'use strict';
/** Log-channel messages, DMs to owner/recipients and the alert/burst throttling. */
const { EmbedBuilder } = require('discord.js');
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data, S } = require('../database/database');
const { sleep, spawn, NO_MENTIONS } = require('../utils/helpers');
const logger = require('../utils/logger');

async function logSend(guild, payload) {
  const cid = data.log_channel;
  const ch = cid && guild ? guild.channels.cache.get(cid) : null;
  if (ch && ch.isTextBased()) {
    try { return await ch.send({ allowedMentions: NO_MENTIONS, ...payload }); } catch (e) { logger.warn('Log send fail:', e.message); }
  }
  return null;
}

/** Who gets DMs. kind = 'alert' (instant) or 'report' (analysis). */
function recipientsIds(kind) {
  const ids = [...S(kind === 'alert' ? 'alert_recipients' : 'report_recipients')];
  if (S('include_owner') || !ids.length) ids.unshift(cfg.OWNER_ID);
  return [...new Set(ids)];
}

/** DM many users. make() returns fresh message options each time (files are single-use). Returns failed ids. */
async function dmMany(userIds, make) {
  const failed = [];
  for (const uid of userIds) {
    try {
      const user = rt.client.users.cache.get(uid) || (await rt.client.users.fetch(uid));
      await user.send({ allowedMentions: NO_MENTIONS, ...make() });
    } catch (e) {
      failed.push(uid);
      logger.warn(`DM fail ${uid}: ${e.name} ${e.message}`);
    }
    await sleep(400);
  }
  return failed;
}
const dmText = (ids, text) => dmMany(ids, () => ({ content: String(text).slice(0, 1900) }));

/**
 * Alert: log channel + DM (owner + chosen members). Too many alerts -> one chart summary instead.
 */
async function reportOwner(guild, title, member, channel, problem, action, { color = 0xE74C3C, force = false } = {}) {
  const e = new EmbedBuilder().setTitle(`🚨 ${title}`.slice(0, 250)).setColor(color).setTimestamp(new Date())
    .addFields(
      { name: 'Member', value: member ? `${member.user ? member.user.tag : member.tag || member.username} (\`${member.id}\`)` : 'N/A' },
      { name: 'Channel', value: channel && channel.id ? `<#${channel.id}>` : 'N/A', inline: true },
      { name: 'Problem', value: String(problem || '-').slice(0, 1000) },
      { name: 'Lost_Gang Manager ka action', value: String(action || '-').slice(0, 500) },
    );
  await logSend(guild, { embeds: [e] });
  if (S('alert_level') === 'off' && !force) return;
  const now = Date.now() / 1000;
  const window = S('burst_window_min') * 60;
  rt.alertTimes.push(now);
  while (rt.alertTimes.length && now - rt.alertTimes[0] > window) rt.alertTimes.shift();
  if (!force) {
    if (now < rt.burstUntil) return; // burst in progress: summary chart already sent
    if (rt.alertTimes.length > S('burst_limit')) {
      rt.burstUntil = now + window;
      const { sendBurstReport } = require('./periodicReports'); // lazy: avoids circular require
      spawn(() => sendBurstReport(guild), 'burst report');
      return;
    }
  }
  spawn(() => dmMany(recipientsIds('alert'), () => ({ embeds: [e] })), 'alert dm');
}

module.exports = { logSend, recipientsIds, dmMany, dmText, reportOwner };
