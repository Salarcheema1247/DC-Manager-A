'use strict';
const { ActionRowBuilder, ButtonBuilder, ButtonStyle, ChannelType, EmbedBuilder, PermissionFlagsBits, AttachmentBuilder, MessageFlags } = require('discord.js');
const cfg = require('../config/config');
const { data } = require('../database/database');
const { logSend } = require('../reports/alerts');
const { sleep, NO_MENTIONS } = require('../utils/helpers');
const logger = require('../utils/logger');

const EPH = { flags: MessageFlags.Ephemeral };

const closeRow = () => new ActionRowBuilder().addComponents(
  new ButtonBuilder().setCustomId('lgm_ticket_close').setLabel('Ticket band karo').setEmoji('🔒').setStyle(ButtonStyle.Danger));
const panelRow = () => new ActionRowBuilder().addComponents(
  new ButtonBuilder().setCustomId('lgm_ticket_open').setLabel('Ticket kholo').setEmoji('🎫').setStyle(ButtonStyle.Success));

function ticketPanelEmbed() {
  return new EmbedBuilder().setTitle('🎫 Madad chahiye?').setColor(0x2ECC71)
    .setDescription('Koi masla, complaint ya sawal hai? Neeche wala button dabao, ek private ticket khul jayega jahan sirf tum aur staff baat kar sakte ho.');
}

function ticketOwnerId(ch) {
  const t = ch.topic || '';
  if (t.startsWith('ticket:')) { const id = t.split(':')[1]; return /^\d+$/.test(id) ? id : null; }
  return null;
}

async function openTicket(i) {
  const g = i.guild;
  const existing = g.channels.cache.find((c) => c.type === ChannelType.GuildText && c.topic === `ticket:${i.user.id}`);
  if (existing) { await i.reply({ content: `Tumhara ticket pehle se khula hua hai: <#${existing.id}>`, ...EPH }); return; }
  await i.deferReply(EPH);
  const perms = [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages, PermissionFlagsBits.AttachFiles, PermissionFlagsBits.ReadMessageHistory];
  const overwrites = [
    { id: g.roles.everyone.id, deny: [PermissionFlagsBits.ViewChannel] },
    { id: i.user.id, allow: perms },
    { id: g.members.me.id, allow: [...perms, PermissionFlagsBits.ManageChannels] },
  ];
  const staff = data.staff_role ? g.roles.cache.get(data.staff_role) : null;
  if (staff) overwrites.push({ id: staff.id, allow: perms });
  const owner = g.members.cache.get(cfg.OWNER_ID);
  if (owner) overwrites.push({ id: owner.id, allow: perms });
  const cat = data.ticket_category ? g.channels.cache.get(data.ticket_category) : null;
  const slug = i.user.username.toLowerCase().replace(/[^a-z0-9]/g, '') || i.user.id;
  let ch;
  try {
    ch = await g.channels.create({ name: `ticket-${slug}`, type: ChannelType.GuildText, parent: cat ? cat.id : undefined, topic: `ticket:${i.user.id}`, permissionOverwrites: overwrites });
  } catch (e) {
    logger.warn('Ticket create fail:', e.message);
    await i.editReply('Yaar ticket nahi ban paya, bot ko Manage Channels ki permission chahiye 🙏');
    return;
  }
  await ch.send({ content: `Hi <@${i.user.id}>! ${staff ? `<@&${staff.id}>` : ''}\nApna masla yahan likh do, thori der me koi aa jayega. Kaam ho jaye to neeche wala button daba ke ticket band kar dena 🙂`,
    components: [closeRow()], allowedMentions: { users: [i.user.id], roles: staff ? [staff.id] : [] } });
  await i.editReply(`Ho gaya, tumhara ticket ye raha: <#${ch.id}>`);
  await logSend(g, { content: `🎫 <@${i.user.id}> ne ticket kholi: <#${ch.id}>` });
}

async function closeTicket(i) {
  const ch = i.channel;
  const isStaff = Boolean(data.staff_role) && i.member.roles.cache.has(data.staff_role);
  const allowed = i.user.id === ticketOwnerId(ch) || i.user.id === cfg.OWNER_ID || isStaff || i.member.permissions.has(PermissionFlagsBits.ManageChannels);
  if (!allowed) { await i.reply({ content: 'Ye ticket sirf kholne wala ya staff band kar sakta hai 🙂', ...EPH }); return; }
  await i.reply('Theek hai, 5 second me ticket band kar raha hoon. Shukriya! 👋');
  const msgs = [];
  let before;
  for (let page = 0; page < 5; page += 1) {
    const batch = await ch.messages.fetch({ limit: 100, ...(before ? { before } : {}) }).catch(() => null);
    if (!batch || !batch.size) break;
    msgs.push(...batch.values());
    before = batch.last().id;
  }
  msgs.sort((a, b) => a.createdTimestamp - b.createdTimestamp);
  const txt = msgs.map((m) => `[${new Date(m.createdTimestamp).toISOString().slice(0, 16).replace('T', ' ')}] ${m.author.tag}: ${m.content}`).join('\n') || '(khali)';
  await logSend(i.guild, { content: `🎫 \`${ch.name}\` band hua, ${i.user.tag} ne band kiya.`, files: [new AttachmentBuilder(Buffer.from(txt, 'utf8'), { name: `${ch.name}.txt` })], allowedMentions: NO_MENTIONS });
  await sleep(5000);
  try { await ch.delete('Ticket closed'); } catch (e) { logger.warn('Ticket delete fail:', e.message); }
}

module.exports = { openTicket, closeTicket, ticketPanelEmbed, panelRow };
