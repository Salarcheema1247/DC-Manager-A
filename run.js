'use strict';
const path = require('path');
const fs = require('fs');
const os = require('os');
process.env.NODE_PATH = path.join(__dirname, 'stubs', 'node_modules');
require('module').Module._initPaths();

const fails = [];
let section = '';
const check = (cond, label) => { console.log(`${cond ? 'OK   ' : 'FAIL '}${label}`); if (!cond) fails.push(label); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'lgm-'));
const BIG = (n) => `1${String(n).padStart(18, '0')}`;       // 19 digit ID

// ---------------------------------------------------------------- 1) storage
(async () => {
  const { Store, parseJson, stringifyJson } = require('../src/storage');
  const f = path.join(tmp, 'a.json');
  const pyFile = `{
 "welcome_channel": ${BIG(5)},
 "chat_channels": [${BIG(6)}, ${BIG(7)}],
 "level_roles": {"5": ${BIG(8)}},
 "xp": {"${BIG(9)}": {"xp": 40, "level": 2}},
 "rules": "id ${BIG(5)} wala rule",
 "pending_approvals": {}, "unknown_python_key": {"x": 1},
 "settings": {"talk_mode": "mention", "timeout_minutes": 5000}
}`;
  fs.writeFileSync(f, pyFile);
  let st = new Store(f);
  check(st.data.welcome_channel === BIG(5) && st.data.chat_channels[1] === BIG(7), 'Python data file ki 19-digit IDs bilkul sahi padhi gayin');
  check(st.data.unknown_python_key && st.data.unknown_python_key.x === 1, 'Python ki anjaani keys bachi rahin');
  check(st.S('talk_mode') === 'mention' && st.S('timeout_minutes') === 1440, 'settings validate hui (hadd se bara 5000 -> 1440)');
  check(st.save() === true, 'save hua');
  const written = fs.readFileSync(f, 'utf8');
  check(written.includes(`"welcome_channel": ${BIG(5)}`) && !written.includes(`"${BIG(5)}"`.replace(/"/g, '')) === false, 'IDs bina quotes ke (number ki tarah) wapas likhi gayin, Python padh sakta hai');
  check(written.includes(`"rules": "id ${BIG(5)} wala rule"`), 'text ke andar ka number nahi chhera gaya');
  st.data.stats.messages = 7; st.lastBak = 0; st.save(); st.data.stats.messages = 8; st.lastBak = 0; st.save();
  fs.writeFileSync(f, '{ kharab'); 
  st = new Store(f);
  check(st.data.stats.messages === 7 && st.fromBackup, 'kharab main file par backup se data wapas mila');
  fs.writeFileSync(f, '{ kharab'); fs.writeFileSync(`${f}.bak`, 'bhi kharab');
  st = new Store(f);
  check(st.blocked && st.save() === false && fs.readFileSync(f, 'utf8') === '{ kharab', 'dono kharab hon to purani files overwrite nahi hui');
  check(new Store(path.join(tmp, 'nahi.json')).data.rules.includes('Respect'), 'file na ho to default se shuru');

  // ---------------------------------------------------------------- 2) util
  const U = require('../src/util');
  const m1 = U.AFK_RE.exec('afk hu toilet pe 10 min');
  check(m1 && U.cleanAfkReason(m1[1]) === 'toilet pe 10 min', 'AFK reason sahi nikla');
  check(!U.AFK_RE.test('kya afk hai ye banda') && U.AFK_RE.test("I'm afk: lunch"), 'AFK sirf shuru me pakda jata hai');
  check(U.extractJson('```json\n{"type":"chat","reply":"hi"}\n```').reply === 'hi' && U.extractJson('bakwas') === null, 'JSON code-fence se nikla');
  check(U.xpNeeded(0) === 100 && U.xpNeeded(3) === 295 && U.totalXp({ xp: 10, level: 1 }) === 110, 'XP formula Python wala hi hai');
  check(U.fmtDur(3700) === '1 ghanta 1 minute' && U.ordinal(22) === '22nd' && U.ordinal(11) === '11th', 'waqt aur ordinal theek');

  // ---------------------------------------------------------------- 3) AI client
  const { createAI } = require('../src/ai');
  const okBody = (t) => ({ status: 200, body: { candidates: [{ content: { parts: [{ text: t }] } }] } });
  const mkFetch = (script, log) => async (url, opts) => {
    const model = url.split('/models/')[1].split(':')[0];
    const key = opts.headers['x-goog-api-key'];
    log.push(`${key}:${model}`);
    const q = script[`${key}:${model}`] || script[key] || [okBody('default')];
    const r = q.length > 1 ? q.shift() : q[0];
    return { status: r.status, json: async () => r.body };
  };
  const msgs = [{ role: 'user', content: 'hi' }];
  let log = [];
  let ai = createAI({ GEMINI_API_KEY_1: 'K1', GEMINI_API_KEY_2: 'K2', GEMINI_RPM: '5' }, mkFetch({
    'K1': [{ status: 429, body: { error: { message: 'quota', details: [{ retryDelay: '30s' }] } } }],
    'K2': [okBody('key2 ne jawab diya')],
  }, log));
  check(await ai.askAi('sys', msgs) === 'key2 ne jawab diya', 'key 1 ki limit par key 2 chali');
  const before = log.length;
  await ai.askAi('sys', msgs);
  check(log.slice(before).every((x) => x.startsWith('K2')), 'limit wali key 1 par dobara request nahi gayi (cooldown)');
  check(ai.statusLines()[0].includes('blocked') && !JSON.stringify(ai.statusLines()).includes('K1'), 'status me blocked dikhta hai, key kabhi nahi');

  log = [];
  ai = createAI({ GEMINI_API_KEY_1: 'K1' }, mkFetch({ 'K1': [{ status: 400, body: { error: { message: 'API key not valid' } } }] }, log));
  let err; try { await ai.askAi('s', msgs); } catch (e) { err = e; }
  check(err && err.kind === 'auth' && log.length === 1, 'galat key par ek hi request aur auth error');

  ai = createAI({}, mkFetch({}, []));
  err = null; try { await ai.askAi('s', msgs); } catch (e) { err = e; }
  check(err && err.kind === 'config' && /GEMINI_API_KEY/.test(err.userMsg), 'key na ho to config error');

  log = [];
  ai = createAI({ GEMINI_API_KEY_1: 'K1', GEMINI_RPM: '2' }, mkFetch({}, log));
  await ai.askAi('s', msgs); await ai.askAi('s', msgs);
  err = null; try { await ai.askAi('s', msgs); } catch (e) { err = e; }
  check(err && err.kind === 'busy', 'bot ki apni RPM hadd lagi');

  log = [];
  ai = createAI({ GEMINI_API_KEY_1: 'K1', GEMINI_MODEL: 'gemini-2.0-flash' }, mkFetch({}, log));
  await ai.askAi('s', msgs);
  check(!log.some((x) => x.includes('gemini-2.0')), 'band ho chuka gemini-2.0 model kabhi use nahi hua');

  let thinkBodies = [];
  const thinkFetch = async (url, opts) => { const b = JSON.parse(opts.body); thinkBodies.push(b.generationConfig); return thinkBodies.length === 1 ? { status: 400, json: async () => ({ error: { message: 'Thinking level not supported' } }) } : { status: 200, json: async () => okBody('ok').body }; };
  ai = createAI({ GEMINI_API_KEY_1: 'K1' }, thinkFetch);
  check(await ai.askAi('s', msgs, 10) === 'ok' && thinkBodies[0].thinkingConfig && !thinkBodies[1].thinkingConfig, 'thinking reject hone par bina thinking ke dobara chala');

  // ---------------------------------------------------------------- 4) poora bot (nakli discord.js)
  const dataFile = path.join(tmp, 'bot.json');
  const GUILD = BIG(1), CH = BIG(2), BOT = '999000000000000001', OWNER = BIG(3);
  fs.writeFileSync(dataFile, `{"chat_channels": [${CH}], "welcome_channel": ${BIG(20)}, "log_channel": ${BIG(21)}, "level_roles": {"1": ${BIG(30)}}, "settings": {"chat_everywhere": false}}`);
  Object.assign(process.env, { DISCORD_TOKEN: 'x', OWNER_ID: OWNER, DATA_FILE: dataFile, GEMINI_API_KEY_1: 'K1', GEMINI_API_KEY_2: 'K2', GEMINI_RPM: '100' });
  const gemini = []; let geminiScript = [];
  globalThis.fetch = async (url, opts) => {
    if (!String(url).includes('generateContent')) return { status: 200, json: async () => ({}) };
    gemini.push(JSON.parse(opts.body));
    const r = geminiScript.length > 1 ? geminiScript.shift() : geminiScript[0];
    return { status: r.status, json: async () => r.body };
  };
  const reply = (type, text) => okBody(JSON.stringify(type === 'chat' ? { type: 'chat', reply: text } : { type: 'skip' }));

  class Coll extends Map {
    filter(fn) { const c = new Coll(); for (const [k, v] of this) if (fn(v, k)) c.set(k, v); return c; }
    some(fn) { for (const [k, v] of this) if (fn(v, k)) return true; return false; }
    find(fn) { for (const [k, v] of this) if (fn(v, k)) return v; return undefined; }
    map(fn) { return [...this].map(([k, v]) => fn(v, k)); }
    sort(fn) { return new Coll([...this].sort((a, b) => fn(a[1], b[1]))); }
  }
  const sent = []; const reacts = []; let created = [];
  const mkChannel = (id, name) => ({ id, name, type: 0, parentId: null, topic: null, members: new Coll(), isTextBased: () => true,
    sendTyping: async () => {}, send: async (p) => { sent.push({ ch: id, ...p }); return { delete: async () => {} }; },
    messages: { fetch: async () => channelFetchResult.v } });
  let channelFetchResult = { v: new Coll() };
  const chan = mkChannel(CH, 'general');
  const guild = { id: GUILD, name: 'LØST_GANG REUNIØN', memberCount: 30, ownerId: OWNER, createdTimestamp: 1e12, iconURL: () => null,
    channels: { cache: new Coll([[CH, chan], [BIG(20), mkChannel(BIG(20), 'welcome')], [BIG(21), mkChannel(BIG(21), 'logs')]]),
      create: async (o) => { created.push(o); const c = mkChannel(BIG(77), o.name); c.topic = o.topic; guild.channels.cache.set(c.id, c); return c; } },
    roles: { cache: new Coll([[GUILD, { id: GUILD, name: '@everyone', managed: false, position: 0 }], [BIG(30), { id: BIG(30), name: 'Level1', managed: false, position: 1 }]]) },
    members: { cache: new Coll() }, systemChannel: null };
  const userOf = (id, name, bot = false) => ({ id, username: name, displayName: name, bot, tag: `${name}#1`, displayAvatarURL: () => 'u' });
  const addedRoles = [];
  let mid = 1000;
  const mkMsg = (author, content, opts = {}) => {
    const mention = (opts.mentions || []);
    return { id: BIG(mid++), author, content, guild, channel: chan, attachments: new Coll(), reference: opts.reference || null,
      member: { displayName: author.displayName, permissions: { has: () => !!opts.admin }, roles: { cache: new Coll(), add: async (r) => { addedRoles.push(r.id); } } },
      mentions: { users: new Coll(mention.map((u) => [u.id, u])) },
      react: async (e) => { reacts.push(e); }, reply: async (p) => { sent.push({ replyTo: true, ...p }); return { delete: async () => {} }; } };
  };
  const bot = require('../index.js');
  const u1 = userOf(BIG(40), 'Ali'), u2 = userOf(BIG(41), 'Barnel'), u3 = userOf(BIG(42), 'Dost'), u4 = userOf(BIG(43), 'Zed'), botUser = userOf(BOT, 'Bot', true);
  guild.members.cache.set(u2.id, { displayName: 'Barnel' });
  const replies = () => sent.filter((s) => s.replyTo).map((s) => s.content);
  const reset = () => { sent.length = 0; reacts.length = 0; gemini.length = 0; };

  // A) mention par ek hi jawab
  geminiScript = [reply('chat', 'Theek hai bhai, bolo')];
  let m = mkMsg(u1, `<@${BOT}> kya haal hai`, { mentions: [botUser] });
  await bot.onMessage(m);
  check(replies().length === 1 && replies()[0] === 'Theek hai bhai, bolo', 'mention par AI ka jawab ek hi baar gaya');
  const sys = gemini[0].system_instruction.parts[0].text;
  check(sys.includes('LØST_GANG REUNIØN') && sys.includes('Level1') && sys.includes('Ali: <@') , 'AI ko server snapshot aur recent chat mila');
  check(gemini[0].generationConfig.responseMimeType === 'application/json', 'JSON mode chala');

  // B) wohi message dobara -> dobara jawab nahi
  const n = gemini.length; await bot.onMessage(m);
  check(gemini.length === n && replies().length === 1, 'duplicate event par dobara AI/jawab nahi');

  // C) doosra instance pehle jawab de chuka ho
  reset(); geminiScript = [reply('chat', 'main bhi bol doon')];
  m = mkMsg(u3, `<@${BOT}> sun to`, { mentions: [botUser] });
  const existing = new Coll([[BIG(900), { author: { id: BOT }, reference: { messageId: m.id } }]]);
  channelFetchResult.v = existing; await bot.onMessage(m); channelFetchResult.v = new Coll();
  check(replies().length === 0, 'doosre instance ka jawab pehle se tha, isliye duplicate nahi bheja');

  // D) AI limit lage -> saaf message, spam nahi
  reset(); geminiScript = [{ status: 429, body: { error: { message: 'quota' } } }];
  await bot.onMessage(mkMsg(u4, `<@${BOT}> hello`, { mentions: [botUser] }));
  check(replies().length === 1 && /limit/i.test(replies()[0]), 'AI ki limit par insani wajah ka message');
  await bot.onMessage(mkMsg(userOf(BIG(44), 'Q'), `<@${BOT}> hello`, { mentions: [botUser] }));
  check(replies().length === 1, '30 second ke andar dobara error message nahi (spam nahi)');

  bot.ai._block.clear();

  // E) AFK
  reset();
  await bot.onMessage(mkMsg(u2, 'afk toilet pe 10 min'));
  check(replies()[0].includes('AFK kar diya') && bot.data.afk[u2.id].reason === 'toilet pe 10 min', 'AFK set hua');
  await bot.onMessage(mkMsg(u3, `<@${u2.id}> kahan hai`, { mentions: [u2] }));
  check(replies().some((r) => r.includes('Barnel') && r.includes('AFK hai') && r.includes('toilet')), 'AFK member ko tag karne par bot ne bataya');
  await bot.onMessage(mkMsg(u2, 'wapas aa gaya bhai'));
  check(sent.some((s) => s.content && s.content.includes('Wapas aa gaye')) && !bot.data.afk[u2.id], 'AFK member wapas aaya to hata diya gaya');

  // F) proactive: AI skip de to chup
  reset(); geminiScript = [reply('skip')];
  bot.data.chat_channels = [CH];
  m = mkMsg(userOf(BIG(45), 'Eve'), 'yaar kya aaj raat game khelna hai?'); await bot.onMessage(m);
  check(gemini.length === 1 && replies().length === 0, 'AI ko bulaya gaya, usne skip kaha to bot chup raha');
  reset(); geminiScript = [reply('chat', 'Haan khelte hain 😄')];
  await bot.onMessage(mkMsg(userOf(BIG(46), 'Fay'), `<@${BOT}> ye kya`, { mentions: [botUser] }));

  // G) XP + level up + role reward
  reset(); const xpUser = userOf(BIG(50), 'Xper');
  bot.data.xp[xpUser.id] = { xp: 95, level: 0 };
  geminiScript = [reply('skip')];
  await bot.giveXp(mkMsg(xpUser, 'aaj bohat acha din tha'));
  check(bot.data.xp[xpUser.id].level === 1 && sent.some((s) => /level|Level/.test(s.content || '') && s.content.includes(`<@${xpUser.id}>`)), 'XP se level up hua aur message gaya');
  check(addedRoles.includes(BIG(30)), 'level reward role mili');

  // H) slash commands
  const mkInt = (name, o = {}) => { const r = []; return { commandName: name, user: o.user || u1, guild, channel: chan, channelId: CH, member: { permissions: { has: () => false }, roles: { cache: new Coll() } }, replied: false, deferred: false, r,
    options: { getString: (k) => (o.str || {})[k], getUser: () => o.target || null, getSubcommand: () => o.sub, getChannel: (k) => (o.ch || {})[k], getRole: () => o.role, getInteger: () => o.int },
    reply: async (p) => { r.push(p); return { react: async () => {} }; }, deferReply: async () => {}, editReply: async (p) => { r.push(p); }, followUp: async (p) => { r.push(p); } }; };
  bot.ai._block.clear();
  geminiScript = [okBody('ask ka jawab')];
  let i = mkInt('ask', { str: { sawal: 'kya hai' } }); await bot.onCommand(i);
  check(i.r[0].content === 'ask ka jawab', '/ask kaam kiya');
  i = mkInt('jarvis', { sub: 'setlog', ch: { channel: { id: BIG(99) } } }); await bot.onCommand(i);
  check(i.r[0].content.includes('Owner ke liye') && bot.data.log_channel === BIG(21), 'owner na ho to /jarvis band');
  i = mkInt('jarvis', { sub: 'setlog', user: userOf(OWNER, 'Salar'), ch: { channel: { id: BIG(99) } } }); await bot.onCommand(i);
  check(bot.data.log_channel === BIG(99), 'owner ka /jarvis setlog chala, 19-digit ID bilkul sahi');
  i = mkInt('rank', { target: xpUser }); await bot.onCommand(i);
  check(/level 1/.test(i.r[0]) , '/rank sahi level dikhata hai');
  i = mkInt('leaderboard'); await bot.onCommand(i);
  check(i.r[0].embeds[0].d.description.includes(xpUser.id), '/leaderboard me XP wala member');
  i = mkInt('jarvis', { sub: 'aitest', user: userOf(OWNER, 'Salar') }); geminiScript = [okBody('ok')]; await bot.onCommand(i);
  check(i.r[0].includes('Gemini chal raha hai') && !i.r[0].includes('K1'), '/jarvis aitest chala, key nahi dikhi');

  // I) welcome / leave
  reset();
  const mem = { id: BIG(60), displayName: 'Naya', user: userOf(BIG(60), 'Naya'), guild, displayAvatarURL: () => 'u', roles: { add: async () => {} } };
  await new Promise((r) => { bot.client.emit('guildMemberAdd', mem); setTimeout(r, 50); });
  const w = sent.find((s) => s.embeds);
  check(w && w.content === `<@${BIG(60)}>` && w.embeds[0].d.title.includes('Naya') && w.embeds[0].d.description.includes('LØST_GANG REUNIØN'), 'welcome card: naam, server aur bot ka mention');
  reset();
  await new Promise((r) => { bot.client.emit('guildMemberRemove', { ...mem, user: mem.user }); setTimeout(r, 50); });
  check(sent.some((s) => s.embeds && s.embeds[0].d.title.includes('chala gaya')), 'leave card gaya');

  // J) ticket
  const ti = { guild, user: u1, customId: 'lgm_ticket_open', replied: false, deferred: false, out: [],
    reply: async (p) => { ti.out.push(p); }, deferReply: async () => {}, editReply: async (p) => { ti.out.push(p); } };
  bot.data.staff_role = BIG(30);
  await new Promise((r) => { bot.client.emit('interactionCreate', Object.assign(ti, { isChatInputCommand: () => false, isButton: () => true })); setTimeout(r, 80); });
  check(created.length === 1 && created[0].topic === `ticket:${u1.id}` && created[0].permissionOverwrites.length >= 4, 'ticket channel private overwrites ke saath bana');
  ti.out.length = 0;
  await new Promise((r) => { bot.client.emit('interactionCreate', Object.assign(ti, {})); setTimeout(r, 80); });
  check(ti.out.some((o) => String(o.content || o).includes('pehle se khula')), 'duplicate ticket nahi banta');

  console.log('\nFAILED:', fails.length ? fails : 'koi nahi');
  process.exit(fails.length ? 1 : 0);
})().catch((e) => { console.log('TEST CRASH:', e); process.exit(2); });
