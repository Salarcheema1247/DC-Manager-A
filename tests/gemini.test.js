'use strict';
require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const cfg = require('../src/config/config');
const gem = require('../src/ai/gemini');

const KEY1 = process.env.GEMINI_API_KEY_1; const KEY2 = process.env.GEMINI_API_KEY_2;
const ok = (text) => ({ status: 200, body: { candidates: [{ content: { parts: [{ text }] } }] } });
function mockFetch(handler) {
  const calls = [];
  global.fetch = async (url, init) => {
    const key = init.headers['x-goog-api-key'];
    const model = String(url).split('/').pop().split(':')[0];
    calls.push({ key, model, url });
    const r = await handler({ key, model, n: calls.length });
    return { status: r.status, text: async () => JSON.stringify(r.body) };
  };
  return calls;
}
const ask = () => gem.askAI('sys', [{ role: 'user', content: 'hi' }], { maxTokens: 20 });
test.beforeEach(() => gem._resetForTests());

test('key 1 answers when healthy; key 2 untouched', async () => {
  const calls = mockFetch(() => ok('hello'));
  assert.equal(await ask(), 'hello');
  assert.deepEqual([...new Set(calls.map((c) => c.key))], [KEY1]);
});

test('429 quota on key 1 -> automatic failover to key 2', async () => {
  const calls = mockFetch(({ key }) => (key === KEY1 ? { status: 429, body: { error: { message: 'quota exceeded' } } } : ok('from key2')));
  assert.equal(await ask(), 'from key2');
  assert.ok(calls.some((c) => c.key === KEY2));
});

test('invalid key 1 (403) -> key 2 used', async () => {
  mockFetch(({ key }) => (key === KEY1 ? { status: 403, body: { error: { message: 'API key not valid' } } } : ok('backup ok')));
  assert.equal(await ask(), 'backup ok');
});

test('model 404 on primary -> fallback model is used', async () => {
  const calls = mockFetch(({ model }) => (model === cfg.AI_MODELS[0] ? { status: 404, body: { error: { message: 'not found' } } } : ok('fallback model')));
  assert.equal(await ask(), 'fallback model');
  assert.ok(calls.some((c) => c.model === cfg.AI_MODELS[1]));
});

test('5xx is retried at most once per model; whole chain is bounded (no infinite loop)', async () => {
  const calls = mockFetch(() => ({ status: 503, body: { error: { message: 'overloaded' } } }));
  await assert.rejects(ask, (e) => e instanceof gem.AIError && e.kind === 'overload');
  // 2 keys x 2 models x 2 attempts = 8 requests max
  assert.ok(calls.length <= 8, `requests: ${calls.length}`);
});

test('everything failing raises AIError with a user message (never a fake answer)', async () => {
  mockFetch(() => ({ status: 429, body: { error: { message: 'quota' } } }));
  await assert.rejects(ask, (e) => e instanceof gem.AIError && e.kind === 'quota' && e.userMsg.length > 10);
});

test('blocked (key,model) pairs are skipped on the next call instead of hammering the API', async () => {
  let calls = mockFetch(() => ({ status: 429, body: { error: { message: 'quota', details: [{ retryDelay: '30s' }] } } }));
  await assert.rejects(ask);
  const first = calls.length;
  calls = mockFetch(() => ok('late'));
  await assert.rejects(ask);          // still blocked: no network call at all
  assert.equal(calls.length, 0);
  assert.ok(first > 0);
});

test('thinkingConfig rejection is retried once without it', async () => {
  const bodies = [];
  global.fetch = async (url, init) => {
    const b = JSON.parse(init.body); bodies.push(b);
    if (b.generationConfig.thinkingConfig) return { status: 400, text: async () => JSON.stringify({ error: { message: 'thinking level not supported' } }) };
    return { status: 200, text: async () => JSON.stringify(ok('no thinking').body) };
  };
  assert.equal(await ask(), 'no thinking');
  assert.equal(bodies.length, 2);
});

test('network error / timeout are classified and fail over', async () => {
  mockFetch(({ key }) => { if (key === KEY1) throw Object.assign(new Error('x'), { name: 'TimeoutError' }); return ok('k2'); });
  assert.equal(await ask(), 'k2');
});

test('logger never prints API keys or the bot token', async () => {
  const logger = require('../src/utils/logger');
  const lines = [];
  const orig = process.stderr.write.bind(process.stderr);
  process.stderr.write = (s) => { lines.push(String(s)); return true; };
  try {
    logger.error(`boom ${KEY1} and ${process.env.DISCORD_TOKEN}`);
    mockFetch(() => ({ status: 403, body: { error: { message: `API key not valid: ${KEY1}` } } }));
    await assert.rejects(ask);
  } finally { process.stderr.write = orig; }
  const all = lines.join('');
  assert.ok(!all.includes(KEY1) && !all.includes(KEY2) && !all.includes(process.env.DISCORD_TOKEN));
  assert.ok(all.includes('[REDACTED]'));
});

test('status lines never expose key values', () => {
  const text = gem.statusLines().join('\n');
  assert.ok(!text.includes('AIza'));
  assert.match(text, /primary/); assert.match(text, /backup/);
});
