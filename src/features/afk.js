'use strict';
const { data, save } = require('../database/database');
const rt = require('../core/runtime');
const { fmtDur, deleteAfter, NO_MENTIONS, mentionsOnly, nowSec } = require('../utils/helpers');

const AFK_RE = /^\s*(?:(?:jarvis|dc manager)[,\s]+)?(?:i\s*am\s+|i'm\s+|main\s+|mein\s+|me\s+)?afk\b[\s:,\-]*([\s\S]*)$/i;

function setAfk(uid, reason) {
  const r = String(reason || '').trim().replace(/^(hoon|hun|hu|ho|hai|raha|rahi)\b[\s,:\-]*/i, '').replace(/@/g, '@\u200b').slice(0, 100) || 'AFK';
  data.afk[uid] = { reason: r, since: nowSec() };
  save();
  return r;
}

/** @returns {Promise<boolean>} true when this message was an "afk" declaration (no AI/XP needed). */
async function afkHandler(message) {
  const uid = message.author.id;
  const content = message.content || '';
  const m = content.match(AFK_RE);
  if (m && content.length <= 150 && !/^(nahi|nhi|not|no)\b/i.test(m[1].trim())) {
    const reason = setAfk(uid, m[1]);
    try {
      const sent = await message.reply({ content: `Theek hai, tumhe AFK kar diya: ${reason}. Wapas aao to bas kuch likh dena.`, allowedMentions: NO_MENTIONS });
      deleteAfter(sent, 20000);
    } catch { /* ignore */ }
    return true;
  }
  if (data.afk[uid]) {
    const info = data.afk[uid];
    delete data.afk[uid];
    save();
    try {
      const sent = await message.channel.send({ content: `Wapas aa gaye <@${uid}>! ${fmtDur(nowSec() - info.since)} AFK rahe.`, allowedMentions: mentionsOnly(uid) });
      deleteAfter(sent, 15000);
    } catch { /* ignore */ }
  }
  const now = Date.now() / 1000;
  for (const u of message.mentions.users.values()) {
    if (u.bot || u.id === uid) continue;
    const info = data.afk[u.id];
    const k = `${message.channel.id}:${u.id}`;
    if (!info || now - (rt.afkNoticeLast.get(k) || 0) < 60) continue;
    rt.afkNoticeLast.set(k, now);
    const member = message.guild.members.cache.get(u.id);
    try {
      await message.reply({ content: `**${member ? member.displayName : u.username}** AFK hai (${fmtDur(nowSec() - info.since)} se): ${info.reason}`, allowedMentions: NO_MENTIONS });
    } catch { /* ignore */ }
  }
  return false;
}

module.exports = { afkHandler, setAfk };
