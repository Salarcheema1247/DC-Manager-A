'use strict';
const { PermissionFlagsBits } = require('discord.js');
const cfg = require('../config/config');
const rt = require('../core/runtime');

const isOwnerId = (id) => String(id) === cfg.OWNER_ID;

/** Owner or a member with the Administrator permission. */
function isAdminMember(member) {
  if (!member) return false;
  if (isOwnerId(member.id)) return true;
  return Boolean(member.permissions && member.permissions.has(PermissionFlagsBits.Administrator));
}

/**
 * Why a member must NEVER be punished (timeout) by the bot, or null if allowed.
 * Covers: itself, the configured owner, the server owner, administrators and members
 * whose top role is >= the bot's top role (Discord hierarchy).
 */
function protectionReason(member) {
  if (!member) return 'member nahi mila';
  const guild = member.guild;
  const me = guild.members.me;
  if (rt.client && rt.client.user && member.id === rt.client.user.id) return 'bot khud';
  if (isOwnerId(member.id)) return 'bot owner (protected)';
  if (member.id === guild.ownerId) return 'server owner (protected)';
  if (member.permissions && member.permissions.has(PermissionFlagsBits.Administrator)) return 'protected administrator';
  if (!me) return 'bot guild me nahi mila';
  if (member.roles.highest.comparePositionTo(me.roles.highest) >= 0) return 'member ka role mere role se upar ya barabar hai (Discord hierarchy)';
  return null;
}

/** Can the bot send messages (and embeds) in this channel? */
function canSend(channel) {
  try {
    const me = channel.guild && channel.guild.members.me;
    if (!me) return true;
    const p = channel.permissionsFor(me);
    return Boolean(p && p.has(PermissionFlagsBits.ViewChannel) && p.has(PermissionFlagsBits.SendMessages));
  } catch { return false; }
}

module.exports = { isOwnerId, isAdminMember, protectionReason, canSend };
