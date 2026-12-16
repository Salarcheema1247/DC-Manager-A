'use strict';
/** Scheduled analysis reports (with chart), burst summary and the daily log-channel report. */
const { EmbedBuilder, AttachmentBuilder } = require('discord.js');
const rt = require('../core/runtime');
const { data, S, save } = require('../database/database');
const { collectStats, aiAnalysisText, tzLabel, when } = require('./analytics');
const { renderChart } = require('./charts');
const { recipientsIds, dmMany, logSend } = require('./alerts');
const { nowSec } = require('../utils/helpers');
const logger = require('../utils/logger');

/** Full analysis + chart to all chosen recipients. Returns { sent, failed }. */
async function sendReport(guild, since = null, until = null, manual = false) {
  until = Math.floor(until || nowSec());
  since = Math.floor(since || until - (S('report_hours') || 10) * 3600);
  const stats = collectStats(guild, since, until, 3600);
  const { text, usedAi } = await aiAnalysisText(stats);
  const subtitle = `${when(since)}  ->  ${when(until)}   (${tzLabel()})`;
  const png = await renderChart(stats, `${guild.name} - Moderation and Activity Report`, subtitle);
  const e = new EmbedBuilder().setTitle(`📊 ${guild.name} — ${Math.round(stats.span / 3600)} ghante ki report`).setDescription(text.slice(0, 3800))
    .setColor(0x1ABC9C).setTimestamp(new Date())
    .addFields(
      { name: 'Messages', value: stats.msgs !== null ? `${stats.msgs.toLocaleString('en-US')} (${stats.msgs_trend})` : '-', inline: true },
      { name: 'Incidents', value: `${stats.incidents} (${stats.inc_trend})`, inline: true },
      { name: 'Joins / Leaves', value: `${stats.joins} / ${stats.leaves}`, inline: true },
    );
  if (stats.offenders.length) e.addFields({ name: 'Top members', value: stats.offenders.slice(0, 3).map(([, n, c]) => `${n} — ${c}`).join('\n').slice(0, 1000) });
  if (png) e.setImage('attachment://report.png');
  e.setFooter({ text: `${subtitle} | analysis: ${usedAi ? 'AI' : 'rule-based'}${manual ? ' | manual' : ''}` });
  const ids = recipientsIds('report');
  const failed = await dmMany(ids, () => ({ embeds: [e], files: png ? [new AttachmentBuilder(png, { name: 'report.png' })] : [] }));
  if (failed.length) await logSend(guild, { content: `⚠️ Report ye members ko DM nahi ho saki (unki DMs band hongi): ${failed.map((u) => `<@${u}>`).join(', ')}` });
  return { sent: ids.length - failed.length, failed };
}

/** Many alerts at once: one chart summary instead of separate DMs. */
async function sendBurstReport(guild) {
  const now = nowSec(); const window = S('burst_window_min') * 60;
  const stats = collectStats(guild, now - window, now, 60);
  const png = await renderChart(stats, `${guild.name} - Alert burst`, `Last ${S('burst_window_min')} minutes  (${tzLabel()})`);
  const topUsers = stats.offenders.slice(0, 3).map(([, n, c]) => `${n} (${c})`).join(', ') || '-';
  const e = new EmbedBuilder().setTitle('📈 Bohat zyada incidents — summary chart').setColor(0xE67E22).setTimestamp(new Date())
    .setDescription(`Pichle **${S('burst_window_min')} minute** me **${stats.incidents}** incidents hue, isliye alag alag alerts ke bajaye ye ek summary bheji hai. `
      + `Agle ${S('burst_window_min')} minute tak individual DM alerts nahi aayenge (log channel me aate rahenge).\nTop members: ${topUsers}`);
  if (png) e.setImage('attachment://burst.png');
  await dmMany(recipientsIds('alert'), () => ({ embeds: [e], files: png ? [new AttachmentBuilder(png, { name: 'burst.png' })] : [] }));
}

/** Every 5 minutes: send the periodic analysis when `report_hours` have passed. */
async function reportTick() {
  const hours = S('report_hours');
  if (hours <= 0) return;
  const now = nowSec(); const last = data.last_report_at || 0;
  if (last === 0) { data.last_report_at = now; save(); return; }
  if (now - last < hours * 3600) return;
  data.last_report_at = now; // write first so an error cannot cause a report loop
  save();
  const since = Math.max(last, now - 72 * 3600);
  for (const g of rt.client.guilds.cache.values()) {
    try { await sendReport(g, since, now); } catch (e) { logger.error('Report error:', e); }
  }
}

function buildDailyEmbed(guild) {
  const s = data.stats;
  const top = Object.entries(data.channel_activity).sort((a, b) => b[1] - a[1]).slice(0, 5);
  return new EmbedBuilder().setTitle('📊 Lost_Gang Manager Activity Report').setColor(0x1ABC9C).setTimestamp(new Date())
    .addFields(
      { name: 'Messages', value: String(s.messages), inline: true }, { name: 'New joins', value: String(s.joins), inline: true },
      { name: 'Leaves', value: String(s.leaves || 0), inline: true }, { name: 'Warnings', value: String(s.warns), inline: true },
      { name: 'Timeouts', value: String(s.timeouts), inline: true }, { name: 'Deleted msgs', value: String(s.deleted), inline: true },
      { name: 'Members', value: String(guild.memberCount), inline: true },
      { name: 'Top channels', value: top.map(([c, n]) => `<#${c}> - ${n} msgs`).join('\n') || '-' },
    );
}

/** 16:00 UTC (9 PM Pakistan). Runs once per day even across restarts. */
async function dailyTick() {
  const d = new Date();
  const day = d.toISOString().slice(0, 10);
  if (d.getUTCHours() < 16 || data.last_daily_day === day) return;
  data.last_daily_day = day;
  save();
  for (const g of rt.client.guilds.cache.values()) {
    const e = buildDailyEmbed(g);
    await logSend(g, { embeds: [e] });
    if (S('daily_dm')) await dmMany(recipientsIds('report'), () => ({ embeds: [e] }));
  }
  for (const k of Object.keys(data.stats)) data.stats[k] = 0;
  data.channel_activity = {};
  save();
}

module.exports = { sendReport, sendBurstReport, reportTick, dailyTick, buildDailyEmbed };
