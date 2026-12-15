'use strict';
/** Conversation memory: per guild+user history (persistent) and per-channel recent chat buffer (in-memory). */
const { data, scheduleSave } = require('../database/database');
const rt = require('../core/runtime');
const { clean } = require('../utils/helpers');

const memKey = (guildId, userId) => `${guildId}:${userId}`;
const memGet = (key) => [...(data.ai_memory[key] || [])];

function memPut(key, userText, reply) {
  const h = data.ai_memory[key] || [];
  delete data.ai_memory[key]; // re-insert at the end so old conversations get evicted first
  h.push({ role: 'user', content: String(userText).slice(0, 800) });
  h.push({ role: 'assistant', content: String(reply).slice(0, 1200) });
  data.ai_memory[key] = h.slice(-10);
  const keys = Object.keys(data.ai_memory);
  if (keys.length > 400) for (const k of keys.slice(0, 100)) delete data.ai_memory[k];
  scheduleSave();
}
const memClear = (key) => { delete data.ai_memory[key]; scheduleSave(); };

/** Append to a channel's recent-chat buffer (max 15 lines). */
function bufPush(channelId, entry) {
  let b = rt.buf.get(channelId);
  if (!b) { b = []; rt.buf.set(channelId, b); }
  b.push(entry);
  if (b.length > 15) b.shift();
}
const bufLines = (channelId, n = 8) => (rt.buf.get(channelId) || []).slice(-n).map((e) => `${clean(e.name, 32)}: ${e.text}`);

/** Number of different humans who spoke in this channel in the last `seconds`. */
function distinctHumans(channelId, seconds) {
  const cut = Date.now() / 1000 - seconds;
  return new Set((rt.buf.get(channelId) || []).filter((e) => !e.bot && e.ts >= cut).map((e) => e.uid)).size;
}

module.exports = { memKey, memGet, memPut, memClear, bufPush, bufLines, distinctHumans };
