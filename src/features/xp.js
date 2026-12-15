'use strict';
const { data, save, S } = require('../database/database');
const rt = require('../core/runtime');
const { LEVELUP_LINES, fill } = require('../utils/lines');
const { pick, randInt, mentionsOnly } = require('../utils/helpers');
const cfg = require('../config/config');

const xpNeeded = (level) => 5 * level ** 2 + 50 * level + 100;
function totalXp(u) {
  let t = u.xp;
  for (let l = 0; l < u.level; l += 1) t += xpNeeded(l);
  return t;
}

async function giveXp(message) {
  const uid = message.author.id;
  const now = Date.now() / 1000;
  if ((message.content || '').trim().length < 4 || now - (rt.xpLast.get(uid) || 0) < cfg.C.XP_COOLDOWN) return;
  rt.xpLast.set(uid, now);
  const u = (data.xp[uid] = data.xp[uid] || { xp: 0, level: 0 });
  u.xp += randInt(15, 25);
  let up = false;
  while (u.xp >= xpNeeded(u.level)) { u.xp -= xpNeeded(u.level); u.level += 1; up = true; }
  if (!up) return;
  save();
  const ch = (data.levelup_channel && message.guild.channels.cache.get(data.levelup_channel)) || message.channel;
  if (S('levelup_msgs')) {
    try { await ch.send({ content: fill(pick(LEVELUP_LINES), { m: `<@${uid}>`, l: u.level }), allowedMentions: mentionsOnly(uid) }); } catch { /* ignore */ }
  }
  for (const [lvl, rid] of Object.entries(data.level_roles)) {
    if (u.level >= Number(lvl)) {
      const role = message.guild.roles.cache.get(rid);
      if (role && message.member && !message.member.roles.cache.has(role.id)) {
        try { await message.member.roles.add(role, 'Level reward'); } catch { /* missing permission / hierarchy */ }
      }
    }
  }
}

module.exports = { giveXp, xpNeeded, totalXp };
