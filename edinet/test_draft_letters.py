#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_draft_letters.py — draft_letters.py を、Grok の返事を真似た偽物で試す

使い方:
    python3 test_draft_letters.py

ネットワークと API キーは使わない。架空の会社と人物だけを使う。
"""

import io
import json
import os
import sys
import tempfile
from urllib import error as urlerror

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import draft_letters as dl

RESULTS = []


def check(name, cond):
    RESULTS.append((name, bool(cond)))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_opener(responses, seen):
    """responses を順に返す偽の urlopen。例外を入れるとそれを投げる。"""
    def opener(req, timeout=None):
        seen.append(req)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return FakeResponse(json.dumps(r).encode("utf-8"))
    return opener


def grok_ok(n=3):
    drafts = [{"label": f"切り口{i}", "body": f"拝啓 本文{i} 敬具"} for i in range(n)]
    return {"choices": [{"message": {"content": json.dumps({"drafts": drafts}, ensure_ascii=False)}}]}


def write_csv(rows):
    fd, path = tempfile.mkstemp(suffix=".csv")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write("企業名,氏名,役職,生年月日,取得元書類ID,取得日\n")
        for r in rows:
            f.write(",".join(r) + "\n")
    return path


CSV = write_csv([
    ["架空製鉄株式会社", "山田 太郎", "代表取締役社長", "1960年1月1日", "S000TEST", "2026-12-07"],
    ["架空製鉄株式会社", "白石 徹", "常務執行役員 CDO", "1970年2月2日", "S000TEST", "2026-12-07"],
    ["架空製鉄株式会社", "鈴木 花子", "取締役 DX推進本部長", "1975年3月3日", "S000TEST", "2026-12-07"],
])

# 1. 読み込みと絞り込み
officers = dl.read_officers(CSV)
check("CSVから3人を読む", len(officers) == 3)
check("役職で絞る（CDO と DX）", [o["name"] for o in dl.filter_by_role(officers, ["cdo", "DX"])] == ["白石 徹", "鈴木 花子"])
check("絞り込み語が無ければ全員", len(dl.filter_by_role(officers, [])) == 3)

# 2. 指示文に生年月日を入れない
prompt = dl.build_prompt(officers[1], "AI業務支援", "中計から")
check("指示文に宛先と売りたいものが入る", "常務執行役員 CDO 白石 徹 様" in prompt and "AI業務支援" in prompt)
check("指示文に生年月日を入れない", "1970" not in prompt)

# 3. Grok の呼び出し
seen = []
drafts = dl.call_grok("p", "KEY", "grok-4.7", make_opener([grok_ok(4)], seen))
body = json.loads(seen[0].data.decode("utf-8"))
check("3案に切りそろえる", len(drafts) == 3)
check("宛先は api.x.ai", seen[0].full_url == "https://api.x.ai/v1/chat/completions")
check("Bearer で鍵を送る", seen[0].get_header("Authorization") == "Bearer KEY")
check("構造化出力を指定する", body["response_format"]["type"] == "json_schema")
check("モデル名を送る", body["model"] == "grok-4.7")

# 4. 混雑のときは取り直す
dl.time.sleep = lambda s: None
seen = []
err429 = urlerror.HTTPError(dl.API_URL, 429, "busy", {}, None)
drafts = dl.call_grok("p", "KEY", "m", make_opener([err429, grok_ok()], seen))
check("429 のあと取り直して成功", len(drafts) == 3 and len(seen) == 2)

# 5. 鍵の間違いは取り直さずに止める
seen = []
err401 = urlerror.HTTPError(dl.API_URL, 401, "bad", {}, None)
try:
    dl.call_grok("p", "KEY", "m", make_opener([err401], seen))
    check("401 は止める", False)
except RuntimeError as e:
    check("401 は止める", "401" in str(e) and len(seen) == 1)

# 6. 通しで Markdown を書き出す
out = CSV + ".md"
os.environ["XAI_API_KEY"] = "KEY"
seen = []
code = dl.main([CSV, "--pitch", "AI業務支援", "--role", "CDO", "--out", out], opener=make_opener([grok_ok()], seen))
text = open(out, encoding="utf-8").read()
check("通しで終了コード0", code == 0)
check("Markdown に宛先と3案が入る", "白石 徹 様" in text and "### 案C" in text)
check("絞った1人だけ呼ぶ", len(seen) == 1)

# 7. 鍵が無ければ API を呼ばない
os.environ.pop("XAI_API_KEY")
seen = []
code = dl.main([CSV, "--pitch", "x"], opener=make_opener([], seen))
check("鍵なしは終了コード2で呼ばない", code == 2 and not seen)

os.remove(CSV)
os.remove(out)

passed = sum(1 for _, ok in RESULTS if ok)
for name, ok in RESULTS:
    print(("PASS " if ok else "FAIL ") + name)
print(f"\n{passed} passed, {len(RESULTS) - passed} failed")
sys.exit(0 if passed == len(RESULTS) else 1)
