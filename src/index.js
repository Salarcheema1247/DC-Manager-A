'use strict';
/**
 * DC AI Manager (Jarvis) - Node.js entry point.
 * Validates the environment, takes a single-instance lock, starts the health server, connects to Discord,
 * and shuts down cleanly (data is always saved).
 */
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { Client, GatewayIntentBits, Partials, Options } = require('discord.js');
const cfg = require('./config/config');
const logger = require('./utils/logger');

const { errors, warnings } = cfg.validateEnv();
warnings.forEach((w) => logger.warn(w));
if (errors.length) {
  errors.forEach((e) => logger.error(e));
  logger.error('.env / hosting environment variables theek karo (README dekho) aur dobara start karo.');
  process.exit(1);
}

const rt = require('./core/runtime');
const db = require('./database/database');
const { registerEvents } = require('./events');

// ------------------------------------------------------------ single instance lock
const lockFile = path.join(path.dirname(cfg.DATA_FILE), 'bot.lock');
function acquireLock() {
  let pid = 0;
  try { pid = parseInt(fs.readFileSync(lockFile, 'utf8'), 10) || 0; } catch { /* no lock file */ }
  if (pid && pid !== process.pid) {
    let alive = false;
    try { process.kill(pid, 0); alive = true; } catch (e) { alive = e.code === 'EPERM'; }
    if (alive) {
      logger.error(`Doosra bot instance (pid ${pid}) pehle se chal raha hai. Is wale ko band kar raha hoon.`);
      process.exit(1);
    }
  }
  try { fs.writeFileSync(lockFile, String(process.pid)); } catch (e) { logger.warn('Lock file nahi likhi ja saki:', e.message); }
}
acquireLock();
const releaseLock = () => { try { if (fs.readFileSync(lockFile, 'utf8') === String(process.pid)) fs.unlinkSync(lockFile); } catch { /* ignore */ } };

// ------------------------------------------------------------ discord client
const intents = [GatewayIntentBits.Guilds, GatewayIntentBits.GuildMembers, GatewayIntentBits.GuildMessages,
  GatewayIntentBits.MessageContent, GatewayIntentBits.GuildVoiceStates, GatewayIntentBits.DirectMessages, GatewayIntentBits.GuildMessageReactions];
if (cfg.PRESENCE_INTENT) intents.push(GatewayIntentBits.GuildPresences);

const client = new Client({
  intents,
  partials: [Partials.Channel, Partials.Message, Partials.Reaction, Partials.User],
  allowedMentions: { parse: [], repliedUser: false }, // nothing pings unless a handler explicitly allows it
  makeCache: Options.cacheWithLimits({ ...Options.DefaultMakeCacheSettings, MessageManager: 100, ReactionManager: 0 }),
  sweepers: { ...Options.DefaultSweeperSettings, messages: { interval: 3600, lifetime: 1800 } },
});
rt.client = client;
registerEvents(client);

// ------------------------------------------------------------ health endpoint (hosting panels)
let server = null;
if (cfg.PORT) {
  server = http.createServer((req, res) => {
    if (req.url === '/' || req.url === '/health') { res.writeHead(200, { 'content-type': 'text/plain; charset=utf-8' }); res.end('Lost_Gang Manager zinda hai'); }
    else { res.writeHead(404); res.end(); }
  });
  server.on('error', (e) => logger.warn('Health server error:', e.message));
  server.listen(Number(cfg.PORT), '0.0.0.0', () => logger.info(`Web server chal raha hai, port ${cfg.PORT}`));
}

// ------------------------------------------------------------ shutdown + crash safety
let closing = false;
async function shutdown(signal, code = 0) {
  if (closing) return;
  closing = true;
  rt.shuttingDown = true;
  logger.info(`${signal} mila, data save karke band ho raha hoon...`);
  try { db.save(); } catch (e) { logger.error('Final save fail:', e); }
  try { if (server) server.close(); await client.destroy(); } catch { /* ignore */ }
  releaseLock();
  process.exit(code);
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('unhandledRejection', (e) => logger.error('Unhandled rejection (bot chalta rahega):', e));
process.on('uncaughtException', (e) => {
  logger.error('Uncaught exception:', e);
  try { db.save(); } catch { /* ignore */ }
  // Recoverable runtime errors are logged; only a broken state would need a restart by the host.
});

client.login(cfg.TOKEN).catch((e) => {
  logger.error('Discord login fail (DISCORD_TOKEN check karo):', e.message);
  shutdown('login-failure', 1);
});
