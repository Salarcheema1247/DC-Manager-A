'use strict';
/**
 * Owner approval system.
 *
 * - The bot NEVER bans or kicks on its own. It only REQUESTS approval (DM to the owner with user info,
 *   violation history, evidence, timestamps and the reason) and executes only after the owner explicitly
 *   approves (button, `haan PLAN-ID`, or `!approveban` / `!approvekick`).
 * - Only OWNER_ID can approve/reject. This is checked in code on every path.
 * - Pending entries survive restarts. An action that was running during a crash is marked "interrupted"
 *   and is never replayed automatically.
 */
const crypto = require('node:crypto');
const { ActionRowBuilder, ButtonBuilder, ButtonStyle, EmbedBuilder, MessageFlags } = require('discord.js');
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data, save, S } = require('../database/database');
const { planMessage } = require('../management/plans');
const { executePlan } = require('../management/executor');
const { timeoutsFor, activeWarnings, evidenceLines } = require('./incidents');
const { protectionReason } = require('../utils/permissions');
const { logSend } = require('../reports/alerts');
const { clean, nowSec, NO_MENTIONS, mentionsOnly } = require('../utils/helpers');
const logger = require('../utils/logger');

const isOwner = (id) => String(id) === cfg.OWNER_ID;
const newPlanId = () => crypto.randomBytes(4).toString('hex').toUpperCase();

function approvalRow() {
  return new ActionRowBuilder().addComponents(
    new ButtonBuilder().setCustomId('jv_approve').setLabel('Approve').setEmoji('✅').setStyle(ButtonStyle.Success),
    new ButtonBuilder().setCustomId('jv_reject').setLabel('Reject').setEmoji('✖️').setStyle(ButtonStyle.Danger),
  );
}

const pendingForGuild = (guildId) => Object.values(data.pending_approvals).filter((e) => e.guild_id === guildId);
function findPendingById(guildId, planId) {
  const want = String(planId || '').trim().toUpperCase();
  return pendingForGuild(guildId).find((e) => String(e.plan_id || '').toUpperCase() === want) || null;
}

/** Pending BAN/KICK entries (kind: 'ban' | 'kick' | undefined = both). */
function pendingRemovals(guildId, kind) {
  const want = { ban: ['ban_member'], kick: ['kick_member'] }[kind] || ['ban_member', 'kick_member'];
  return pendingForGuild(guildId).filter((e) => (e.status || 'pending') === 'pending'
    && ((e.plan || {}).actions || []).some((a) => want.includes(a.action)));
}

async function entryChannel(entry) {
  return rt.client.channels.cache.get(entry.channel_id) || rt.client.channels.fetch(entry.channel_id).catch(() => null);
}

async function finishApprovalMessage(entry, text) {
  try {
    const ch = await entryChannel(entry);
    if (!ch) return;
    const msg = await ch.messages.fetch(entry.message_id);
    await msg.edit({ content: `${msg.content || ''}\n\n${text}`.trim().slice(0, 2000), components: [], allowedMentions: NO_MENTIONS });
  } catch (e) { logger.debug('finishApprovalMessage:', e.message); }
}

async function approveEntry(guild, channel, entry) {
  if ((entry.status || 'pending') !== 'pending') {
    await channel.send('Ye plan pending nahi hai. Agar bot restart hua tha to `!pending` mein status dekho; uncertain action automatic repeat nahi hoga.');
    return;
  }
  entry.status = 'executing'; // set synchronously: a second click cannot start the same plan again
  entry.execution_started = nowSec();
  entry.current_action = null;
  entry.current_action_status = 'starting';
  if (!save()) { // durable state BEFORE the first Discord change
    entry.status = 'pending';
    await channel.send('❌ Data file save nahi hui. Safety ke liye koi action execute nahi kiya; storage fix karke dobara try karo.');
    return;
  }
  await finishApprovalMessage(entry, '⏳ Owner approval mil gayi. Execution shuru...');
  try {
    await executePlan(guild, channel, entry.plan, entry);
    entry.status = 'completed';
    entry.completed_at = nowSec();
    delete data.pending_approvals[String(entry.message_id)];
    save();
    await finishApprovalMessage(entry, '✅ Plan execution complete. Details channel mein di gayi hain.');
  } catch (e) {
    entry.status = 'interrupted';
    entry.interrupted_at = nowSec();
    entry.interrupt_reason = e.name;
    save();
    await finishApprovalMessage(entry, '⚠️ Execution interrupt ho gayi. Safety ke liye automatic retry band hai; `!pending` mein status check karo.');
    throw e;
  }
}

async function rejectEntry(entry, text = '✖️ Owner ne reject kar diya.') {
  entry.status = 'rejected';
  entry.rejected_at = nowSec();
  delete data.pending_approvals[String(entry.message_id)];
  save();
  await finishApprovalMessage(entry, text);
}

/** Button handler for jv_approve / jv_reject. */
async function handleApprovalButton(i) {
  const approve = i.customId === 'jv_approve';
  const eph = { flags: MessageFlags.Ephemeral };
  if (!isOwner(i.user.id)) {
    await i.reply({ content: `${approve ? 'Approval' : 'Reject'} sirf Owner de sakta hai.`, ...eph });
    return;
  }
  const entry = data.pending_approvals[String(i.message.id)];
  if (!entry || (i.guildId && entry.guild_id !== i.guildId)) {
    await i.reply({ content: 'Ye plan expire ho chuka ya pehle hi handle ho gaya.', ...eph });
    return;
  }
  if ((entry.status || 'pending') !== 'pending') {
    await i.reply({ content: `Ye plan pending nahi. Status: \`${entry.status}\``, ...eph });
    return;
  }
  if (!approve) {
    await rejectEntry(entry);
    await i.reply({ content: 'Plan cancel, kuch change nahi kiya.', ...eph });
    return;
  }
  await i.reply({ content: `Plan \`${entry.plan_id || 'unknown'}\` approve kar diya. Execution shuru.`, ...eph });
  const guild = rt.client.guilds.cache.get(entry.guild_id);
  if (!guild) { await i.followup({ content: 'Bot us server me nahi mila, plan execute nahi hua.', ...eph }); return; }
  const channel = i.channel || await entryChannel(entry);
  await approveEntry(guild, channel, entry);
}

/** AI-proposed plan that needs approval: post with Approve/Reject buttons in the channel. */
async function postPlan(message, plan) {
  plan = { ...plan, plan_id: newPlanId() };
  const text = planMessage(plan, false);
  const fromOwner = isOwner(message.author.id);
  const msg = await message.reply({
    content: (fromOwner ? '' : `<@${cfg.OWNER_ID}> `) + text,
    components: [approvalRow()],
    allowedMentions: fromOwner ? NO_MENTIONS : mentionsOnly(cfg.OWNER_ID),
  });
  data.pending_approvals[String(msg.id)] = {
    guild_id: message.guild.id, channel_id: message.channel.id, message_id: msg.id, requester_id: message.author.id,
    plan, plan_id: plan.plan_id, status: 'pending', created: nowSec(), completed_actions: [],
  };
  save();
}

// ------------------------------------------------------------------ BAN / KICK requests
function buildRemovalEmbed(guild, member, kind, count, need, reason, planId) {
  const warnsAll = (data.warnings[member.id] || []);
  const touts = timeoutsFor(guild.id, member.id).slice(-5);
  const joined = member.joinedTimestamp ? `<t:${Math.floor(member.joinedTimestamp / 1000)}:R>` : '?';
  const roles = [...member.roles.cache.values()].filter((r) => r.id !== guild.id).slice(0, 6).map((r) => r.name).join(', ') || '-';
  const warnLines = warnsAll.slice(-5).map((w) => `<t:${w.t}:f> ${String(w.reason || '').slice(0, 60)}`).join('\n') || '-';
  const toLines = touts.map((t) => `<t:${t.t}:f> ${t.m || '?'} min — ${String(t.r || '').slice(0, 50)}`).join('\n') || '-';
  const label = kind === 'ban' ? 'BAN' : 'KICK';
  return new EmbedBuilder()
    .setTitle(`${kind === 'ban' ? '🔨' : '👢'} ${label} approval chahiye`)
    .setColor(kind === 'ban' ? 0xE74C3C : 0xE67E22)
    .setDescription(`**${member.user.tag}** (<@${member.id}>, \`${member.id}\`) ko **${label}** karne ki sifarish.\nBot khud kabhi ban/kick nahi karta — sirf aapke approve karne par.`)
    .addFields(
      { name: '👤 User info', value: `Server: ${guild.name}\nJoined: ${joined} | Account: <t:${Math.floor(member.user.createdTimestamp / 1000)}:R>\nRoles: ${roles}`.slice(0, 1000) },
      { name: '📜 Violation history', value: `Warnings: **${warnsAll.length}** (active: ${activeWarnings(member.id).length}) | Timeouts: **${count}**\n${warnLines}`.slice(0, 1000) },
      { name: '⏱️ Timeouts', value: toLines.slice(0, 1000) },
      { name: '🧾 Evidence (latest incidents)', value: evidenceLines(guild.id, member.id, 6).slice(0, 1000) },
      { name: '❓ Reason for recommendation', value: `${count} timeout(s) ho chuke (threshold: ${need}). Aakhri wajah: ${clean(reason, 150)}`.slice(0, 1000) },
      { name: '✅ Kaise jawab dein', value: `Neeche ke buttons, ya \`!approve${kind} ${planId}\` / \`!reject ${planId}\`.`.slice(0, 500) },
    )
    .setFooter({ text: `Plan ID: ${planId} • ${Math.round(cfg.C.REMOVAL_APPROVAL_TTL / 86400)} din tak valid` })
    .setTimestamp(new Date());
}

/**
 * Called after an automatic timeout. After `kick_suggest_after` timeouts (default 2) -> KICK request,
 * after `ban_suggest_after` (default 3) -> BAN request. Never executes anything itself.
 */
async function maybeSuggestRemoval(guild, member, reason) {
  const banNeed = S('ban_suggest_after'); const kickNeed = S('kick_suggest_after');
  const count = timeoutsFor(guild.id, member.id).length;
  let kind; let need;
  if (banNeed && count >= banNeed) { kind = 'ban'; need = banNeed; }
  else if (kickNeed && count >= kickNeed) { kind = 'kick'; need = kickNeed; }
  else return null;

  const prot = protectionReason(member);
  if (prot) { logger.info(`${kind} request skipped for ${member.id}: ${prot}`); return null; }

  const key = `${kind}:${member.id}`;
  if (nowSec() - (rt.suggested.get(key) || 0) < cfg.C.SUGGEST_COOLDOWN) return null;
  const dup = pendingRemovals(guild.id, kind).some((e) => e.plan.actions.some((a) => a.target === member.id));
  if (dup) return null;
  rt.suggested.set(key, nowSec());

  // A BAN request supersedes a still-pending KICK request for the same member.
  if (kind === 'ban') {
    for (const e of pendingRemovals(guild.id, 'kick')) {
      if (e.plan.actions.some((a) => a.target === member.id)) await rejectEntry(e, '↪️ BAN request ne ise replace kar diya.');
    }
  }

  const planId = newPlanId();
  const plan = {
    summary: `[${guild.name}] ${member.user.tag} ko ${kind.toUpperCase()} karna? (${count} dafa timeout, wajah: ${clean(reason, 100)})`.slice(0, 400),
    actions: [{ action: `${kind}_member`, target: member.id, reason: clean(`${reason} (repeat offender, ${count} timeouts)`, 150) }],
    danger: true, large: false, plan_id: planId,
  };
  const embed = buildRemovalEmbed(guild, member, kind, count, need, reason, planId);
  const payload = { content: `⚠️ **Owner approval chahiye** — Plan ID \`${planId}\``, embeds: [embed], components: [approvalRow()], allowedMentions: NO_MENTIONS };

  let msg = null;
  try {
    const owner = await rt.client.users.fetch(cfg.OWNER_ID);
    msg = await owner.send(payload);
  } catch (e) {
    logger.warn(`Ban/kick request DM fail (${e.message}); log channel try kar raha hoon.`);
    msg = await logSend(guild, { ...payload, content: `<@${cfg.OWNER_ID}> ${payload.content}`, allowedMentions: mentionsOnly(cfg.OWNER_ID) });
  }
  if (!msg) { rt.suggested.delete(key); logger.error('Ban/kick request kahin deliver nahi ho saki.'); return null; }
  data.pending_approvals[String(msg.id)] = {
    guild_id: guild.id, channel_id: msg.channelId || msg.channel.id, message_id: msg.id, requester_id: cfg.OWNER_ID,
    plan, plan_id: planId, status: 'pending', created: nowSec(), completed_actions: [],
    recommendation: kind, target_id: member.id, ttl: cfg.C.REMOVAL_APPROVAL_TTL,
  };
  save();
  return { kind, planId };
}

/** Mark plans that were running when the process died as interrupted (never replayed automatically). */
function recoverInterrupted() {
  if (rt.approvalRecoveryDone) return;
  let recovered = false;
  for (const e of Object.values(data.pending_approvals)) {
    if (e.status === 'executing') {
      e.status = 'interrupted'; e.interrupted_at = nowSec(); e.interrupt_reason = 'process_restart_during_execution';
      recovered = true;
    }
  }
  if (recovered) { save(); logger.warn('In-flight approval(s) interrupted mark ki gayi; safety ke liye auto-retry nahi hoga.'); }
  rt.approvalRecoveryDone = true;
}

async function expireOldApprovals() {
  const now = nowSec();
  for (const [id, e] of Object.entries(data.pending_approvals)) {
    const ttl = e.ttl || cfg.C.APPROVAL_TTL;
    if ((e.status || 'pending') === 'pending' && now - (e.created || now) > ttl) {
      delete data.pending_approvals[id];
      save();
      await finishApprovalMessage(e, `⌛ Ye plan expire ho gaya (${Math.round(ttl / 3600)} ghante).`);
    }
  }
}

module.exports = {
  approvalRow, pendingForGuild, findPendingById, pendingRemovals, finishApprovalMessage, approveEntry, rejectEntry,
  handleApprovalButton, postPlan, maybeSuggestRemoval, recoverInterrupted, expireOldApprovals, newPlanId,
};
