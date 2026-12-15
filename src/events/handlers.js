'use strict';
/** Discord event handlers (join/leave/voice/presence/edit/ready). Registered exactly once from events/index.js. */
const { EmbedBuilder, ActivityType, ChannelType, PermissionFlagsBits } = require('discord.js');
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data, S, save, runMigrations } = require('../database/database');
const { bumpHourly, logIncident } = require('../moderation/incidents');
const { automod } = require('../moderation/automod');
const { reportOwner, logSend } = require('../reports/alerts');
const { ownerActivity } = require('../reports/ownerReports');
const { recoverInterrupted } = require('../moderation/approval');
const { startSchedulers } = require('../features/maintenance');
const { checkModelOnce } = require('../ai/gemini');
const commands = require('../commands');
const { WELCOME_LINES, LEAVE_LINES, fill } = require('../utils/lines');
const { pick, ordinal, spawn, mentionsOnly, NO_MENTIONS } = require('../utils/helpers');
const { applyTimeout } = require('../moderation/timeout');
const logger = require('../utils/logger');

async function onReady(client) {
  recoverInterrupted();
  runMigrations();
  try { await client.application.commands.set(commands.definitions()); logger.info('Slash commands sync ho gaye.'); } catch (e) { logger.error('Slash command sync fail:', e); }
  client.user.setPresence({ activities: [{ name: 'server 24/7 👀', type: ActivityType.Watching }], status: 'online' });
  logger.info(`Discord bot online as ${client.user.tag}`);
  logger.info(`Gemini keys: ${cfg.GEMINI_KEYS.length} | model: ${cfg.AI_MODELS[0]}${cfg.AI_MODELS.length > 1 ? ` (fallback: ${cfg.AI_MODELS.slice(1).join(', ')})` : ''}`);
  logger.info(cfg.GEMINI_KEYS.length ? 'AI status: Ready' : 'WARNING: Koi Gemini key set nahi! AI status: Disabled');
  for (const g of client.guilds.cache.values()) {
    try { await g.members.fetch(); } catch (e) { logger.warn(`Members fetch fail (${g.name}): ${e.message}`); }
  }
  startSchedulers();
  if (!rt.startupChecked) { rt.startupChecked = true; spawn(checkModelOnce, 'model check'); }
}

async function onMemberAdd(member) {
  const g = member.guild;
  data.stats.joins += 1;
  bumpHourly('j');
  const now = Date.now() / 1000;
  const hist = rt.joinHist.get(g.id) || [];
  hist.push(now);
  while (hist.length > cfg.C.RAID_JOINS) hist.shift();
  rt.joinHist.set(g.id, hist);
  const young = Date.now() - member.user.createdTimestamp < cfg.C.NEW_ACCOUNT_DAYS * 86400000;
  const raidUntil = rt.raidUntil.get(g.id) || 0;

  if (hist.length === cfg.C.RAID_JOINS && now - hist[0] < cfg.C.RAID_SECONDS && now > raidUntil) {
    rt.raidUntil.set(g.id, now + cfg.C.RAID_MODE_SECONDS);
    await reportOwner(g, 'RAID alert', member, null, `${cfg.C.RAID_JOINS} members ${cfg.C.RAID_SECONDS}s me join hue. Raid mode 10 min ON.`, 'Naye joiners ko timeout de raha hoon', { force: true });
    logIncident(g, 'raid', member, null, 'raid-mode', 'mass join');
  }
  if (now < (rt.raidUntil.get(g.id) || 0)) {
    await applyTimeout(member, 10, 'Lost_Gang Manager raid mode'); // protections apply (never admins/owner)
    return;
  }
  if (young) await logSend(g, { content: `👀 Suspicious: <@${member.id}> ka account ${cfg.C.NEW_ACCOUNT_DAYS} din se chhota hai.` });
  if (data.auto_role) {
    const role = g.roles.cache.get(data.auto_role);
    if (role) { try { await member.roles.add(role, 'Lost_Gang Manager auto role'); } catch { /* hierarchy/permission */ } }
  }
  const ch = (data.welcome_channel && g.channels.cache.get(data.welcome_channel)) || g.systemChannel;
  if (ch && ch.isTextBased()) {
    const e = new EmbedBuilder().setTitle(`🎉 Welcome ${member.displayName}!`).setColor(0x2ECC71).setThumbnail(member.displayAvatarURL())
      .setDescription(fill(pick(WELCOME_LINES), { s: g.name, b: `<@${rt.client.user.id}>` })).setFooter({ text: `Tum ${ordinal(g.memberCount)} member ho` });
    try { await ch.send({ content: `<@${member.id}>`, embeds: [e], allowedMentions: mentionsOnly(member.id) }); } catch { /* ignore */ }
  }
}

async function onMemberRemove(member) {
  if (member.user && member.user.bot) return;
  const g = member.guild;
  data.stats.leaves = (data.stats.leaves || 0) + 1;
  bumpHourly('l');
  delete data.afk[member.id];
  const cid = data.leave_channel || data.welcome_channel;
  const ch = (cid && g.channels.cache.get(cid)) || g.systemChannel;
  if (!ch || !ch.isTextBased()) return;
  const name = member.displayName || (member.user && member.user.username) || 'member';
  const e = new EmbedBuilder().setTitle('👋 Ek member chala gaya').setColor(0xE74C3C)
    .setDescription(fill(pick(LEAVE_LINES), { n: name })).setFooter({ text: `Ab server me ${g.memberCount} members hain` });
  if (member.user) e.setThumbnail(member.displayAvatarURL());
  try { await ch.send({ embeds: [e], allowedMentions: NO_MENTIONS }); } catch { /* ignore */ }
}

async function onVoiceState(before, after) {
  const trig = data.temp_vc_trigger;
  const member = after.member || before.member;
  const g = (after.guild || before.guild);
  try {
    if (trig && after.channel && after.channel.id === trig && member && !member.user.bot) {
      if (g.members.me.permissions.has(PermissionFlagsBits.ManageChannels)) {
        const vc = await g.channels.create({ name: `🎧 ${member.displayName}'s room`.slice(0, 100), type: ChannelType.GuildVoice, parent: after.channel.parentId || undefined });
        data.temp_vcs.push(vc.id); save();
        try { await member.voice.setChannel(vc); } catch { /* member left meanwhile */ }
      }
    }
    if (before.channel && data.temp_vcs.includes(before.channel.id) && before.channel.members.size === 0) {
      try { await before.channel.delete('Lost_Gang Manager temp room empty'); } catch { /* already gone */ }
      data.temp_vcs = data.temp_vcs.filter((x) => x !== before.channel.id);
      save();
    }
  } catch (e) { logger.warn('Temp VC error:', e.message); }
}

async function onPresence(before, after) {
  if (!after || after.userId !== cfg.OWNER_ID || !after.guild) return;
  const wasOffline = !before || before.status === 'offline';
  if (wasOffline && after.status !== 'offline') spawn(() => ownerActivity(after.guild, true), 'owner presence');
}

async function onMessageUpdate(before, after) {
  try {
    if (after.partial) after = await after.fetch();
    if (!after.author || after.author.bot || !after.guild || !data.automod) return;
    if (!before.partial && before.content === after.content) return;
    const key = `${after.id}:${after.editedTimestamp || 0}`;
    if (rt.seenEdits.has(key)) return;
    rt.seenEdits.add(key);
    await automod(after, true); // edited messages are moderated too
  } catch (e) { logger.debug('messageUpdate:', e.message); }
}

module.exports = { onReady, onMemberAdd, onMemberRemove, onVoiceState, onPresence, onMessageUpdate };
