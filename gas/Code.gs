/**
 * LetterOS（仮称）モック — Stage 2 イメージ版
 *
 * 何のためのファイルか：
 *   スプレッドシートをデータベース代わりに使い、Webアプリ（index.html）から
 *   レター生成〜送付依頼〜着荷〜架電記録までの流れをデモできるようにする裏方。
 *
 * 設置手順（README.md参照）：
 *   1. sheets.new で新しいスプレッドシートを作る
 *   2. 拡張機能 > Apps Script を開き、このファイルの中身を Code.gs に貼る
 *   3. ファイル追加（＋）> HTML で「index」を作り、index.html の中身を貼る
 *   4. デプロイ > 新しいデプロイ > 種類:ウェブアプリ > 自分として実行 > デプロイ
 *
 * 本物のAI生成を試す場合（任意）：
 *   プロジェクトの設定 > スクリプトプロパティ に XAI_API_KEY（Grok）を追加すると、
 *   文面と架電台本の生成がテンプレートではなく xAI の Grok API 経由になる。
 *   モデルは XAI_MODEL で変えられる（既定 grok-4.7）。
 *   GEMINI_API_KEY / ANTHROPIC_API_KEY も使え、Grok → Gemini → Claude の順に切り替わる。
 */

const SHEET_LETTERS = 'レター台帳';
const SHEET_CREDITS = 'クレジット履歴';
const INITIAL_CREDITS = 30;
const TZ = 'Asia/Tokyo';

const LETTER_HEADERS = ['ID', '作成日時', '企業名', '宛先氏名', '役職', '切り口', '採用案', '本文', '訴求メモ', 'ステータス', '送付依頼日', '発送予定日', '追跡番号', '着荷日', '架電結果'];
const CREDIT_HEADERS = ['日時', '種別', '増減', '残高', '備考'];
const STATUS_FLOW = ['送付依頼済み', '印刷・封入中', '発送済み', '配達中', '着荷'];

function doGet() {
  return HtmlService.createHtmlOutputFromFile('index')
    .setTitle('LetterOS（仮称）モック')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

// ---------- ユーティリティ ----------

function now_() { return Utilities.formatDate(new Date(), TZ, 'yyyy/MM/dd HH:mm'); }
function today_() { return Utilities.formatDate(new Date(), TZ, 'yyyy/MM/dd'); }

/**
 * データ保存先のスプレッドシートを取得する。
 * ・「拡張機能 > Apps Script」から作った場合（シート紐づき）→ そのシートを使う
 * ・単体のApps Scriptプロジェクトに貼った場合 → 初回に「LetterOS台帳」を自動作成してIDを記憶
 * どちらの作り方でも動くようにするための関数。
 */
function ss_() {
  const active = SpreadsheetApp.getActiveSpreadsheet();
  if (active) return active;
  const props = PropertiesService.getScriptProperties();
  const saved = props.getProperty('LETTEROS_SHEET_ID');
  if (saved) {
    try { return SpreadsheetApp.openById(saved); } catch (e) { /* 台帳が削除された場合は作り直す */ }
  }
  const created = SpreadsheetApp.create('LetterOS台帳');
  props.setProperty('LETTEROS_SHEET_ID', created.getId());
  return created;
}

function sheet_(name, headers) {
  const ss = ss_();
  let sh = ss.getSheetByName(name);
  if (!sh) {
    sh = ss.insertSheet(name);
    sh.appendRow(headers);
    sh.setFrozenRows(1);
  }
  return sh;
}

function creditBalance_() {
  const sh = sheet_(SHEET_CREDITS, CREDIT_HEADERS);
  if (sh.getLastRow() < 2) {
    sh.appendRow([now_(), '初期付与', INITIAL_CREDITS, INITIAL_CREDITS, 'デモ用']);
    return INITIAL_CREDITS;
  }
  return Number(sh.getRange(sh.getLastRow(), 4).getValue());
}

function rowToLetter_(r) {
  return {
    id: String(r[0]), createdAt: String(r[1]), company: String(r[2]),
    person: String(r[3]), title: String(r[4]), kirikuchi: String(r[5]),
    plan: String(r[6]), body: String(r[7]), pitch: String(r[8]),
    status: String(r[9]), requestedAt: String(r[10]), shipDate: String(r[11]),
    tracking: String(r[12]), arrivedAt: String(r[13]), callResult: String(r[14])
  };
}

function findRow_(sh, id) {
  if (sh.getLastRow() < 2) throw new Error('レターが見つかりません: ' + id);
  const vals = sh.getRange(2, 1, sh.getLastRow() - 1, 1).getValues();
  for (let i = 0; i < vals.length; i++) {
    if (String(vals[i][0]) === id) return i + 2;
  }
  throw new Error('レターが見つかりません: ' + id);
}

function businessDaysLater_(n) {
  const d = new Date();
  let added = 0;
  while (added < n) {
    d.setDate(d.getDate() + 1);
    const w = d.getDay();
    if (w !== 0 && w !== 6) added++;
  }
  return Utilities.formatDate(d, TZ, 'yyyy/MM/dd');
}

function trackingNo_() {
  let s = '';
  for (let i = 0; i < 12; i++) s += Math.floor(Math.random() * 10);
  return s;
}

// ---------- 画面から呼ばれる関数 ----------

/** 画面初期化用：クレジット残高・レター一覧・履歴・AI/EDINET接続の有無をまとめて返す */
function getAppData() {
  const credits = creditBalance_();
  const shC = sheet_(SHEET_CREDITS, CREDIT_HEADERS);
  const history = shC.getLastRow() < 2 ? [] :
    shC.getRange(2, 1, shC.getLastRow() - 1, 5).getValues().map(function (r) {
      return { at: String(r[0]), type: String(r[1]), delta: Number(r[2]), balance: Number(r[3]), memo: String(r[4]) };
    }).reverse();
  const shL = sheet_(SHEET_LETTERS, LETTER_HEADERS);
  const letters = shL.getLastRow() < 2 ? [] :
    shL.getRange(2, 1, shL.getLastRow() - 1, LETTER_HEADERS.length).getValues().map(rowToLetter_).reverse();
  const props = PropertiesService.getScriptProperties();
  return {
    credits: credits, letters: letters, history: history,
    aiEnabled: !!props.getProperty('XAI_API_KEY') || !!props.getProperty('ANTHROPIC_API_KEY') || !!props.getProperty('GEMINI_API_KEY'),
    edinetEnabled: !!props.getProperty('EDINET_API_KEY')
  };
}

/** 1クレジット消費（残高不足ならエラー）。生成のたびに呼ばれる */
function spendCredit(memo) {
  const bal = creditBalance_();
  if (bal < 1) throw new Error('クレジットが不足しています。クレジット画面から追加してください。');
  sheet_(SHEET_CREDITS, CREDIT_HEADERS).appendRow([now_(), '生成消費', -1, bal - 1, memo || '']);
  return bal - 1;
}

/** デモ用のクレジット追加（決済は未実装） */
function addCredits(n) {
  const bal = creditBalance_();
  sheet_(SHEET_CREDITS, CREDIT_HEADERS).appendRow([now_(), '購入（ダミー）', n, bal + n, 'デモ用の追加']);
  return bal + n;
}

/** 採用した文面をレター台帳に「下書き」として保存 */
function saveLetter(l) {
  const id = 'L' + new Date().getTime().toString(36).toUpperCase();
  sheet_(SHEET_LETTERS, LETTER_HEADERS).appendRow([
    id, now_(), l.company, l.person, l.title, l.kirikuchi, l.plan, l.body,
    l.pitch || '', '下書き', '', '', '', '', ''
  ]);
  return { id: id };
}

/** 送付依頼：ステータスを進めて発送予定日（2営業日後）をセット */
function requestSend(id) {
  const sh = sheet_(SHEET_LETTERS, LETTER_HEADERS);
  const row = findRow_(sh, id);
  const ship = businessDaysLater_(2);
  sh.getRange(row, 10).setValue('送付依頼済み');
  sh.getRange(row, 11).setValue(now_());
  sh.getRange(row, 12).setValue(ship);
  return { ok: true, shipDate: ship };
}

/**
 * デモ用：配送を1日ぶん進める。
 * 本番では発送代行業者の追跡データを4時間ごとに取り込む処理に置き換わる部分。
 */
function advanceDemoStatuses() {
  const sh = sheet_(SHEET_LETTERS, LETTER_HEADERS);
  if (sh.getLastRow() < 2) return { changed: 0, letters: [] };
  const rng = sh.getRange(2, 1, sh.getLastRow() - 1, LETTER_HEADERS.length);
  const vals = rng.getValues();
  let changed = 0;
  vals.forEach(function (r) {
    const idx = STATUS_FLOW.indexOf(String(r[9]));
    if (idx >= 0 && idx < STATUS_FLOW.length - 1) {
      const next = STATUS_FLOW[idx + 1];
      r[9] = next;
      if (next === '発送済み' && !r[12]) r[12] = trackingNo_();
      if (next === '着荷') r[13] = today_();
      changed++;
    }
  });
  rng.setValues(vals);
  // 画面が全データを取り直さずに済むよう、更新後のレター一覧も一緒に返す（体感速度対策）
  return { changed: changed, letters: vals.map(rowToLetter_).reverse() };
}

/** 架電結果の記録（アポ獲得／不在／見送り）→ 切り口×結果のナレッジがここに貯まる */
function recordCallResult(id, result) {
  const sh = sheet_(SHEET_LETTERS, LETTER_HEADERS);
  sh.getRange(findRow_(sh, id), 15).setValue(result);
  return { ok: true };
}

// ---------- 本物のAI生成（任意・スクリプトプロパティにキーがある場合のみ） ----------
// GEMINI_API_KEY（無料枠あり・優先）／ ANTHROPIC_API_KEY（品質重視）のどちらでも動く。

/** 手紙生成の指示文（GeminiとClaudeで共通） */
function letterPrompt_(req) {
  return [
    'あなたはエンタープライズ企業の決裁者宛てアポ獲得レターの専門家です。',
    '以下の条件で、切り口の異なるパーソナライズ手紙本文を必ず3案、日本語で書いてください。',
    '各案は250〜350字。拝啓〜敬具の手紙形式。差出人名は「（差出人名）」のまま残す。',
    '20分の面談依頼と、後日秘書ご担当者様へ架電する旨で締めること。',
    '',
    '企業名: ' + req.company,
    '宛先: ' + req.title + ' ' + req.person + ' 様',
    '切り口: ' + req.kirikuchi,
    '企業情報: ' + (req.meta || '特になし'),
    '差出人が売りたいもの: ' + (req.pitch || '未指定'),
    '',
    '各案の label は切り口の違いが一目で分かる短い見出しにすること。',
    '出力は {"drafts":[{"label":"…","body":"…"},…]} のJSONのみ。'
  ].join('\n');
}

/**
 * 画面から呼ばれる生成の入口。キーの有無でプロバイダを自動選択する。
 * Geminiキーがあれば無料枠のGeminiを優先し、失敗時はClaude（キーがあれば）に切り替える。
 */
function generateDraftsAI(req) {
  const props = PropertiesService.getScriptProperties();
  const xKey = String(props.getProperty('XAI_API_KEY') || '').trim();
  const gKey = String(props.getProperty('GEMINI_API_KEY') || '').trim();
  const aKey = String(props.getProperty('ANTHROPIC_API_KEY') || '').trim();
  if (xKey) {
    try { return generateWithGrok_(req, xKey); }
    catch (e) { if (!gKey && !aKey) throw e; }
  }
  if (gKey) {
    try { return generateWithGemini_(req, gKey); }
    catch (e) { if (!aKey) throw e; }
  }
  if (aKey) return generateWithClaude(req);
  throw new Error(NO_KEY_MSG_);
}

const NO_KEY_MSG_ = 'AIキーが未設定です（スクリプトプロパティに XAI_API_KEY・GEMINI_API_KEY・ANTHROPIC_API_KEY のどれかを追加）';

// ---------- Grok（xAI API） ----------
// xAI の Chat Completions（OpenAI 互換）を使う。https://docs.x.ai/
function grokModel_() {
  return String(PropertiesService.getScriptProperties().getProperty('XAI_MODEL') || 'grok-4.7').trim();
}

/** Grok に1回問い合わせて本文の文字列を返す。responseFormat を渡すと構造化出力になる */
function grokChat_(prompt, key, responseFormat) {
  const payload = { model: grokModel_(), messages: [{ role: 'user', content: prompt }] };
  if (responseFormat) payload.response_format = responseFormat;
  const res = UrlFetchApp.fetch('https://api.x.ai/v1/chat/completions', {
    method: 'post', contentType: 'application/json',
    headers: { Authorization: 'Bearer ' + key },
    payload: JSON.stringify(payload), muteHttpExceptions: true
  });
  const code = res.getResponseCode();
  let data = {};
  try { data = JSON.parse(res.getContentText() || '{}'); } catch (e) { data = {}; }
  if (code !== 200) {
    const msg = (data.error && (data.error.message || data.error)) || res.getContentText();
    throw new Error('Grok APIエラー (' + code + '): ' + String(msg).slice(0, 200));
  }
  const choice = (data.choices || [])[0] || {};
  const text = String((choice.message || {}).content || '').trim();
  if (!text) throw new Error('Grokの応答が空でした');
  return text;
}

/** Grok で手紙を3案作る（構造化出力で {drafts:[{label,body}]} を受け取る） */
function generateWithGrok_(req, key) {
  const schema = {
    type: 'object',
    properties: {
      drafts: {
        type: 'array',
        items: {
          type: 'object',
          properties: { label: { type: 'string' }, body: { type: 'string' } },
          required: ['label', 'body'],
          additionalProperties: false
        }
      }
    },
    required: ['drafts'],
    additionalProperties: false
  };
  const text = grokChat_(letterPrompt_(req), key,
    { type: 'json_schema', json_schema: { name: 'letter_drafts', schema: schema, strict: true } });
  const drafts = JSON.parse(text).drafts;
  if (!drafts || !drafts.length) throw new Error('Grokの応答からJSONを読み取れませんでした');
  return drafts.slice(0, 3);
}

/** Geminiで生成。混雑(429/503)時は flash-lite → flash の順で自動フォールバック */
function generateWithGemini_(req, key) {
  const models = ['gemini-2.5-flash-lite', 'gemini-2.5-flash'];
  const payload = {
    contents: [{ parts: [{ text: letterPrompt_(req) }] }],
    generationConfig: {
      responseMimeType: 'application/json',
      responseSchema: {
        type: 'OBJECT',
        properties: {
          drafts: {
            type: 'ARRAY',
            items: {
              type: 'OBJECT',
              properties: { label: { type: 'STRING' }, body: { type: 'STRING' } },
              required: ['label', 'body']
            }
          }
        },
        required: ['drafts']
      }
    }
  };
  let lastErr = 'Gemini APIに接続できませんでした';
  for (let i = 0; i < models.length; i++) {
    const res = UrlFetchApp.fetch(
      'https://generativelanguage.googleapis.com/v1beta/models/' + models[i]
        + ':generateContent?key=' + encodeURIComponent(key),
      { method: 'post', contentType: 'application/json',
        payload: JSON.stringify(payload), muteHttpExceptions: true });
    const code = res.getResponseCode();
    const data = JSON.parse(res.getContentText());
    if (code === 429 || code === 503) { // 無料枠の上限 or 混雑 → 次のモデルへ
      lastErr = 'Gemini混雑/上限（' + code + '）';
      continue;
    }
    if (code !== 200) {
      throw new Error('Gemini APIエラー (' + code + '): ' + ((data.error && data.error.message) || '').slice(0, 200));
    }
    const parts = (((data.candidates || [])[0] || {}).content || {}).parts || [];
    const text = parts.map(function (p) { return p.text || ''; }).join('');
    const drafts = JSON.parse(text).drafts;
    if (drafts && drafts.length) return drafts.slice(0, 3);
    lastErr = 'Geminiの応答からJSONを読み取れませんでした';
  }
  throw new Error(lastErr);
}

function generateWithClaude(req) {
  const key = PropertiesService.getScriptProperties().getProperty('ANTHROPIC_API_KEY');
  if (!key) throw new Error('ANTHROPIC_API_KEY が未設定です（プロジェクトの設定 > スクリプトプロパティ）');

  const prompt = letterPrompt_(req);

  const payload = {
    model: 'claude-opus-5-5',
    max_tokens: 16000,
    output_config: {
      format: {
        type: 'json_schema',
        schema: {
          type: 'object',
          properties: {
            drafts: {
              type: 'array',
              items: {
                type: 'object',
                properties: { label: { type: 'string' }, body: { type: 'string' } },
                required: ['label', 'body'],
                additionalProperties: false
              }
            }
          },
          required: ['drafts'],
          additionalProperties: false
        }
      }
    },
    messages: [{ role: 'user', content: prompt }]
  };

  const res = UrlFetchApp.fetch('https://api.anthropic.com/v1/messages', {
    method: 'post',
    contentType: 'application/json',
    headers: { 'x-api-key': key, 'anthropic-version': '2023-06-01' },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  });

  const code = res.getResponseCode();
  const data = JSON.parse(res.getContentText());
  if (code !== 200) {
    const msg = (data.error && data.error.message) || res.getContentText().slice(0, 200);
    throw new Error('Claude APIエラー (' + code + '): ' + msg);
  }
  const text = (data.content || []).filter(function (b) { return b.type === 'text'; })
    .map(function (b) { return b.text; }).join('');
  return JSON.parse(text).drafts.slice(0, 3);
}

// ---------- 架電台本のAI生成（送付したレター本文を素材にする・v2機能） ----------

function callScriptPrompt_(req) {
  return [
    'あなたはエンタープライズ決裁者への「手紙送付後フォローコール」の専門家です。',
    '以下の送付済みレターを素材に、架電台本を日本語の話し言葉で作成してください。',
    '',
    '構成（この順で、見出し付き）：',
    '① 受付突破（代表電話→秘書室への取次依頼。手紙を送付済みという事実を必ず使う）',
    '② 突破後トーク（秘書またはご本人向け。レターの切り口を一文に要約して伝え、20分の面談を打診し、日程は二者択一で締める）',
    '③ 想定切り返し（「資料を送って」「今は必要ない」「担当部署に回す」への返し各1〜2文）',
    '④ 不在時の伝言（改めて架電する旨＋手紙がお手元に届いているかの確認依頼）',
    '',
    '全体で400〜600字。差出人名は「（差出人名）」のまま。売り込み臭を抑え、秘書室への敬意を保つこと。',
    '',
    '宛先: ' + req.company + '　' + req.title + '　' + req.person + ' 様',
    '切り口: ' + (req.kirikuchi || ''),
    '送付済みレター本文:',
    String(req.body || '').slice(0, 2000)
  ].join('\n');
}

/** Geminiにプレーンテキストを生成させる（混雑時はモデルを自動切替） */
function geminiText_(prompt, key) {
  const models = ['gemini-2.5-flash-lite', 'gemini-2.5-flash'];
  let lastErr = 'Gemini APIに接続できませんでした';
  for (let i = 0; i < models.length; i++) {
    const res = UrlFetchApp.fetch(
      'https://generativelanguage.googleapis.com/v1beta/models/' + models[i]
        + ':generateContent?key=' + encodeURIComponent(key),
      { method: 'post', contentType: 'application/json',
        payload: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }] }),
        muteHttpExceptions: true });
    const code = res.getResponseCode();
    const data = JSON.parse(res.getContentText());
    if (code === 429 || code === 503) { lastErr = 'Gemini混雑/上限（' + code + '）'; continue; }
    if (code !== 200) {
      throw new Error('Gemini APIエラー (' + code + '): ' + ((data.error && data.error.message) || '').slice(0, 200));
    }
    const parts = (((data.candidates || [])[0] || {}).content || {}).parts || [];
    const text = parts.map(function (p) { return p.text || ''; }).join('').trim();
    if (text) return text;
    lastErr = 'Geminiの応答が空でした';
  }
  throw new Error(lastErr);
}

/** Claudeにプレーンテキストを生成させる */
function claudeText_(prompt, key) {
  const res = UrlFetchApp.fetch('https://api.anthropic.com/v1/messages', {
    method: 'post', contentType: 'application/json',
    headers: { 'x-api-key': key, 'anthropic-version': '2023-06-01' },
    payload: JSON.stringify({
      model: 'claude-opus-5-5', max_tokens: 16000,
      messages: [{ role: 'user', content: prompt }]
    }),
    muteHttpExceptions: true });
  const code = res.getResponseCode();
  const data = JSON.parse(res.getContentText());
  if (code !== 200) {
    throw new Error('Claude APIエラー (' + code + '): ' + ((data.error && data.error.message) || '').slice(0, 200));
  }
  return (data.content || []).filter(function (b) { return b.type === 'text'; })
    .map(function (b) { return b.text; }).join('').trim();
}

/** 画面から呼ばれる：レター本文を参照した架電台本の生成（クレジット消費なし） */
function generateCallScriptAI(req) {
  const props = PropertiesService.getScriptProperties();
  const xKey = String(props.getProperty('XAI_API_KEY') || '').trim();
  const gKey = String(props.getProperty('GEMINI_API_KEY') || '').trim();
  const aKey = String(props.getProperty('ANTHROPIC_API_KEY') || '').trim();
  const prompt = callScriptPrompt_(req);
  if (xKey) {
    try { return { script: grokChat_(prompt, xKey) }; }
    catch (e) { if (!gKey && !aKey) throw e; }
  }
  if (gKey) {
    try { return { script: geminiText_(prompt, gKey) }; }
    catch (e) { if (!aKey) throw e; }
  }
  if (aKey) return { script: claudeText_(prompt, aKey) };
  throw new Error(NO_KEY_MSG_);
}

// ===========================================================================
// EDINET連携（本物の役員リサーチ）
// スクリプトプロパティに EDINET_API_KEY を設定すると、「リサーチ開始」が
// 架空データではなく、有価証券報告書の「役員の状況」から実データを引くようになる。
// ===========================================================================

const EDINET_BASE = 'https://api.edinet-fsa.go.jp/api/v2';
const EDINET_CODELIST_URL = 'https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip';
const SHEET_CODELIST = 'EDINETコード表';
const CODELIST_HEADERS = ['EDINETコード', '提出者名', '証券コード', '決算日', '上場区分', '提出者名（英字）'];

function edinetKey_() {
  return String(PropertiesService.getScriptProperties().getProperty('EDINET_API_KEY') || '').trim();
}

/**
 * 企業名⇔EDINETコードの対応表を用意する。
 * 初回だけEDINETからZIPを取得してシートにキャッシュし、以降はシートから読む
 * （毎回2MBをダウンロードしないため）。
 */
function ensureCodelist_() {
  const sh = sheet_(SHEET_CODELIST, CODELIST_HEADERS);
  if (sh.getLastRow() > 1 && sh.getLastColumn() >= 6) {
    return sh.getRange(2, 1, sh.getLastRow() - 1, 6).getValues();
  }
  // 旧5列キャッシュ（英字名なし）は作り直す
  if (sh.getLastRow() > 1) { sh.clear(); sh.appendRow(CODELIST_HEADERS); sh.setFrozenRows(1); }
  const resp = UrlFetchApp.fetch(EDINET_CODELIST_URL, { muteHttpExceptions: true });
  if (resp.getResponseCode() !== 200) throw new Error('EDINETコードリストの取得に失敗しました（HTTP ' + resp.getResponseCode() + '）');
  const files = Utilities.unzip(resp.getBlob().setContentType('application/zip'));
  let rows = null;
  for (let i = 0; i < files.length; i++) {
    if (!/\.csv$/i.test(files[i].getName())) continue;
    rows = Utilities.parseCsv(files[i].getDataAsString('Shift_JIS'));
    break;
  }
  if (!rows || rows.length < 3) throw new Error('EDINETコードリストの中身が読めませんでした');
  // 1行目=メタ情報、2行目=見出し、3行目以降=データ
  const header = rows[1];
  function colIdx(kw) {
    for (let i = 0; i < header.length; i++) { if (String(header[i]).indexOf(kw) >= 0) return i; }
    return -1;
  }
  const iCode = colIdx('ＥＤＩＮＥＴ'), iName = colIdx('提出者名'), iSec = colIdx('証券コード'),
        iClose = colIdx('決算日'), iListed = colIdx('上場区分'), iEng = colIdx('英字');
  const out = [];
  for (let r = 2; r < rows.length; r++) {
    const row = rows[r];
    const code = iCode >= 0 ? String(row[iCode] || '') : '';
    if (!/^E\d+/.test(code)) continue;
    out.push([code,
      iName >= 0 ? String(row[iName] || '') : '',
      iSec >= 0 ? String(row[iSec] || '') : '',
      iClose >= 0 ? String(row[iClose] || '') : '',
      iListed >= 0 ? String(row[iListed] || '') : '',
      iEng >= 0 ? String(row[iEng] || '') : '']);
  }
  if (out.length) sh.getRange(2, 1, out.length, 6).setValues(out);
  return out;
}

/** 企業名または証券コードから対応表の1行を探す（確実な順に：証券コード→完全一致→部分一致） */
function resolveCompanyGs_(q) {
  const list = ensureCodelist_();
  q = String(q || '').trim();
  if (/^\d{4,5}$/.test(q)) {
    const target = q.length === 5 ? q : q + '0'; // 表上の証券コードは5桁（7203→72030）
    for (let i = 0; i < list.length; i++) {
      if (String(list[i][2]).trim() === target) return { row: list[i] };
    }
    return { error: '証券コード ' + q + ' に該当する企業が見つかりません' };
  }
  const norm = q.replace(/株式会社/g, '').trim();
  const qLower = q.toLowerCase();
  const name = function (r) { return String(r[1]).trim(); };
  const eng = function (r) { return String(r[5] || '').trim().toLowerCase(); };
  let hit = list.filter(function (r) { return name(r) === q; });
  if (hit.length) return { row: hit[0] };
  hit = list.filter(function (r) { return name(r).replace(/株式会社/g, '').trim() === norm; });
  if (hit.length) return { row: hit[0] };
  // 英字名でも探す（例：英字の通称で呼ばれる会社は、登録名がカタカナの場合がある）
  hit = list.filter(function (r) { return eng(r) === qLower; });
  if (hit.length) return { row: hit[0] };
  let partial = norm ? list.filter(function (r) {
    return name(r).indexOf(norm) >= 0
      || (qLower.length >= 3 && eng(r).indexOf(qLower) >= 0);
  }) : [];
  const listed = partial.filter(function (r) { return String(r[4]).indexOf('上場') >= 0; });
  const pool = listed.length ? listed : partial;
  if (pool.length === 1) return { row: pool[0] };
  if (pool.length > 1) {
    return { error: '「' + q + '」は複数の企業に一致します（例：' + pool.slice(0, 3).map(name).join('、') + '）。正式名称か証券コードで指定してください' };
  }
  return { error: '「' + q + '」に一致する上場企業が見つかりません' };
}

/**
 * 有報の提出日候補を賢く絞る。
 * 書類一覧APIは「1日ずつ」しか照会できないため、365日を総当たりすると遅すぎる。
 * 有報は決算日の約2〜3.5ヶ月後に提出されるので、その窓（決算日+55〜110日）だけを
 * 直近2年度ぶん、新しい順に並べる（最大140日ぶん）。
 */
function candidateDates_(closingStr) {
  let m = 3, d = 31; // 決算日が読めない場合は3月末と仮定（日本の上場企業の多数派）
  if (closingStr && typeof closingStr.getMonth === 'function') {
    // スプレッドシートが「3月31日」を日付として解釈しDate型で返すことがある。
    // これを読めないと3月末と誤仮定し、6月決算の会社の有報が見つからなくなる
    m = closingStr.getMonth() + 1;
    d = closingStr.getDate();
  } else {
    const mt = String(closingStr || '').match(/(\d{1,2})月(\d{1,2})日/);
    if (mt) { m = Number(mt[1]); d = Number(mt[2]); }
  }
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const DAY = 86400000;
  const dates = [], seen = {};
  function push(t) {
    const s = Utilities.formatDate(new Date(t), TZ, 'yyyy-MM-dd');
    if (!seen[s]) { seen[s] = 1; dates.push(s); }
  }
  // 第1候補：決算日の55〜110日後（有報の提出が集中する窓）を直近2年度ぶん。
  // 大半の企業はここで数バッチ以内にヒットして高速に終わる。
  const ends = [];
  for (let y = today.getFullYear(); y >= today.getFullYear() - 2 && ends.length < 2; y--) {
    const e = new Date(y, m - 1, d);
    if ((today.getTime() - e.getTime()) / DAY >= 55) ends.push(e);
  }
  ends.forEach(function (e) {
    const start = e.getTime() + 55 * DAY;
    let stop = e.getTime() + 110 * DAY;
    if (stop > today.getTime()) stop = today.getTime();
    for (let t = stop; t >= start; t -= DAY) push(t);
  });
  // 第2候補：窓で外れた会社（決算期変更・遅延提出・上場直後など）向けに、
  // 直近180日を新しい順に総当たり（重複日は自動でスキップ）。
  for (let i = 0; i <= 180; i++) push(today.getTime() - i * DAY);
  return dates.slice(0, 330);
}

/** 提出日候補を10日ずつまとめて照会し（並列fetch）、最初に見つかった有報を返す */
function findAnnualReportGs_(edinetCode, dates, key) {
  for (let i = 0; i < dates.length; i += 10) {
    const batch = dates.slice(i, i + 10);
    const reqs = batch.map(function (ds) {
      return {
        url: EDINET_BASE + '/documents.json?date=' + ds + '&type=2&Subscription-Key=' + encodeURIComponent(key),
        muteHttpExceptions: true
      };
    });
    const resps = UrlFetchApp.fetchAll(reqs);
    for (let j = 0; j < resps.length; j++) {
      if (resps[j].getResponseCode() !== 200) continue;
      let data;
      try { data = JSON.parse(resps[j].getContentText()); } catch (e) { continue; }
      // 注意：EDINETはキー不正でも「HTTP 200＋中身がエラー」を返すため、中身も確認する
      const inner = String(data.StatusCode || (data.metadata && data.metadata.status) || '');
      if (inner === '401' || inner === '403') {
        throw new Error('EDINETのAPIキーが拒否されました。スクリプトプロパティの EDINET_API_KEY を確認してください');
      }
      const results = data.results || [];
      for (let k = 0; k < results.length; k++) {
        if (results[k].edinetCode === edinetCode && results[k].docTypeCode === '120') {
          return {
            docID: String(results[k].docID || ''),
            desc: String(results[k].docDescription || ''),
            submitted: String(results[k].submitDateTime || '')
          };
        }
      }
    }
  }
  return null;
}

/** 書類のCSV版（UTF-16タブ区切りZIP）から「役員の状況」のHTML本文を取り出す */
function edinetOfficersHtml_(docId, key) {
  const resp = UrlFetchApp.fetch(
    EDINET_BASE + '/documents/' + docId + '?type=5&Subscription-Key=' + encodeURIComponent(key),
    { muteHttpExceptions: true });
  const ct = String((resp.getHeaders()['Content-Type'] || ''));
  if (resp.getResponseCode() !== 200 || ct.toLowerCase().indexOf('json') >= 0) {
    throw new Error('書類CSVの取得に失敗しました（書類ID: ' + docId + '）');
  }
  const files = Utilities.unzip(resp.getBlob().setContentType('application/zip'));
  let best = null, bestScore = -1;
  for (let i = 0; i < files.length; i++) {
    if (!/\.csv$/i.test(files[i].getName())) continue;
    let text = '';
    try { text = files[i].getDataAsString('UTF-16'); }
    catch (e) { try { text = files[i].getDataAsString('UTF-16LE'); } catch (e2) { continue; } }
    let rows;
    try { rows = Utilities.parseCsv(text, '\t'); } catch (e) { continue; }
    if (!rows || rows.length < 2) continue;
    const header = rows[0];
    let iElem = -1, iItem = -1, iVal = -1;
    for (let h = 0; h < header.length; h++) {
      const s = String(header[h]);
      if (s.indexOf('要素ID') >= 0) iElem = h;
      if (s.indexOf('項目名') >= 0) iItem = h;
      if (s.indexOf('値') >= 0 && iVal < 0) iVal = h;
    }
    if (iVal < 0) continue;
    for (let r = 1; r < rows.length; r++) {
      const row = rows[r];
      if (row.length <= iVal) continue;
      const elem = iElem >= 0 ? String(row[iElem]) : '';
      const item = iItem >= 0 ? String(row[iItem]) : '';
      const val = String(row[iVal]);
      const elemHit = elem.toLowerCase().indexOf('informationaboutofficers') >= 0;
      const itemHit = item.indexOf('役員の状況') >= 0;
      if (!elemHit && !itemHit) continue;
      let score = 0;
      if (elemHit) score += 2;
      if (val.toLowerCase().indexOf('<table') >= 0) score += 4;
      if (score > bestScore) { bestScore = score; best = val; }
    }
  }
  return best;
}

/**
 * 本文HTMLから「役員の状況」の節だけを切り出す。
 * 節の始まり「【役員の状況】」から、次の節見出し（監査の状況など）の手前まで。
 * 大株主の状況など「氏名」列を持つ別の表を巻き込まないための範囲限定。
 */
function cutOfficersSection_(html) {
  let start = html.indexOf('【役員の状況】');
  if (start < 0) start = html.indexOf('役員の状況');
  if (start < 0) return null;
  const enders = ['【監査の状況】', '【コーポレート・ガバナンスの状況', '【株式の保有状況】', '【監査報酬'];
  let end = -1;
  for (let i = 0; i < enders.length; i++) {
    const p = html.indexOf(enders[i], start + 10);
    if (p >= 0 && (end < 0 || p < end)) end = p;
  }
  if (end < 0) end = Math.min(html.length, start + 400000);
  const cut = html.slice(start, end);
  return cut.toLowerCase().indexOf('<table') >= 0 ? cut : null;
}

/**
 * フォールバック：書類の提出データ一式（type=1のZIP）から本文HTMLを取り出し、
 * 「第4 提出会社の状況」（ファイル名に 0104010 を含む本文）の役員の状況を切り出す。
 * CSV変換版（type=5）に役員の状況が入っていない書類への対策。
 */
function edinetOfficersHtmlFromHonbun_(docId, key) {
  const resp = UrlFetchApp.fetch(
    EDINET_BASE + '/documents/' + docId + '?type=1&Subscription-Key=' + encodeURIComponent(key),
    { muteHttpExceptions: true });
  const ct = String((resp.getHeaders()['Content-Type'] || ''));
  if (resp.getResponseCode() !== 200 || ct.toLowerCase().indexOf('json') >= 0) return null;
  const files = Utilities.unzip(resp.getBlob().setContentType('application/zip'));
  const all = files.filter(function (f) {
    return /\.html?$/i.test(f.getName()) && f.getName().indexOf('honbun') >= 0;
  });
  const pub = all.filter(function (f) { return f.getName().indexOf('PublicDoc') >= 0; });
  const pool = pub.length ? pub : all;
  // 「提出会社の状況」（0104010）を最優先で見る
  pool.sort(function (a, b) {
    return (a.getName().indexOf('0104010') >= 0 ? 0 : 1) - (b.getName().indexOf('0104010') >= 0 ? 0 : 1);
  });
  for (let i = 0; i < pool.length; i++) {
    let html = '';
    try { html = pool[i].getDataAsString('UTF-8'); } catch (e) { continue; }
    if (html.indexOf('役員の状況') < 0) {
      // 古い書類はShift_JISのことがあるので読み直す
      try {
        const sj = pool[i].getDataAsString('Shift_JIS');
        if (sj.indexOf('役員の状況') >= 0) html = sj;
      } catch (e2) { /* そのままUTF-8の結果を使う */ }
    }
    const cut = cutOfficersSection_(html);
    if (cut) return cut;
  }
  return null;
}

/** 役員の「表」を含んでいそうか（素のHTMLでもエスケープ済みHTMLでも判定できる） */
function looksLikeOfficerTable_(html) {
  const low = String(html || '').toLowerCase();
  return low.indexOf('<table') >= 0 || low.indexOf('&lt;table') >= 0;
}

/**
 * CSV版→本文HTML版の順で「役員の状況」を取りにいく共通処理。
 * CSV版から取れても「表を含まない断片」（人数の説明文だけ等）の場合は
 * 本文HTML版に切り替える。それも失敗したら断片を最後の頼みとして返す。
 */
function fetchOfficersHtmlAny_(docId, key) {
  let csvHtml = null;
  try { csvHtml = edinetOfficersHtml_(docId, key); } catch (e) { /* CSV版なし等 → 本文HTMLへ */ }
  if (csvHtml && looksLikeOfficerTable_(csvHtml)) return { html: csvHtml, source: 'CSV版' };
  const honbun = edinetOfficersHtmlFromHonbun_(docId, key);
  if (honbun) return { html: honbun, source: '本文HTML版' };
  if (csvHtml) return { html: csvHtml, source: 'CSV版（表なし断片）' };
  return null;
}

/**
 * 画面から呼ばれる本体：企業名/証券コード → 役員の状況HTML。
 * HTMLの表解析はブラウザ側（DOMParser）でやるため、ここでは本文をそのまま返す。
 */
function researchEdinet(query) {
  const key = edinetKey_();
  if (!key) return { ok: false, reason: 'EDINET_API_KEYが未設定です（スクリプトプロパティ）' };
  const r = resolveCompanyGs_(query);
  if (r.error) return { ok: false, reason: r.error };
  const companyName = String(r.row[1]).trim();
  const doc = findAnnualReportGs_(String(r.row[0]), candidateDates_(r.row[3]), key);
  if (!doc) return { ok: false, reason: companyName + ' の有価証券報告書が提出日候補から見つかりませんでした' };
  const got = fetchOfficersHtmlAny_(doc.docID, key);
  if (!got) return { ok: false, reason: '書類から「役員の状況」を抽出できませんでした（書類ID: ' + doc.docID + '）' };
  return {
    ok: true, companyName: companyName, officersHtml: got.html,
    docId: doc.docID, docDesc: doc.desc, submitDate: doc.submitted
  };
}

/**
 * 動作確認用：EDINETリサーチがどの段階で失敗しているかを調べる。
 * 使い方：GASエディタ上部の関数選択で「debugEdinet」を選んで「実行」→
 * 　　　　「実行ログ」（表示されない場合は Ctrl+Enter）を見る。
 * 調べたい企業を変えるときは下の q の値を書き換える。
 */
function debugEdinet() {
  const q = '7203'; // ← 調べたい企業名・証券コードに書き換えてよい
  try {
    const key = edinetKey_();
    Logger.log('1) APIキー: ' + (key ? '設定あり（長さ' + key.length + '文字）' : '★未設定'));
    if (!key) return;
    const list = ensureCodelist_();
    Logger.log('2) EDINETコード表: ' + list.length + '件 読み込みOK');
    const r = resolveCompanyGs_(q);
    if (r.error) { Logger.log('3) 企業解決: ★失敗 → ' + r.error); return; }
    Logger.log('3) 企業解決: ' + r.row[1] + '（EDINETコード ' + r.row[0] + ' / 決算日 ' + r.row[3] + '）');
    const dates = candidateDates_(r.row[3]);
    Logger.log('4) 提出日候補: ' + dates.length + '日ぶん（' + dates[0] + ' 〜 ' + dates[dates.length - 1] + '）');
    const doc = findAnnualReportGs_(String(r.row[0]), dates, key);
    if (!doc) { Logger.log('5) 有報検索: ★見つからず'); return; }
    Logger.log('5) 有報検索: ' + doc.desc + '（書類ID ' + doc.docID + ' / 提出 ' + doc.submitted + '）');
    const got = fetchOfficersHtmlAny_(doc.docID, key);
    if (!got) { Logger.log('6) 役員の状況: ★抽出失敗（CSV版・本文HTML版とも）'); return; }
    const low = got.html.toLowerCase();
    const diag = low.indexOf('<table') >= 0 ? '表あり'
      : (low.indexOf('&lt;table') >= 0 ? '表あり（エスケープ形式）' : '★表が見つからない');
    Logger.log('6) 役員の状況: ' + got.source + 'から取得（' + got.html.length + '文字 / ' + diag + '）'
      + (diag.indexOf('★') < 0 ? ' → 画面で動くはず' : ''));
    if (diag.indexOf('★') === 0) Logger.log('   冒頭200文字: ' + got.html.slice(0, 200));
  } catch (e) {
    Logger.log('★エラー: ' + e.message);
  }
}
