'use strict';
const { dir } = require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const idx = path.join(__dirname, '..', 'src', 'index.js');
const baseEnv = () => ({ ...process.env, NODE_PATH: process.env.NODE_PATH });

test('missing DISCORD_TOKEN / bad OWNER_ID -> clear error, exit code 1, no key leaks', () => {
  const env = { ...baseEnv(), DISCORD_TOKEN: '', OWNER_ID: 'abc' };
  const r = spawnSync(process.execPath, [idx], { env, encoding: 'utf8' });
  assert.equal(r.status, 1);
  assert.match(r.stderr, /DISCORD_TOKEN/); assert.match(r.stderr, /OWNER_ID/);
  assert.ok(!r.stderr.includes('AIza'));
});

test('startup + SIGTERM: health endpoint answers, data is saved, exit 0, lock released', async () => {
  const data = path.join(dir, 'startup.json');
  const env = { ...baseEnv(), DATA_FILE: data, PORT: '38917' };
  const p = spawn(process.execPath, [idx], { env });
  let out = ''; p.stdout.on('data', (d) => { out += d; }); p.stderr.on('data', (d) => { out += d; });
  await new Promise((r) => setTimeout(r, 1500));
  const res = await fetch('http://127.0.0.1:38917/health'); assert.equal(res.status, 200);
  assert.ok(fs.existsSync(path.join(dir, 'bot.lock')));
  const code = await new Promise((r) => { p.on('exit', r); p.kill('SIGTERM'); });
  assert.equal(code, 0);
  assert.ok(fs.existsSync(data));
  assert.ok(!fs.existsSync(path.join(dir, 'bot.lock')));
  assert.ok(!out.includes('AIzaFAKEKEY') && !out.includes('test-token-'));
  assert.match(out, /Web server/);
});

test('registerEvents is idempotent (no duplicate handlers)', () => {
  const rt = require('../src/core/runtime');
  const { registerEvents } = require('../src/events');
  let n = 0; const fake = { once() { n++; }, on() { n++; } };
  rt.handlersRegistered = false;
  registerEvents(fake); const first = n; registerEvents(fake);
  assert.equal(n, first); assert.ok(first >= 8);
});
