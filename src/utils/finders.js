'use strict';
const { ChannelType } = require('discord.js');
const cfg = require('../config/config');

function refId(ref) {
  const m = String(ref || '').trim().match(/^<?[@#]?!?&?(\d{15,25})>?$/);
  return m ? m[1] : null;
}

const textLike = (c) => c.type === ChannelType.GuildText || c.type === ChannelType.GuildAnnouncement;
const voiceLike = (c) => c.type === ChannelType.GuildVoice || c.type === ChannelType.GuildStageVoice;

function squash(t) { return String(t).toLowerCase().replace(/[^a-z0-9\u0600-\u06ff]/g, ''); }

function findChannel(guild, ref, kinds = ['text', 'voice', 'category']) {
  ref = String(ref || '').trim();
  const pools = [];
  for (const c of guild.channels.cache.values()) {
    if (kinds.includes('text') && textLike(c)) pools.push(c);
    else if (kinds.includes('voice') && voiceLike(c)) pools.push(c);
    else if (kinds.includes('category') && c.type === ChannelType.GuildCategory) pools.push(c);
  }
  const id = refId(ref);
  if (id) return pools.find((c) => c.id === id) || null;
  const low = ref.toLowerCase();
  const norm = low.replace(/ /g, '-');
  const hit = pools.find((c) => [low, norm].includes(c.name.toLowerCase()));
  if (hit) return hit;
  const want = squash(ref);
  if (!want) return null;
  const exact = pools.filter((c) => squash(c.name) === want);
  if (exact.length === 1) return exact[0];
  const part = pools.filter((c) => squash(c.name).includes(want));
  return part.length === 1 ? part[0] : null;
}

function findRole(guild, ref) {
  const roles = [...guild.roles.cache.values()].filter((r) => r.id !== guild.id);
  const id = refId(ref);
  if (id) return roles.find((r) => r.id === id) || null;
  const low = String(ref || '').trim().toLowerCase();
  return roles.find((r) => r.name.toLowerCase() === low) || null;
}

async function findMember(guild, ref) {
  const id = refId(ref);
  if (id) {
    return guild.members.cache.get(id) || (await guild.members.fetch(id).catch(() => null));
  }
  const low = String(ref || '').trim().toLowerCase().replace(/^@/, '');
  if (!low) return null;
  const all = [...guild.members.cache.values()];
  const exact = all.filter((m) => [m.displayName.toLowerCase(), m.user.username.toLowerCase()].includes(low));
  if (exact.length === 1) return exact[0];
  if (!exact.length) {
    const starts = all.filter((m) => m.displayName.toLowerCase().startsWith(low) || m.user.username.toLowerCase().startsWith(low));
    if (starts.length === 1) return starts[0];
  }
  return null;
}

/** Guild that owner commands refer to when used in DM. */
function ownerGuild(client, message) {
  if (message.guild) return message.guild;
  return client.guilds.cache.find((g) => g.members.cache.has(cfg.OWNER_ID)) || client.guilds.cache.first() || null;
}

module.exports = { refId, findChannel, findRole, findMember, ownerGuild, textLike, voiceLike };
