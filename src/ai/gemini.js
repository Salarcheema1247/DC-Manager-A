'use strict';
/**
 * Gemini client with automatic key failover (key 1 primary -> key 2 backup -> ...).
 *
 * - Every key gets its own local requests/minute limiter and per-(key,model) cooldown blocks.
 * - Models are tried in order (GEMINI_MODEL, then GEMINI_FALLBACK_MODEL).
 * - Retries are bounded: each model gets at most 2 attempts (only for 5xx / thinking-config rejection),
 *   each key is tried once per request and the whole chain stops after ~25 seconds. No infinite loops.
 * - Fake answers are never produced: failure raises AIError.
 */
const cfg = require('../config/config');
const logger = require('../utils/logger');
const { Semaphore, sleep } = require('../utils/helpers');

const sem = new Semaphore(2);
const st = {
  calls: new Map(),        // keyN -> [timestamps]
  block: new Map(),        // `${keyN}|${model}` -> {until, kind, text}
  noThinking: new Set(),
  lastError: '',
  lastOkModel: null,
  modelCheck: 'abhi check nahi hua',
};

class AIError extends Error {
  constructor(kind, detail = '') {
    super(kind);
    this.name = 'AIError';
    this.kind = kind;
    this.detail = detail;
  }

  get userMsg() {
    return {
      config: 'AI abhi set nahi hai (GEMINI_API_KEY_1/2 nahi mili). Owner `/jarvis aitest` chalaye.',
      quota: 'AI ki limit abhi poori hai, thori der baad try karo. Owner `/jarvis aitest` se dekh sakta hai.',
      busy: 'Thora ruko, ek minute me AI requests ki limit poori ho gayi. Chand second baad dobara poochho.',
      model: 'AI ka model abhi available nahi hai. Owner `/jarvis aitest` se wajah dekh sakta hai.',
      auth: 'AI ki API key ya permission me masla hai. Owner `/jarvis aitest` se wajah dekh sakta hai.',
      overload: 'AI abhi busy hai, thori der baad dobara try karo.',
      network: 'AI tak pohanch nahi paya (network masla). Thori der baad try karo.',
      empty: 'AI ne is dafa koi jawab nahi diya. Dobara try karo.',
    }[this.kind] || 'AI abhi jawab nahi de saka. Owner `/jarvis aitest` se wajah dekh sakta hai.';
  }
}

function retrySeconds(result, errText) {
  const blob = typeof result === 'object' ? JSON.stringify(result) : String(result);
  const m = blob.match(/"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/) || blob.match(/retry in (\d+(?:\.\d+)?)s/i);
  if (m) return Math.min(Math.max(parseFloat(m[1]), 3), 900);
  if (blob.toLowerCase().replace(/[_ ]/g, '').includes('perday')) return 1800;
  return 25; // per-minute limits reset quickly; do not lock the key for a full minute
}

function extractText(result) {
  if (!result || typeof result !== 'object') return { text: null, reason: 'invalid response' };
  const cands = result.candidates || [];
  if (!cands.length) {
    const fb = (result.promptFeedback || {}).blockReason;
    return { text: null, reason: fb ? `Gemini ne request block ki (${fb})` : 'Gemini ne koi candidate nahi diya' };
  }
  const c = cands[0];
  const parts = ((c.content || {}).parts) || [];
  const text = parts.filter((p) => p.text && !p.thought).map((p) => p.text).join('').trim();
  if (text) return { text, reason: '' };
  return { text: null, reason: `khali jawab (finishReason=${c.finishReason || '?'})` };
}

function pruneCalls(keyN, now) {
  let calls = st.calls.get(keyN);
  if (!calls) { calls = []; st.calls.set(keyN, calls); }
  while (calls.length && now - calls[0] > 60000) calls.shift();
  return calls;
}

/** Single-key request across the configured models. Returns text or throws AIError. */
async function askWithKey(system, messages, opts, slot) {
  const { maxTokens = 400, imageParts = null, jsonMode = false } = opts;
  const keyN = slot.n;
  if (!slot.key) {
    st.lastError = 'Gemini API key missing (GEMINI_API_KEY_1/2)';
    throw new AIError('config', st.lastError);
  }

  const msgs = messages.filter((m) => String(m.content ?? '').trim());
  while (msgs.length && msgs[0].role !== 'user') msgs.shift(); // Gemini history must start with a user turn
  if (!msgs.length) throw new AIError('other', 'empty conversation');
  const contents = msgs.map((m, n) => {
    const parts = [{ text: String(m.content) }];
    if (n === msgs.length - 1 && imageParts && imageParts.length) parts.push(...imageParts);
    return { role: m.role === 'user' ? 'user' : 'model', parts };
  });

  const problems = [];
  const answer = await sem.run(async () => {
    for (const model of cfg.AI_MODELS) {
      const nowMs = Date.now();
      const bkey = `${keyN}|${model}`;
      const blk = st.block.get(bkey);
      if (blk && blk.until > nowMs) {
        problems.push([blk.kind, `key${keyN} ${model}: ${blk.text} (~${Math.round((blk.until - nowMs) / 1000)}s baad dobara)`]);
        continue;
      }
      const calls = pruneCalls(keyN, nowMs);
      if (calls.length >= cfg.GEMINI_RPM) {
        problems.push(['busy', `key${keyN}: local limit, ek minute me ${cfg.GEMINI_RPM} se zyada requests nahi bhejta`]);
        break;
      }

      for (let attempt = 1; attempt <= 2; attempt += 1) {
        const gen = { maxOutputTokens: Math.min(maxTokens + 1500, 8192) };
        if (jsonMode) gen.responseMimeType = 'application/json';
        if (cfg.GEMINI_THINKING && !st.noThinking.has(model)) gen.thinkingConfig = { thinkingLevel: cfg.GEMINI_THINKING };
        const body = { system_instruction: { parts: [{ text: system }] }, contents, generationConfig: gen };
        calls.push(Date.now());

        let status; let result;
        try {
          const res = await fetch(`${cfg.GEMINI_BASE}/${model}:generateContent`, {
            method: 'POST',
            headers: { 'content-type': 'application/json', 'x-goog-api-key': slot.key },
            body: JSON.stringify(body),
            signal: AbortSignal.timeout(25000),
          });
          status = res.status;
          const raw = await res.text();
          try { result = JSON.parse(raw); } catch { result = { error: { message: raw.slice(0, 200) } }; }
        } catch (e) {
          if (e && (e.name === 'TimeoutError' || e.name === 'AbortError')) {
            st.block.set(bkey, { until: Date.now() + 8000, kind: 'network', text: 'Gemini ne time par jawab nahi diya' });
            problems.push(['network', `key${keyN} ${model}: timeout`]);
          } else {
            st.block.set(bkey, { until: Date.now() + 4000, kind: 'network', text: e?.name || 'network error' });
            problems.push(['network', `key${keyN} ${model}: network error ${e?.name || ''}`]);
          }
          break;
        }

        if (status === 200) {
          const { text, reason } = extractText(result);
          if (text) {
            st.lastOkModel = model;
            st.lastError = '';
            st.block.delete(bkey);
            return text;
          }
          problems.push(['empty', `key${keyN} ${model}: ${reason}`]);
          break;
        }

        let err = (result && result.error && result.error.message) || (typeof result === 'string' ? result : '');
        err = String(err).split(/\s+/).join(' ').slice(0, 200);
        if (status === 400 && attempt === 1 && /thinking/i.test(err) && !st.noThinking.has(model)) {
          st.noThinking.add(model); // this model rejects thinkingConfig; retry once without it
          continue;
        }
        if (status === 401 || status === 403 || (status === 400 && /api key/i.test(err))) {
          const detail = `key${keyN} ${model} -> HTTP ${status}: ${err}`;
          st.lastError = detail;
          logger.error(`Gemini auth error (key ${keyN}): ${detail}`);
          throw new AIError('auth', detail);
        }
        if (status === 429) {
          const wait = retrySeconds(result, err);
          st.block.set(bkey, { until: Date.now() + wait * 1000, kind: 'quota', text: 'quota/rate limit' });
          problems.push(['quota', `key${keyN} ${model} -> HTTP 429: ${err || 'quota khatam'}`]);
        } else if (status === 404) {
          st.block.set(bkey, { until: Date.now() + 600000, kind: 'model', text: 'model nahi mila' });
          problems.push(['model', `key${keyN} ${model} -> HTTP 404: ${err || 'model nahi mila'}`]);
        } else if ([500, 502, 503, 504].includes(status)) {
          if (attempt === 1) { await sleep(1500); continue; }
          st.block.set(bkey, { until: Date.now() + 8000, kind: 'overload', text: 'Gemini busy' });
          problems.push(['overload', `key${keyN} ${model} -> HTTP ${status}: ${err || 'server busy'}`]);
        } else {
          problems.push(['other', `key${keyN} ${model} -> HTTP ${status}: ${err}`]);
        }
        break;
      }
    }
    return null;
  });

  if (answer) return answer;
  st.lastError = problems.map((p) => p[1]).join(' | ').slice(0, 700) || 'pata nahi';
  logger.warn('Gemini error:', st.lastError);
  throw new AIError(problems.length ? problems[0][0] : 'other', st.lastError);
}

function chain(only) {
  if (only && /^gemini[1-4]$/.test(only)) {
    const n = parseInt(only.slice(-1), 10);
    return cfg.GEMINI_KEYS.filter((k) => k.n === n);
  }
  return [...cfg.GEMINI_KEYS];
}

const aiAvailable = () => cfg.GEMINI_KEYS.length > 0;

/**
 * Key 1 -> on failure key 2 -> ... Every key is tried at most once per call (no retry loops).
 * opts: { maxTokens, imageParts, jsonMode, only }
 */
async function askAI(system, messages, opts = {}) {
  const keys = chain(opts.only);
  if (!keys.length) {
    st.lastError = 'Gemini API key nahi mili (GEMINI_API_KEY_1/2)';
    throw new AIError('config', st.lastError);
  }
  const errors = [];
  const started = Date.now();
  for (let i = 0; i < keys.length; i += 1) {
    if (errors.length && Date.now() - started > 25000) break; // do not make users wait forever
    try {
      return await askWithKey(system, messages, opts, keys[i]);
    } catch (e) {
      if (!(e instanceof AIError)) throw e;
      errors.push(e);
      if (i < keys.length - 1) logger.warn(`Gemini key ${keys[i].n} fail (${e.kind}); key ${keys[i + 1].n} try kar raha hoon.`);
    }
  }
  st.lastError = errors.map((e) => e.detail || e.kind).join(' | ').slice(0, 700) || 'pata nahi';
  const kinds = new Set(errors.map((e) => e.kind));
  const kind = kinds.size === 1 ? errors[0].kind : (kinds.has('quota') ? 'quota' : errors[errors.length - 1].kind);
  throw new AIError(kind, keys.length > 1 ? `Saari ${keys.length} Gemini keys fail: ${st.lastError}` : st.lastError);
}

/** Free request slots left on the least-used key (lets background checks yield to real chat). */
function budgetLeft() {
  if (!cfg.GEMINI_KEYS.length) return 0;
  return Math.max(...cfg.GEMINI_KEYS.map((k) => cfg.GEMINI_RPM - pruneCalls(k.n, Date.now()).length));
}

function statusLines() {
  const lines = [];
  for (let n = 1; n <= 4; n += 1) {
    const slot = cfg.GEMINI_KEYS.find((k) => k.n === n);
    if (!slot) {
      if (n <= 2) lines.push(`Gemini key ${n}: ❌ set nahi`);
      continue;
    }
    const used = pruneCalls(n, Date.now()).length;
    const blocked = [];
    for (const [k, v] of st.block) {
      const [kn, model] = k.split('|');
      if (Number(kn) === n && v.until > Date.now()) blocked.push(`${model} (~${Math.round((v.until - Date.now()) / 1000)}s)`);
    }
    lines.push(`Gemini key ${n}${n === 1 ? ' (primary)' : n === 2 ? ' (backup)' : ''}: ✅ set | ${used}/${cfg.GEMINI_RPM} req/min${blocked.length ? ` | blocked: ${blocked.join(', ')}` : ''}`);
  }
  lines.push(`Model: ${st.lastOkModel || cfg.AI_MODELS[0]}`);
  return lines;
}

/** Startup check: models.get is free (no tokens used). */
async function checkModelOnce() {
  const lines = [];
  for (const slot of cfg.GEMINI_KEYS) {
    for (const model of cfg.AI_MODELS) {
      try {
        const res = await fetch(`${cfg.GEMINI_BASE}/${model}`, { headers: { 'x-goog-api-key': slot.key }, signal: AbortSignal.timeout(10000) });
        let j = {};
        try { j = await res.json(); } catch { /* ignore */ }
        if (res.status === 200) {
          const ok = (j.supportedGenerationMethods || ['generateContent']).includes('generateContent');
          lines.push(ok ? `key${slot.n} ${model}: OK` : `key${slot.n} ${model}: generateContent support nahi`);
        } else {
          const msg = String((j.error || {}).message || '').split(/\s+/).join(' ').slice(0, 120);
          lines.push(`key${slot.n} ${model}: HTTP ${res.status} ${msg}`);
        }
      } catch (e) {
        lines.push(`key${slot.n} ${model}: check fail (${e?.name || 'error'})`);
      }
    }
  }
  st.modelCheck = lines.join(' | ') || 'koi Gemini key nahi hai';
  logger.info('Model check:', st.modelCheck);
}

/** Test helper: reset limiter/blocks. */
function _resetForTests() {
  st.calls.clear(); st.block.clear(); st.noThinking.clear(); st.lastError = ''; st.lastOkModel = null;
}

module.exports = { AIError, askAI, aiAvailable, budgetLeft, statusLines, checkModelOnce, state: st, _resetForTests };
