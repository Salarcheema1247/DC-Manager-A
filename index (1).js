'use strict';
/**
 * Lost_Gang Manager (DC Manager AI) - Node.js, Stage 1 (core)
 * discord.js v14. Data file Python bot wali salar_data.json ke saath compatible.
 * Secrets sirf environment variables se: DISCORD_TOKEN, OWNER_ID, GEMINI_API_KEY_1..4
 */
const fs = require('fs');
const http = require('http');
const {
  Client, GatewayIntentBits, Partials, EmbedBuilder, ActionRowBuilder, ButtonBuilder, ButtonStyle, REST, Routes,
  SlashCommandBuilder, ChannelType, PermissionFlagsBits, AttachmentBuilder, Events, ActivityType,
} = require('discord.js');
const { Store } = require('./src/storage');
const { createAI, AIError } = require('./src/ai');
const U = require('./src/util');

// ---- .env (sirf local PC par; hosting me Environment Variables use hoti hain)
if (fs.existsSync('.env')) {
  for (const line of fs.readFileSync('.env', 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/);
    if (m && !(m[1] in process.env)) process.env[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
}
const TOKEN = (process.env.DISCORD_TOKEN || '').trim();
const OWNER_ID = (process.env.OWNER_ID || '').trim();
if (!TOKEN || !/^\d{15,25}$/.test(OWNER_ID)) {
  console.log('DISCORD_TOKEN aur OWNER_ID (sirf number) environment variables me zaroori hain.');
  process.exit(1);
}

const store = new Store();
const data = store.data;
const S = (n) => store.S(n);
const save = () => store.save();
const ai = createAI();
const BOT_NAME = 'Lost_Gang Manager';

const client = new Client({
  intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildMembers, GatewayIntentBits.GuildMessages,
    GatewayIntentBits.MessageContent, GatewayIntentBits.GuildVoiceStates],
  partials: [Partials.Channel, Partials.Message],
  allowedMentions: { parse: [], repliedUser: false },     // koi ping tab tak nahi jab tak khud na likha ho
});

// ----------------------------------------------------------------- state
const START = Date.now();
const buf = new Map();                 // channelId -> ["naam: msg", ...]
const seenIds = new U.Lru(300);
const recentTalk = new Map();          // "cid:uid" -> time
const userAiLast = new Map();
const noticeLast = new Map();
const lastProactive = new Map();
const chanCounter = new Map();
const afkNoticeLast = new Map();
const xpLast = new Map();
const USER_AI_COOLDOWN = 4, NOTICE_COOLDOWN = 30, FOLLOWUP_WINDOW = 60, PROACTIVE_EVERY = 12, PROACTIVE_COOLDOWN = 90;
const XP_COOLDOWN = 45;
const IMG_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp']);
const now = () => Date.now() / 1000;

function bufAdd(cid, line) {
  const a = buf.get(cid) || [];
  a.push(line);
  if (a.length > 25) a.shift();
  buf.set(cid, a);
}

// ----------------------------------------------------------------- insani lines
const WELCOME_LINES = [
  '**{s}** mein welcome! 🎉 Rules zaroor padh lena aur kuch poochna ho to mujhe ({b}) bol dena.',
  '**{s}** ka hissa banne par khush aamdeed! 🙌 Pehle rules parh lena, phir maze karo. Koi sawal ho to mujhe ({b}) bata dena.',
  'Aap **{s}** mein aa gaye, welcome! 😎 Rules ek nazar dekh lena aur madad chahiye to mujhe ({b}) bula lena.',
  '**{s}** mein khush aamdeed! 🤝 Gup shup karo, rules ka khayal rakho, aur kuch poochna ho to mujhe ({b}) bol dena.',
];
const LEAVE_LINES = [
  '**{n}** ne server chhor diya 😔 jahan bhi rahe khush rahe.',
  '**{n}** ne alvida keh diya 🥲 darwaza khula hai, wapas aana chaho to aa jana 👋',
  'Alvida **{n}**! Umeed hai phir milenge 🤝',
  '**{n}** ab hamare saath nahi hai. Khuda hafiz!',
];
const LEVELUP_LINES = [
  'Wah {m}! Level {l} ho gaya tumhara 🔥 chhaye hue ho!',
  '{m} ne level {l} cross kar liya 🎉 mubarak ho yaar!',
  'Oye hoye! {m} ab level {l} par hai 😎 chalo party do.',
  '{m} level {l}! Lagta hai yahan kaafi time laga rahe ho 😄',
  'Mubarak {m}, level {l} unlock 🙌',
];
const fill = (t, o) => t.replace(/\{(\w+)\}/g, (_, k) => (k in o ? o[k] : `{${k}}`));

// ----------------------------------------------------------------- helpers
const isOwner = (id) => String(id) === OWNER_ID;
const NO_PING = { parse: [], repliedUser: false };

async function safe(promise) { try { return await promise; } catch (e) { return null; } }
const safeReact = (message, emoji) => safe(message.react(emoji));
async function safeReply(message, content, extra = {}) {
  return safe(message.reply({ content: String(content).slice(0, 1900), allowedMentions: NO_PING, ...extra }));
}
async function logSend(guild, payload) {
  const ch = data.log_channel ? guild.channels.cache.get(data.log_channel) : null;
  if (ch && ch.isTextBased()) return safe(ch.send({ allowedMentions: NO_PING, ...payload }));
  return null;
}

async function alreadyReplied(message) {
  // Agar kisi aur instance ne is message ka jawab de diya ho to dobara nahi dete
  await new Promise((r) => setTimeout(r, 200 + Math.random() * 700));
  const msgs = await safe(message.channel.messages.fetch({ after: message.id, limit: 8 }));
  if (!msgs) return false;
  return msgs.some((m) => m.author.id === client.user.id && m.reference && m.reference.messageId === message.id);
}

function persona(guild) {
  const name = guild ? guild.name : 'server';
  return `Tum Jarvis ho (DC Manager AI / Lost_Gang Manager), Discord server '${name}' ke AI manager. ` +
    'Tumhari zimmedari: members ki help, server ko organize karna, owner/admin ke instructions follow karna. ' +
    'Tum friendly, samajhdaar aur thoda desi ho. Members ki language (Roman Urdu/Hinglish/English) me chhota jawab do (1-4 lines). ' +
    "Gaali kabhi mat do. Robot ki tarah mat likho: ek normal dost ki tarah casual likho, 'main ek AI hoon' ya " +
    "'kaise madad kar sakta hoon' jaise formal jumle mat use karo, emojis kam, kabhi kabhi chhota sa mazaaq. Ek hi baat repeat mat karo.\n" +
    `Server rules:\n${data.rules}\n` +
    'Agar kisi ko moderator action chahiye ya serious masla ho to bolo ke Owner ko report kar diya jayega. ' +
    'Kisi ko ban/kick karne ka wada khud se mat karo.';
}

function serverSnapshot(guild) {
  const cats = [];
  const cache = guild.channels.cache;
  for (const c of cache.filter((x) => x.type === ChannelType.GuildCategory).values()) {
    const kids = cache.filter((x) => x.parentId === c.id).map((x) => `${x.type === ChannelType.GuildVoice ? '🔊' : '#'}${x.name}`);
    cats.push(`${c.name}: ${kids.slice(0, 15).join(', ') || '-'}`);
  }
  const loose = cache.filter((x) => !x.parentId && x.type !== ChannelType.GuildCategory).map((x) => x.name);
  const roles = guild.roles.cache.filter((r) => r.id !== guild.id && !r.managed).sort((a, b) => b.position - a.position).map((r) => r.name);
  return `Server: ${guild.name} | members: ${guild.memberCount}\nCategories: ${cats.slice(0, 20).join(' | ') || '-'}\n` +
    `Bina category: ${loose.slice(0, 15).join(', ') || '-'}\nRoles: ${roles.slice(0, 25).join(', ') || '-'}`;
}

// ----------------------------------------------------------------- AI memory + chat
const memGet = (key) => [...(data.ai_memory[key] || [])];
function memPut(key, userText, reply) {
  const mem = data.ai_memory;
  const h = mem[key] || [];
  delete mem[key];
  h.push({ role: 'user', content: userText.slice(0, 800) }, { role: 'assistant', content: reply.slice(0, 1200) });
  mem[key] = h.slice(-10);
  const keys = Object.keys(mem);
  if (keys.length > 400) keys.slice(0, 100).forEach((k) => delete mem[k]);
  save();
}

async function addressedMode(message) {
  const text = (message.content || '').trim();
  const cid = message.channel.id, uid = message.author.id;
  const t = now();
  if (message.mentions.users.has(client.user.id)) return 'direct';
  let ref = null;
  if (message.reference && message.reference.messageId) {
    ref = await safe(message.channel.messages.fetch(message.reference.messageId));
    if (ref && ref.author.id === client.user.id) return 'direct';
  }
  if (U.NAME_RE.test(text)) return 'direct';
  if (S('talk_mode') !== 'active') return null;
  const others = message.mentions.users.filter((u) => u.id !== client.user.id);
  if (others.size || (ref && ref.author.id !== client.user.id)) return null;   // kisi aur insaan ke liye
  if (text && t - (recentTalk.get(`${cid}:${uid}`) || 0) < FOLLOWUP_WINDOW && text.length >= 3) return 'followup';
  if (data.chat_channels.includes(cid) || S('chat_everywhere')) {
    chanCounter.set(cid, (chanCounter.get(cid) || 0) + 1);
    if (text.length >= 8 && t - (lastProactive.get(cid) || 0) >= PROACTIVE_COOLDOWN &&
        ((U.QUESTION_RE.test(text) && !/^(http|<)/.test(text)) || chanCounter.get(cid) >= PROACTIVE_EVERY)) {
      lastProactive.set(cid, t); chanCounter.set(cid, 0);
      return 'proactive';
    }
  }
  return null;
}

async function respond(message, text, mode, isAdmin, imageParts) {
  const g = message.guild;
  const role = isOwner(message.author.id) ? 'Owner' : (isAdmin ? 'Admin' : 'Member');
  const ctx = (buf.get(message.channel.id) || []).slice(-8).join('\n');
  const must = mode === 'direct' ? 'Ye message seedha tumse hai, isliye type=skip mat do.'
    : 'Ye message shayad tumse nahi; agar tumse related ya madad wala sawal nahi to type=skip do.';
  const system = persona(g) +
    `\nBaat karne wala: ${message.author.displayName || message.author.username} (${role}). Mode: ${mode}. ${must}\n` +
    'Normal baat-cheet me type=chat. Agar baat tumse nahi to type=skip.\n' +
    'Sirf JSON do: {"type":"chat","reply":"..."} YA {"type":"skip"}\n' +
    'Abhi tum server me kuch banane/badalne (channel, role, ban, kick, announcement) nahi kar sakte (ye hissa is version me ' +
    'abhi shamil nahi). Aisa kaha jaye to seedha batao ke ye abhi available nahi, jhoota wada mat karo.\n' +
    'Server ka haal pooche to neeche snapshot se jawab do, andaza mat lagao. Sawal ka seedha jawab do.\n' +
    `--- Server snapshot ---\n${serverSnapshot(g)}\n--- Is channel ki recent chat ---\n${ctx}`;
  const key = `${g.id}:${message.author.id}`;
  const userLine = `${message.author.displayName || message.author.username}: ${text}`;
  const out = await ai.askAi(system, [...memGet(key), { role: 'user', content: userLine }], 1000, { imageParts, jsonMode: true });
  const parsed = U.extractJson(out);
  if (!parsed || typeof parsed !== 'object') {
    if (mode === 'direct' && out) { memPut(key, userLine, out.slice(0, 1800)); return ['chat', out.slice(0, 1800)]; }
    return ['skip', null];
  }
  if (parsed.type === 'skip') return ['skip', null];
  const reply = String(parsed.reply || '').trim().slice(0, 1800);
  if (!reply) return ['skip', null];
  memPut(key, userLine, reply);
  return ['chat', reply];
}

async function converse(user, guild, text) {          // /ask ke liye; AIError raise kar sakta hai
  const key = `${guild.id}:${user.id}`;
  const line = `${user.displayName || user.username}: ${text}`;
  const sys = `${persona(guild)}\nPichli conversation ka context yaad rakho. User ki language mein natural jawab do.\n--- Server snapshot ---\n${serverSnapshot(guild)}`;
  const out = await ai.askAi(sys, [...memGet(key), { role: 'user', content: line }], 450);
  memPut(key, line, out);
  return out.slice(0, 1900);
}

// ----------------------------------------------------------------- AFK
function setAfk(uid, reason) {
  const r = U.cleanAfkReason(reason);
  data.afk[String(uid)] = { reason: r, since: Math.floor(now()) };
  save();
  return r;
}

async function afkHandler(message) {       // true = ye message AFK set karne wala tha
  const uid = message.author.id;
  const content = message.content || '';
  const m = U.AFK_RE.exec(content);
  if (m && content.length <= 150 && !/^(nahi|nhi|not|no)\b/i.test(m[1].trim())) {
    const reason = setAfk(uid, m[1]);
    const r = await safeReply(message, `Theek hai, tumhe AFK kar diya: ${reason}. Wapas aao to bas kuch likh dena.`);
    if (r) setTimeout(() => safe(r.delete()), 20000);
    return true;
  }
  if (data.afk[uid]) {
    const info = data.afk[uid];
    delete data.afk[uid];
    save();
    const r = await safe(message.channel.send({ content: `Wapas aa gaye <@${uid}>! ${U.fmtDur(now() - info.since)} AFK rahe.`, allowedMentions: { users: [uid] } }));
    if (r) setTimeout(() => safe(r.delete()), 15000);
  }
  const t = now();
  for (const u of message.mentions.users.values()) {
    if (u.bot || u.id === uid) continue;
    const info = data.afk[u.id];
    const k = `${message.channel.id}:${u.id}`;
    if (!info || t - (afkNoticeLast.get(k) || 0) < 60) continue;
    afkNoticeLast.set(k, t);
    const member = message.guild.members.cache.get(u.id);
    await safeReply(message, `**${member ? member.displayName : u.username}** AFK hai (${U.fmtDur(t - info.since)} se): ${info.reason}`);
  }
  return false;
}

// ----------------------------------------------------------------- XP
async function giveXp(message) {
  const uid = message.author.id;
  const t = now();
  if ((message.content || '').trim().length < 4 || t - (xpLast.get(uid) || 0) < XP_COOLDOWN) return;
  xpLast.set(uid, t);
  const u = data.xp[uid] || (data.xp[uid] = { xp: 0, level: 0 });
  u.xp += 15 + Math.floor(Math.random() * 11);
  let up = false;
  while (u.xp >= U.xpNeeded(u.level)) { u.xp -= U.xpNeeded(u.level); u.level += 1; up = true; }
  if (!up) return;
  save();
  if (S('levelup_msgs')) {
    const ch = (data.levelup_channel && message.guild.channels.cache.get(data.levelup_channel)) || message.channel;
    await safe(ch.send({ content: fill(U.pick(LEVELUP_LINES), { m: `<@${uid}>`, l: u.level }), allowedMentions: { users: [uid] } }));
  }
  for (const [lvl, rid] of Object.entries(data.level_roles)) {
    const role = message.guild.roles.cache.get(rid);
    if (u.level >= Number(lvl) && role && message.member && !message.member.roles.cache.has(rid)) {
      await safe(message.member.roles.add(role, 'Level reward'));
    }
  }
}

// ----------------------------------------------------------------- messageCreate
async function onMessage(message) {
  if (message.author.bot || !message.guild) return;
  if (seenIds.has(message.id)) return;           // duplicate event se bachao
  seenIds.add(message.id);

  const cid = message.channel.id;
  data.stats.messages += 1;
  data.channel_activity[cid] = (data.channel_activity[cid] || 0) + 1;
  bufAdd(cid, `${message.author.displayName || message.author.username}: ${(message.content || '[attachment]').slice(0, 300)}`);

  if (await afkHandler(message)) return;
  await giveXp(message);

  const mode = await addressedMode(message);
  if (!mode) return;
  if (now() - (userAiLast.get(message.author.id) || 0) < USER_AI_COOLDOWN) {
    if (mode === 'direct') await safeReact(message, '⏳');
    return;
  }
  userAiLast.set(message.author.id, now());

  let text = (message.content || '').replace(new RegExp(`<@!?${client.user.id}>`, 'g'), '').trim();
  const imageParts = [];
  if (mode === 'direct' || mode === 'followup') {
    for (const a of [...message.attachments.values()].slice(0, 3)) {
      const ctype = (a.contentType || '').split(';')[0];
      if (IMG_TYPES.has(ctype) && a.size <= 4800000) {
        try {
          const res = await fetch(a.url, { signal: AbortSignal.timeout(15000) });
          imageParts.push({ inline_data: { mime_type: ctype, data: Buffer.from(await res.arrayBuffer()).toString('base64') } });
        } catch (e) { console.log('Image read failed:', e.message); }
      }
    }
  }
  if (!text && !imageParts.length) return;
  const isAdmin = !!(message.member && message.member.permissions.has(PermissionFlagsBits.Administrator));

  let kind, out;
  try {
    if (mode === 'direct') await message.channel.sendTyping().catch(() => {});
    [kind, out] = await respond(message, text || 'Is image ko dekho.', mode, isAdmin, imageParts);
  } catch (e) {
    if (e instanceof AIError) {
      const t = now();
      if (mode === 'direct' && t - (noticeLast.get(cid) || 0) >= NOTICE_COOLDOWN) {
        noticeLast.set(cid, t);
        await safeReply(message, e.userMsg);
      }
    } else console.log('Jarvis error:', e);
    return;
  }
  if (kind === 'chat' && out) {
    if (await alreadyReplied(message)) return;
    await safeReply(message, out);
    recentTalk.set(`${cid}:${message.author.id}`, now());
  }
}

// ----------------------------------------------------------------- members
client.on(Events.GuildMemberAdd, async (member) => {
  try {
    data.stats.joins += 1;
    if (data.auto_role) {
      const role = member.guild.roles.cache.get(data.auto_role);
      if (role) await safe(member.roles.add(role, 'Lost_Gang Manager auto role'));
    }
    const ch = (data.welcome_channel && member.guild.channels.cache.get(data.welcome_channel)) || member.guild.systemChannel;
    if (!ch) return;
    const e = new EmbedBuilder().setTitle(`🎉 Welcome ${member.displayName}!`).setColor(0x2ECC71)
      .setDescription(fill(U.pick(WELCOME_LINES), { s: member.guild.name, b: `<@${client.user.id}>` }))
      .setThumbnail(member.displayAvatarURL()).setFooter({ text: `Tum ${U.ordinal(member.guild.memberCount)} member ho` });
    await safe(ch.send({ content: `<@${member.id}>`, embeds: [e], allowedMentions: { users: [member.id] } }));
  } catch (e) { console.log('Join error:', e); }
});

client.on(Events.GuildMemberRemove, async (member) => {
  try {
    if (member.user && member.user.bot) return;
    data.stats.leaves += 1;
    const cid = data.leave_channel || data.welcome_channel;
    const ch = (cid && member.guild.channels.cache.get(cid)) || member.guild.systemChannel;
    if (!ch) return;
    const e = new EmbedBuilder().setTitle('👋 Ek member chala gaya').setColor(0xE74C3C)
      .setDescription(fill(U.pick(LEAVE_LINES), { n: member.displayName || (member.user && member.user.username) || 'koi' }))
      .setFooter({ text: `Ab server me ${member.guild.memberCount} members hain` });
    if (member.user) e.setThumbnail(member.user.displayAvatarURL());
    await safe(ch.send({ embeds: [e] }));
  } catch (e) { console.log('Leave error:', e); }
});

client.on(Events.VoiceStateUpdate, async (before, after) => {
  try {
    const trig = data.temp_vc_trigger;
    if (trig && after.channelId === trig && after.member) {
      const vc = await after.guild.channels.create({ name: `🎧 ${after.member.displayName}'s room`, type: ChannelType.GuildVoice, parent: after.channel.parentId });
      data.temp_vcs.push(vc.id);
      save();
      await safe(after.member.voice.setChannel(vc));
    }
    if (before.channelId && data.temp_vcs.includes(before.channelId) && before.channel && before.channel.members.size === 0) {
      await safe(before.channel.delete('Lost_Gang Manager temp room empty'));
      data.temp_vcs = data.temp_vcs.filter((x) => x !== before.channelId);
      save();
    }
  } catch (e) { console.log('Temp VC error:', e.message); }
});

// ----------------------------------------------------------------- tickets
const ticketOwnerId = (ch) => ((ch.topic || '').startsWith('ticket:') ? (ch.topic || '').split(':')[1] : null);

function ticketPanelPayload() {
  const e = new EmbedBuilder().setTitle('🎫 Madad chahiye?').setColor(0x2ECC71)
    .setDescription('Koi masla, complaint ya sawal hai? Neeche wala button dabao, ek private ticket khul jayega jahan sirf tum aur staff baat kar sakte ho.');
  const row = new ActionRowBuilder().addComponents(new ButtonBuilder().setCustomId('lgm_ticket_open').setLabel('Ticket kholo').setEmoji('🎫').setStyle(ButtonStyle.Success));
  return { embeds: [e], components: [row] };
}

async function openTicket(i) {
  const g = i.guild;
  const existing = g.channels.cache.find((c) => c.topic === `ticket:${i.user.id}`);
  if (existing) return i.reply({ content: `Tumhara ticket pehle se khula hua hai: <#${existing.id}>`, ephemeral: true });
  await i.deferReply({ ephemeral: true });
  const allow = [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages, PermissionFlagsBits.AttachFiles, PermissionFlagsBits.ReadMessageHistory];
  const overwrites = [
    { id: g.id, deny: [PermissionFlagsBits.ViewChannel] },
    { id: i.user.id, allow },
    { id: client.user.id, allow: [...allow, PermissionFlagsBits.ManageChannels] },
  ];
  const staff = data.staff_role ? g.roles.cache.get(data.staff_role) : null;
  if (staff) overwrites.push({ id: staff.id, allow });
  if (g.members.cache.has(OWNER_ID)) overwrites.push({ id: OWNER_ID, allow });
  const slug = i.user.username.toLowerCase().replace(/[^a-z0-9]/g, '') || i.user.id;
  let ch;
  try {
    const parent = data.ticket_category && g.channels.cache.get(data.ticket_category);
    ch = await g.channels.create({ name: `ticket-${slug}`, type: ChannelType.GuildText, parent: parent ? parent.id : undefined, topic: `ticket:${i.user.id}`, permissionOverwrites: overwrites });
  } catch (e) {
    return i.editReply('Yaar ticket nahi ban paya, bot ko Manage Channels ki permission chahiye 🙏');
  }
  const close = new ActionRowBuilder().addComponents(new ButtonBuilder().setCustomId('lgm_ticket_close').setLabel('Ticket band karo').setEmoji('🔒').setStyle(ButtonStyle.Danger));
  await ch.send({ content: `Hi <@${i.user.id}>! ${staff ? `<@&${staff.id}>` : ''}\nApna masla yahan likh do, thori der me koi aa jayega. Kaam ho jaye to neeche wala button daba ke ticket band kar dena 🙂`, components: [close], allowedMentions: { users: [i.user.id], roles: staff ? [staff.id] : [] } });
  await i.editReply(`Ho gaya, tumhara ticket ye raha: <#${ch.id}>`);
  await logSend(g, { content: `🎫 <@${i.user.id}> ne ticket kholi: <#${ch.id}>` });
}

async function closeTicket(i) {
  const ch = i.channel;
  const isStaff = data.staff_role && i.member.roles.cache.has(data.staff_role);
  const allowed = [ticketOwnerId(ch), OWNER_ID].includes(i.user.id) || isStaff || i.member.permissions.has(PermissionFlagsBits.ManageChannels);
  if (!allowed) return i.reply({ content: 'Ye ticket sirf kholne wala ya staff band kar sakta hai 🙂', ephemeral: true });
  await i.reply('Theek hai, 5 second me ticket band kar raha hoon. Shukriya! 👋');
  const lines = [];
  let before;
  for (let n = 0; n < 5; n++) {                    // 500 messages tak
    const batch = await safe(ch.messages.fetch({ limit: 100, before }));
    if (!batch || !batch.size) break;
    lines.unshift(...[...batch.values()].sort((a, b) => a.createdTimestamp - b.createdTimestamp).map((m) => `[${new Date(m.createdTimestamp).toISOString().slice(0, 16).replace('T', ' ')}] ${m.author.tag}: ${m.content}`));
    before = [...batch.values()].sort((a, b) => a.createdTimestamp - b.createdTimestamp)[0].id;
    if (batch.size < 100) break;
  }
  const file = new AttachmentBuilder(Buffer.from(lines.join('\n') || '(khali)', 'utf8'), { name: `${ch.name}.txt` });
  await logSend(i.guild, { content: `🎫 \`${ch.name}\` band hua, ${i.user.tag} ne band kiya.`, files: [file] });
  setTimeout(() => safe(ch.delete('Ticket closed')), 5000);
}

// ----------------------------------------------------------------- slash commands
const txtCh = (o) => o.setName('channel').setDescription('Channel').addChannelTypes(ChannelType.GuildText).setRequired(true);
const sub = (name, desc, fn) => (s) => { s.setName(name).setDescription(desc); if (fn) fn(s); return s; };

const commands = [
  new SlashCommandBuilder().setName('ask').setDescription(`${BOT_NAME} se baat karo`).addStringOption((o) => o.setName('sawal').setDescription('Kya poochna hai').setRequired(true)),
  new SlashCommandBuilder().setName('afk').setDescription('Khud ko AFK mark karo').addStringOption((o) => o.setName('reason').setDescription('Wajah')),
  new SlashCommandBuilder().setName('status').setDescription('System status'),
  new SlashCommandBuilder().setName('help').setDescription('Commands list'),
  new SlashCommandBuilder().setName('server').setDescription('Server information'),
  new SlashCommandBuilder().setName('clear').setDescription('Chat memory clear'),
  new SlashCommandBuilder().setName('rules').setDescription('Server rules'),
  new SlashCommandBuilder().setName('feedback').setDescription('Complaint ya suggestion Owner ko bhejo')
    .addStringOption((o) => o.setName('kind').setDescription('Qism').setRequired(true).addChoices({ name: 'Complaint', value: 'Complaint' }, { name: 'Suggestion', value: 'Suggestion' }))
    .addStringOption((o) => o.setName('message').setDescription('Kya kehna hai').setRequired(true)),
  new SlashCommandBuilder().setName('poll').setDescription('Poll banao (options comma se alag)')
    .addStringOption((o) => o.setName('sawal').setDescription('Sawal').setRequired(true))
    .addStringOption((o) => o.setName('options').setDescription('chai, coffee, juice').setRequired(true)),
  new SlashCommandBuilder().setName('rank').setDescription('Apna ya kisi ka level dekho').addUserOption((o) => o.setName('member').setDescription('Kiska')),
  new SlashCommandBuilder().setName('leaderboard').setDescription('Server ke top members'),
  new SlashCommandBuilder().setName('jarvis').setDescription('Owner manager controls')
    .addSubcommand(sub('setlog', 'Log/report channel set karo', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('setwelcome', 'Welcome channel set karo', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('setleave', 'Leave message wala channel set karo', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('setlevelup', 'Level up message wala channel set karo', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('chatchannel', 'Channel jahan bot khud baat kare (toggle)', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('setrules', 'Server rules update karo', (s) => s.addStringOption((o) => o.setName('rules').setDescription('Rules (nayi line ke liye \\n)').setRequired(true))))
    .addSubcommand(sub('autorole', 'Naye members ko di jane wali role', (s) => s.addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true))))
    .addSubcommand(sub('tempvc', "'Join to create' voice channel set karo", (s) => s.addChannelOption((o) => o.setName('channel').setDescription('Voice channel').addChannelTypes(ChannelType.GuildVoice).setRequired(true))))
    .addSubcommand(sub('levelrole', 'Kisi level par role reward set karo', (s) => s.addIntegerOption((o) => o.setName('level').setDescription('Level').setMinValue(1).setRequired(true)).addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true))))
    .addSubcommand(sub('ticketpanel', 'Ticket button wala panel channel me bhejo', (s) => s.addChannelOption(txtCh)))
    .addSubcommand(sub('ticketcategory', 'Tickets kis category me banen', (s) => s.addChannelOption((o) => o.setName('category').setDescription('Category').addChannelTypes(ChannelType.GuildCategory).setRequired(true))))
    .addSubcommand(sub('staffrole', 'Tickets dekhne wali staff role', (s) => s.addRoleOption((o) => o.setName('role').setDescription('Role').setRequired(true))))
    .addSubcommand(sub('aitest', 'Gemini AI keys aur models test karo', (s) => s.addStringOption((o) => o.setName('provider').setDescription('Sirf ek key').addChoices({ name: 'Key 1', value: 'gemini1' }, { name: 'Key 2', value: 'gemini2' }, { name: 'Key 3', value: 'gemini3' }, { name: 'Key 4', value: 'gemini4' })))),
];

const HELP = '**🤖 Commands**\n`/ask` bot se baat\n`/afk` AFK ho jao\n`/status` bot ka status\n`/server` server info\n`/rules` rules\n' +
  '`/rank` apna level\n`/leaderboard` top members\n`/poll` poll banao\n`/feedback` complaint/suggestion Owner tak\n`/clear` meri chat memory saaf\n' +
  '`/jarvis` Owner ke controls\nYa mujhe @mention karo!';

async function simpleOwnerSet(i, key, text, value) {
  data[key] = value;
  save();
  return i.reply({ content: text, ephemeral: true });
}

async function onCommand(i) {
  const name = i.commandName;
  if (name === 'ask') {
    await i.deferReply();
    try { return await i.editReply({ content: await converse(i.user, i.guild, i.options.getString('sawal', true)), allowedMentions: NO_PING }); }
    catch (e) { return i.editReply(e instanceof AIError ? e.userMsg : 'AI abhi busy hai yaar, thori der baad try karo 🙏'); }
  }
  if (name === 'afk') {
    const r = setAfk(i.user.id, i.options.getString('reason') || '');
    return i.reply(`Theek hai, tumhe AFK kar diya: ${r}. Wapas aao to bas kuch likh dena.`);
  }
  if (name === 'status') {
    const s = data.stats;
    const e = new EmbedBuilder().setTitle('🤖 Lost_Gang Manager Status').setColor(0x2ECC71)
      .addFields({ name: 'Uptime', value: U.fmtDur((Date.now() - START) / 1000), inline: true },
        { name: 'Ping', value: `${Math.round(client.ws.ping)} ms`, inline: true },
        { name: 'AI', value: ai.statusLines().join('\n').slice(0, 1000) },
        { name: 'Aaj ke stats', value: `Msgs ${s.messages} | Joins ${s.joins} | Leaves ${s.leaves}` });
    return i.reply({ embeds: [e] });
  }
  if (name === 'help') return i.reply({ content: HELP, ephemeral: true });
  if (name === 'server') {
    const g = i.guild;
    const e = new EmbedBuilder().setTitle(g.name).setColor(0x3498DB)
      .addFields({ name: 'Members', value: String(g.memberCount), inline: true }, { name: 'Channels', value: String(g.channels.cache.size), inline: true },
        { name: 'Roles', value: String(g.roles.cache.size), inline: true }, { name: 'Owner', value: `<@${g.ownerId}>`, inline: true },
        { name: 'Created', value: `<t:${Math.floor(g.createdTimestamp / 1000)}:D>`, inline: true });
    if (g.iconURL()) e.setThumbnail(g.iconURL());
    return i.reply({ embeds: [e] });
  }
  if (name === 'clear') {
    delete data.ai_memory[`${i.guild.id}:${i.user.id}`];
    buf.delete(i.channelId);
    save();
    return i.reply({ content: '🧹 Teri chat memory aur is channel ka context saaf kar diya.', ephemeral: true });
  }
  if (name === 'rules') return i.reply(`📜 **Rules**\n${data.rules}`);
  if (name === 'feedback') {
    const kind = i.options.getString('kind', true), msg = i.options.getString('message', true);
    const e = new EmbedBuilder().setTitle(`📨 ${kind}`).setColor(0x3498DB).setDescription(msg.slice(0, 1500))
      .addFields({ name: 'Member', value: `${i.user.tag} (${i.user.id})` }, { name: 'Channel', value: `<#${i.channelId}>` });
    const owner = await safe(client.users.fetch(OWNER_ID));
    if (owner) await safe(owner.send({ embeds: [e] }));
    await logSend(i.guild, { embeds: [e] });
    return i.reply({ content: '✅ Owner tak pohanch gaya. Shukriya!', ephemeral: true });
  }
  if (name === 'poll') {
    const opts = i.options.getString('options', true).split(',').map((x) => x.trim()).filter(Boolean).slice(0, 10);
    if (opts.length < 2) return i.reply({ content: 'Kam az kam 2 options do.', ephemeral: true });
    const em = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟'];
    const e = new EmbedBuilder().setTitle(`📊 ${i.options.getString('sawal', true)}`).setColor(0x9B59B6).setDescription(opts.map((o, n) => `${em[n]} ${o}`).join('\n'));
    const msg = await i.reply({ embeds: [e], fetchReply: true });
    for (let n = 0; n < opts.length; n++) await safe(msg.react(em[n]));
    return null;
  }
  if (name === 'rank') {
    const m = i.options.getUser('member') || i.user;
    const u = data.xp[m.id];
    const nm = (i.guild.members.cache.get(m.id) || {}).displayName || m.username;
    if (!u) return i.reply(`${nm} ne abhi tak koi XP nahi kamaya, pehle thori baat cheet to karo 😄`);
    const board = Object.entries(data.xp).sort((a, b) => U.totalXp(b[1]) - U.totalXp(a[1]));
    const pos = board.findIndex(([k]) => k === m.id) + 1;
    return i.reply(`${nm} abhi **level ${u.level}** par hai, ${u.xp}/${U.xpNeeded(u.level)} XP, aur server me #${pos} number par hai 🔥`);
  }
  if (name === 'leaderboard') {
    const board = Object.entries(data.xp).sort((a, b) => U.totalXp(b[1]) - U.totalXp(a[1])).slice(0, 10);
    if (!board.length) return i.reply('Abhi kisi ne XP nahi kamaya, baat cheet shuru karo 😄');
    const medals = ['🥇', '🥈', '🥉'];
    const lines = board.map(([k, u], n) => `${n < 3 ? medals[n] : `\`${n + 1}.\``} <@${k}> - level ${u.level}`);
    return i.reply({ embeds: [new EmbedBuilder().setTitle('🏆 Top members').setColor(0xF1C40F).setDescription(lines.join('\n'))], allowedMentions: NO_PING });
  }
  if (name === 'jarvis') {
    if (!isOwner(i.user.id)) return i.reply({ content: '🔒 Ye command sirf Owner ke liye hai.', ephemeral: true });
    const s = i.options.getSubcommand();
    const ch = i.options.getChannel('channel');
    const role = i.options.getRole('role');
    if (s === 'setlog') return simpleOwnerSet(i, 'log_channel', `Log channel: <#${ch.id}>`, ch.id);
    if (s === 'setwelcome') return simpleOwnerSet(i, 'welcome_channel', `Welcome channel: <#${ch.id}>`, ch.id);
    if (s === 'setleave') return simpleOwnerSet(i, 'leave_channel', `Leave channel: <#${ch.id}>`, ch.id);
    if (s === 'setlevelup') return simpleOwnerSet(i, 'levelup_channel', `Level up channel: <#${ch.id}>`, ch.id);
    if (s === 'autorole') return simpleOwnerSet(i, 'auto_role', `Auto role: <@&${role.id}>`, role.id);
    if (s === 'staffrole') return simpleOwnerSet(i, 'staff_role', `Staff role: <@&${role.id}>`, role.id);
    if (s === 'tempvc') return simpleOwnerSet(i, 'temp_vc_trigger', `Temp VC trigger: <#${ch.id}>`, ch.id);
    if (s === 'ticketcategory') { const c = i.options.getChannel('category'); return simpleOwnerSet(i, 'ticket_category', `Ab tickets **${c.name}** me banengi.`, c.id); }
    if (s === 'setrules') return simpleOwnerSet(i, 'rules', '📜 Rules update ho gaye.', i.options.getString('rules').replace(/\\n/g, '\n'));
    if (s === 'chatchannel') {
      const has = data.chat_channels.includes(ch.id);
      data.chat_channels = has ? data.chat_channels.filter((x) => x !== ch.id) : [...data.chat_channels, ch.id];
      save();
      return i.reply({ content: has ? `<#${ch.id}> se hata diya.` : `Ab main <#${ch.id}> me khud participate karunga.`, ephemeral: true });
    }
    if (s === 'levelrole') {
      data.level_roles[String(i.options.getInteger('level'))] = role.id;
      save();
      return i.reply({ content: `Level ${i.options.getInteger('level')} par ab <@&${role.id}> milegi.`, ephemeral: true });
    }
    if (s === 'ticketpanel') {
      await ch.send(ticketPanelPayload());
      return i.reply({ content: 'Panel bhej diya ✅', ephemeral: true });
    }
    if (s === 'aitest') {
      await i.deferReply({ ephemeral: true });
      const only = i.options.getString('provider') || undefined;
      let line;
      try { await ai.askAi("Sirf 'ok' likho.", [{ role: 'user', content: 'test' }], 20, { only }); line = '✅ Gemini chal raha hai.'; }
      catch (e) { line = `❌ Gemini jawab nahi de raha.\nWajah: \`${(e.detail || e.kind).slice(0, 600)}\``; }
      return i.editReply(`${line}\n${ai.statusLines().join('\n')}\nStartup check: ${ai.state.modelCheck.slice(0, 500)}`);
    }
  }
  return null;
}

client.on(Events.InteractionCreate, async (i) => {
  try {
    if (i.isChatInputCommand()) await onCommand(i);
    else if (i.isButton() && i.customId === 'lgm_ticket_open') await openTicket(i);
    else if (i.isButton() && i.customId === 'lgm_ticket_close') await closeTicket(i);
  } catch (e) {
    console.log('Command error:', e);
    const msg = '⚠️ Kuch masla ho gaya.';
    if (i.replied || i.deferred) await safe(i.followUp({ content: msg, ephemeral: true }));
    else await safe(i.reply({ content: msg, ephemeral: true }));
  }
});

client.on(Events.MessageCreate, (m) => { onMessage(m).catch((e) => console.log('on_message error:', e)); });

client.once(Events.ClientReady, async () => {
  console.log(`Discord bot online as ${client.user.tag}`);
  console.log(`Gemini keys: ${ai.keyCount()}`);
  console.log(`Gemini model: ${ai.models()[0]}` + (ai.models().length > 1 ? ` (fallback: ${ai.models().slice(1).join(', ')})` : ''));
  console.log(ai.available() ? 'AI status: Ready' : 'WARNING: Koi Gemini key set nahi! GEMINI_API_KEY_1 daalo. AI status: Disabled');
  client.user.setActivity('server 24/7 👀', { type: ActivityType.Watching });
  try {
    await new REST({ version: '10' }).setToken(TOKEN).put(Routes.applicationCommands(client.user.id), { body: commands.map((c) => c.toJSON()) });
    console.log(`${commands.length} slash commands register ho gaye.`);
  } catch (e) { console.log('Commands register nahi hue:', e.message); }
  ai.checkModelOnce().catch(() => {});
});

// ----------------------------------------------------------------- background + start
setInterval(save, 5 * 60 * 1000).unref();
process.on('unhandledRejection', (e) => console.log('Unhandled rejection:', e));
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { save(); process.exit(0); });

if (process.env.PORT) {     // kuch hostings web port maangti hain
  http.createServer((req, res) => { res.end('Lost_Gang Manager zinda hai'); }).listen(Number(process.env.PORT));
}

if (require.main === module) client.login(TOKEN);
module.exports = { client, onMessage, onCommand, data, ai, addressedMode, giveXp, afkHandler };
