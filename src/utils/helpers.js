'use strict';
const logger = require('./logger');

const nowSec = () => Math.floor(Date.now() / 1000);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];
const randInt = (lo, hi) => lo + Math.floor(Math.random() * (hi - lo + 1));

/** Strip control chars, mention/markdown-ish chars, collapse whitespace. */
function clean(s, n = 90) {
  let t = String(s ?? '').replace(/[\x00-\x1f]/g, ' ').replace(/[@#`<>]/g, '');
  t = t.split(/\s+/).filter(Boolean).join(' ');
  return t.slice(0, n);
}

/** Keep text but defuse @mentions. */
function cleanText(s, n = 1500) {
  return String(s ?? '').replace(/@/g, '@\u200b').trim().slice(0, n);
}

function fmtDur(sec) {
  sec = Math.floor(Math.max(0, sec));
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const parts = [];
  if (d) parts.push(`${d} din`);
  if (h) parts.push(`${h} ghanta`);
  if (m || !parts.length) parts.push(`${m} minute`);
  return parts.join(' ');
}

function ordinal(n) {
  let suf = 'th';
  if (!(n % 100 >= 10 && n % 100 <= 20)) suf = { 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th';
  return `${n}${suf}`;
}

function extractJson(text) {
  if (!text) return null;
  const cleaned = String(text).trim().replace(/^```(?:json)?\s*/i, '').replace(/```\s*$/i, '').trim();
  try { return JSON.parse(cleaned); } catch { /* fall through */ }
  const m = cleaned.match(/\{[\s\S]*\}/);
  if (m) {
    try { return JSON.parse(m[0]); } catch { /* ignore */ }
  }
  return null;
}

/** Counting semaphore (limits concurrent Gemini calls). */
class Semaphore {
  constructor(n) { this.n = n; this.q = []; }
  async run(fn) {
    if (this.n <= 0) await new Promise((r) => this.q.push(r));
    else this.n -= 1;
    try { return await fn(); } finally {
      const next = this.q.shift();
      if (next) next(); else this.n += 1;
    }
  }
}

/** Insertion-ordered bounded set (duplicate-event protection without leaks). */
class BoundedSet {
  constructor(max) { this.max = max; this.s = new Set(); }
  has(v) { return this.s.has(v); }
  add(v) {
    this.s.add(v);
    if (this.s.size > this.max) this.s.delete(this.s.values().next().value);
  }
}

const bgTasks = new Set();
/** Fire-and-forget that never dies silently and never crashes the process. */
function spawn(promiseOrFn, label = 'task') {
  const p = (typeof promiseOrFn === 'function' ? Promise.resolve().then(promiseOrFn) : Promise.resolve(promiseOrFn))
    .catch((e) => logger.error(`Background ${label} error:`, e))
    .finally(() => bgTasks.delete(p));
  bgTasks.add(p);
  return p;
}

function deleteAfter(msg, ms) {
  if (!msg) return;
  const t = setTimeout(() => { msg.delete().catch(() => {}); }, ms);
  if (t.unref) t.unref();
}

function chunkText(text, n = 1900) {
  const out = [];
  let t = String(text || '');
  while (t.length) { out.push(t.slice(0, n)); t = t.slice(n); }
  return out;
}

const NO_MENTIONS = Object.freeze({ parse: [] });
const mentionsOnly = (users) => ({ parse: [], users: [].concat(users) });

function isForbidden(e) {
  return Boolean(e) && (e.status === 403 || e.code === 50013 || e.code === 50001 || e.code === 50007);
}
function isNotFound(e) {
  return Boolean(e) && (e.status === 404 || e.code === 10003 || e.code === 10008 || e.code === 10007 || e.code === 10013 || e.code === 10011);
}
const isDiscordError = (e) => Boolean(e) && (typeof e.status === 'number' || typeof e.code === 'number') && e.name !== 'TypeError';

module.exports = {
  nowSec, sleep, pick, randInt, clean, cleanText, fmtDur, ordinal, extractJson, Semaphore, BoundedSet, spawn,
  deleteAfter, chunkText, NO_MENTIONS, mentionsOnly, isForbidden, isNotFound, isDiscordError, bgTasks,
};
