'use strict';
/**
 * Timeouts. One entry point for every automatic or approved timeout so the safety rules cannot be bypassed:
 * never the server owner / bot owner / administrators / the bot itself / members above the bot's role.
 */
const { PermissionFlagsBits } = require('discord.js');
const { data, S } = require('../database/database');
const { protectionReason } = require('../utils/permissions');
const { recordTimeout } = require('./incidents');
const { isDiscordError } = require('../utils/helpers');
const logger = require('../utils/logger');

const MAX_MINUTES = 40320; // Discord limit: 28 days

/** Next timeout length for the n-th active warning (grows each time, capped). */
function timeoutMinutesFor(n, limit) {
  const base = S('timeout_minutes');
  return Math.min(base * Math.max(1, n - limit), S('max_timeout_minutes'), MAX_MINUTES);
}

/**
 * @returns {Promise<{ok:boolean, minutes?:number, why?:string}>}
 */
async function applyTimeout(member, minutes, reason) {
  const prot = protectionReason(member);
  if (prot) return { ok: false, why: prot };
  const me = member.guild.members.me;
  if (!me.permissions.has(PermissionFlagsBits.ModerateMembers)) return { ok: false, why: 'bot ke paas Moderate Members permission nahi' };
  if (member.communicationDisabledUntilTimestamp && member.communicationDisabledUntilTimestamp > Date.now()) {
    return { ok: false, why: 'member pehle se timeout me hai' }; // avoids timeout loops / double counting
  }
  minutes = Math.max(1, Math.min(Math.floor(minutes), MAX_MINUTES));
  try {
    await member.timeout(minutes * 60 * 1000, `Lost_Gang Manager: ${String(reason).slice(0, 400)}`);
  } catch (e) {
    if (isDiscordError(e)) return { ok: false, why: `Discord ne timeout nahi diya (${e.status || e.code})` };
    logger.error('Timeout error:', e);
    return { ok: false, why: 'andruni error' };
  }
  data.stats.timeouts += 1;
  recordTimeout(member.guild.id, member.id, minutes, reason);
  return { ok: true, minutes };
}

module.exports = { applyTimeout, timeoutMinutesFor, MAX_MINUTES };
