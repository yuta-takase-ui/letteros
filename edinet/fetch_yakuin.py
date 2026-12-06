#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_yakuin.py — 上場企業の役員情報をEDINET（金融庁の開示システム）から自動取得する
LetterOS（仮称）Stage 1 プロトタイプ

使い方:
    python3 fetch_yakuin.py <企業名または証券コード> [複数可]

例:
    python3 fetch_yakuin.py トヨタ自動車
    python3 fetch_yakuin.py 7203 6758 "任天堂"

処理の流れ:
    1. EDINETコードリスト（CSV）で企業名/証券コード → EDINETコードを解決
    2. 書類一覧APIを過去1年ぶん遡り、最新の有価証券報告書（docTypeCode=120）を特定
    3. 書類取得APIで CSV版（type=5）のZIPをダウンロード
    4. CSVの中から「役員の状況」のTextBlock（HTML）を抽出
    5. HTMLテーブルをパースして 氏名・役職・生年月日 を構造化
    6. yakuin_<企業名>.csv に出力

依存: Python 標準ライブラリのみ（requests 不要）
必要な環境変数: EDINET_API_KEY
"""

import csv
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

# ---------------------------------------------------------------------------
# 定数（接続先・保存先）
# ---------------------------------------------------------------------------

# EDINET API v2 のベースURL（金融庁の公式API）
API_BASE = "https://api.edinet-fsa.go.jp/api/v2"

# EDINETコードリスト（企業名⇔EDINETコードの対応表）の配布URL。ZIP形式
CODELIST_URL = "https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip"

# このスクリプトが置いてあるフォルダ。出力・キャッシュの基準にする
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# EDINETコードリストのキャッシュ置き場（毎回ダウンロードしないため）
CACHE_DIR = os.path.join(SCRIPT_DIR, "cache")
CODELIST_CACHE = os.path.join(CACHE_DIR, "Edinetcode.zip")

# 有価証券報告書の書類種別コード（EDINETの仕様で「120」が有報）
DOC_TYPE_ANNUAL_REPORT = "120"

# 書類一覧APIを何日ぶん遡るか（有報は年1回提出なので365日で必ず1回は出る）
LOOKBACK_DAYS = 365

# APIを連続で叩くときの待ち時間（秒）。相手のサーバーに負荷をかけないための礼儀
API_WAIT_SEC = 0.2


# ---------------------------------------------------------------------------
# APIキーの取得（無ければ取得手順を案内して終了）
# ---------------------------------------------------------------------------

def get_api_key():
    """環境変数からEDINETのAPIキーを読む。

    なぜ必要か: EDINET API v2 は無料だが、利用登録して発行された
    APIキーを付けないとデータを返してくれない仕様のため。
    """
    key = os.environ.get("EDINET_API_KEY", "").strip()
    if key:
        return key

    print("""
[エラー] 環境変数 EDINET_API_KEY が設定されていません。

EDINET APIキーの取得手順（無料・5分程度）:
  1. EDINETのトップページを開く
       https://disclosure2.edinet-fsa.go.jp/
  2. ページ下部などの「EDINET API」リンクから API利用規約のページへ進む
     （直接の案内ページ: https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/WZEK0110.html ）
  3. 利用規約に同意し、メールアドレスを登録する
  4. 届いたメールの認証コードで本登録すると、APIキーが発行される
  5. 発行されたキーを環境変数に設定する:
       export EDINET_API_KEY="発行されたキー"
     （毎回使うなら ~/.zshrc や ~/.bashrc に追記しておく）

設定後にもう一度実行してください:
    python3 fetch_yakuin.py <企業名または証券コード>
""")
    sys.exit(1)


# ---------------------------------------------------------------------------
# HTTP通信の共通部品（標準ライブラリ urllib で実装。requests 不要）
# ---------------------------------------------------------------------------

def http_get(url, params=None, timeout=60):
    """URLにGETリクエストを送り、レスポンスの中身（バイト列）を返す。

    なぜ自作するか: 外部ライブラリ requests が入っていない環境でも
    動かせるように、標準ライブラリだけで通信部分をまかなうため。
    """
    if params:
        url = url + "?" + urlparse.urlencode(params)
    req = urlrequest.Request(url, headers={"User-Agent": "LetterOS-prototype/0.1"})
    with urlrequest.urlopen(req, timeout=timeout) as resp:
        return resp.read(), resp.headers.get("Content-Type", "")


# ---------------------------------------------------------------------------
# ステップ1: EDINETコードリストで企業を特定する
# ---------------------------------------------------------------------------

def load_codelist():
    """EDINETコードリスト（全提出者の一覧CSV）を読み込んで返す。

    なぜ必要か: EDINETのAPIは「EDINETコード」(E12345のような番号)でしか
    企業を指定できない。人間が使う企業名・証券コードから変換する対応表がこれ。
    初回だけダウンロードし、cache/ に保存して2回目以降は再利用する。
    """
    if not os.path.exists(CODELIST_CACHE):
        print("[情報] EDINETコードリストをダウンロードしています（初回のみ）...")
        os.makedirs(CACHE_DIR, exist_ok=True)
        data, _ = http_get(CODELIST_URL)
        with open(CODELIST_CACHE, "wb") as f:
            f.write(data)
        print(f"[情報] キャッシュに保存しました: {CODELIST_CACHE}")

    rows = []
    with zipfile.ZipFile(CODELIST_CACHE) as zf:
        # ZIPの中のCSVファイルを探す（通常は EdinetcodeDlInfo.csv 1本）
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            raise RuntimeError("コードリストZIPの中にCSVが見つかりません")
        with zf.open(csv_names[0]) as f:
            # EDINET配布のCSVはShift-JIS系（cp932）。1行目はメタ情報なので飛ばす
            text = io.TextIOWrapper(f, encoding="cp932", errors="replace")
            reader = csv.reader(text)
            all_rows = list(reader)

    # 1行目=メタ情報、2行目=見出し、3行目以降=データ という構造
    if len(all_rows) < 3:
        raise RuntimeError("コードリストCSVの中身が想定より短いです")
    header = all_rows[1]
    for r in all_rows[2:]:
        if len(r) < len(header):
            continue
        rows.append(dict(zip(header, r)))
    return rows


def _col(row, keyword):
    """列名のゆらぎ（全角・空白など）に強くするため、部分一致で列の値を取る補助関数。"""
    for k, v in row.items():
        if keyword in k:
            return v
    return ""


def resolve_company(query, codelist):
    """企業名または証券コードから、該当企業の1行（EDINETコード入り）を探す。

    なぜベストエフォートか: 「トヨタ」だけだと複数社ヒットする等、
    人間の入力はあいまいなので、確実な順（証券コード→名前完全一致→部分一致）で探し、
    決めきれないときは候補を表示してその企業はスキップする。
    """
    query = query.strip()

    # --- 証券コードで検索（4桁 or 5桁の数字）---
    # コードリスト上の証券コードは5桁（例: トヨタ7203 → 72030）で入っている
    if re.fullmatch(r"\d{4,5}", query):
        target = query if len(query) == 5 else query + "0"
        for row in codelist:
            if _col(row, "証券コード").strip() == target:
                return row
        print(f"[警告] 証券コード {query} に該当する上場企業が見つかりません")
        return None

    # --- 企業名で検索 ---
    def name_of(row):
        return _col(row, "提出者名").strip()

    # 完全一致 →「株式会社」を除いた一致 → 部分一致 の順で探す
    exact = [r for r in codelist if name_of(r) == query]
    if exact:
        return exact[0]

    norm = query.replace("株式会社", "").strip()
    stripped = [r for r in codelist if name_of(r).replace("株式会社", "").strip() == norm]
    if stripped:
        return stripped[0]

    partial = [r for r in codelist if norm and norm in name_of(r)]
    # 上場企業を優先（手紙の宛先は上場企業の役員を想定しているため）
    listed = [r for r in partial if "上場" in _col(r, "上場区分")]
    pool = listed or partial
    if len(pool) == 1:
        return pool[0]
    if len(pool) > 1:
        print(f"[警告] 「{query}」は複数の企業に一致しました。より正確な名前か証券コードで指定してください:")
        for r in pool[:10]:
            print(f"    - {name_of(r)}（証券コード: {_col(r, '証券コード') or 'なし'}）")
        return None

    print(f"[警告] 「{query}」に一致する企業が見つかりません（EDINET提出者のみ検索対象）")
    return None


# ---------------------------------------------------------------------------
# ステップ2: 書類一覧APIで最新の有価証券報告書を探す
# ---------------------------------------------------------------------------

def candidate_dates(closing_str=""):
    """有報の提出日候補を賢く絞る。

    書類一覧APIは「1日ずつ」しか照会できないため総当たりは遅い。
    有報は決算日の約2〜3.5ヶ月後に提出されるので、その窓（+55〜110日）を
    直近2年度ぶん優先し、外れた会社向けに直近180日の総当たりを後ろに足す。
    """
    m, d = 3, 31  # 決算日が読めない場合は3月末と仮定
    mt = re.search(r"(\d{1,2})月(\d{1,2})日", str(closing_str or ""))
    if mt:
        m, d = int(mt.group(1)), int(mt.group(2))
    today = date.today()
    dates, seen = [], set()

    def push(dt):
        s = dt.isoformat()
        if s not in seen:
            seen.add(s)
            dates.append(s)

    ends, y = [], today.year
    while len(ends) < 2 and y >= today.year - 2:
        try:
            e = date(y, m, d)
        except ValueError:  # 2月29日など存在しない日付
            e = date(y, m, 28)
        if (today - e).days >= 55:
            ends.append(e)
        y -= 1
    for e in ends:
        cur = min(e + timedelta(days=110), today)
        start = e + timedelta(days=55)
        while cur >= start:
            push(cur)
            cur -= timedelta(days=1)
    for i in range(181):
        push(today - timedelta(days=i))
    return dates[:330]


def find_latest_annual_report(edinet_code, api_key, closing_str=""):
    """指定企業の最新の有価証券報告書（docID）を探す。

    決算日から提出時期を推定した候補日リスト（candidate_dates）を
    新しい順に照会し、最初に見つかった有報を返す。
    """
    dates = candidate_dates(closing_str)
    for i, ds in enumerate(dates):
        if i > 0 and i % 30 == 0:
            print(f"    ... 検索中（{i}/{len(dates)}日目・{ds}周辺）")
        params = {
            "date": ds,
            "type": "2",  # 2 = 提出書類の一覧＋メタデータを返すモード
            "Subscription-Key": api_key,
        }
        try:
            raw, _ = http_get(f"{API_BASE}/documents.json", params)
        except urlerror.HTTPError as e:
            if e.code in (401, 403):
                print("[エラー] APIキーが拒否されました（401/403）。EDINET_API_KEY を確認してください")
                sys.exit(1)
            print(f"[警告] {d.isoformat()} の一覧取得に失敗（HTTP {e.code}）。この日は飛ばします")
            continue

        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue

        # 注意: EDINET APIはキーが無効でも「HTTP 200＋中身がエラーJSON」を返す仕様。
        # 中身のステータスも確認しないと、エラーに気づかず1年ぶん空振りしてしまう
        inner_status = str(data.get("StatusCode")
                           or (data.get("metadata") or {}).get("status") or "")
        if inner_status in ("401", "403"):
            print("[エラー] APIキーが拒否されました。EDINET_API_KEY の値を確認してください")
            print(f"        APIからの応答: {data.get('message', '')}")
            sys.exit(1)

        for doc in data.get("results", []) or []:
            if (doc.get("edinetCode") == edinet_code
                    and doc.get("docTypeCode") == DOC_TYPE_ANNUAL_REPORT):
                return doc

        time.sleep(API_WAIT_SEC)  # サーバーへの負荷を抑えるため少し待つ

    return None


# ---------------------------------------------------------------------------
# ステップ3: 書類取得APIでCSV版のZIPをダウンロード
# ---------------------------------------------------------------------------

def download_document_zip(doc_id, api_key, doc_type="5"):
    """書類IDを指定して書類データのZIPをダウンロードする。

    doc_type="5" はCSV変換版（解析しやすい）、"1" は提出データ一式（本文HTML入り）。
    なぜ2種類使うか: 新しい提出方式の会社はCSV版に役員の「表」が入っておらず、
    本文HTMLから取るしかないため（新興市場の会社に多い）。
    """
    params = {"type": str(doc_type), "Subscription-Key": api_key}
    raw, ctype = http_get(f"{API_BASE}/documents/{doc_id}", params)
    # エラー時はZIPではなくJSONが返ってくる仕様なので、中身を確認する
    if "json" in ctype.lower():
        raise RuntimeError(f"書類データが取得できませんでした: {raw[:200]!r}")
    return raw


def looks_like_table(html_text):
    """役員の「表」を含んでいそうか（素のHTMLでもエスケープ済みでも判定）。"""
    low = (html_text or "").lower()
    return "<table" in low or "&lt;table" in low


def cut_officers_section(h):
    """本文HTMLから「役員の状況」の節だけを切り出す。

    大株主の状況など、氏名列を持つ別の表を巻き込まないための範囲限定。
    """
    s = h.find("【役員の状況】")
    if s < 0:
        s = h.find("役員の状況")
    if s < 0:
        return None
    enders = ["【監査の状況】", "【コーポレート・ガバナンスの状況", "【株式の保有状況】", "【監査報酬"]
    cands = [p for p in (h.find(t, s + 10) for t in enders) if p >= 0]
    e = min(cands) if cands else min(len(h), s + 400000)
    cut = h[s:e]
    return cut if "<table" in cut.lower() else None


def extract_officers_from_honbun(zip_bytes):
    """提出データ一式（type=1）のZIPから、本文HTMLの役員の状況を切り出す。

    「第4 提出会社の状況」（ファイル名に 0104010 を含む本文）を最優先で見る。
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = [n for n in zf.namelist()
                 if "honbun" in n and n.lower().endswith((".htm", ".html"))]
        pub = [n for n in names if "PublicDoc" in n]
        pool = sorted(pub or names, key=lambda n: 0 if "0104010" in n else 1)
        for n in pool:
            data = zf.read(n)
            try:
                h = data.decode("utf-8")
            except UnicodeDecodeError:
                h = data.decode("cp932", errors="replace")
            if "役員の状況" not in h:
                continue
            cut = cut_officers_section(h)
            if cut:
                return cut, n.split("/")[-1]
    return None, None


# ---------------------------------------------------------------------------
# ステップ4: ZIP内のCSVから「役員の状況」TextBlock（HTML）を抽出
# ---------------------------------------------------------------------------

def extract_officer_html(zip_bytes):
    """有報CSVのZIPから「役員の状況」のHTML本文を取り出す。

    なぜ部分一致で探すか: 「役員の状況」を入れるタグ名は
    jpcrp_cor:InformationAboutOfficersTextBlock が代表だが、
    会社・年度・様式によって微妙に違うことがある。
    タグ名の部分一致＋項目名の日本語一致の両方で柔軟に拾う。
    """
    candidates = []  # (優先度, 要素ID, HTML) を貯めて一番良いものを選ぶ

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for name in zf.namelist():
            if not name.lower().endswith(".csv"):
                continue
            with zf.open(name) as f:
                # EDINETのCSV版は UTF-16 エンコード・タブ区切り という特殊な形式
                try:
                    text = f.read().decode("utf-16")
                except UnicodeDecodeError:
                    continue
            reader = csv.reader(io.StringIO(text), delimiter="\t")
            rows = list(reader)
            if not rows:
                continue
            header = rows[0]

            # 「要素ID」「項目名」「値」の列位置を特定する（列名の部分一致）
            def col_index(kw):
                for idx, h in enumerate(header):
                    if kw in h:
                        return idx
                return -1

            i_elem = col_index("要素ID")
            i_item = col_index("項目名")
            i_val = col_index("値")
            if i_val < 0:
                continue

            for r in rows[1:]:
                if len(r) <= i_val:
                    continue
                elem = r[i_elem] if i_elem >= 0 else ""
                item = r[i_item] if i_item >= 0 else ""
                val = r[i_val]

                # 役員の状況らしい要素かどうかを判定（タグ名 or 日本語の項目名）
                elem_hit = "informationaboutofficers" in elem.lower()
                item_hit = "役員の状況" in item
                if not (elem_hit or item_hit):
                    continue

                # HTMLのテーブルを含むものを最優先（氏名一覧が入っているのはこれ）
                score = 0
                if elem_hit:
                    score += 2
                if "<table" in val.lower():
                    score += 4
                candidates.append((score, elem or item, val))

    if not candidates:
        return None, None
    candidates.sort(key=lambda c: c[0], reverse=True)
    best = candidates[0]
    return best[2], best[1]


# ---------------------------------------------------------------------------
# ステップ5: HTMLテーブルのパース（標準ライブラリ html.parser 使用）
# ---------------------------------------------------------------------------

class _TableGridParser(HTMLParser):
    """HTML文字列の中の<table>を「文字列の2次元表」に変換するパーサー。

    なぜ自作するか: 依存を標準ライブラリに抑えるため（BeautifulSoup等を使わない）。
    有報のテーブルは rowspan/colspan（セル結合）だらけなので、
    結合セルを展開して、Excelのような素直なマス目に直すのが仕事。
    """

    def __init__(self):
        super().__init__()
        self.tables = []        # 完成したテーブル（マス目展開済み）の一覧
        self._depth = 0         # 入れ子テーブルを無視するための深さカウンタ
        self._rows = None       # 処理中テーブルの行データ
        self._row = None        # 処理中の行
        self._cell = None       # 処理中セルの文字列の断片
        self._span = (1, 1)     # 処理中セルの (rowspan, colspan)

    # --- タグの開始 ---
    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._rows = []
            return
        if self._depth != 1:
            return  # テーブル外・入れ子テーブル内は無視（文字だけ拾う）
        if tag == "tr":
            # 前の行の</tr>が省略されたHTMLでも行を失わないよう、先に確定させる
            self._flush_cell()
            self._flush_row()
            self._row = []
        elif tag in ("td", "th"):
            self._flush_cell()
            a = dict(attrs)
            self._span = (self._to_int(a.get("rowspan")), self._to_int(a.get("colspan")))
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")  # 改行タグはセル内の区切りとして残す

    # --- タグの終了 ---
    def handle_endtag(self, tag):
        if tag == "table":
            if self._depth == 1:
                self._flush_cell()
                self._flush_row()
                if self._rows:
                    self.tables.append(self._expand(self._rows))
                self._rows = None
            self._depth = max(0, self._depth - 1)
            return
        if self._depth != 1:
            return
        if tag in ("td", "th"):
            self._flush_cell()
        elif tag == "tr":
            self._flush_cell()
            self._flush_row()

    # --- タグに挟まれた文字 ---
    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    # --- 内部の後片付け ---
    def _flush_cell(self):
        """開きっぱなしのセルを行に確定させる（閉じタグ漏れのHTML対策）。"""
        if self._cell is not None and self._row is not None:
            text = "".join(self._cell)
            rs, cs = self._span
            self._row.append((text, rs, cs))
        self._cell = None
        self._span = (1, 1)

    def _flush_row(self):
        """開きっぱなしの行をテーブルに確定させる。"""
        if self._row is not None and self._rows is not None and self._row:
            self._rows.append(self._row)
        self._row = None

    @staticmethod
    def _to_int(v):
        """rowspan/colspan属性を安全に整数化する（無い・壊れている場合は1）。"""
        try:
            return max(1, int(str(v).strip()))
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _expand(rows):
        """rowspan/colspan（セル結合）を展開して、全行同じ列数のマス目にする。

        なぜ必要か: 有報の役員表は「氏名が2行ぶん結合」のような作りが多く、
        結合を展開しないと行と列がズレて、氏名と生年月日の対応が壊れるため。
        """
        grid = []
        carry = {}  # 列番号 → (あと何行ぶんこのセルが続くか, 文字列)
        for cells in rows:
            out = []
            col = 0
            queue = list(cells)
            while queue or any(c >= col for c in carry):
                if col in carry:
                    remain, text = carry.pop(col)
                    out.append(text)
                    if remain > 1:
                        carry[col] = (remain - 1, text)
                    col += 1
                elif queue:
                    text, rs, cs = queue.pop(0)
                    for _ in range(cs):
                        out.append(text)
                        if rs > 1:
                            carry[col] = (rs - 1, text)
                        col += 1
                else:
                    out.append("")  # 空セル省略などで欠けた列は空文字で埋める
                    col += 1
            grid.append(out)
        return grid


def _clean(text):
    """セル内の文字列を整える（連続する空白・改行を1つのスペースに）。"""
    return re.sub(r"\s+", " ", (text or "")).strip()


def _clean_name(text):
    """氏名セルの文字列を整える。

    なぜ特別扱いか: 氏名セルにはふりがなや注記が同居していることがある。
    複数行あるときは漢字を含む行を氏名とみなす（ベストエフォート）。
    """
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    if not lines:
        return ""
    # 漢字（CJK統合漢字）を含む行を優先して氏名とみなす
    kanji_lines = [ln for ln in lines if re.search(r"[一-鿿]", ln)]
    picked = kanji_lines[0] if kanji_lines else lines[0]
    return _clean(picked)


def _clean_birth(text):
    """生年月日セルから日付らしい部分だけを抜き出す。

    なぜ必要か: セルには「1965年4月1日生」「昭和40年4月1日」のように
    書式ゆれ・余計な文字（「生」）が混ざるため、日付部分だけ拾って整える。
    """
    t = _clean(text)
    m = re.search(
        r"((?:明治|大正|昭和|平成|令和)\s*\d{1,2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
        r"|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)",
        t,
    )
    if m:
        return re.sub(r"\s+", "", m.group(1))
    return t.rstrip("生").strip()


def parse_officers(html_text):
    """「役員の状況」のHTMLから役員一覧を抜き出す（本プロトタイプの心臓部）。

    戻り値: (役員のリスト, 警告メッセージのリスト)
        役員は {"name": 氏名, "role": 役職, "birth": 生年月日} の辞書。

    なぜベストエフォートか: 有報のテーブル構造は会社ごとにバラバラ
    （役名・職名が別列/同列、男女で表が分かれる、ふりがな行あり等）。
    見出し行から「氏名」「役職」「生年月日」の列を推定して拾い、
    拾えなかった場合も例外で落とさず警告を返す設計にしている。
    """
    warnings = []
    officers = []

    # CSV版にエスケープ形式（&lt;table）で格納された書類への対策：実体参照を戻す
    if html_text and "<table" not in html_text.lower() and "&lt;table" in html_text.lower():
        html_text = (html_text.replace("&lt;", "<").replace("&gt;", ">")
                     .replace("&quot;", '"').replace("&#39;", "'").replace("&amp;", "&"))

    if not html_text or "<table" not in html_text.lower():
        warnings.append("HTML内にテーブルが見つかりませんでした。書類の本文を直接確認してください")
        return officers, warnings

    parser = _TableGridParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception as e:  # HTMLが壊れていても、途中まで読めた分は使う
        warnings.append(f"HTMLの解析中にエラーが発生しました（途中まで解析）: {e}")

    matched_any_table = False
    seen = set()  # 同一人物の重複行（セル結合の展開で生じる）を除くための記録

    for grid in parser.tables:
        # --- 見出し行を探す: 最初の数行のうち「氏名」を含む行 ---
        header_idx = -1
        for i, row in enumerate(grid[:5]):
            if any("氏名" in _clean(c) for c in row):
                header_idx = i
                break
        if header_idx < 0:
            continue  # 役員表ではないテーブル（注記など）はスキップ
        matched_any_table = True
        header = [_clean(c) for c in grid[header_idx]]

        # --- 列の位置を推定する ---
        def find_col(keywords):
            for idx, h in enumerate(header):
                if any(kw in h for kw in keywords):
                    return idx
            return -1

        name_col = find_col(["氏名"])
        birth_col = find_col(["生年月日"])
        # 役職は「役名」「職名」が別列のことがあるので、該当列を全部集めて結合する
        role_cols = []
        for idx, h in enumerate(header):
            if any(kw in h for kw in ["役職", "役名", "職名"]) and idx not in role_cols:
                role_cols.append(idx)

        # --- データ行を1行ずつ処理する ---
        for row in grid[header_idx + 1:]:
            name = _clean_name(row[name_col]) if name_col < len(row) else ""
            if not name or name == "氏名":
                continue
            # 合計行・注記行は役員ではないので飛ばす
            if name in ("計", "合計") or name.startswith(("（注", "(注", "※")):
                continue

            roles = []
            for rc in role_cols:
                if rc < len(row):
                    v = _clean(row[rc])
                    if v and v not in roles:
                        roles.append(v)
            role = " ".join(roles)

            birth = _clean_birth(row[birth_col]) if 0 <= birth_col < len(row) else ""

            key = (name, birth)
            if key in seen:
                continue  # セル結合の展開による同一人物の重複行
            seen.add(key)
            officers.append({"name": name, "role": role, "birth": birth})

    if not matched_any_table:
        warnings.append("「氏名」列を持つテーブルが見つかりませんでした（表の構造が想定外の可能性）")
    elif not officers:
        warnings.append("テーブルは見つかりましたが、役員を1人も抽出できませんでした")

    return officers, warnings


# ---------------------------------------------------------------------------
# ステップ6: CSVファイルへの出力
# ---------------------------------------------------------------------------

def write_output_csv(company_name, officers, doc_id):
    """抽出した役員一覧を yakuin_<企業名>.csv として保存する。

    なぜ utf-8-sig か: Windows の Excel でダブルクリックしたときに
    文字化けしないようにするため（BOM付きUTF-8）。
    """
    safe_name = re.sub(r'[\\/:*?"<>|\s]', "", company_name)
    out_path = os.path.join(SCRIPT_DIR, f"yakuin_{safe_name}.csv")
    today = date.today().isoformat()
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["企業名", "氏名", "役職", "生年月日", "取得元書類ID", "取得日"])
        for o in officers:
            w.writerow([company_name, o["name"], o["role"], o["birth"], doc_id, today])
    return out_path


# ---------------------------------------------------------------------------
# メイン処理: 企業ごとに 解決→検索→取得→抽出→出力 を回す
# ---------------------------------------------------------------------------

def process_company(query, codelist, api_key):
    """1社ぶんの処理をまとめて実行する。失敗しても例外で全体を止めない。"""
    print(f"\n=== {query} ===")

    # (a) 企業名/証券コード → EDINETコード
    row = resolve_company(query, codelist)
    if row is None:
        return False
    edinet_code = _col(row, "ＥＤＩＮＥＴコード") or _col(row, "EDINETコード")
    company_name = _col(row, "提出者名").strip()
    print(f"[情報] 企業を特定: {company_name}（EDINETコード: {edinet_code}）")

    # (b) 最新の有価証券報告書を探す（決算日から提出時期を推定して高速化）
    print("[情報] 最新の有価証券報告書を検索中（決算日から提出時期を推定します）...")
    doc = find_latest_annual_report(edinet_code, api_key, _col(row, "決算日"))
    if doc is None:
        print(f"[警告] 過去{LOOKBACK_DAYS}日以内に {company_name} の有価証券報告書が見つかりません")
        print("       （新規上場直後、決算期変更、持株会社経由の提出などの可能性）")
        return False
    doc_id = doc.get("docID", "")
    print(f"[情報] 有報を発見: {doc.get('docDescription', '')} "
          f"（書類ID: {doc_id} / 提出日: {doc.get('submitDateTime', '')}）")

    # (c) CSV版ZIPをダウンロード
    print("[情報] 書類のCSV版をダウンロード中...")
    try:
        zip_bytes = download_document_zip(doc_id, api_key, "5")
    except (RuntimeError, urlerror.HTTPError) as e:
        print(f"[警告] 書類の取得に失敗しました: {e}")
        return False

    # (d) 「役員の状況」TextBlockを抽出。表が無い形式なら本文HTMLに切り替える
    html_text, elem_id = extract_officer_html(zip_bytes)
    if html_text is None or not looks_like_table(html_text):
        print("[情報] CSV版に役員の表が無い形式のため、本文HTML（提出会社の状況）から抽出します...")
        try:
            zip1 = download_document_zip(doc_id, api_key, "1")
            h2, src = extract_officers_from_honbun(zip1)
            if h2 is not None:
                html_text, elem_id = h2, "本文HTML:" + (src or "")
        except (RuntimeError, urlerror.HTTPError) as e:
            print(f"[警告] 本文HTMLの取得に失敗しました: {e}")
    if html_text is None:
        print("[警告] この書類から「役員の状況」の要素が見つかりませんでした")
        return False
    print(f"[情報] 「役員の状況」を発見（要素: {elem_id}）")

    # (e) HTMLテーブルから氏名・役職・生年月日を抽出
    officers, warnings = parse_officers(html_text)
    for w in warnings:
        print(f"[警告] {w}")
    if not officers:
        print("[警告] 役員を抽出できませんでした。書類を人間の目で確認してください")
        print(f"       https://disclosure2.edinet-fsa.go.jp/ で書類ID {doc_id} を検索")
        return False

    # (f) CSVに出力
    out_path = write_output_csv(company_name, officers, doc_id)
    print(f"[完了] {len(officers)}名の役員を抽出 → {out_path}")
    for o in officers[:5]:
        print(f"    {o['name']} / {o['role']} / {o['birth']}")
    if len(officers) > 5:
        print(f"    ... ほか{len(officers) - 5}名")
    return True


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    api_key = get_api_key()

    try:
        codelist = load_codelist()
    except Exception as e:
        print(f"[エラー] EDINETコードリストの取得・読み込みに失敗しました: {e}")
        print(f"        キャッシュが壊れている場合は {CODELIST_CACHE} を削除して再実行してください")
        sys.exit(1)
    print(f"[情報] EDINETコードリスト読み込み完了（{len(codelist)}件）")

    ok, ng = 0, 0
    for query in sys.argv[1:]:
        try:
            if process_company(query, codelist, api_key):
                ok += 1
            else:
                ng += 1
        except KeyboardInterrupt:
            print("\n[中断] ユーザー操作により中断しました")
            sys.exit(130)
        except Exception as e:
            # 1社の失敗で全体を止めない（複数社指定時の安全網）
            print(f"[警告] {query} の処理中に予期しないエラー: {e}")
            ng += 1

    print(f"\n===== 結果: 成功 {ok}社 / 失敗 {ng}社 =====")
    if ok:
        print("[注意] 有報は年1回の提出です。直近の人事異動は反映されていません。")
        print("       手紙の宛名に使う前に、必ず各社の公式サイトで現任か確認してください。")


if __name__ == "__main__":
    main()
