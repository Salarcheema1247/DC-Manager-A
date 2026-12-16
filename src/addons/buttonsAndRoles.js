'use strict';
/**
 * ADD-ON (auto-loaded from src/addons): role-button panels, reaction roles, button generator, panel editor, role for ALL members.
 * Everything is owner-only to CREATE; members only click. Buttons survive restarts (state is in the customId / database).
 *
 * Commands: /rolepanel /buttonpanel /reactionrole /roleall /editpanel
 */
const { SlashCommandBuilder, ChannelType, EmbedBuilder, ActionRowBuilder, ButtonBuilder, ButtonStyle, ModalBuilder, TextInputBuilder,
  TextInputStyle, MessageFlags } = require('discord.js');
const { data, save } = require('../database/database');
const { findRole } = require('../utils/finders');
const { roleProblem, massRole } = require('../management/massRole');
const { isOwnerId } = require('../utils/permissions');
const { NO_MENTIONS } = require('../utils/helpers');
const logger = require('../utils/logger');

const EPH = { flags: MessageFlags.Ephemeral };
const TEXT = [ChannelType.GuildText, ChannelType.GuildAnnouncement];
const ownerOnly = new Set(['rolepanel', 'buttonpanel', 'reactionrole', 'roleall', 'editpanel']);
const roleOpt = (o, n, req) => o.setName(n).setDescription('Role').setRequired(req);

const definitions = [
  new SlashCommandBuilder().setName('rolepanel').setDescription('Role buttons wala panel banao (click = role mile/hate)')
    .addChannelOption((o) => o.setName('channel').setDescription('Kahan bhejna hai').setRequired(true).addChannelTypes(...TEXT))
    .addStringOption((o) => o.setName('title').setDescription('Panel ka title').setRequired(true).setMaxLength(200))
    .addRoleOption((o) => roleOpt(o, 'role1', true)).addRoleOption((o) => roleOpt(o, 'role2', false))
    .addRoleOption((o) => roleOpt(o, 'role3', false)).addRoleOption((o) => roleOpt(o, 'role4', false))
    .addRoleOption((o) => roleOpt(o, 'role5', false))
    .addStringOption((o) => o.setName('description').setDescription('Panel ka text').setMaxLength(1500)),
  new SlashCommandBuilder().setName('buttonpanel').setDescription('Custom buttons wala message banao ya purane ko badlo')
    .addChannelOption((o) => o.setName('channel').setDescription('Channel').setRequired(true).addChannelTypes(...TEXT))
    .addStringOption((o) => o.setName('message_id').setDescription('Purana bot message badalna ho to uski ID')),
  new SlashCommandBuilder().setName('reactionrole').setDescription('Message par emoji reaction se role do')
    .addChannelOption((o) => o.setName('channel').setDescription('Message wala channel').setRequired(true).addChannelTypes(...TEXT))
    .addStringOption((o) => o.setName('message_id').setDescription('Message ID').setRequired(true))
    .addStringOption((o) => o.setName('emoji').setDescription('Emoji (jaise 🎮)').setRequired(true))
    .addRoleOption((o) => roleOpt(o, 'role', true))
    .addBooleanOption((o) => o.setName('remove').setDescription('Ye reaction role hatana hai?')),
  new SlashCommandBuilder().setName('roleall').setDescription('Server ke SAB members ko ek role do ya hatao')
    .addRoleOption((o) => roleOpt(o, 'role', true))
    .addStringOption((o) => o.setName('mode').setDescription('Do ya hatao').addChoices({ name: 'Do (add)', value: 'add' }, { name: 'Hatao (remove)', value: 'remove' }))
    .addBooleanOption((o) => o.setName('include_bots').setDescription('Bots ko bhi?')),
  new SlashCommandBuilder().setName('editpanel').setDescription("Bot ke bheje panel ka title/text/color badlo")
    .addChannelOption((o) => o.setName('channel').setDescription('Channel').setRequired(true).addChannelTypes(...TEXT))
    .addStringOption((o) => o.setName('message_id').setDescription('Message ID').setRequired(true))
    .addStringOption((o) => o.setName('title').setDescription('Naya title').setMaxLength(200))
    .addStringOption((o) => o.setName('description').setDescription('Naya text').setMaxLength(3500))
    .addStringOption((o) => o.setName('color').setDescription('Hex color jaise #ff0000').setMaxLength(7)),
];

// ------------------------------------------------------------------ helpers
const colorInt = (hex) => (/^#?[0-9a-fA-F]{6}$/.test(String(hex || '').trim()) ? parseInt(String(hex).trim().replace('#', ''), 16) : null);

async function fetchOwnMessage(i, channel, id) {
  const msg = await channel.messages.fetch(id).catch(() => null);
  if (!msg) { await i.reply({ content: 'Message nahi mila (channel aur ID check karo).', ...EPH }); return null; }
  if (msg.author.id !== i.client.user.id) { await i.reply({ content: 'Main sirf apne bheje hue messages badal sakta hoon.', ...EPH }); return null; }
  return msg;
}

/** Buttons text format, one per line:  Label | role | RoleName | 🎮(optional)   Label | link | https://..   Label | ticket   Label | reply | text */
function parseButtons(guild, text) {
  const rows = []; const errors = []; let cur = [];
  const lines = String(text || '').split('\n').map((l) => l.trim()).filter(Boolean).slice(0, 25);
  let replyN = 0;
  for (const line of lines) {
    const [label, type, value, emoji] = line.split('|').map((x) => x.trim());
    if (!label || !type) { errors.push(`galat line: ${line.slice(0, 40)}`); continue; }
    const b = new ButtonBuilder().setLabel(label.slice(0, 80));
    const kind = type.toLowerCase();
    if (kind === 'role') {
      const role = findRole(guild, value); const bad = role ? roleProblem(guild, role) : 'role nahi mila';
      if (bad) { errors.push(`${label}: ${bad}`); continue; }
      b.setCustomId(`rp:${role.id}`).setStyle(ButtonStyle.Primary);
      if (emoji) b.setEmoji(emoji);
    } else if (kind === 'link') {
      if (!/^https?:\/\//i.test(value || '')) { errors.push(`${label}: link http(s) se shuru ho`); continue; }
      b.setURL(value).setStyle(ButtonStyle.Link);
    } else if (kind === 'ticket') {
      b.setCustomId('lgm_ticket_open').setStyle(ButtonStyle.Success);
    } else if (kind === 'reply') {
      if (!value) { errors.push(`${label}: reply text likho`); continue; }
      replyN += 1;
      const id = `${Date.now().toString(36)}${replyN}`;
      data.button_replies[id] = value.slice(0, 1800);
      b.setCustomId(`bp:r:${id}`).setStyle(ButtonStyle.Secondary);
    } else { errors.push(`${label}: type role/link/ticket/reply me se ho`); continue; }
    cur.push(b);
    if (cur.length === 5) { rows.push(new ActionRowBuilder().addComponents(cur)); cur = []; }
  }
  if (cur.length) rows.push(new ActionRowBuilder().addComponents(cur));
  return { rows: rows.slice(0, 5), errors };
}

// ------------------------------------------------------------------ slash handlers
const handlers = {
  async rolepanel(i) {
    const ch = i.options.getChannel('channel', true);
    const roles = ['role1', 'role2', 'role3', 'role4', 'role5'].map((n) => i.options.getRole(n)).filter(Boolean);
    const probs = roles.map((r) => [r, roleProblem(i.guild, r)]).filter(([, p]) => p);
    if (probs.length) { await i.reply({ content: `Ye role nahi de sakta:\n${probs.map(([r, p]) => `• ${r.name}: ${p}`).join('\n')}`, ...EPH }); return; }
    const e = new EmbedBuilder().setTitle(i.options.getString('title', true)).setColor(0x5865F2)
      .setDescription(`${i.options.getString('description') || 'Neeche ke button dabao: role mil jayega, dobara dabao to hat jayega.'}\n\n${roles.map((r) => `• <@&${r.id}>`).join('\n')}`);
    const row = new ActionRowBuilder().addComponents(roles.map((r) => new ButtonBuilder().setCustomId(`rp:${r.id}`).setLabel(r.name.slice(0, 80)).setStyle(ButtonStyle.Primary)));
    await ch.send({ embeds: [e], components: [row], allowedMentions: NO_MENTIONS });
    await i.reply({ content: `✅ Role panel <#${ch.id}> me bhej diya.`, ...EPH });
  },
  async buttonpanel(i) {
    const ch = i.options.getChannel('channel', true);
    const mid = i.options.getString('message_id') || '0';
    const f = (id, label, style, ph, req) => new ActionRowBuilder().addComponents(new TextInputBuilder().setCustomId(id).setLabel(label).setStyle(style).setRequired(req).setPlaceholder(ph).setMaxLength(style === TextInputStyle.Short ? 200 : 2000));
    await i.showModal(new ModalBuilder().setCustomId(`bp:m:${ch.id}:${mid}`).setTitle('Button panel banao').addComponents(
      f('title', 'Title', TextInputStyle.Short, 'Server Roles', true),
      f('desc', 'Text', TextInputStyle.Paragraph, 'Neeche ke buttons use karo', false),
      f('btns', 'Buttons (har line ek button)', TextInputStyle.Paragraph, 'Gamer | role | Gamer | 🎮\nSupport | ticket\nWebsite | link | https://example.com\nRules | reply | Rules ye hain...', true),
      f('color', 'Color hex (optional)', TextInputStyle.Short, '#5865F2', false)));
  },
  async reactionrole(i) {
    const ch = i.options.getChannel('channel', true); const id = i.options.getString('message_id', true);
    const emoji = i.options.getString('emoji', true).trim(); const role = i.options.getRole('role', true);
    const msg = await ch.messages.fetch(id).catch(() => null);
    if (!msg) { await i.reply({ content: 'Message nahi mila.', ...EPH }); return; }
    const custom = emoji.match(/^<a?:\w+:(\d+)>$/);
    const key = custom ? custom[1] : emoji;
    if (i.options.getBoolean('remove')) {
      if (data.reaction_roles[id]) delete data.reaction_roles[id][key];
      save(); await i.reply({ content: 'Reaction role hata diya.', ...EPH }); return;
    }
    const bad = roleProblem(i.guild, role);
    if (bad) { await i.reply({ content: `Ye role nahi de sakta: ${bad}`, ...EPH }); return; }
    try { await msg.react(custom ? custom[1] : emoji); } catch { await i.reply({ content: 'Ye emoji use nahi ho saka (server ka ya normal emoji do).', ...EPH }); return; }
    (data.reaction_roles[id] = data.reaction_roles[id] || {})[key] = role.id;
    save();
    await i.reply({ content: `✅ Ab ${emoji} dabane par <@&${role.id}> milegi.`, ...EPH, allowedMentions: NO_MENTIONS });
  },
  async roleall(i) {
    const role = i.options.getRole('role', true); const mode = i.options.getString('mode') || 'add';
    const bad = roleProblem(i.guild, role);
    if (bad) { await i.reply({ content: `Nahi ho sakta: ${bad}`, ...EPH }); return; }
    await i.reply({ content: `⏳ ${mode === 'add' ? 'Dena' : 'Hatana'} shuru: <@&${role.id}> sab members ${mode === 'add' ? 'ko' : 'se'}. Bade server me time lagta hai (rate limit se bachne ke liye dheere chalta hai). Khatam hone par yahan batata hoon.`, ...EPH, allowedMentions: NO_MENTIONS });
    const channel = i.channel;
    try {
      const r = await massRole(i.guild, role, mode, Boolean(i.options.getBoolean('include_bots')));
      await channel.send({ content: `✅ Role <@&${role.id}> (${mode}): **${r.ok}** members, ${r.skipped} skip (pehle se tha/upar wale roles), ${r.failed} fail.`, allowedMentions: NO_MENTIONS });
    } catch (e) { await channel.send({ content: `❌ Role-all fail: ${e.message}`, allowedMentions: NO_MENTIONS }).catch(() => {}); }
  },
  async editpanel(i) {
    const msg = await fetchOwnMessage(i, i.options.getChannel('channel', true), i.options.getString('message_id', true));
    if (!msg) return;
    const base = msg.embeds[0] ? EmbedBuilder.from(msg.embeds[0]) : new EmbedBuilder();
    const t = i.options.getString('title'); const d = i.options.getString('description'); const c = colorInt(i.options.getString('color'));
    if (t) base.setTitle(t); if (d) base.setDescription(d); if (c !== null) base.setColor(c);
    await msg.edit({ embeds: [base], allowedMentions: NO_MENTIONS });
    await i.reply({ content: '✅ Panel update ho gaya.', ...EPH });
  },
};

// ------------------------------------------------------------------ component / modal handler
async function toggleRole(i) {
  const role = i.guild.roles.cache.get(i.customId.slice(3));
  const bad = roleProblem(i.guild, role);
  if (bad) { await i.reply({ content: `Ye role abhi nahi mil sakta: ${bad}`, ...EPH }); return; }
  const m = i.member;
  try {
    if (m.roles.cache.has(role.id)) { await m.roles.remove(role, 'Role button'); await i.reply({ content: `➖ **${role.name}** hata di.`, ...EPH }); }
    else { await m.roles.add(role, 'Role button'); await i.reply({ content: `➕ **${role.name}** mil gayi!`, ...EPH }); }
  } catch { await i.reply({ content: 'Role nahi de saka (bot ka role upar hona chahiye).', ...EPH }); }
}

async function handleInteraction(i) {
  if (i.isChatInputCommand() && ownerOnly.has(i.commandName)) {
    if (!i.guild) { await i.reply({ content: 'Sirf server me.', ...EPH }); return true; }
    if (!isOwnerId(i.user.id)) { await i.reply({ content: '🔒 Ye command sirf Owner ke liye hai.', ...EPH }); return true; }
    await handlers[i.commandName](i); return true;
  }
  const id = i.customId || '';
  if (i.isButton() && id.startsWith('rp:') && i.guild) { await toggleRole(i); return true; }
  if (i.isButton() && id.startsWith('bp:r:')) {
    await i.reply({ content: data.button_replies[id.slice(5)] || 'Ye button purana ho chuka hai.', ...EPH, allowedMentions: NO_MENTIONS }); return true;
  }
  if (i.isModalSubmit() && id.startsWith('bp:m:')) {
    if (!isOwnerId(i.user.id)) { await i.reply({ content: '🔒 Sirf Owner.', ...EPH }); return true; }
    const [, , channelId, messageId] = id.split(':');
    const ch = i.guild.channels.cache.get(channelId);
    const { rows, errors } = parseButtons(i.guild, i.fields.getTextInputValue('btns'));
    if (!rows.length) { await i.reply({ content: `Koi sahi button nahi bana:\n${errors.join('\n') || '-'}`, ...EPH }); return true; }
    const e = new EmbedBuilder().setTitle(i.fields.getTextInputValue('title')).setColor(colorInt(i.fields.getTextInputValue('color')) ?? 0x5865F2);
    const desc = i.fields.getTextInputValue('desc'); if (desc) e.setDescription(desc);
    const payload = { embeds: [e], components: rows, allowedMentions: NO_MENTIONS };
    try {
      if (messageId !== '0') { const old = await ch.messages.fetch(messageId); if (old.author.id !== i.client.user.id) throw new Error('mera message nahi'); await old.edit(payload); }
      else await ch.send(payload);
      save();
      await i.reply({ content: `✅ Panel ${messageId !== '0' ? 'update' : 'bhej'} diya.${errors.length ? `\n⚠️ Ye lines skip hui:\n${errors.join('\n')}` : ''}`, ...EPH });
    } catch (err) { logger.warn('buttonpanel:', err.message); await i.reply({ content: `❌ Nahi ho saka: ${err.message}`, ...EPH }); }
    return true;
  }
  return false;
}

// ------------------------------------------------------------------ reaction roles
async function onReaction(reaction, user, add) {
  if (user.bot) return;
  if (reaction.partial) reaction = await reaction.fetch().catch(() => null);
  if (!reaction || !reaction.message.guild) return;
  const map = data.reaction_roles[reaction.message.id];
  const roleId = map && map[reaction.emoji.id || reaction.emoji.name];
  if (!roleId) return;
  const guild = reaction.message.guild; const role = guild.roles.cache.get(roleId);
  if (roleProblem(guild, role)) return;
  const member = await guild.members.fetch(user.id).catch(() => null);
  if (!member) return;
  try { if (add) await member.roles.add(role, 'Reaction role'); else await member.roles.remove(role, 'Reaction role'); } catch { /* hierarchy */ }
}

module.exports = {
  definitions, handleInteraction,
  events: { messageReactionAdd: (r, u) => onReaction(r, u, true), messageReactionRemove: (r, u) => onReaction(r, u, false) },
};
