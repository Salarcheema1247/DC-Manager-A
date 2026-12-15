'use strict';
// Plain-object fakes of the small part of the discord.js API that the bot uses.
const { PermissionFlagsBits } = require('discord.js');

let seq = 200000000000000000n;
const nextId = () => String(seq++);

function makeGuild({ name = 'Test Guild', ownerId = '500000000000000001' } = {}) {
  const guild = { id: nextId(), name, ownerId, memberCount: 10, systemChannel: null, calls: [] };
  guild.members = { cache: new Map(), fetch: async (id) => guild.members.cache.get(id) || null, me: null,
    ban: async (m, o) => { guild.calls.push(['ban', m.id, o]); }, unban: async () => {} };
  guild.channels = { cache: new Map(), create: async () => ({ id: nextId(), name: 'x' }) };
  guild.roles = { cache: new Map(), everyone: { id: guild.id } };
  guild.iconURL = () => null;
  const me = makeMember(guild, { id: '999000000000000001', name: 'Jarvis', pos: 50, all: true });
  guild.members.me = me;
  return guild;
}

function makeMember(guild, { id = nextId(), name = 'user', pos = 1, admin = false, all = false, perms = [] } = {}) {
  const calls = { timeout: [], kick: [], send: [], roles: [] };
  const m = {
    id, guild, calls, displayName: name, joinedTimestamp: Date.now() - 1e9, communicationDisabledUntilTimestamp: null,
    user: { id, username: name, tag: `${name}#0001`, bot: false, createdTimestamp: Date.now() - 1e10 },
    permissions: { has: (f) => all || admin || (f === PermissionFlagsBits.Administrator ? admin : perms.includes(f)) },
    roles: { highest: { pos, comparePositionTo: (o) => pos - o.pos }, cache: new Map() },
    timeout: async (ms, reason) => { calls.timeout.push([ms, reason]); m.communicationDisabledUntilTimestamp = ms ? Date.now() + ms : null; },
    kick: async (reason) => { calls.kick.push(reason); },
    send: async (o) => { calls.send.push(o); return { id: nextId(), channelId: nextId() }; },
    displayAvatarURL: () => 'http://x/a.png',
  };
  guild.members.cache.set(id, m);
  return m;
}

function makeChannel(guild, { nsfw = false } = {}) {
  const ch = { id: nextId(), guildId: guild.id, guild, nsfw, parent: null, sent: [], type: 0 };
  ch.messages = { cache: new Map(), fetch: async () => ({ size: 0, some: () => false, values: () => [] }) };
  ch.send = async (o) => { const msg = { id: nextId(), channelId: ch.id, content: o.content, delete: async () => {} }; ch.sent.push(o); return msg; };
  ch.sendTyping = async () => {};
  ch.permissionsFor = () => ({ has: () => true });
  ch.isTextBased = () => true;
  guild.channels.cache.set(ch.id, ch);
  return ch;
}

let mid = 700000000000000000n;
function makeMessage({ guild, channel, member, content, mentions = [], attachments = [] }) {
  const m = {
    id: String(mid++), content, author: member.user, member, guild, channel, channelId: channel.id, webhookId: null, reference: null,
    attachments: new Map(attachments.map((a, i) => [String(i), a])), replies: [], deleted: false, reactions: [],
    mentions: { users: new Map(mentions.map((u) => [u.id, u])), repliedUser: null },
  };
  m.delete = async () => { m.deleted = true; };
  m.react = async (e) => { m.reactions.push(e); };
  m.reply = async (o) => { m.replies.push(typeof o === 'string' ? { content: o } : o); return { id: String(mid++), channelId: channel.id, delete: async () => {} }; };
  return m;
}

function makeClient(guild, ownerId) {
  const ownerDMs = [];
  const owner = { id: ownerId, send: async (o) => { ownerDMs.push(o); return { id: nextId(), channelId: nextId(), channel: { id: nextId() } }; } };
  const client = {
    user: { id: '999000000000000001', tag: 'Jarvis#0001' }, ws: { ping: 10 },
    users: { cache: new Map([[ownerId, owner]]), fetch: async () => owner },
    channels: { cache: new Map(), fetch: async () => null },
    guilds: { cache: new Map([[guild.id, guild]]) },
  };
  return { client, owner, ownerDMs };
}

module.exports = { makeGuild, makeMember, makeChannel, makeMessage, makeClient, nextId };
