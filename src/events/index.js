'use strict';
const { Events } = require('discord.js');
const rt = require('../core/runtime');
const h = require('./handlers');
const { onMessageCreate } = require('./messageCreate');
const { handleInteraction, addons } = require('../commands');
const cfg = require('../config/config');
const logger = require('../utils/logger');

/** Wrap so a handler error is logged and never crashes the bot. */
const safe = (name, fn) => async (...args) => {
  if (rt.shuttingDown) return;
  try { await fn(...args); } catch (e) { logger.error(`${name} handler error:`, e); }
};

/** Registers every handler exactly once (no duplicate listeners, even if called twice). */
function registerEvents(client) {
  if (rt.handlersRegistered) return;
  rt.handlersRegistered = true;
  client.once(Events.ClientReady, safe('ready', h.onReady));
  client.on(Events.MessageCreate, safe('messageCreate', onMessageCreate));
  client.on(Events.MessageUpdate, safe('messageUpdate', h.onMessageUpdate));
  client.on(Events.GuildMemberAdd, safe('guildMemberAdd', h.onMemberAdd));
  client.on(Events.GuildMemberRemove, safe('guildMemberRemove', h.onMemberRemove));
  client.on(Events.VoiceStateUpdate, safe('voiceStateUpdate', h.onVoiceState));
  client.on(Events.InteractionCreate, safe('interactionCreate', handleInteraction));
  if (cfg.PRESENCE_INTENT) client.on(Events.PresenceUpdate, safe('presenceUpdate', h.onPresence));
  for (const a of addons) for (const [name, fn] of Object.entries(a.events || {})) client.on(Events[name.charAt(0).toUpperCase() + name.slice(1)] || name, safe(name, fn));
  client.on(Events.Error, (e) => logger.error('Client error:', e));
  client.on(Events.Warn, (m) => logger.warn('Client warn:', m));
  client.on(Events.ShardDisconnect, (ev, id) => logger.warn(`Shard ${id} disconnected (code ${ev && ev.code}); discord.js reconnect karega.`));
  client.on(Events.ShardReconnecting, (id) => logger.info(`Shard ${id} reconnecting...`));
}

module.exports = { registerEvents };
