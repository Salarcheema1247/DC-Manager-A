'use strict';
// Chhote madadgar functions (Python bot ke pick/fmt_dur/ordinal/xp wale hisse)

const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

function fmtDur(sec) {
  sec = Math.max(0, Math.floor(sec));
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
  const suf = n % 100 >= 10 && n % 100 <= 20 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th');
  return `${n}${suf}`;
}

const xpNeeded = (level) => 5 * level ** 2 + 50 * level + 100;
const totalXp = (u) => { let t = u.xp; for (let l = 0; l < u.level; l++) t += xpNeeded(l); return t; };

// ---- AFK
const AFK_RE = /^\s*(?:(?:jarvis|dc manager)[,\s]+)?(?:i\s*am\s+|i'm\s+|main\s+|mein\s+|me\s+)?afk\b[\s:,\-]*([\s\S]*)$/i;
function cleanAfkReason(reason) {
  let r = String(reason || '').trim().replace(/^(hoon|hun|hu|ho|hai|raha|rahi)\b[\s,:\-]*/i, '');
  r = r.replace(/@/g, '@\u200b').slice(0, 100);
  return r || 'AFK';
}

// ---- chat ke liye regex
const NAME_RE = /\b(jarvis|dc manager|lost[_ ]?gang manager)\b/i;
const QUESTION_RE = /\?|\b(kaise|kaun|kya|kyun|kyu|kab|kahan|kidhar|how|what|why|when|where|who|help|madad)\b/i;

// JSON nikalna (AI kabhi code-fence ke saath bhejta hai)
function extractJson(text) {
  if (!text) return null;
  const cleaned = String(text).trim().replace(/^```(?:json)?\s*|\s*```$/gim, '').trim();
  try { return JSON.parse(cleaned); } catch (_) { /* neeche try */ }
  const m = cleaned.match(/\{[\s\S]*\}/);
  if (m) { try { return JSON.parse(m[0]); } catch (_) { /* nahi */ } }
  return null;
}

// Python ki AFK/XP jaisi chhoti queue
class Lru {
  constructor(max) { this.max = max; this.set = new Set(); }
  has(x) { return this.set.has(x); }
  add(x) { this.set.add(x); if (this.set.size > this.max) this.set.delete(this.set.values().next().value); }
}

module.exports = { pick, fmtDur, ordinal, xpNeeded, totalXp, AFK_RE, cleanAfkReason, NAME_RE, QUESTION_RE, extractJson, Lru };
