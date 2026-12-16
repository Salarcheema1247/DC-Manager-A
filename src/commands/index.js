'use strict';
/** Command registry + interaction router. Owner-only commands are enforced here, in code, for every path. */
const { MessageFlags } = require('discord.js');
const general = require('./generalCommands');
const mod = require('./moderationCommands');
const panel = require('./panel');
const { handleApprovalButton } = require('../moderation/approval');
const { openTicket, closeTicket } = require('../features/tickets');
const { isOwnerId } = require('../utils/permissions');
const logger = require('../utils/logger');

const EPH = { flags: MessageFlags.Ephemeral };

const definitions = () => [...general.definitions, mod.definition, panel.definition].map((d) => d.toJSON());

async function safeReply(i, content) {
  try {
    if (i.replied || i.deferred) await i.followup({ content, ...EPH });
    else await i.reply({ content, ...EPH });
  } catch { /* interaction expired */ }
}

async function handleInteraction(i) {
  try {
    if (i.isChatInputCommand()) {
      if (!i.guild) { await i.reply({ content: 'Ye command sirf server me chalta hai.', ...EPH }); return; }
      if (['jarvis', 'panel'].includes(i.commandName) && !isOwnerId(i.user.id)) {
        await i.reply({ content: '🔒 Ye command sirf Owner ke liye hai.', ...EPH }); return;
      }
      if (i.commandName === 'panel') { await panel.openPanel(i); return; }
      if (i.commandName === 'jarvis') {
        const fn = mod.subs[i.options.getSubcommand()];
        if (fn) await fn(i);
        return;
      }
      const fn = general.handlers[i.commandName];
      if (fn) await fn(i);
      return;
    }
    const id = i.customId || '';
    if (id.startsWith('pnl:')) {
      if (!isOwnerId(i.user.id)) { await i.reply({ content: '🔒 Ye panel sirf Owner ke liye hai.', ...EPH }); return; }
      await panel.handlePanelInteraction(i); return;
    }
    if (id === 'jv_approve' || id === 'jv_reject') { await handleApprovalButton(i); return; }
    if (id === 'lgm_ticket_open') { await openTicket(i); return; }
    if (id === 'lgm_ticket_close') { await closeTicket(i); return; }
  } catch (e) {
    logger.error('Interaction error:', e);
    await safeReply(i, '⚠️ Kuch masla ho gaya.');
  }
}

module.exports = { definitions, handleInteraction };
