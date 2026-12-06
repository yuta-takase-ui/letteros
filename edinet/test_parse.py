#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_parse.py — fetch_yakuin.py のHTMLパース部分だけを検証するテスト

使い方:
    python3 test_parse.py

何をテストするか:
    EDINETの有価証券報告書「役員の状況」に出てくる典型的なテーブル構造を
    モックHTML（自作の擬似データ）で再現し、氏名・役職・生年月日が
    正しく抽出できることを確認する。実在の人物・企業のデータではない。
    ネットワーク・APIキーは一切不要（パース関数だけを呼ぶ）。
"""

import sys
import os

# 同じフォルダの fetch_yakuin.py からパース関数を読み込む
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_yakuin import parse_officers, extract_officer_html


# ---------------------------------------------------------------------------
# テストの実行基盤（成功/失敗を数えて最後にまとめて報告する）
# ---------------------------------------------------------------------------

RESULTS = []  # (テスト名, 成功したか, 失敗理由)


def check(test_name, condition, detail=""):
    """1つの検証結果を記録する。"""
    RESULTS.append((test_name, bool(condition), detail))


# ---------------------------------------------------------------------------
# テスト1: 標準的な役員表（役名・職名が別列、セル結合あり、和暦・西暦混在）
# ---------------------------------------------------------------------------

def test_standard_table():
    """最も典型的な有報の役員表を模したHTMLでの抽出テスト。

    ポイント:
    - 「役名」「職名」が別の列 → 結合して役職になること
    - 山田太郎の行は rowspan=2 のセル結合 → 行ズレせず1人と数えること
    - 生年月日が和暦（昭和）と西暦の両方 → どちらも拾えること
    """
    html = """
    <p>(2) 役員の状況</p>
    <table border="1">
      <tr>
        <td>役名</td><td>職名</td><td>氏名</td><td>生年月日</td>
        <td>略歴</td><td>任期</td><td>所有株式数(千株)</td>
      </tr>
      <tr>
        <td rowspan="2">代表取締役社長</td>
        <td rowspan="2">社長執行役員</td>
        <td rowspan="2">山田 太郎</td>
        <td rowspan="2">昭和40年4月1日生</td>
        <td>1990年4月 当社入社</td>
        <td rowspan="2">(注)3</td>
        <td rowspan="2">120</td>
      </tr>
      <tr>
        <td>2020年6月 代表取締役社長就任(現任)</td>
      </tr>
      <tr>
        <td>取締役</td>
        <td>専務執行役員 営業本部長</td>
        <td>鈴木 花子</td>
        <td>1970年10月15日生</td>
        <td>2015年6月 取締役就任(現任)</td>
        <td>(注)3</td>
        <td>45</td>
      </tr>
      <tr>
        <td>監査役</td>
        <td>（常勤）</td>
        <td>佐藤 一郎</td>
        <td>昭和35年12月3日生</td>
        <td>2018年6月 監査役就任(現任)</td>
        <td>(注)4</td>
        <td>10</td>
      </tr>
      <tr>
        <td colspan="6">計</td>
        <td>175</td>
      </tr>
    </table>
    """
    officers, warnings = parse_officers(html)
    names = [o["name"] for o in officers]

    check("標準表: 3名を抽出（結合セル・計の行に惑わされない）",
          len(officers) == 3, f"実際: {len(officers)}名 {names}")
    check("標準表: 氏名が正しい",
          names == ["山田 太郎", "鈴木 花子", "佐藤 一郎"], f"実際: {names}")

    if len(officers) == 3:
        check("標準表: 役名と職名が結合される",
              officers[0]["role"] == "代表取締役社長 社長執行役員",
              f"実際: {officers[0]['role']!r}")
        check("標準表: 和暦の生年月日を抽出（「生」を除去）",
              officers[0]["birth"] == "昭和40年4月1日",
              f"実際: {officers[0]['birth']!r}")
        check("標準表: 西暦の生年月日を抽出",
              officers[1]["birth"] == "1970年10月15日",
              f"実際: {officers[1]['birth']!r}")
    check("標準表: 警告なし", not warnings, f"実際: {warnings}")


# ---------------------------------------------------------------------------
# テスト2: 「役職名」1列タイプ＋氏名セルにふりがな（<br>区切り）
# ---------------------------------------------------------------------------

def test_single_role_column_with_furigana():
    """役職が1列にまとまっていて、氏名にふりがなが同居するタイプのテスト。

    ポイント:
    - 見出しが「役職名」1列だけ → その列を役職として拾うこと
    - 氏名セルが「ふりがな<br>漢字氏名」→ 漢字の行を氏名とみなすこと
    """
    html = """
    <table>
      <tr><th>役職名</th><th>氏名</th><th>生年月日</th><th>略歴</th></tr>
      <tr>
        <td>取締役会長</td>
        <td>たなか じろう<br/>田中 次郎</td>
        <td>1958年3月8日</td>
        <td>2010年6月 取締役会長就任</td>
      </tr>
      <tr>
        <td>社外取締役</td>
        <td>こばやし みき<br/>小林 美紀</td>
        <td>平成2年7月20日生</td>
        <td>2022年6月 社外取締役就任</td>
      </tr>
    </table>
    """
    officers, warnings = parse_officers(html)
    names = [o["name"] for o in officers]

    check("役職名1列: 2名を抽出", len(officers) == 2, f"実際: {len(officers)}名 {names}")
    if len(officers) == 2:
        check("役職名1列: ふりがなではなく漢字の氏名を採用",
              names == ["田中 次郎", "小林 美紀"], f"実際: {names}")
        check("役職名1列: 役職名の列を役職として採用",
              officers[0]["role"] == "取締役会長", f"実際: {officers[0]['role']!r}")
        check("役職名1列: 平成の生年月日も抽出",
              officers[1]["birth"] == "平成2年7月20日", f"実際: {officers[1]['birth']!r}")


# ---------------------------------------------------------------------------
# テスト3: 男女別など、役員表が複数に分かれているタイプ
# ---------------------------------------------------------------------------

def test_multiple_tables():
    """役員表が2つ以上に分割されている書類のテスト（全テーブル合算で抽出）。"""
    html = """
    <p>男性 2名 女性 1名</p>
    <table>
      <tr><td>役名</td><td>氏名</td><td>生年月日</td></tr>
      <tr><td>代表取締役</td><td>高橋 三郎</td><td>1962年1月5日生</td></tr>
      <tr><td>取締役</td><td>伊藤 四郎</td><td>1968年9月30日生</td></tr>
    </table>
    <p>（社外役員）</p>
    <table>
      <tr><td>役名</td><td>氏名</td><td>生年月日</td></tr>
      <tr><td>社外監査役</td><td>渡辺 五月</td><td>1975年5月5日生</td></tr>
    </table>
    """
    officers, warnings = parse_officers(html)
    names = [o["name"] for o in officers]

    check("複数表: 2つの表から合計3名を抽出",
          len(officers) == 3, f"実際: {len(officers)}名 {names}")
    check("複数表: 全員の氏名が揃う",
          names == ["高橋 三郎", "伊藤 四郎", "渡辺 五月"], f"実際: {names}")


# ---------------------------------------------------------------------------
# テスト4: 想定外の入力でも例外で落ちない（安全性のテスト）
# ---------------------------------------------------------------------------

def test_graceful_failure():
    """壊れた入力・関係ないHTMLでも、例外を出さず警告を返すことのテスト。

    ポイント: 本番では会社ごとに構造が違うため「落ちない」ことが最重要。
    """
    # 4a: テーブルが1つもないHTML
    officers, warnings = parse_officers("<p>該当事項はありません。</p>")
    check("安全性: テーブルなし → 0名＋警告あり（例外なし）",
          officers == [] and len(warnings) > 0, f"実際: {officers}, {warnings}")

    # 4b: テーブルはあるが役員表ではない（「氏名」列がない）
    officers, warnings = parse_officers(
        "<table><tr><td>区分</td><td>金額</td></tr>"
        "<tr><td>売上高</td><td>1,000</td></tr></table>"
    )
    check("安全性: 氏名列のない表 → 0名＋警告あり",
          officers == [] and len(warnings) > 0, f"実際: {officers}, {warnings}")

    # 4c: 空文字・None相当
    officers, warnings = parse_officers("")
    check("安全性: 空文字 → 0名＋警告あり", officers == [] and len(warnings) > 0)

    # 4d: 閉じタグが壊れているHTML（それでも読める範囲は読む）
    broken = """
    <table>
      <tr><td>役名<td>氏名<td>生年月日
      <tr><td>取締役<td>中村 六実<td>1980年2月29日生
    </table>
    """
    try:
        officers, warnings = parse_officers(broken)
        check("安全性: 閉じタグ欠落HTMLでも例外を出さない", True)
        check("安全性: 閉じタグ欠落HTMLからも氏名を拾える（ベストエフォート）",
              any(o["name"] == "中村 六実" for o in officers),
              f"実際: {officers}")
    except Exception as e:
        check("安全性: 閉じタグ欠落HTMLでも例外を出さない", False, f"例外: {e}")


# ---------------------------------------------------------------------------
# テスト5: EDINETのCSV版ZIP（UTF-16・タブ区切り）からのTextBlock抽出
# ---------------------------------------------------------------------------

def test_zip_csv_extraction():
    """書類取得APIが返すZIPを模したデータで、抽出→パースの連携をテスト。

    ポイント:
    - EDINETのCSV版は「UTF-16エンコード・タブ区切り」という特殊形式 → 読めること
    - 複数の要素が並ぶ中から「役員の状況」のTextBlockだけを選べること
    - 抽出したHTMLがそのまま parse_officers に渡せること
    """
    import io
    import csv as csv_mod
    import zipfile

    officer_html = (
        "<table><tr><td>役名</td><td>氏名</td><td>生年月日</td></tr>"
        "<tr><td>代表取締役</td><td>試験 太郎</td><td>1965年8月10日生</td></tr></table>"
    )

    # EDINETのCSV版と同じ列構成のCSVをメモリ上で作る
    buf = io.StringIO()
    w = csv_mod.writer(buf, delimiter="\t")
    w.writerow(["要素ID", "項目名", "コンテキストID", "相対年度", "連結・個別",
                "期間・時点", "ユニットID", "単位", "値"])
    w.writerow(["jpcrp_cor:CompanyNameCoverPage", "会社名", "FilingDateInstant",
                "提出日", "", "時点", "", "", "テスト株式会社"])
    w.writerow(["jpcrp_cor:InformationAboutOfficersTextBlock", "役員の状況",
                "FilingDateInstant", "提出日", "", "時点", "", "", officer_html])

    # それをZIPに詰める（実際の書類取得API type=5 の応答を模す）
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("XBRL_TO_CSV/jpcrp030000-asr-001_E99999-000_2026-03-31.csv",
                    buf.getvalue().encode("utf-16"))

    html, elem = extract_officer_html(zbuf.getvalue())
    check("ZIP抽出: 役員の状況TextBlockを特定できる",
          html is not None and "InformationAboutOfficers" in (elem or ""),
          f"実際の要素: {elem!r}")

    if html:
        officers, _ = parse_officers(html)
        check("ZIP抽出: 抽出HTMLからそのまま役員をパースできる",
              len(officers) == 1 and officers[0]["name"] == "試験 太郎",
              f"実際: {officers}")


# ---------------------------------------------------------------------------
# 実行と結果報告
# ---------------------------------------------------------------------------

def main():
    print("=" * 60)
    print("fetch_yakuin.py パース部分のテスト（モックHTML使用）")
    print("=" * 60)

    test_standard_table()
    test_single_role_column_with_furigana()
    test_multiple_tables()
    test_graceful_failure()
    test_zip_csv_extraction()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed

    for name, ok, detail in RESULTS:
        mark = "OK " if ok else "FAIL"
        print(f"[{mark}] {name}")
        if not ok and detail:
            print(f"       {detail}")

    print("-" * 60)
    print(f"結果: {passed} 件成功 / {failed} 件失敗（全 {len(RESULTS)} 件）")
    if failed:
        sys.exit(1)
    print("すべてのテストに合格しました。")


if __name__ == "__main__":
    main()
