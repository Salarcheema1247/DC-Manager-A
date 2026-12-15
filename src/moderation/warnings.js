'use strict';
/**
 * Two-warning system (defaults): 1st violation -> Warning 1 (+ message deleted),
 * 2nd violation -> Warning 2 + 60 min timeout, 3rd -> longer timeout, ...
 * (warns_before_timeout / timeout_minutes / max_timeout_minutes / warn_expiry_days are owner-configurable.)
 * Warnings are persistent. After 2 timeouts the owner is asked for KICK, after 3 for BAN (never automatic).
 */
const { EmbedBuilder } = require('discord.js');
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data, S, save } = require('../database/database');
const { OFFENSE_LABEL, WARN_LINES, REASON_CASUAL, fill } = require('../utils/lines');
const { logIncident, activeWarnings } = require('./incidents');
const { applyTimeout, timeoutMinutesFor } = require('./timeout');
const { reportOwner, logSend } = require('../reports/alerts');
const { maybeSuggestRemoval } = require('./approval');
const { canSend } = require('../utils/permissions');
const { nowSec, pick, deleteAfter, NO_MENTIONS, mentionsOnly } = require('../utils/helpers');
const logger = require('../utils/logger');

async function safeReact(message, emoji = '⚠️') {
  try { await message.react(emoji); return true; } catch { return false; }
}
async function safeDelete(message) {
  try { await message.delete(); data.stats.deleted += 1; return true; } catch { return false; }
}

/**
 * Warn a member. `message` may be null (manual/AI warnings).
 * @returns {Promise<number>} warning timestamp (used by undo)
 */
async function warnMember(member, message, channel, reason, { kind = 'manual', del = null, detail = '' } = {}) {
  const now = nowSec();
  const list = (data.warnings[member.id] = data.warnings[member.id] || []);
  list.push({ t: now, reason });
  if (list.length > cfg.PER_USER_HISTORY_CAP) list.splice(0, list.length - cfg.PER_USER_HISTORY_CAP);
  data.stats.warns += 1;

  const n = activeWarnings(member.id).length;
  const limit = S('warns_before_timeout');
  const base = S('timeout_minutes');
  let action = n <= limit ? `Warning ${n}/${limit}` : `Warning #${n}`;
  let code = 'warn';
  let timedOut = false;
  if (limit && n === limit) action += ` (agli baar ${base} min timeout)`;

  let deleted = false;
  if (message) {
    if (del === null ? true : del) deleted = await safeDelete(message);
    else if (S('react_abuse')) await safeReact(message);
  }

  if (n > limit) {
    const res = await applyTimeout(member, timeoutMinutesFor(n, limit), reason);
    if (res.ok) { action = `Warning #${n} + Timeout ${res.minutes} min`; code = 'timeout'; timedOut = true; }
    else action = `Warning #${n} (timeout nahi hua: ${res.why})`;
  }
  rt.lastWarnAt.set(member.id, Date.now() / 1000);
  logIncident(member.guild, kind, member, channel, code, detail || reason, deleted);

  // Short public notice (no ping), removes itself after 20 seconds.
  const who = message ? `**${member.displayName}**` : `<@${member.id}>`;
  const line = `⚠️ ${fill(pick(WARN_LINES), { m: who, r: REASON_CASUAL[reason] || reason, a: action })}`;
  try {
    if (channel && canSend(channel)) {
      let sent;
      if (message && !deleted) sent = await message.reply({ content: line, allowedMentions: NO_MENTIONS });
      else sent = await channel.send({ content: line, allowedMentions: message ? NO_MENTIONS : mentionsOnly(member.id) });
      deleteAfter(sent, 20000);
    }
  } catch (e) { logger.debug('warn notice fail:', e.message); }

  if (!timedOut) await logSend(member.guild, { content: `⚠️ <@${member.id}> warned (${reason}) - ${action}` });
  if (kind !== 'manual') {
    const level = S('alert_level');
    if (level === 'all' || (level === 'important' && (timedOut || kind === 'nsfw'))) {
      const problem = reason + (detail ? `: \`${detail}\`` : '');
      await reportOwner(member.guild, timedOut ? 'Repeat offender' : reason, member, channel, problem, action,
        { color: timedOut ? 0xE74C3C : 0xF1C40F });
    }
  }
  if (timedOut) {
    try { await maybeSuggestRemoval(member.guild, member, reason); } catch (e) { logger.error('maybeSuggestRemoval:', e); }
  }

  if (S('dm_moderation_notice')) {
    try {
      await member.send({
        embeds: [new EmbedBuilder()
          .setTitle(timedOut ? '⛔ Server moderation notice' : '⚠️ Server warning')
          .setDescription(`**Server:** ${member.guild.name}\n**Reason:** ${reason}\n**Action:** ${action}\n**Warnings:** ${n}\n\n`
            + 'Agar aapko lagta hai action ghalat hua hai, server staff se respectfully contact karein.')
          .setColor(timedOut ? 0xE74C3C : 0xF1C40F).setTimestamp(new Date())],
      });
    } catch { /* member's DMs are closed */ }
  }
  save();
  return now;
}

/** Called by automod for abuse / nsfw / spam / link / harassment. */
async function handleOffense(message, kind, detail = '') {
  const m = message.member;
  const del = !['abuse', 'harassment'].includes(kind) || S('delete_abusive');
  if (Date.now() / 1000 - (rt.lastWarnAt.get(m.id) || 0) < cfg.C.WARN_COOLDOWN) {
    // just warned: do not count again, only handle the message itself
    if (del) await safeDelete(message); else if (S('react_abuse')) await safeReact(message);
    return;
  }
  if (kind === 'spam') { rt.spamHist.delete(m.id); rt.dupHist.delete(m.id); }
  await warnMember(m, message, message.channel, OFFENSE_LABEL[kind], { kind, del, detail });
}

module.exports = { warnMember, handleOffense, safeReact, safeDelete };
