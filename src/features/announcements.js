'use strict';
const { EmbedBuilder } = require('discord.js');
const rt = require('../core/runtime');
const { data, save } = require('../database/database');
const { nowSec, randInt, NO_MENTIONS } = require('../utils/helpers');
const logger = require('../utils/logger');

function scheduleAnnouncement(guildId, channelId, text, at, ping) {
  const used = new Set(data.scheduled_announcements.map((x) => x.id));
  let sid = randInt(1000, 9999);
  while (used.has(sid)) sid = randInt(1000, 9999);
  data.scheduled_announcements.push({ id: sid, guild_id: guildId, channel_id: channelId, text, at: Math.floor(at), ping: ping || null });
  save();
  return sid;
}

async function sendAnnouncement(channel, text, ping) {
  const e = new EmbedBuilder().setTitle('📢 Announcement').setDescription(String(text).slice(0, 3500)).setColor(0x3498DB).setTimestamp(new Date());
  const content = { everyone: '@everyone', here: '@here' }[ping];
  return channel.send({ content: content || undefined, embeds: [e], allowedMentions: content ? { parse: ['everyone'] } : NO_MENTIONS });
}

/** Called every 30 seconds. */
async function announceTick() {
  const now = nowSec();
  const due = data.scheduled_announcements.filter((a) => a.at <= now);
  if (!due.length) return;
  data.scheduled_announcements = data.scheduled_announcements.filter((a) => a.at > now); // remove first: no repeat on failure
  save();
  for (const a of due) {
    const g = rt.client.guilds.cache.get(a.guild_id);
    const ch = g && g.channels.cache.get(a.channel_id);
    if (!ch || !ch.isTextBased()) continue;
    try { await sendAnnouncement(ch, a.text, a.ping); } catch (e) { logger.warn('Scheduled announcement fail:', e.message); }
  }
}

module.exports = { scheduleAnnouncement, sendAnnouncement, announceTick };
