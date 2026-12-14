'use strict';
// Gemini client: 4 keys tak failover, har (key, model) ka alag cooldown, local RPM limiter.
// Python bot ke _ask_gemini / ask_ai ka port. Key kabhi print/log nahi hoti.

const envInt = (name, def) => { const n = parseInt((process.env[name] || '').trim(), 10); return Number.isFinite(n) ? n : def; };

class AIError extends Error {
  constructor(kind, detail = '') { super(kind); this.kind = kind; this.detail = detail; }
  get userMsg() {
    return ({
      config: 'AI abhi set nahi hai (GEMINI_API_KEY_1..4 nahi mili). Owner `/jarvis aitest` chalaye.',
      quota: 'AI ki limit abhi poori hai, thori der baad try karo. Owner `/jarvis aitest` se dekh sakta hai.',
      busy: 'Thora ruko, ek minute me AI requests ki limit poori ho gayi. Chand second baad dobara poochho.',
      model: 'AI ka model abhi available nahi hai. Owner `/jarvis aitest` se wajah dekh sakta hai.',
      auth: 'AI ki API key ya permission me masla hai. Owner `/jarvis aitest` se wajah dekh sakta hai.',
      overload: 'AI abhi busy hai, thori der baad dobara try karo.',
      network: 'AI tak pohanch nahi paya (network masla). Thori der baad try karo.',
      empty: 'AI ne is dafa koi jawab nahi diya. Dobara try karo.',
    })[this.kind] || 'AI abhi jawab nahi de saka. Owner `/jarvis aitest` se wajah dekh sakta hai.';
  }
}

class Semaphore {
  constructor(n) { this.n = n; this.q = []; }
  async acquire() { if (this.n > 0) { this.n--; return; } await new Promise((r) => this.q.push(r)); }
  release() { const next = this.q.shift(); if (next) next(); else this.n++; }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function createAI(env = process.env, fetchImpl = globalThis.fetch) {
  const BASE = (env.GEMINI_API_BASE || 'https://generativelanguage.googleapis.com/v1beta/models').replace(/\/+$/, '');
  const DEFAULT_MODEL = 'gemini-3.5-flash-lite';
  const MODEL = (env.GEMINI_MODEL || '').trim() || DEFAULT_MODEL;
  const FALLBACK = (env.GEMINI_FALLBACK_MODEL || 'gemini-3.8-flash').trim();
  let THINKING = (env.GEMINI_THINKING || 'low').trim().toLowerCase();
  if (['off', 'none', 'no', '0'].includes(THINKING)) THINKING = '';
  const RPM = Math.max(1, parseInt(env.GEMINI_RPM || env.AI_RPM || '5', 10) || 5);

  // gemini-2.0-* Google ne June 2026 me band kar diye
  const usable = (m) => { if (m.startsWith('gemini-2.0')) { console.log(`WARNING: model '${m}' band ho chuka hai, ignore.`); return false; } return !!m; };
  let MODELS = [...new Set([MODEL, FALLBACK, DEFAULT_MODEL])].filter(usable);
  if (!MODELS.length) MODELS = [DEFAULT_MODEL];

  const KEYS = [];
  const seen = new Set();
  [1, 2, 3, 4].forEach((n) => {
    const v = (env[`GEMINI_API_KEY_${n}`] || '').trim();
    if (v && !seen.has(v)) { seen.add(v); KEYS.push({ n, key: v }); }
  });

  const calls = { 1: [], 2: [], 3: [], 4: [] };
  const block = new Map();        // "n:model" -> {until, why}
  const noThinking = new Set();
  const sem = new Semaphore(2);
  const state = { lastError: '', lastOkModel: null, modelCheck: 'abhi check nahi hua' };

  const retrySeconds = (result) => {
    const blob = typeof result === 'object' ? JSON.stringify(result) : String(result);
    const m = blob.match(/"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"/) || blob.match(/retry in (\d+(?:\.\d+)?)s/i);
    if (m) return Math.min(Math.max(parseFloat(m[1]), 5), 900);
    if (blob.toLowerCase().replace(/[_ ]/g, '').includes('perday')) return 1800;
    return 60;
  };

  const extractText = (result) => {
    if (!result || typeof result !== 'object') return [null, 'invalid response'];
    const cands = result.candidates || [];
    if (!cands.length) {
      const fb = (result.promptFeedback || {}).blockReason;
      return [null, fb ? `Gemini ne request block ki (${fb})` : 'Gemini ne koi candidate nahi diya'];
    }
    const c = cands[0];
    const parts = ((c.content || {}).parts) || [];
    const text = parts.filter((p) => p.text && !p.thought).map((p) => p.text).join('').trim();
    return text ? [text, ''] : [null, `khali jawab (finishReason=${c.finishReason || '?'})`];
  };

  async function post(url, body, apiKey) {
    const r = await fetchImpl(url, {
      method: 'POST', body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
      headers: { 'content-type': 'application/json', 'x-goog-api-key': apiKey },
    });
    let result;
    try { result = await r.json(); } catch (_) { result = { error: { message: 'jawab parh nahi paya' } }; }
    return { status: r.status, result };
  }

  async function askGemini(system, messages, maxTokens, opts) {
    const { imageParts, jsonMode, apiKey, keyN } = opts;
    if (!apiKey) { state.lastError = 'Gemini API key missing'; throw new AIError('config', state.lastError); }
    let msgs = messages.filter((m) => String(m.content || '').trim());
    while (msgs.length && msgs[0].role !== 'user') msgs.shift();   // history user se shuru honi chahiye
    if (!msgs.length) throw new AIError('other', 'empty conversation');
    const contents = msgs.map((m, n) => {
      const parts = [{ text: String(m.content) }];
      if (n === msgs.length - 1 && imageParts) parts.push(...imageParts);
      return { role: m.role === 'user' ? 'user' : 'model', parts };
    });

    const problems = [];
    await sem.acquire();
    try {
      for (const model of MODELS) {
        const now = Date.now() / 1000;
        const bkey = `${keyN}:${model}`;
        const b = block.get(bkey);
        if (b && b.until > now) {
          const [kind, text] = b.why.split('|');
          problems.push([kind, `key${keyN} ${model}: ${text} (~${Math.floor(b.until - now)}s baad dobara)`]);
          continue;
        }
        const arr = calls[keyN];
        while (arr.length && now - arr[0] > 60) arr.shift();
        if (arr.length >= RPM) { problems.push(['busy', `key${keyN}: local limit, ek minute me ${RPM} se zyada requests nahi bhejta`]); break; }

        for (let attempt = 1; attempt <= 2; attempt++) {
          const gen = { maxOutputTokens: Math.min(maxTokens + 1500, 8192) };
          if (jsonMode) gen.responseMimeType = 'application/json';
          if (THINKING && !noThinking.has(model)) gen.thinkingConfig = { thinkingLevel: THINKING };
          const body = { system_instruction: { parts: [{ text: system }] }, contents, generationConfig: gen };
          arr.push(Date.now() / 1000);
          let status, result;
          try {
            ({ status, result } = await post(`${BASE}/${model}:generateContent`, body, apiKey));
          } catch (e) {
            const timeout = e && (e.name === 'TimeoutError' || e.name === 'AbortError');
            block.set(bkey, { until: Date.now() / 1000 + (timeout ? 45 : 15), why: timeout ? 'network|Gemini ne time par jawab nahi diya' : `network|${e.name || 'Error'}` });
            problems.push(['network', `key${keyN} ${model}: ${timeout ? 'timeout' : 'network error ' + (e.name || '')}`]);
            break;
          }
          if (status === 200) {
            const [text, reason] = extractText(result);
            if (text) { state.lastOkModel = model; state.lastError = ''; block.delete(bkey); return text; }
            problems.push(['empty', `key${keyN} ${model}: ${reason}`]);
            break;
          }
          const err = String((result && result.error && result.error.message) || '').replace(/\s+/g, ' ').slice(0, 200);
          if (status === 400 && attempt === 1 && /thinking/i.test(err) && !noThinking.has(model)) { noThinking.add(model); continue; }
          if (status === 401 || status === 403 || (status === 400 && /api key/i.test(err))) {
            const detail = `key${keyN} ${model} -> HTTP ${status}: ${err}`;
            state.lastError = detail;
            console.log(`Gemini auth error (key ${keyN}):`, detail);
            throw new AIError('auth', detail);
          }
          if (status === 429) {
            block.set(bkey, { until: Date.now() / 1000 + retrySeconds(result), why: 'quota|quota/rate limit' });
            problems.push(['quota', `key${keyN} ${model} -> HTTP 429: ${err || 'quota khatam'}`]);
          } else if (status === 404) {
            block.set(bkey, { until: Date.now() / 1000 + 600, why: 'model|model nahi mila' });
            problems.push(['model', `key${keyN} ${model} -> HTTP 404: ${err || 'model nahi mila'}`]);
          } else if ([500, 502, 503, 504].includes(status)) {
            if (attempt === 1) { await sleep(1500); continue; }
            block.set(bkey, { until: Date.now() / 1000 + 20, why: 'overload|Gemini busy' });
            problems.push(['overload', `key${keyN} ${model} -> HTTP ${status}: ${err || 'server busy'}`]);
          } else problems.push(['other', `key${keyN} ${model} -> HTTP ${status}: ${err}`]);
          break;
        }
      }
    } finally { sem.release(); }

    state.lastError = problems.map(([, t]) => t).join(' | ').slice(0, 700) || 'pata nahi';
    console.log('Gemini error:', state.lastError);
    throw new AIError(problems.length ? problems[0][0] : 'other', state.lastError);
  }

  const chain = (only) => {
    if (/^gemini[1-4]$/.test(only || '')) return KEYS.filter((k) => k.n === parseInt(only.slice(-1), 10));
    return [...KEYS];
  };

  // Key 1 -> fail to key 2 -> 3 -> 4. Har key max ek baar, koi infinite retry nahi.
  async function askAi(system, messages, maxTokens = 400, opts = {}) {
    const keys = chain(opts.only);
    if (!keys.length) { state.lastError = 'Gemini API key nahi mili (GEMINI_API_KEY_1 .. GEMINI_API_KEY_4)'; throw new AIError('config', state.lastError); }
    const errors = [];
    const started = Date.now();
    for (const slot of keys) {
      if (errors.length && Date.now() - started > 25000) break;
      try {
        return await askGemini(system, messages, maxTokens, { imageParts: opts.imageParts, jsonMode: opts.jsonMode, apiKey: slot.key, keyN: slot.n });
      } catch (e) {
        if (!(e instanceof AIError)) throw e;
        errors.push(e);
        const next = keys[keys.indexOf(slot) + 1];
        if (next) console.log(`Gemini key ${slot.n} fail (${e.kind}); key ${next.n} try kar raha hoon.`);
      }
    }
    state.lastError = errors.map((e) => e.detail || e.kind).join(' | ').slice(0, 700) || 'pata nahi';
    const kinds = new Set(errors.map((e) => e.kind));
    const kind = kinds.size === 1 ? errors[0].kind : (kinds.has('quota') ? 'quota' : errors[errors.length - 1].kind);
    throw new AIError(kind, keys.length > 1 ? `Saari ${keys.length} Gemini keys fail: ${state.lastError}` : state.lastError);
  }

  const statusLines = () => {
    const lines = [];
    for (const n of [1, 2, 3, 4]) {
      if (!KEYS.some((k) => k.n === n)) { lines.push(`Gemini key ${n}: ❌ set nahi`); continue; }
      const now = Date.now() / 1000;
      const used = calls[n].filter((t) => now - t <= 60).length;
      const blocked = [...block.entries()].filter(([k, v]) => k.startsWith(`${n}:`) && v.until > now)
        .map(([k, v]) => `${k.split(':')[1]} (~${Math.floor(v.until - now)}s)`);
      lines.push(`Gemini key ${n}: ✅ set | ${used}/${RPM} req/min` + (blocked.length ? ` | blocked: ${blocked.join(', ')}` : ''));
    }
    lines.push(`Model: ${state.lastOkModel || MODELS[0]}`);
    return lines;
  };

  // Startup check: models.get free hai, token kharch nahi hote
  async function checkModelOnce() {
    const lines = [];
    for (const slot of KEYS) {
      for (const model of MODELS) {
        try {
          const r = await fetchImpl(`${BASE}/${model}`, { headers: { 'x-goog-api-key': slot.key }, signal: AbortSignal.timeout(15000) });
          let j = {};
          try { j = await r.json(); } catch (_) { /* khali */ }
          if (r.status === 200) lines.push(`key${slot.n} ${model}: OK`);
          else lines.push(`key${slot.n} ${model}: HTTP ${r.status} ${String(((j || {}).error || {}).message || '').replace(/\s+/g, ' ').slice(0, 120)}`);
        } catch (e) { lines.push(`key${slot.n} ${model}: check fail (${e.name})`); }
      }
    }
    state.modelCheck = lines.join(' | ') || 'koi Gemini key nahi hai';
    console.log('Model check:', state.modelCheck);
  }

  return { askAi, AIError, state, statusLines, checkModelOnce, available: () => KEYS.length > 0, keyCount: () => KEYS.length, models: () => MODELS, _block: block, _calls: calls };
}

module.exports = { createAI, AIError, envInt };
