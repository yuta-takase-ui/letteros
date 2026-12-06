# LetterOS

**From a public filing to a personalized letter on an executive's desk.**
A research-to-outreach pipeline for Japanese B2B sales, with Grok writing the letters.

**Live demo:** https://yuta-takase-ui.github.io/letteros/ (runs in your browser, fictional data, no sign-up)

![Three letter drafts generated for one executive](screenshots/00_drafts_demo.png)

## Why letters

In Japan, cold email and cold calls rarely reach a director or C-level person at a large company. A paper letter addressed by name, followed by a call to the executive's secretary, often does. The hard parts are knowing *who* to write to and writing something that reads as if it were meant for that one person. LetterOS automates both and leaves the final check to a human.

## The pipeline

```
EDINET (Japan FSA disclosure API)
  └─ fetch_yakuin.py   latest annual securities report → officers (name, title)
       └─ draft_letters.py   Grok → 3 letters per executive, each from a different angle
            └─ human review   facts and names checked by a person before anything is sent
                 └─ web app (GAS)   send request → delivery tracking → next-day call queue
                                    → Grok drafts the call script for the secretary
```

| Step | What it does | Where |
|---|---|---|
| Research | Resolves a company name or securities code, finds its latest annual report on EDINET, and parses the officer table (merged cells, Japanese and Western dates) | `edinet/fetch_yakuin.py` |
| Draft | Sends company, name, title, angle and pitch to Grok and gets three drafts back as JSON via structured outputs. Birth dates from the filing are never sent | `edinet/draft_letters.py`, `gas/Code.gs` |
| Operate | A Google Apps Script web app that uses a spreadsheet as its database: credits, letter ledger, delivery status, call queue, call results | `gas/` |
| Demo | The same UI with a localStorage shim and template drafts, so anyone can click through without keys | `docs/index.html` |

## Grok integration

- Endpoint: `https://api.x.ai/v1/chat/completions` (OpenAI-compatible)
- Model: `grok-4.7` by default, overridable with `XAI_MODEL`
- Letters use `response_format: json_schema` (strict) so the UI always receives `{"drafts":[{"label","body"}]}`
- Call scripts use plain text output
- The CLI retries on 429/5xx and stops immediately on auth errors
- In the web app, Grok is tried first. Gemini and Claude remain as fallbacks if their keys are set

## Quick start

```bash
# 1. Officers of a listed company (free EDINET API key: https://api.edinet-fsa.go.jp/)
export EDINET_API_KEY=...
python3 edinet/fetch_yakuin.py 7203            # or a company name

# 2. Letter drafts with Grok
export XAI_API_KEY=...
python3 edinet/draft_letters.py edinet/yakuin_<company>.csv \
  --pitch "AI support for sales teams" --role CDO --role DX --limit 3

# See exactly what would be sent, without calling the API
python3 edinet/draft_letters.py edinet/yakuin_<company>.csv --pitch "..." --dry-run
```

Python standard library only. No `pip install`.

The web app setup (spreadsheet, Apps Script, script properties) is in [gas/README_ja.md](gas/README_ja.md).

## Tests

```bash
python3 edinet/test_parse.py          # officer-table parser, 19 cases on mock HTML
python3 edinet/test_draft_letters.py  # Grok client and CLI, 16 cases with a fake API
```

No network or keys needed. All test data is fictional.

## Data and privacy

- Every company and person in the demo and tests is fictional.
- No officer data is committed. `yakuin_*.csv` and the EDINET cache are git-ignored.
- Officer names come from public filings, but filings are annual. Check the company's site for the current title before sending anything.
- A person reads and approves every letter. Nothing is mailed automatically.

## Screenshots

| | |
|---|---|
| ![Dashboard](screenshots/01_dashboard.png) | ![Choosing an executive](screenshots/02_exec_selection.png) |
| ![Call queue](screenshots/04_call_queue.png) | ![Call script](screenshots/06_call_script_modal.png) |

---

## 日本語の説明

上場企業の有価証券報告書（EDINET）から役員の名前と役職を取り、Grok で役員1人ごとに切り口の違う手紙を3案作り、人が確かめてから送る。送ったあとは着荷の翌日に秘書室へ電話する順番待ちと、その電話の台本まで画面で扱う。デモは上の URL で、架空の会社と人物で動く。

## License

MIT
