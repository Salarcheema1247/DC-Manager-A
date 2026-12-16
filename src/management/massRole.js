'use strict';
/** Give/remove ONE role for all members (paced for Discord rate limits). Used by /roleall and AI plans. */
const { PermissionFlagsBits } = require('discord.js');
const { sleep } = require('../utils/helpers');

const POWERFUL = [PermissionFlagsBits.Administrator, PermissionFlagsBits.ManageGuild, PermissionFlagsBits.ManageRoles,
  PermissionFlagsBits.BanMembers, PermissionFlagsBits.KickMembers, PermissionFlagsBits.ManageChannels];
const running = new Set();

/** Returns an error text if the bot must not hand out this role, else null. */
function roleProblem(guild, role) {
  const me = guild.members.me;
  if (!role) return 'role nahi mila';
  if (role.id === guild.id) return '@everyone par ye nahi hota';
  if (role.managed) return 'ye bot/integration wali managed role hai';
  if (role.comparePositionTo(me.roles.highest) >= 0) return 'ye role mere role se upar/barabar hai (Discord hierarchy: bot ka role upar karo)';
  if (POWERFUL.some((p) => role.permissions.has(p))) return 'is role me admin/manage jaisi powerful permissions hain, mass-assign allowed nahi';
  if (!me.permissions.has(PermissionFlagsBits.ManageRoles)) return 'bot ke paas Manage Roles permission nahi';
  return null;
}

/** @returns {Promise<{ok:number, skipped:number, failed:number}>} */
async function massRole(guild, role, mode = 'add', includeBots = false, onProgress = null) {
  const bad = roleProblem(guild, role);
  if (bad) throw new Error(bad);
  if (running.has(guild.id)) throw new Error('is server me pehle se ek mass-role kaam chal raha hai');
  running.add(guild.id);
  const res = { ok: 0, skipped: 0, failed: 0 };
  try {
    await guild.members.fetch();
    const me = guild.members.me;
    const targets = [...guild.members.cache.values()].filter((m) => (includeBots || !m.user.bot));
    for (let n = 0; n < targets.length; n += 1) {
      const m = targets[n];
      const has = m.roles.cache.has(role.id);
      if ((mode === 'add' && has) || (mode === 'remove' && !has) || m.id === guild.ownerId || m.roles.highest.comparePositionTo(me.roles.highest) >= 0) { res.skipped += 1; continue; }
      try {
        if (mode === 'add') await m.roles.add(role, 'Mass role (owner)'); else await m.roles.remove(role, 'Mass role (owner)');
        res.ok += 1;
      } catch { res.failed += 1; }
      await sleep(350);
      if (onProgress && n % 100 === 99) onProgress(n + 1, targets.length, res);
    }
  } finally { running.delete(guild.id); }
  return res;
}

module.exports = { massRole, roleProblem };
