'use strict';
const { SlashCommandBuilder, EmbedBuilder, MessageFlags, time: fmtTimestamp, TimestampStyles } = require('discord.js');
const rt = require('../core/runtime');
const { data } = require('../database/database');
const { converse } = require('../ai/conversation');
const { memKey, memClear } = require('../ai/memory');
const { AIError, state: aiState } = require('../ai/gemini');
const { setAfk } = require('../features/afk');
const { xpNeeded, totalXp } = require('../features/xp');
const { reportOwner } = require('../reports/alerts');
const { NO_MENTIONS, fmtDur } = require('../utils/helpers');

const EPH = { flags: MessageFlags.Ephemeral };

const definitions = [
  new SlashCommandBuilder().setName('ask').setDescription('Lost_Gang Manager se baat karo')
    .addStringOption((o) => o.setName('sawal').setDescription('Apna sawal').setRequired(true).setMaxLength(1500)),
  new SlashCommandBuilder().setName('afk').setDescription('Khud ko AFK mark karo')
    .addStringOption((o) => o.setName('reason').setDescription('Wajah').setMaxLength(100)),
  new SlashCommandBuilder().setName('status').setDescription('System status'),
  new SlashCommandBuilder().setName('help').setDescription('Commands list'),
  new SlashCommandBuilder().setName('server').setDescription('Server information'),
  new SlashCommandBuilder().setName('clear').setDescription('Chat memory clear'),
  new SlashCommandBuilder().setName('rules').setDescription('Server rules'),
  new SlashCommandBuilder().setName('feedback').setDescription('Complaint ya suggestion Owner ko bhejo')
    .addStringOption((o) => o.setName('kind').setDescription('Kis qisam ka').setRequired(true)
      .addChoices({ name: 'Complaint', value: 'Complaint' }, { name: 'Suggestion', value: 'Suggestion' }))
    .addStringOption((o) => o.setName('message').setDescription('Aapka paigham').setRequired(true).setMaxLength(900)),
  new SlashCommandBuilder().setName('poll').setDescription('Poll banao (options comma se alag)')
    .addStringOption((o) => o.setName('sawal').setDescription('Poll ka sawal').setRequired(true).setMaxLength(200))
    .addStringOption((o) => o.setName('options').setDescription('Options comma se alag').setRequired(true).setMaxLength(800)),
  new SlashCommandBuilder().setName('rank').setDescription('Apna ya kisi ka level dekho')
    .addUserOption((o) => o.setName('member').setDescription('Kiska level')),
  new SlashCommandBuilder().setName('leaderboard').setDescription('Server ke top members'),
];

const handlers = {
  async ask(i) {
    await i.deferReply();
    try {
      const out = await converse(i.member || i.user, i.guild, i.options.getString('sawal', true));
      await i.editReply({ content: out, allowedMentions: NO_MENTIONS });
    } catch (e) {
      if (e instanceof AIError) await i.editReply(e.userMsg); else throw e;
    }
  },
  async afk(i) {
    const r = setAfk(i.user.id, i.options.getString('reason') || '');
    await i.reply({ content: `Theek hai, AFK set: ${r}. Wapas aake kuch likh dena.`, ...EPH });
  },
  async status(i) {
    const s = data.stats;
    const e = new EmbedBuilder().setTitle('🤖 Lost_Gang Manager Status').setColor(0x2ECC71).addFields(
      { name: 'Uptime', value: fmtDur(Date.now() / 1000 - rt.START), inline: true },
      { name: 'Ping', value: `${Math.round(rt.client.ws.ping)} ms`, inline: true },
      { name: 'AutoMod', value: data.automod ? 'ON ✅' : 'OFF ❌', inline: true },
      { name: 'Raid mode', value: (rt.raidUntil.get(i.guildId) || 0) > Date.now() / 1000 ? 'ON 🚨' : 'OFF', inline: true },
      { name: 'AI', value: `${aiState.lastOkModel || 'abhi use nahi hua'}${aiState.lastError ? ' ⚠️' : ' ✅'}`, inline: true },
      { name: 'Aaj ke stats', value: `Msgs ${s.messages} | Warns ${s.warns} | Timeouts ${s.timeouts}` },
    );
    await i.reply({ embeds: [e] });
  },
  async help(i) {
    await i.reply({
      content: '**🤖 Lost_Gang Manager (Jarvis) Commands**\n`/ask` - Jarvis se baat\n`/status` - System status\n`/server` - Server info\n'
        + '`/rules` - Rules\n`/poll` - Poll banao\n`/afk` - AFK mark karo\n`/feedback` - Complaint/suggestion Owner tak\n'
        + '`/rank` - Apna level\n`/leaderboard` - Top members\n`/clear` - Meri chat memory clear\n`/jarvis` - Manager controls (Owner)\n'
        + '`/panel` - Control panel: reports, saza, recipients (Owner)\nOwner DM/server me: `!ohelp`\n'
        + 'Mujhse normal baat bhi kar sakte ho: mera naam (Jarvis) likho, mention karo ya mere message ka reply do. '
        + 'Owner/admin natural language me server setup bhi bol sakte hain, Owner approve karega.',
      ...EPH,
    });
  },
  async server(i) {
    const g = i.guild;
    const e = new EmbedBuilder().setTitle(g.name).setColor(0x3498DB).addFields(
      { name: 'Members', value: String(g.memberCount), inline: true }, { name: 'Channels', value: String(g.channels.cache.size), inline: true },
      { name: 'Roles', value: String(g.roles.cache.size), inline: true }, { name: 'Owner', value: `<@${g.ownerId}>`, inline: true },
      { name: 'Created', value: fmtTimestamp(Math.floor(g.createdTimestamp / 1000), TimestampStyles.LongDate), inline: true },
    );
    if (g.iconURL()) e.setThumbnail(g.iconURL());
    await i.reply({ embeds: [e] });
  },
  async clear(i) {
    memClear(memKey(i.guildId, i.user.id));
    await i.reply({ content: '🧹 Teri chat memory clear ho gayi.', ...EPH });
  },
  async rules(i) { await i.reply(`📜 **Rules**\n${data.rules}`); },
  async feedback(i) {
    const kind = i.options.getString('kind', true);
    await reportOwner(i.guild, kind, i.member, i.channel, i.options.getString('message', true), 'Owner ko forward kiya', { color: 0x3498DB, force: true });
    await i.reply({ content: '✅ Owner tak pohanch gaya. Shukriya!', ...EPH });
  },
  async poll(i) {
    const opts = i.options.getString('options', true).split(',').map((o) => o.trim()).filter(Boolean).slice(0, 10);
    if (opts.length < 2) { await i.reply({ content: 'Kam az kam 2 options do.', ...EPH }); return; }
    const emojis = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟'];
    const e = new EmbedBuilder().setTitle(`📊 ${i.options.getString('sawal', true)}`).setColor(0x9B59B6)
      .setDescription(opts.map((o, n) => `${emojis[n]} ${o}`).join('\n'));
    const msg = await i.reply({ embeds: [e], fetchReply: true });
    for (let n = 0; n < opts.length; n += 1) await msg.react(emojis[n]);
  },
  async rank(i) {
    const user = i.options.getUser('member') || i.user;
    const m = i.guild.members.cache.get(user.id);
    const name = m ? m.displayName : user.username;
    const u = data.xp[user.id];
    if (!u) { await i.reply(`${name} ne abhi tak koi XP nahi kamaya, pehle thori baat cheet to karo 😄`); return; }
    const board = Object.entries(data.xp).sort((a, b) => totalXp(b[1]) - totalXp(a[1]));
    const pos = board.findIndex(([k]) => k === user.id) + 1;
    await i.reply(`${name} abhi **level ${u.level}** par hai, ${u.xp}/${xpNeeded(u.level)} XP, aur server me #${pos} number par hai 🔥`);
  },
  async leaderboard(i) {
    const board = Object.entries(data.xp).sort((a, b) => totalXp(b[1]) - totalXp(a[1])).slice(0, 10);
    if (!board.length) { await i.reply('Abhi kisi ne XP nahi kamaya, baat cheet shuru karo 😄'); return; }
    const medals = ['🥇', '🥈', '🥉'];
    const lines = board.map(([k, u], n) => `${n < 3 ? medals[n] : `\`${n + 1}.\``} <@${k}> - level ${u.level}`);
    await i.reply({ embeds: [new EmbedBuilder().setTitle('🏆 Top members').setDescription(lines.join('\n')).setColor(0xF1C40F)], allowedMentions: NO_MENTIONS });
  },
};

module.exports = { definitions, handlers };
