'use strict';
/** Persistent moderation log: incidents (reports/charts), timeout history (kick/ban thresholds), evidence. */
const { data, S } = require('../database/database');
const cfg = require('../config/config');
const { clean, nowSec } = require('../utils/helpers');

const hourKey = () => String(Math.floor(Date.now() / 3600000));

function bumpHourly(field) {
  const h = (data.hourly[hourKey()] = data.hourly[hourKey()] || { m: 0, j: 0, l: 0 });
  h[field] = (h[field] || 0) + 1;
}

function nameOf(member) {
  if (!member) return '';
  return member.displayName || (member.user && member.user.username) || member.username || '';
}

/** Every moderation event is written here; reports and charts are built from it. */
function logIncident(guild, kind, member, channel, action, detail = '', deleted = false) {
  data.incidents.push({
    t: nowSec(), g: guild ? guild.id : '0', k: kind, u: member ? member.id : '0', n: clean(nameOf(member), 40),
    c: channel && channel.guildId ? channel.id : '0', a: String(action).slice(0, 40), d: clean(detail, 120), x: deleted ? 1 : 0,
  });
  if (data.incidents.length > cfg.INCIDENT_CAP + 200) data.incidents.splice(0, data.incidents.length - cfg.INCIDENT_CAP);
}

function recordTimeout(guildId, userId, minutes, reason) {
  const list = (data.timeout_history[userId] = data.timeout_history[userId] || []);
  list.push({ t: nowSec(), g: guildId, m: minutes, r: clean(reason, 120) });
  if (list.length > cfg.PER_USER_HISTORY_CAP) list.splice(0, list.length - cfg.PER_USER_HISTORY_CAP);
}

const timeoutsFor = (guildId, userId) => (data.timeout_history[userId] || []).filter((x) => x.g === guildId);

function activeWarnings(userId) {
  const w = data.warnings[userId] || [];
  const expiry = S('warn_expiry_days') * 86400;
  const now = nowSec();
  return w.filter((x) => !expiry || now - (x.t || 0) <= expiry);
}

function evidenceLines(guildId, userId, n = 5) {
  const inc = data.incidents.filter((x) => x.u === userId && x.g === guildId).slice(-n);
  return inc.map((x) => `<t:${x.t}:d> ${x.k}/${x.a}: ${x.d.slice(0, 70)}`).join('\n') || '-';
}

module.exports = { bumpHourly, logIncident, recordTimeout, timeoutsFor, activeWarnings, evidenceLines, nameOf };
