'use strict';
/**
 * Owner-only "!" commands (work in servers and in DM): !report !warnings !userinfo !modlogs !pending
 * !approveban !approvekick !reject !resetwarnings !status !ohelp
 * Every command is rejected unless message.author.id === OWNER_ID.
 */
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data, S, save } = require('../database/database');
const { statusLines, state: aiState } = require('../ai/gemini');
const { findMember, ownerGuild } = require('../utils/finders');
const { isOwnerId } = require('../utils/permissions');
const { fmtDur, nowSec, NO_MENTIONS } = require('../utils/helpers');
const { evidenceLines, timeoutsFor } = require('../moderation/incidents');
const { pendingRemovals, approveEntry, rejectEntry } = require('../moderation/approval');
const { deliverOwnerReport } = require('../reports/ownerReports');

const KNOWN = new Set(['report', 'warnings', 'userinfo', 'modlogs', 'approveban', 'approvekick', 'resetwarnings', 'status', 'pending', 'reject', 'ohelp']);

async function handleOwnerPrefix(message) {
  const text = (message.content || '').trim();
  if (!text.startsWith('!') || !isOwnerId(message.author.id)) return false;
  const parts = text.slice(1).split(/\s+/);
  const cmd = (parts[0] || '').toLowerCase();
  const args = parts.slice(1);
  if (!KNOWN.has(cmd)) return false;
  const g = ownerGuild(rt.client, message);
  const reply = (t) => message.reply({ content: String(t).slice(0, 1990), allowedMentions: NO_MENTIONS });
  if (!g) { await reply('Koi server nahi mila.'); return true; }
  const memberArg = () => (args.length ? findMember(g, args.join(' ')) : null);

  if (cmd === 'ohelp') {
    await reply('`!report` `!warnings [user]` `!userinfo <user>` `!modlogs [user]` `!pending` `!approveban [id]` `!approvekick [id]` `!reject <id>` `!resetwarnings <user>` `!status`');
  } else if (cmd === 'report') {
    const ok = await deliverOwnerReport(g, data.owner_upto || nowSec() - 86400, 'manual');
    await reply(ok ? '✅ Report DM me bhej di.' : '❌ DM fail (apne DMs khulay rakho).');
  } else if (cmd === 'status') {
    await reply(`✅ Online | uptime ${fmtDur(Date.now() / 1000 - rt.START)} | Gemini keys: ${cfg.GEMINI_KEYS.length} | model: ${aiState.lastOkModel || cfg.AI_MODELS[0]}\n`
      + `${statusLines().join('\n')}\n`
      + `Incidents saved: ${data.incidents.length} | pending BAN/KICK: ${pendingRemovals(g.id).length} | data file: \`${require('node:path').basename(cfg.DATA_FILE)}\`\n`
      + `Timeout rule: ${S('warns_before_timeout')} warning(s) ke baad ${S('timeout_minutes')} min | KICK request: ${S('kick_suggest_after')} timeouts | BAN request: ${S('ban_suggest_after')} timeouts`);
  } else if (cmd === 'warnings') {
    const m = await memberArg();
    if (args.length && !m) await reply('Member nahi mila (mention ya id do).');
    else if (m) {
      const w = data.warnings[m.id] || [];
      await reply(`**${m.displayName}** ki warnings: ${w.length}\n${w.slice(-10).map((x) => `<t:${x.t || 0}:d> ${x.reason || ''}`).join('\n')}`);
    } else {
      const topw = Object.entries(data.warnings).filter(([, w]) => w.length).map(([u, w]) => [u, w.length]).sort((a, b) => b[1] - a[1]).slice(0, 15);
      await reply(`**Top warnings:**\n${topw.map(([u, n]) => `<@${u}>: ${n}`).join('\n') || 'Koi warning nahi.'}`);
    }
  } else if (cmd === 'userinfo') {
    const m = await memberArg();
    if (!m) await reply('Use: `!userinfo @user`');
    else {
      const roles = [...m.roles.cache.values()].filter((r) => r.id !== g.id).slice(0, 5).map((r) => r.name).join(', ') || '-';
      await reply(`**${m.user.tag}** (\`${m.id}\`)\nJoin: <t:${Math.floor((m.joinedTimestamp || 0) / 1000)}:R> | Account: <t:${Math.floor(m.user.createdTimestamp / 1000)}:R>\n`
        + `Warnings: ${(data.warnings[m.id] || []).length} | Timeouts: ${timeoutsFor(g.id, m.id).length} | Roles: ${roles}\nSaboot:\n${evidenceLines(g.id, m.id)}`);
    }
  } else if (cmd === 'modlogs') {
    const m = await memberArg();
    const rows = data.incidents.filter((x) => x.g === g.id && (!m || x.u === m.id)).slice(-15);
    await reply(`**Mod logs:**\n${rows.map((x) => `<t:${x.t}:f> ${x.n || '?'} — ${x.k}/${x.a}: ${x.d.slice(0, 60)}`).join('\n') || 'Kuch nahi.'}`);
  } else if (cmd === 'resetwarnings') {
    const m = await memberArg();
    if (!m) await reply('Use: `!resetwarnings @user`');
    else {
      const n = (data.warnings[m.id] || []).length;
      delete data.warnings[m.id];
      save();
      await reply(`✅ ${m.displayName} ki ${n} warnings reset.`);
    }
  } else if (cmd === 'pending') {
    const rows = pendingRemovals(g.id);
    await reply(`**Pending BAN/KICK:**\n${rows.map((e) => `\`${e.plan_id}\` ${e.plan.summary.slice(0, 150)}`).join('\n') || 'Koi nahi.'}`);
  } else {
    const kind = { approveban: 'ban', approvekick: 'kick' }[cmd];
    const rows = pendingRemovals(g.id, kind);
    const pid = args[0] ? args[0].toUpperCase() : '';
    const entry = pid ? rows.find((e) => String(e.plan_id || '').toUpperCase() === pid) : (rows.length === 1 ? rows[0] : null);
    if (!entry) await reply(`Plan nahi mila / ek se zyada hain. \`!pending\` se id dekho phir \`!${cmd} <id>\` likho.`);
    else if (cmd === 'reject') {
      await rejectEntry(entry);
      await reply(`Plan \`${entry.plan_id}\` reject. Koi action nahi hua.`);
    } else {
      await reply(`Plan \`${entry.plan_id}\` approve, execute kar raha hoon.`);
      await approveEntry(g, message.channel, entry);
    }
  }
  return true;
}

module.exports = { handleOwnerPrefix };
