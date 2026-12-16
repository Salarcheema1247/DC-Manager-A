'use strict';
/** /jarvis ... owner controls (all subcommands are restricted to OWNER_ID by the interaction router). */
const { SlashCommandBuilder, ChannelType, EmbedBuilder, MessageFlags } = require('discord.js');
const cfg = require('../config/config');
const { data, save } = require('../database/database');
const { warnMember } = require('../moderation/warnings');
const { pendingForGuild } = require('../moderation/approval');
const { undoLast } = require('../management/executor');
const { scheduleAnnouncement, sendAnnouncement } = require('../features/announcements');
const { ticketPanelEmbed, panelRow } = require('../features/tickets');
const { buildDailyEmbed } = require('../reports/periodicReports');
const { askAI, aiAvailable, statusLines, state: aiState, AIError } = require('../ai/gemini');
const { clean, nowSec, NO_MENTIONS } = require('../utils/helpers');

const EPH = { flags: MessageFlags.Ephemeral };
const TEXT = [ChannelType.GuildText, ChannelType.GuildAnnouncement];

const chOpt = (o, desc = 'Channel') => o.setName('channel').setDescription(desc).setRequired(true).addChannelTypes(...TEXT);
const memberOpt = (o) => o.setName('member').setDescription('Member').setRequired(true);

const builder = new SlashCommandBuilder().setName('jarvis').setDescription('Owner manager controls')
  .addSubcommand((s) => s.setName('automod').setDescription('Auto moderation on/off').addBooleanOption((o) => o.setName('on').setDescription('ON ya OFF').setRequired(true)))
  .addSubcommand((s) => s.setName('setlog').setDescription('Log/report channel set karo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('setwelcome').setDescription('Welcome channel set karo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('chatchannel').setDescription('Channel jahan Lost_Gang Manager khud baat kare (toggle)').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('setrules').setDescription('Server rules update karo').addStringOption((o) => o.setName('rules').setDescription('Rules (\\n se nayi line)').setRequired(true).setMaxLength(1800)))
  .addSubcommand((s) => s.setName('autorole').setDescription('Naye members ko di jane wali role').addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true)))
  .addSubcommand((s) => s.setName('giverole').setDescription('Member ko role do').addUserOption(memberOpt).addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true)))
  .addSubcommand((s) => s.setName('tempvc').setDescription("'Join to create' voice channel set karo").addChannelOption((o) => o.setName('channel').setDescription('Voice channel').setRequired(true).addChannelTypes(ChannelType.GuildVoice)))
  .addSubcommand((s) => s.setName('warnings').setDescription('Member ki warnings dekho').addUserOption(memberOpt))
  .addSubcommand((s) => s.setName('warn').setDescription('Member ko warning do').addUserOption(memberOpt).addStringOption((o) => o.setName('reason').setDescription('Wajah').setRequired(true).setMaxLength(150)))
  .addSubcommand((s) => s.setName('clearwarns').setDescription('Member ki warnings saaf karo').addUserOption(memberOpt))
  .addSubcommand((s) => s.setName('memberinfo').setDescription('Member ka profile aur activity').addUserOption(memberOpt))
  .addSubcommand((s) => s.setName('report').setDescription('Abhi activity report lo'))
  .addSubcommand((s) => s.setName('setleave').setDescription('Leave message wala channel set karo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('setlevelup').setDescription('Level up message wala channel set karo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('levelrole').setDescription('Kisi level par role reward set karo')
    .addIntegerOption((o) => o.setName('level').setDescription('Level').setRequired(true).setMinValue(1).setMaxValue(1000))
    .addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true)))
  .addSubcommand((s) => s.setName('ticketpanel').setDescription('Ticket button wala panel channel me bhejo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('ticketcategory').setDescription('Tickets kis category me banen').addChannelOption((o) => o.setName('category').setDescription('Category').setRequired(true).addChannelTypes(ChannelType.GuildCategory)))
  .addSubcommand((s) => s.setName('staffrole').setDescription('Tickets dekhne wali staff role').addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true)))
  .addSubcommand((s) => s.setName('announcechannel').setDescription('Default announcement channel set karo').addChannelOption((o) => chOpt(o)))
  .addSubcommand((s) => s.setName('announce').setDescription('Announcement bhejo ya schedule karo')
    .addStringOption((o) => o.setName('message').setDescription('Paigham').setRequired(true).setMaxLength(3500))
    .addChannelOption((o) => o.setName('channel').setDescription('Channel').addChannelTypes(...TEXT))
    .addStringOption((o) => o.setName('ping').setDescription('Ping').addChoices({ name: 'Koi ping nahi', value: 'none' }, { name: '@everyone', value: 'everyone' }, { name: '@here', value: 'here' }))
    .addIntegerOption((o) => o.setName('after_minutes').setDescription('Itne minute baad bhejo').setMinValue(0).setMaxValue(10080)))
  .addSubcommand((s) => s.setName('announcements').setDescription('Scheduled announcements dekho ya (id de kar) cancel karo').addIntegerOption((o) => o.setName('cancel_id').setDescription('Cancel karne ki id')))
  .addSubcommand((s) => s.setName('pending').setDescription('Pending approvals dekho'))
  .addSubcommand((s) => s.setName('undo').setDescription('Pichla Jarvis action undo karo'))
  .addSubcommand((s) => s.setName('aitest').setDescription('Gemini AI keys aur models test karo')
    .addStringOption((o) => o.setName('provider').setDescription('Kis Gemini key ko test karna hai (khali = automatic failover)')
      .addChoices({ name: 'Automatic (key 1 -> 2)', value: 'auto' }, { name: 'Sirf Gemini key 1', value: 'gemini1' }, { name: 'Sirf Gemini key 2', value: 'gemini2' },
        { name: 'Sirf Gemini key 3', value: 'gemini3' }, { name: 'Sirf Gemini key 4', value: 'gemini4' })));

const reply = (i, content, extra = {}) => i.reply({ content, ...EPH, ...extra });
const setChannelKey = (key, label) => async (i) => {
  const ch = i.options.getChannel('channel', true);
  data[key] = ch.id; save();
  await reply(i, `${label}: <#${ch.id}>`);
};

const subs = {
  automod: async (i) => { const on = i.options.getBoolean('on', true); data.automod = on; save(); await reply(i, `🛡️ AutoMod ${on ? 'ON' : 'OFF'}`); },
  setlog: setChannelKey('log_channel', 'Log channel'),
  setwelcome: setChannelKey('welcome_channel', 'Welcome channel'),
  setleave: setChannelKey('leave_channel', 'Leave channel'),
  setlevelup: setChannelKey('levelup_channel', 'Level up channel'),
  announcechannel: setChannelKey('announce_channel', 'Announcement channel'),
  async chatchannel(i) {
    const ch = i.options.getChannel('channel', true);
    const L = data.chat_channels; const idx = L.indexOf(ch.id);
    let msg;
    if (idx >= 0) { L.splice(idx, 1); msg = `<#${ch.id}> se hata diya.`; }
    else { L.push(ch.id); msg = `Ab main <#${ch.id}> me zaroorat par khud participate karunga (har baar nahi, cooldown ke saath).`; }
    save(); await reply(i, msg);
  },
  async setrules(i) { data.rules = i.options.getString('rules', true).replace(/\\n/g, '\n'); save(); await reply(i, '📜 Rules update ho gaye.'); },
  async autorole(i) { const r = i.options.getRole('role', true); data.auto_role = r.id; save(); await reply(i, `Auto role: <@&${r.id}>`); },
  async giverole(i) {
    const member = i.options.getMember('member'); const role = i.options.getRole('role', true);
    if (!member) { await reply(i, 'Member server me nahi mila.'); return; }
    try { await member.roles.add(role.id, 'Owner via Lost_Gang Manager'); await reply(i, `✅ <@${member.id}> ko <@&${role.id}> mil gayi.`, { allowedMentions: NO_MENTIONS }); }
    catch { await reply(i, '❌ Permission nahi (meri role us role se upar honi chahiye).'); }
  },
  async tempvc(i) { const ch = i.options.getChannel('channel', true); data.temp_vc_trigger = ch.id; save(); await reply(i, `Temp VC trigger: <#${ch.id}>`); },
  async warnings(i) {
    const u = i.options.getUser('member', true);
    const w = data.warnings[u.id] || [];
    await reply(i, `**${u.tag}**\n${w.slice(-10).map((x) => `- <t:${x.t}:d> ${x.reason}`).join('\n') || 'Koi warning nahi.'}`);
  },
  async warn(i) {
    const member = i.options.getMember('member');
    if (!member) { await reply(i, 'Member server me nahi mila.'); return; }
    await reply(i, 'Warning de raha hoon.');
    await warnMember(member, null, i.channel, clean(i.options.getString('reason', true), 150) || 'Owner ke kehne par');
  },
  async clearwarns(i) { const u = i.options.getUser('member', true); delete data.warnings[u.id]; save(); await reply(i, '✅ Warnings clear.'); },
  async memberinfo(i) {
    const m = i.options.getMember('member');
    if (!m) { await reply(i, 'Member server me nahi mila.'); return; }
    const u = data.xp[m.id] || { xp: 0, level: 0 }; const afk = data.afk[m.id];
    const roles = [...m.roles.cache.values()].filter((r) => r.id !== i.guildId).slice(0, 15).map((r) => `<@&${r.id}>`).join(', ') || '-';
    const e = new EmbedBuilder().setTitle(m.user.tag).setColor(0x3498DB).setThumbnail(m.displayAvatarURL()).addFields(
      { name: 'Joined', value: m.joinedTimestamp ? `<t:${Math.floor(m.joinedTimestamp / 1000)}:R>` : '?', inline: true },
      { name: 'Account', value: `<t:${Math.floor(m.user.createdTimestamp / 1000)}:R>`, inline: true },
      { name: 'Level', value: `${u.level} (${u.xp} XP)`, inline: true },
      { name: 'Warnings', value: String((data.warnings[m.id] || []).length), inline: true },
      { name: 'AFK', value: afk ? afk.reason : 'Nahi', inline: true },
      { name: 'Roles', value: roles });
    await i.reply({ embeds: [e], ...EPH, allowedMentions: NO_MENTIONS });
  },
  async report(i) { await i.reply({ embeds: [buildDailyEmbed(i.guild)], ...EPH }); },
  async levelrole(i) {
    const lvl = i.options.getInteger('level', true); const r = i.options.getRole('role', true);
    data.level_roles[String(lvl)] = r.id; save();
    await reply(i, `Level ${lvl} par ab <@&${r.id}> milegi.`);
  },
  async ticketpanel(i) {
    const ch = i.options.getChannel('channel', true);
    await ch.send({ embeds: [ticketPanelEmbed()], components: [panelRow()] });
    await reply(i, 'Panel bhej diya ✅');
  },
  async ticketcategory(i) { const c = i.options.getChannel('category', true); data.ticket_category = c.id; save(); await reply(i, `Ab tickets **${c.name}** me banengi.`); },
  async staffrole(i) { const r = i.options.getRole('role', true); data.staff_role = r.id; save(); await reply(i, `Staff role: <@&${r.id}>`); },
  async announce(i) {
    const ch = i.options.getChannel('channel') || (data.announce_channel ? i.guild.channels.cache.get(data.announce_channel) : null);
    if (!ch) { await reply(i, 'Channel batao ya pehle `/jarvis announcechannel` set karo.'); return; }
    const text = i.options.getString('message', true).replace(/\\n/g, '\n').slice(0, 3500);
    const ping = i.options.getString('ping'); const pv = ping && ping !== 'none' ? ping : null;
    const after = i.options.getInteger('after_minutes') || 0;
    if (after > 0) {
      const sid = scheduleAnnouncement(i.guildId, ch.id, text, nowSec() + after * 60, pv);
      await reply(i, `⏰ Announcement #${sid} ${after} minute baad <#${ch.id}> me jayegi.`); return;
    }
    await sendAnnouncement(ch, text, pv);
    await reply(i, `✅ <#${ch.id}> me bhej di.`);
  },
  async announcements(i) {
    const cancel = i.options.getInteger('cancel_id');
    if (cancel !== null) {
      const before = data.scheduled_announcements.length;
      data.scheduled_announcements = data.scheduled_announcements.filter((a) => !(a.id === cancel && a.guild_id === i.guildId));
      save();
      await reply(i, data.scheduled_announcements.length < before ? 'Cancel kar di.' : 'Is id ki announcement nahi mili.'); return;
    }
    const L = data.scheduled_announcements.filter((a) => a.guild_id === i.guildId);
    await reply(i, L.map((a) => `\`#${a.id}\` <t:${a.at}:R> in <#${a.channel_id}>: ${a.text.slice(0, 50)}`).join('\n') || 'Koi scheduled announcement nahi.');
  },
  async pending(i) {
    const L = pendingForGuild(i.guildId).slice(0, 20);
    let txt = L.map((e) => `\`${e.plan_id || 'NO-ID'}\` **${e.status || 'pending'}** — <#${e.channel_id}> — ${(e.plan.summary || 'Plan').slice(0, 65)} (${e.plan.actions.length} actions)`
      + (['executing', 'interrupted'].includes(e.status) ? ` — current action: ${e.current_action} (${e.current_action_status})` : '')).join('\n') || 'Koi pending/interrupted approval nahi.';
    txt += '\n\nApprove: `haan PLAN-ID` ya `!approveban/!approvekick ID` | Reject: `cancel PLAN-ID` ya `!reject ID`. Executing/interrupted plans automatic retry nahi honge.';
    await reply(i, txt.slice(0, 1990));
  },
  async undo(i) { await reply(i, 'Undo chal raha hai...'); await undoLast(i.channel); },
  async aitest(i) {
    await i.deferReply(EPH);
    if (!aiAvailable()) { await i.editReply('❌ Koi AI key nahi mili. FadeHost environment variables me `GEMINI_API_KEY_1` (aur `GEMINI_API_KEY_2`) daalo.'); return; }
    const p = i.options.getString('provider'); const only = p && p !== 'auto' ? p : null;
    const info = `Models: \`${cfg.AI_MODELS.join(', ')}\` | limit: \`${cfg.GEMINI_RPM}/min\` har key\n${statusLines().join('\n')}\nStartup check: \`${aiState.modelCheck}\``;
    try {
      await askAI("Sirf 'ok' likho.", [{ role: 'user', content: 'test' }], { maxTokens: 20, only });
      await i.editReply(`✅ AI chal raha hai (jawab dene wala: \`${aiState.lastOkModel}\`).\n${info}`.slice(0, 1990));
    } catch (e) {
      if (!(e instanceof AIError)) throw e;
      await i.editReply(`❌ AI jawab nahi de raha.\nWajah: \`${e.detail || aiState.lastError || 'pata nahi'}\`\n${info}`.slice(0, 1990));
    }
  },
};

module.exports = { definition: builder, subs };
