'use strict';
/**
 * Server-management tools (plan executor + undo). Used for owner/admin AI plans and for owner-approved BAN/KICK.
 * Every action re-checks bot permissions and the Discord role hierarchy.
 */
const { ChannelType, PermissionFlagsBits } = require('discord.js');
const cfg = require('../config/config');
const { data, save } = require('../database/database');
const { ACTIONS, SAFE_PERMS, describe } = require('./plans');
const { findChannel, findRole, findMember } = require('../utils/finders');
const { logIncident } = require('../moderation/incidents');
const { applyTimeout } = require('../moderation/timeout');
const { scheduleAnnouncement, sendAnnouncement } = require('../features/announcements');
const { sleep, nowSec, chunkText, NO_MENTIONS, isForbidden, isNotFound, isDiscordError } = require('../utils/helpers');
const logger = require('../utils/logger');

class ActionError extends Error {}
const REASON = 'Jarvis approved action';

class ExecCtx {
  constructor(guild, channel) {
    this.guild = guild;
    this.channel = channel;
    this.me = guild.members.me;
    this.categories = new Map();
    this.undo = [];
    this.irreversible = [];
  }
}

const aboveOrEqualMe = (ctx, role) => role.comparePositionTo(ctx.me.roles.highest) >= 0;

function checkTargetMember(ctx, member) {
  if (member.id === cfg.OWNER_ID || member.id === ctx.guild.ownerId) throw new ActionError('server Owner par ye action allowed nahi');
  if (member.id === ctx.me.id) throw new ActionError('main khud par ye action nahi kar sakta');
  if (aboveOrEqualMe(ctx, member.roles.highest)) throw new ActionError('us member ka role mere role se upar ya barabar hai (Discord hierarchy). Mera role upar karo');
}

function resolveCategory(ctx, name) {
  if (!name) return { cat: null, note: '' };
  const cat = ctx.categories.get(String(name).toLowerCase()) || findChannel(ctx.guild, name, ['category']);
  if (cat) return { cat, note: '' };
  return { cat: null, note: ` (category \`${name}\` nahi mili, bina category ke bana di)` };
}

const POWERFUL = [PermissionFlagsBits.Administrator, PermissionFlagsBits.ManageGuild, PermissionFlagsBits.ManageRoles,
  PermissionFlagsBits.BanMembers, PermissionFlagsBits.KickMembers, PermissionFlagsBits.ManageChannels];

async function needMember(g, ref) {
  const m = await findMember(g, ref);
  if (!m) throw new ActionError(`member \`${ref}\` nahi mila (mention ya id use karo)`);
  return m;
}

async function runAction(ctx, a) {
  const g = ctx.guild; const me = ctx.me; const k = a.action;
  const spec = ACTIONS[k];
  if (spec.perm && !me.permissions.has(PermissionFlagsBits[spec.perm])) throw new ActionError(`bot ke paas \`${spec.perm}\` permission nahi`);

  if (k === 'create_category') {
    const obj = await g.channels.create({ name: a.name, type: ChannelType.GuildCategory, reason: REASON });
    ctx.categories.set(a.name.toLowerCase(), obj);
    ctx.undo.push({ type: 'category', id: obj.id, name: obj.name });
    return `Category \`${obj.name}\` bani`;
  }
  if (k === 'create_text_channel' || k === 'create_voice_channel') {
    const { cat, note } = resolveCategory(ctx, a.category);
    if (k === 'create_text_channel') {
      const obj = await g.channels.create({ name: a.name, type: ChannelType.GuildText, parent: cat ? cat.id : undefined, topic: a.topic || undefined, reason: REASON });
      ctx.undo.push({ type: 'text', id: obj.id, name: obj.name });
      return `Text channel \`${obj.name}\` bana${note}`;
    }
    const obj = await g.channels.create({ name: a.name, type: ChannelType.GuildVoice, parent: cat ? cat.id : undefined, reason: REASON });
    ctx.undo.push({ type: 'voice', id: obj.id, name: obj.name });
    return `Voice channel \`${obj.name}\` bana${note}`;
  }
  if (k === 'create_role') {
    const obj = await g.roles.create({ name: a.name, reason: REASON });
    ctx.undo.push({ type: 'role', id: obj.id, name: obj.name });
    return `Role \`${obj.name}\` bana`;
  }

  if (spec.setting) {
    let obj;
    if (k === 'set_auto_role') {
      obj = findRole(g, a.target);
      if (!obj) throw new ActionError(`role \`${a.target}\` nahi mila`);
      if (aboveOrEqualMe(ctx, obj)) throw new ActionError('ye role mere role se upar hai, main nahi de sakta');
    } else {
      obj = findChannel(g, a.target, ['text']);
      if (!obj) throw new ActionError(`text channel \`${a.target}\` nahi mila`);
    }
    ctx.undo.push({ type: 'setting', key: spec.setting, old: data[spec.setting] });
    data[spec.setting] = obj.id;
    return `\`${spec.setting}\` ab ${obj.name} par set hai`;
  }

  if (k === 'announce') {
    const ch = a.target ? findChannel(g, a.target, ['text'])
      : (data.announce_channel ? g.channels.cache.get(data.announce_channel) : ctx.channel);
    if (!ch) throw new ActionError('announcement channel nahi mila');
    if (a.in_minutes) {
      const sid = scheduleAnnouncement(g.id, ch.id, a.text, nowSec() + a.in_minutes * 60, null);
      ctx.undo.push({ type: 'schedule', id: sid });
      return `Announcement #${sid} ${a.in_minutes} min baad <#${ch.id}> me jayegi`;
    }
    const msg = await sendAnnouncement(ch, a.text, null);
    ctx.undo.push({ type: 'message', channel_id: ch.id, id: msg.id });
    return `Announcement <#${ch.id}> me bhej di`;
  }

  if (['warn_member', 'timeout_member', 'kick_member', 'ban_member'].includes(k)) {
    const member = await needMember(g, a.target);
    if (k !== 'warn_member') checkTargetMember(ctx, member);
    const reason = a.reason || REASON;
    if (k === 'warn_member') {
      const { warnMember } = require('../moderation/warnings'); // lazy: avoids circular require
      const t = await warnMember(member, null, ctx.channel, reason);
      ctx.undo.push({ type: 'warn', member_id: member.id, t });
      return `${member.displayName} ko warning di`;
    }
    if (k === 'timeout_member') {
      const res = await applyTimeout(member, a.minutes || 10, reason);
      if (!res.ok) throw new ActionError(res.why);
      ctx.undo.push({ type: 'timeout', member_id: member.id });
      logIncident(g, 'manual', member, ctx.channel, 'timeout', reason);
      return `${member.displayName} ko ${res.minutes} min timeout diya`;
    }
    if (k === 'kick_member') {
      const name = member.displayName;
      await member.kick(reason);
      logIncident(g, 'manual', member, ctx.channel, 'kick', reason);
      ctx.irreversible.push(`${name} kick hua (wapas nahi aa sakta jab tak khud join na kare)`);
      return `${name} ko kick kiya`;
    }
    const name = member.displayName;
    await g.members.ban(member, { reason, deleteMessageSeconds: 0 });
    ctx.undo.push({ type: 'ban', user_id: member.id });
    logIncident(g, 'manual', member, ctx.channel, 'ban', reason);
    return `${name} ban kiya`;
  }

  if (k === 'give_role' || k === 'remove_role') {
    const member = await needMember(g, a.target);
    const role = findRole(g, a.role);
    if (!role) throw new ActionError(`role \`${a.role}\` nahi mila`);
    if (role.managed || aboveOrEqualMe(ctx, role)) throw new ActionError('ye role managed hai ya mere role se upar/barabar hai (Discord hierarchy). Mera role upar karo');
    if (member.id !== g.ownerId && aboveOrEqualMe(ctx, member.roles.highest)) throw new ActionError('us member ka role mere role se upar ya barabar hai (Discord hierarchy)');
    if (POWERFUL.some((p) => role.permissions.has(p))) {
      throw new ActionError('is role mein admin/manage jaisi powerful permissions hain, main khud nahi deta/leta. `/jarvis giverole` ya Discord se khud karo');
    }
    if (k === 'give_role') {
      if (member.roles.cache.has(role.id)) return `${member.displayName} ke paas \`${role.name}\` pehle se hai`;
      await member.roles.add(role, REASON);
      ctx.undo.push({ type: 'role_given', member_id: member.id, role_id: role.id, name: role.name });
      return `${member.displayName} ko \`${role.name}\` role de diya`;
    }
    if (!member.roles.cache.has(role.id)) return `${member.displayName} ke paas \`${role.name}\` tha hi nahi`;
    await member.roles.remove(role, REASON);
    ctx.undo.push({ type: 'role_removed', member_id: member.id, role_id: role.id, name: role.name });
    return `${member.displayName} se \`${role.name}\` role le liya`;
  }

  if (k === 'delete_messages') {
    const who = a.target ? await needMember(g, a.target) : null;
    const tch = a.channel ? findChannel(g, a.channel, ['text']) : ctx.channel;
    if (!tch || !tch.messages) throw new ActionError(`text channel \`${a.channel}\` nahi mila`);
    const picked = [];
    let before;
    for (let page = 0; page < 2 && picked.length < a.count; page += 1) {
      const batch = await tch.messages.fetch({ limit: 100, ...(before ? { before } : {}) });
      if (!batch.size) break;
      for (const m of batch.values()) if (!who || m.author.id === who.id) picked.push(m.id);
      before = batch.last().id;
    }
    const ids = picked.slice(0, a.count);
    const deleted = ids.length ? await tch.bulkDelete(ids, true) : { size: 0 };
    data.stats.deleted += deleted.size;
    ctx.irreversible.push(`${deleted.size} messages delete hue`);
    return `${deleted.size} messages delete kiye`;
  }

  if (k === 'delete_role') {
    const role = findRole(g, a.target);
    if (!role) throw new ActionError(`role \`${a.target}\` nahi mila`);
    if (role.managed || aboveOrEqualMe(ctx, role)) throw new ActionError('ye role managed hai ya mere role se upar hai');
    const name = role.name;
    await role.delete(REASON);
    ctx.irreversible.push(`role \`${name}\` delete hua`);
    return `Role \`${name}\` delete kiya`;
  }
  if (k === 'delete_channel' || k === 'delete_category') {
    const kinds = k === 'delete_category' ? ['category'] : ['text', 'voice'];
    const ch = findChannel(g, a.target, kinds);
    if (!ch) throw new ActionError(`\`${a.target}\` nahi mila`);
    const name = ch.name;
    await ch.delete(REASON);
    ctx.irreversible.push(`\`${name}\` delete hua`);
    return `\`${name}\` delete kiya`;
  }
  if (k === 'send_message') {
    const ch = a.target ? findChannel(g, a.target, ['text']) : ctx.channel;
    if (!ch || !ch.send) throw new ActionError(`text channel \`${a.target}\` nahi mila`);
    if (ch.guild && !ch.permissionsFor(me).has(PermissionFlagsBits.SendMessages)) throw new ActionError(`<#${ch.id}> me mere paas message bhejne ki permission nahi`);
    const msg = await ch.send({ content: a.text, allowedMentions: NO_MENTIONS });
    ctx.undo.push({ type: 'message', channel_id: ch.id, id: msg.id });
    return `<#${ch.id}> me message bhej diya`;
  }
  if (k === 'dm_member') {
    const member = await needMember(g, a.target);
    try { await member.send({ content: a.text, allowedMentions: NO_MENTIONS }); } catch (e) {
      if (isForbidden(e)) throw new ActionError(`${member.displayName} ke DM band hain`);
      throw e;
    }
    return `${member.displayName} ko DM bhej diya`;
  }
  if (['rename_channel', 'set_channel_topic', 'set_slowmode', 'move_channel', 'lock_channel', 'unlock_channel'].includes(k)) {
    const kinds = ['rename_channel', 'move_channel'].includes(k) ? ['text', 'voice', 'category'] : ['text', 'voice'];
    const ch = findChannel(g, a.target, kinds);
    if (!ch) throw new ActionError(`channel \`${a.target}\` nahi mila`);
    if (k === 'rename_channel') { const old = ch.name; await ch.setName(a.name, REASON); return `\`${old}\` ka naam ab \`${a.name}\` hai`; }
    if (k === 'set_channel_topic') {
      if (ch.type !== ChannelType.GuildText) throw new ActionError('topic sirf text channel ka hota hai');
      await ch.setTopic(a.text || null, REASON);
      return `<#${ch.id}> ka topic badal diya`;
    }
    if (k === 'set_slowmode') {
      if (ch.type !== ChannelType.GuildText) throw new ActionError('slowmode sirf text channel par hota hai');
      await ch.setRateLimitPerUser(a.count || 0, REASON);
      return `<#${ch.id}> slowmode ${a.count || 0}s`;
    }
    if (k === 'move_channel') {
      const { cat } = resolveCategory(ctx, a.category);
      if (!cat) throw new ActionError(`category \`${a.category}\` nahi mili`);
      await ch.setParent(cat.id, { reason: REASON });
      return `\`${ch.name}\` ko \`${cat.name}\` me move kiya`;
    }
    const lock = k === 'lock_channel';
    const voice = ch.type === ChannelType.GuildVoice || ch.type === ChannelType.GuildStageVoice;
    await ch.permissionOverwrites.edit(g.roles.everyone, voice ? { Connect: lock ? false : null } : { SendMessages: lock ? false : null }, { reason: REASON });
    return `\`${ch.name}\` ${lock ? 'lock' : 'unlock'} kar diya`;
  }
  if (k === 'rename_role') {
    const role = findRole(g, a.target);
    if (!role) throw new ActionError(`role \`${a.target}\` nahi mila`);
    if (role.managed || aboveOrEqualMe(ctx, role)) throw new ActionError('ye role managed hai ya mere role se upar/barabar hai');
    const old = role.name;
    await role.setName(a.name, REASON);
    return `Role \`${old}\` ka naam \`${a.name}\` kar diya`;
  }
  if (k === 'give_role_all') {
    const role = findRole(g, a.role);
    if (!role) throw new ActionError(`role \`${a.role}\` nahi mila`);
    const { massRole } = require('./massRole');
    try { const r = await massRole(g, role, a.mode || 'add', false); ctx.irreversible.push(`role-all: ${r.ok} members`); return `Role \`${role.name}\` (${a.mode || 'add'}): ${r.ok} members, ${r.skipped} skip, ${r.failed} fail`; }
    catch (e) { throw new ActionError(e.message); }
  }
  if (k === 'set_role_color') {
    const role = findRole(g, a.target);
    if (!role) throw new ActionError(`role \`${a.target}\` nahi mila`);
    if (role.managed || aboveOrEqualMe(ctx, role)) throw new ActionError('ye role managed hai ya mere role se upar/barabar hai');
    const old = role.color;
    await role.setColor(parseInt(a.color, 16), REASON);
    ctx.undo.push({ type: 'role_color', id: role.id, old });
    return `Role \`${role.name}\` ka color #${a.color} kar diya`;
  }
  if (k === 'set_role_permissions') {
    const role = findRole(g, a.target);
    if (!role) throw new ActionError(`role \`${a.target}\` nahi mila`);
    if (role.managed || aboveOrEqualMe(ctx, role)) throw new ActionError('ye role managed hai ya mere role se upar/barabar hai');
    const list = a.perms.filter((x) => SAFE_PERMS.includes(x)).map((x) => PermissionFlagsBits[x]).filter(Boolean);
    if (!list.length) throw new ActionError('sirf safe permissions allowed hain');
    const old = role.permissions.bitfield.toString();
    await role.setPermissions(a.mode === 'remove' ? role.permissions.remove(list) : role.permissions.add(list), REASON);
    ctx.undo.push({ type: 'role_perms', id: role.id, old });
    return `Role \`${role.name}\` me permissions ${a.mode === 'remove' ? 'hata di' : 'de di'}: ${a.perms.join(', ')}`;
  }
  if (k === 'set_channel_access') {
    const ch = findChannel(g, a.target, ['text', 'voice']);
    if (!ch) throw new ActionError(`channel \`${a.target}\` nahi mila`);
    const role = findRole(g, a.role);
    if (!role) throw new ActionError(`role \`${a.role}\` nahi mila`);
    const voice = ch.type === ChannelType.GuildVoice || ch.type === ChannelType.GuildStageVoice;
    const open = voice ? { ViewChannel: true, Connect: true, Speak: true } : { ViewChannel: true, SendMessages: true, ReadMessageHistory: true };
    const readOnly = voice ? { ViewChannel: true, Connect: true, Speak: false } : { ViewChannel: true, ReadMessageHistory: true, SendMessages: false };
    if (a.access === 'private') {
      await ch.permissionOverwrites.edit(g.roles.everyone, { ViewChannel: false }, { reason: REASON });
      await ch.permissionOverwrites.edit(role, open, { reason: REASON });
    } else if (a.access === 'full') await ch.permissionOverwrites.edit(role, open, { reason: REASON });
    else if (a.access === 'view') await ch.permissionOverwrites.edit(role, readOnly, { reason: REASON });
    else await ch.permissionOverwrites.edit(role, { ViewChannel: false }, { reason: REASON });
    ctx.irreversible.push(`\`${ch.name}\` ki access badli (dobara \`set_channel_access\` se wapas karo)`);
    return `\`${ch.name}\`: role \`${role.name}\` ke liye access = ${a.access}`;
  }
  if (k === 'rename_server') { await g.setName(a.name, REASON); return `Server ka naam \`${a.name}\` kar diya`; }
  if (['set_nickname', 'untimeout_member', 'move_member_voice', 'disconnect_member_voice'].includes(k)) {
    const member = await needMember(g, a.target);
    if (k !== 'untimeout_member') checkTargetMember(ctx, member);
    if (k === 'set_nickname') {
      await member.setNickname(a.name || null, REASON);
      return `${member.user.username} ka nickname ${a.name ? `\`${a.name}\` kar diya` : 'reset kar diya'}`;
    }
    if (k === 'untimeout_member') { await member.timeout(null, REASON); return `${member.displayName} ka timeout khatam kiya`; }
    if (!member.voice || !member.voice.channel) throw new ActionError(`${member.displayName} abhi voice channel me nahi hai`);
    if (k === 'disconnect_member_voice') { await member.voice.disconnect(REASON); return `${member.displayName} ko voice se nikal diya`; }
    const vc = findChannel(g, a.channel, ['voice']);
    if (!vc) throw new ActionError(`voice channel \`${a.channel}\` nahi mila`);
    await member.voice.setChannel(vc, REASON);
    return `${member.displayName} ko \`${vc.name}\` me move kiya`;
  }
  if (k === 'unban_member') {
    const m = String(a.target).match(/(\d{15,25})/);
    if (!m) throw new ActionError('unban ke liye user ki numeric id do');
    await g.members.unban(m[1], REASON);
    return `User \`${m[1]}\` unban ho gaya`;
  }
  if (k === 'create_invite') {
    const ch = a.target ? findChannel(g, a.target, ['text', 'voice']) : ctx.channel;
    if (!ch || !ch.createInvite) throw new ActionError(`channel \`${a.target}\` nahi mila`);
    const inv = await ch.createInvite({ maxAge: 86400, maxUses: 0, unique: true, reason: REASON });
    return `Invite link (24 ghante): ${inv.url}`;
  }
  throw new ActionError('unknown action');
}

function pushHistory(guildId, undo, irreversible, summary) {
  if (!undo.length && !irreversible.length) return;
  data.undo_history.push({ guild_id: guildId, created: undo, irreversible, summary: String(summary).slice(0, 200), time: nowSec() });
  data.undo_history = data.undo_history.slice(-15);
}

async function sendLong(channel, text) {
  for (const part of chunkText(text, 1900)) await channel.send({ content: part, allowedMentions: NO_MENTIONS });
}

function markEntry(entry, status, errText) {
  if (!entry) return;
  entry.current_action_status = status;
  if (status === 'failed') {
    (entry.failed_actions = entry.failed_actions || []).push({ index: entry.current_action, error: String(errText).slice(0, 300) });
  }
  save();
}

async function executePlan(guild, channel, plan, approvalEntry = null) {
  const ctx = new ExecCtx(guild, channel);
  const done = []; const failed = [];
  for (let index = 0; index < plan.actions.length; index += 1) {
    const a = plan.actions[index];
    if (approvalEntry) {
      // Write-ahead marker: after a crash this action must never be blindly repeated.
      approvalEntry.current_action = index;
      approvalEntry.current_action_status = 'running_uncertain_until_recorded';
      if (!save()) throw new Error('approval progress could not be saved; action was not started');
    }
    try {
      const result = await runAction(ctx, a);
      done.push(result);
      if (approvalEntry) {
        (approvalEntry.completed_actions = approvalEntry.completed_actions || []).push({ index, result });
        markEntry(approvalEntry, 'completed');
      }
    } catch (e) {
      let text;
      if (e instanceof ActionError) text = e.message;
      else if (isForbidden(e)) text = 'Discord ne permission nahi di (bot permission ya role hierarchy check karo)';
      else if (isDiscordError(e)) text = `Discord error ${e.status || e.code} ${String(e.message || '').slice(0, 100)}`;
      else { logger.error('Plan action error:', e); text = `andruni error \`${e.name}\``; }
      failed.push(`${describe(a)}: ${text}`);
      markEntry(approvalEntry, 'failed', text);
    }
    await sleep(400); // be gentle with Discord rate limits
  }
  pushHistory(guild.id, ctx.undo, ctx.irreversible, plan.summary);
  save();
  const out = [];
  if (done.length) out.push(`✅ **Ho gaya:**\n${done.map((x) => `• ${x}`).join('\n')}`);
  if (failed.length) out.push(`❌ **Ye nahi ho saka (wajah ke saath):**\n${failed.map((x) => `• ${x}`).join('\n')}`);
  if (ctx.irreversible.length) out.push(`ℹ️ Ye undo nahi ho sakta: ${ctx.irreversible.join('; ')}`);
  if (ctx.undo.length) out.push('Wapas karna ho to `undo` likho.');
  await sendLong(channel, out.join('\n\n') || 'Kuch nahi hua.');
  return { done, failed };
}

// ------------------------------------------------------------------ undo
async function rollbackOne(guild, it) {
  const t = it.type;
  try {
    if (['category', 'text', 'voice'].includes(t)) {
      const obj = guild.channels.cache.get(it.id);
      if (obj) await obj.delete('Jarvis Undo');
    } else if (t === 'role') {
      const obj = guild.roles.cache.get(it.id);
      if (obj) await obj.delete('Jarvis Undo');
    } else if (t === 'setting') {
      data[it.key] = it.old === undefined ? null : it.old;
    } else if (t === 'role_color') {
      const r = guild.roles.cache.get(it.id);
      if (r) await r.setColor(it.old, 'Jarvis Undo');
    } else if (t === 'role_perms') {
      const r = guild.roles.cache.get(it.id);
      if (r) await r.setPermissions(BigInt(it.old), 'Jarvis Undo');
    } else if (t === 'timeout') {
      const m = guild.members.cache.get(it.member_id);
      if (m) await m.timeout(null, 'Jarvis Undo');
    } else if (t === 'ban') {
      await guild.members.unban(it.user_id, 'Jarvis Undo');
    } else if (t === 'role_given' || t === 'role_removed') {
      const m = guild.members.cache.get(it.member_id); const r = guild.roles.cache.get(it.role_id);
      if (m && r) {
        if (t === 'role_given') await m.roles.remove(r, 'Jarvis Undo'); else await m.roles.add(r, 'Jarvis Undo');
      }
    } else if (t === 'warn') {
      const w = data.warnings[it.member_id] || [];
      const idx = w.findIndex((x) => x.t === it.t);
      if (idx >= 0) w.splice(idx, 1);
    } else if (t === 'message') {
      const ch = guild.channels.cache.get(it.channel_id);
      if (ch) { const msg = await ch.messages.fetch(it.id); await msg.delete(); }
    } else if (t === 'schedule') {
      data.scheduled_announcements = data.scheduled_announcements.filter((x) => x.id !== it.id);
    }
  } catch (e) {
    if (!isNotFound(e)) throw e; // already gone = already undone
  }
  return true;
}

async function rollbackItems(guild, items) {
  const remaining = []; const notes = [];
  for (const it of [...items].reverse()) {
    try { await rollbackOne(guild, it); } catch (e) {
      remaining.push(it);
      const label = it.name || it.type;
      if (isForbidden(e)) notes.push(`\`${label}\`: permission nahi`);
      else if (isDiscordError(e)) notes.push(`\`${label}\`: Discord error ${e.status || e.code}`);
      else notes.push(`\`${label}\`: internal error ${e.name}`);
    }
    await sleep(300);
  }
  remaining.reverse();
  return { remaining, notes };
}

async function undoLast(channel) {
  const hist = data.undo_history;
  let idx = -1;
  for (let n = hist.length - 1; n >= 0; n -= 1) if (hist[n].guild_id === channel.guild.id) { idx = n; break; }
  if (idx < 0) { await channel.send('Undo karne ke liye is server ka koi recent Jarvis action nahi mila.'); return; }
  const batch = hist[idx];
  const { remaining, notes } = await rollbackItems(channel.guild, batch.created);
  if (remaining.length) {
    batch.created = remaining;
    save();
    await channel.send({ content: `⚠️ Undo adhoora raha. Ye abhi baqi hain:\n${notes.map((n) => `• ${n}`).join('\n')}\nMasla theek karke dobara \`undo\` likho.`, allowedMentions: NO_MENTIONS });
    return;
  }
  hist.splice(idx, 1);
  save();
  const extra = batch.irreversible && batch.irreversible.length ? `\nℹ️ Ye wapas nahi ho sakta tha: ${batch.irreversible.join('; ')}` : '';
  await channel.send({ content: `↩️ Last Jarvis action undo kar diya.${extra}`, allowedMentions: NO_MENTIONS });
}

module.exports = { ActionError, ExecCtx, runAction, executePlan, undoLast, sendLong, checkTargetMember, REASON };
