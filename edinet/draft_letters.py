#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
draft_letters.py — fetch_yakuin.py が出した役員一覧から、Grok で手紙の下書きを作る

使い方:
    python3 draft_letters.py yakuin_<企業名>.csv --pitch "売りたいもの" [オプション]

例:
    python3 draft_letters.py yakuin_架空製鉄.csv --pitch "営業部門向けのAI業務支援" \
        --role CDO --role DX --angle "中期経営計画のテーマから入る" --limit 3

    # API を呼ばずに、Grok に送る指示文だけを確かめる
    python3 draft_letters.py yakuin_架空製鉄.csv --pitch "..." --dry-run

処理の流れ:
    1. 役員一覧の CSV を読む（列: 企業名, 氏名, 役職, 生年月日, ...）
    2. --role で役職を絞る（指定が無ければ全員）
    3. 1人ずつ xAI の Grok API に、切り口の違う手紙を3案頼む（構造化出力で JSON を受け取る）
    4. letters_<企業名>.md に書き出す（人が読んで直し、社長が確認してから送る前提）

Grok に送るのは 企業名・氏名・役職・切り口・売りたいもの だけ。生年月日は送らない。

依存: Python 標準ライブラリのみ
必要な環境変数: XAI_API_KEY（--dry-run のときは不要）
任意の環境変数: XAI_MODEL（既定 grok-4.7）
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from urllib import error as urlerror
from urllib import request as urlrequest

API_URL = "https://api.x.ai/v1/chat/completions"
DEFAULT_MODEL = "grok-4.7"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Grok に返してほしい形。3案それぞれに見出しと本文を持たせる
DRAFTS_SCHEMA = {
    "type": "object",
    "properties": {
        "drafts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"label": {"type": "string"}, "body": {"type": "string"}},
                "required": ["label", "body"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["drafts"],
    "additionalProperties": False,
}


def read_officers(path):
    """役員一覧の CSV を読み、[{company, name, role}] を返す。BOM付きでも読める。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    officers = []
    for r in rows:
        name = (r.get("氏名") or "").strip()
        if not name:
            continue
        officers.append({
            "company": (r.get("企業名") or "").strip(),
            "name": name,
            "role": (r.get("役職") or "").strip(),
        })
    return officers


def filter_by_role(officers, keywords):
    """役職に keywords のどれかを含む人だけ残す。keywords が空なら全員。"""
    if not keywords:
        return officers
    kws = [k.lower() for k in keywords]
    return [o for o in officers if any(k in o["role"].lower() for k in kws)]


def build_prompt(officer, pitch, angle):
    """1人ぶんの指示文を作る。画面版（gas/Code.gs の letterPrompt_）と同じ条件にそろえる。"""
    return "\n".join([
        "あなたはエンタープライズ企業の決裁者宛てアポ獲得レターの専門家です。",
        "以下の条件で、切り口の異なるパーソナライズ手紙本文を必ず3案、日本語で書いてください。",
        "各案は250〜350字。拝啓〜敬具の手紙形式。差出人名は「（差出人名）」のまま残す。",
        "20分の面談依頼と、後日秘書ご担当者様へ架電する旨で締めること。",
        "事実として確かめられないこと（数字・受賞・取引実績など）は書かないこと。",
        "",
        f"企業名: {officer['company']}",
        f"宛先: {officer['role']} {officer['name']} 様",
        f"切り口: {angle or 'おまかせ（3案で切り口を変える）'}",
        f"差出人が売りたいもの: {pitch}",
        "",
        "各案の label は切り口の違いが一目で分かる短い見出しにすること。",
        '出力は {"drafts":[{"label":"…","body":"…"},…]} のJSONのみ。',
    ])


def call_grok(prompt, api_key, model, opener=urlrequest.urlopen, retries=2):
    """Grok に1回頼んで 3案のリストを返す。429/5xx は少し待って取り直す。"""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "letter_drafts", "schema": DRAFTS_SCHEMA, "strict": True},
        },
    }
    body = json.dumps(payload).encode("utf-8")
    last_err = None
    for attempt in range(retries + 1):
        req = urlrequest.Request(API_URL, data=body, method="POST", headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })
        try:
            with opener(req, timeout=120) as res:
                data = json.loads(res.read().decode("utf-8"))
            text = data["choices"][0]["message"]["content"]
            drafts = json.loads(text)["drafts"]
            if not drafts:
                raise ValueError("Grokの応答に案がありません")
            return drafts[:3]
        except urlerror.HTTPError as e:
            last_err = f"Grok APIエラー ({e.code})"
            if e.code in (429, 500, 502, 503) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(last_err) from e
    raise RuntimeError(last_err or "Grok APIに接続できませんでした")


def render_markdown(results, pitch, model):
    """人が読んで直すための Markdown を作る。"""
    lines = ["# 手紙の下書き（Grok）", "",
             f"- 売りたいもの: {pitch}", f"- モデル: {model}",
             "- 送る前に、事実と固有名詞を人が確かめること。", ""]
    for officer, drafts in results:
        lines += [f"## {officer['company']} {officer['role']} {officer['name']} 様", ""]
        for i, d in enumerate(drafts):
            lines += [f"### 案{'ABC'[i]}：{d['label']}", "", d["body"].strip(), ""]
    return "\n".join(lines)


def main(argv=None, opener=urlrequest.urlopen):
    ap = argparse.ArgumentParser(description="役員一覧から Grok で手紙の下書きを作る")
    ap.add_argument("csv_path", help="fetch_yakuin.py が出した yakuin_<企業名>.csv")
    ap.add_argument("--pitch", required=True, help="差出人が売りたいもの")
    ap.add_argument("--angle", default="", help="切り口（例: 中期経営計画のテーマから入る）")
    ap.add_argument("--role", action="append", default=[], help="役職で絞る語（複数可）")
    ap.add_argument("--limit", type=int, default=5, help="何人まで作るか（既定5）")
    ap.add_argument("--dry-run", action="store_true", help="APIを呼ばず指示文だけ表示する")
    ap.add_argument("--out", default="", help="出力先（既定 letters_<企業名>.md）")
    args = ap.parse_args(argv)

    officers = filter_by_role(read_officers(args.csv_path), args.role)[: args.limit]
    if not officers:
        print("[警告] 条件に合う役員がいません（--role を見直してください）")
        return 1

    model = os.environ.get("XAI_MODEL", DEFAULT_MODEL)
    if args.dry_run:
        for o in officers:
            print(f"----- {o['company']} {o['role']} {o['name']} -----")
            print(build_prompt(o, args.pitch, args.angle))
        return 0

    api_key = os.environ.get("XAI_API_KEY", "").strip()
    if not api_key:
        print("[エラー] 環境変数 XAI_API_KEY が未設定です（https://console.x.ai で発行）")
        return 2

    results = []
    for o in officers:
        print(f"[情報] {o['company']} {o['role']} {o['name']} 様の下書きを作成中...")
        try:
            results.append((o, call_grok(build_prompt(o, args.pitch, args.angle), api_key, model, opener)))
        except (RuntimeError, ValueError, KeyError, json.JSONDecodeError) as e:
            print(f"[警告] {o['name']} 様の分は作れませんでした: {e}")

    if not results:
        return 3
    company = re.sub(r'[\\/:*?"<>|\s]', "", officers[0]["company"]) or "company"
    out_path = args.out or os.path.join(SCRIPT_DIR, f"letters_{company}.md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(render_markdown(results, args.pitch, model))
    print(f"[完了] {len(results)}人ぶんを書き出しました: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
