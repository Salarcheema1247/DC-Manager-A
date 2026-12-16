'use strict';
/**
 * AI "action plans": strict allow-list + validation. The AI can only PROPOSE plans from this list;
 * who may run them (owner/admin/approval) is decided in code, never by the AI or by message text.
 */
const { clean, cleanText } = require('../utils/helpers');

const ACTIONS = {
  create_category: { perm: 'ManageChannels' },
  create_text_channel: { perm: 'ManageChannels' },
  create_voice_channel: { perm: 'ManageChannels' },
  create_role: { perm: 'ManageRoles' },
  set_welcome_channel: { setting: 'welcome_channel' },
  set_leave_channel: { setting: 'leave_channel' },
  set_log_channel: { setting: 'log_channel' },
  set_levelup_channel: { setting: 'levelup_channel' },
  set_announcement_channel: { setting: 'announce_channel' },
  set_auto_role: { setting: 'auto_role' },
  announce: {},
  warn_member: {},
  give_role: { perm: 'ManageRoles' },
  remove_role: { perm: 'ManageRoles' },
  delete_messages: { perm: 'ManageMessages' },
  timeout_member: { perm: 'ModerateMembers' },
  kick_member: { perm: 'KickMembers', danger: true },
  ban_member: { perm: 'BanMembers', danger: true },
  delete_channel: { perm: 'ManageChannels', danger: true },
  delete_category: { perm: 'ManageChannels', danger: true },
  delete_role: { perm: 'ManageRoles', danger: true },
  send_message: {}, dm_member: {},
  rename_channel: { perm: 'ManageChannels' }, set_channel_topic: { perm: 'ManageChannels' },
  set_slowmode: { perm: 'ManageChannels' }, move_channel: { perm: 'ManageChannels' },
  lock_channel: { perm: 'ManageRoles' }, unlock_channel: { perm: 'ManageRoles' },
  rename_role: { perm: 'ManageRoles' }, set_nickname: { perm: 'ManageNicknames' },
  untimeout_member: { perm: 'ModerateMembers' }, unban_member: { perm: 'BanMembers' },
  move_member_voice: { perm: 'MoveMembers' }, disconnect_member_voice: { perm: 'MoveMembers' },
  create_invite: { perm: 'CreateInstantInvite' }, rename_server: { perm: 'ManageGuild' },
  give_role_all: { perm: 'ManageRoles', danger: true },
  set_role_color: { perm: 'ManageRoles' },
  set_role_permissions: { perm: 'ManageRoles', danger: true },
  set_channel_access: { perm: 'ManageRoles' },
};
const SAFE_PERMS = ['ViewChannel', 'SendMessages', 'ReadMessageHistory', 'AddReactions', 'EmbedLinks', 'AttachFiles', 'Connect', 'Speak', 'UseExternalEmojis', 'ChangeNickname', 'CreateInstantInvite', 'ManageMessages', 'MuteMembers', 'MoveMembers'];
const ACCESS_MODES = ['private', 'view', 'full', 'hidden'];
const SIMPLE_ACTIONS = new Set(['warn_member', 'timeout_member', 'delete_messages']); // admins may run these without approval

const PLAN_SCHEMA = '{"type":"plan","summary":"...","actions":[{"action":"<naam>", "name":"...", "target":"...", '
  + '"category":"...", "topic":"...", "text":"...", "reason":"...", "role":"...", "count":10, "minutes":10, "in_minutes":0, "channel":"..."}]}';

const ACTION_HELP = 'Allowed actions: '
  + 'create_category(name), create_text_channel(name, category?, topic?), create_voice_channel(name, category?), create_role(name), '
  + 'set_welcome_channel(target=channel), set_leave_channel(target), set_log_channel(target), set_levelup_channel(target), '
  + 'set_announcement_channel(target), set_auto_role(target=role), announce(text, target=channel?, in_minutes?), '
  + 'warn_member(target=member, reason), give_role(target=member, role), remove_role(target=member, role), '
  + 'delete_messages(count=1-50, target=member optional; isi channel ke messages delete), timeout_member(target, minutes, reason), kick_member(target, reason), '
  + 'ban_member(target, reason), delete_channel(target), delete_category(target), delete_role(target). '
  + 'send_message(target=channel naam ya id, text) = us channel me normal message bhejo (user ko wahan jaane ki zaroorat nahi; '
  + 'agar target na ho to isi channel me), dm_member(target=member, text), rename_channel(target, name), set_channel_topic(target, text), '
  + 'set_slowmode(target=channel, count=seconds 0-21600), move_channel(target, category), lock_channel(target), unlock_channel(target), '
  + 'rename_role(target=role, name), set_nickname(target=member, name; khali = reset), untimeout_member(target), unban_member(target=user id), '
  + 'move_member_voice(target=member, channel=voice channel), disconnect_member_voice(target), create_invite(target=channel optional), '
  + 'rename_server(name), set_role_color(target=role, color=hex jaise #ff0000), '
  + 'give_role_all(role=role naam, mode=add|remove; SAB members ko ek saath role), '
  + 'set_role_permissions(target=role, mode=add|remove, perms=[ViewChannel,SendMessages,AttachFiles,Connect,Speak,ManageMessages...] sirf safe permissions), '
  + 'set_channel_access(target=channel, role=role naam, access=private(sirf ye role dekhe)|view(dekhe par likh na sake)|full(dekhe+likhe)|hidden(chhupao)). '
  + 'Admin/ManageServer jaisi powerful permissions kabhi mat do. delete_messages me channel=dusra channel bhi de sakte ho. '
  + 'Channel ke liye server snapshot me likhi numeric id ya naam target me likho. '
  + 'Delete/kick/ban/timeout sirf tab propose karo jab user ne saaf kaha ho.';

const intIn = (v, lo, hi, def) => {
  const n = parseInt(v, 10);
  return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : def;
};

function validatePlan(raw) {
  if (!raw || typeof raw !== 'object' || raw.type !== 'plan' || !Array.isArray(raw.actions)) return null;
  const actions = [];
  for (const item of raw.actions.slice(0, 25)) {
    if (!item || typeof item !== 'object' || !Object.prototype.hasOwnProperty.call(ACTIONS, item.action)) continue;
    const kind = item.action;
    const a = { action: kind };
    const name = clean(item.name);
    const target = clean(item.target);
    if (kind.startsWith('create_')) {
      if (!name) continue;
      a.name = name;
      if (item.category) a.category = clean(item.category);
      if (item.topic && kind === 'create_text_channel') a.topic = clean(item.topic, 200);
    } else if (kind === 'announce') {
      const text = cleanText(item.text);
      if (!text) continue;
      a.text = text;
      if (target) a.target = target;
      a.in_minutes = intIn(item.in_minutes, 0, 10080, 0);
    } else if (kind === 'give_role_all') {
      const role = clean(item.role);
      if (!role) continue;
      a.role = role; a.mode = item.mode === 'remove' ? 'remove' : 'add';
    } else if (kind === 'give_role' || kind === 'remove_role') {
      const role = clean(item.role);
      if (!target || !role) continue;
      a.target = target; a.role = role;
    } else if (kind === 'delete_messages') {
      a.count = intIn(item.count, 1, 50, 10);
      if (target) a.target = target;
      if (item.channel) a.channel = clean(item.channel);
    } else if (kind === 'send_message') {
      const text = cleanText(item.text);
      if (!text) continue;
      a.text = text;
      if (target) a.target = target;
    } else if (kind === 'dm_member') {
      const text = cleanText(item.text);
      if (!target || !text) continue;
      a.target = target; a.text = text;
    } else if (['rename_channel', 'rename_role', 'move_channel', 'rename_server', 'set_channel_topic', 'set_slowmode'].includes(kind)) {
      if (kind !== 'rename_server' && !target) continue;
      if (target) a.target = target;
      if (['rename_channel', 'rename_role', 'rename_server'].includes(kind)) {
        if (!name) continue;
        a.name = name;
      } else if (kind === 'move_channel') {
        a.category = clean(item.category || item.name);
      } else if (kind === 'set_channel_topic') {
        a.text = clean(item.text || item.topic, 1000);
      } else {
        a.count = intIn(item.count, 0, 21600, 0);
      }
    } else if (kind === 'set_nickname') {
      if (!target) continue;
      a.target = target; a.name = name.slice(0, 32);
    } else if (kind === 'move_member_voice') {
      if (!target || !clean(item.channel)) continue;
      a.target = target; a.channel = clean(item.channel);
    } else if (kind === 'set_role_color') {
      const color = String(item.color || '').trim().replace(/^#/, '');
      if (!target || !/^[0-9a-fA-F]{6}$/.test(color)) continue;
      a.target = target; a.color = color.toLowerCase();
    } else if (kind === 'set_role_permissions') {
      const perms = (Array.isArray(item.perms) ? item.perms : []).map((x) => String(x)).filter((x) => SAFE_PERMS.includes(x));
      if (!target || !perms.length) continue;
      a.target = target; a.perms = [...new Set(perms)]; a.mode = item.mode === 'remove' ? 'remove' : 'add';
    } else if (kind === 'set_channel_access') {
      const role = clean(item.role); const access = String(item.access || '').toLowerCase();
      if (!target || !role || !ACCESS_MODES.includes(access)) continue;
      a.target = target; a.role = role; a.access = access;
    } else if (kind === 'create_invite') {
      if (target) a.target = target;
    } else {
      if (!target) continue;
      a.target = target;
      if (['warn_member', 'timeout_member', 'kick_member', 'ban_member'].includes(kind)) a.reason = clean(item.reason || 'Owner ke kehne par', 150);
      if (kind === 'timeout_member') a.minutes = intIn(item.minutes, 1, 40320, 10);
    }
    actions.push(a);
  }
  if (!actions.length) return null;
  const danger = actions.some((a) => ACTIONS[a.action].danger);
  return { summary: cleanText(raw.summary || 'Server plan', 400), actions, danger, large: actions.length > 10 };
}

function describe(a) {
  const k = a.action;
  const label = k.replace(/_/g, ' ');
  const who = a.name || a.target || '';
  let s = `**${label}**${who ? ` — \`${who}\`` : ''}`;
  if (a.category) s += ` (category: \`${a.category}\`)`;
  if (k === 'give_role' || k === 'remove_role') s += ` → role \`${a.role}\``;
  if (k === 'delete_messages') s += ` (${a.count} messages${a.target ? `, sirf \`${a.target}\` ke` : ''})`;
  if (k === 'set_role_color') s += ` → #${a.color}`;
  if (k === 'set_role_permissions') s += ` ${a.mode}: ${a.perms.join(', ')}`;
  if (k === 'set_channel_access') s += ` → role \`${a.role}\`: ${a.access}`;
  if (k === 'timeout_member') s += ` ${a.minutes || 10} min`;
  if (['send_message', 'dm_member', 'set_channel_topic'].includes(k)) s += `: ${(a.text || '').slice(0, 60)}`;
  if (k === 'announce') s += `: ${a.text.slice(0, 60)}${a.in_minutes ? ` (${a.in_minutes} min baad)` : ''}`;
  if (ACTIONS[k].danger) s = `⚠️ ${s}`;
  return s;
}

function planMessage(plan, dm = false) {
  const lines = plan.actions.map((a, n) => `${n + 1}. ${describe(a)}`).join('\n');
  let head = `**Plan ready:** ${plan.summary}\n\n${lines}`;
  if (plan.danger) head += '\n\n🚨 **Is plan mein dangerous actions hain** (kick/ban/delete). Delete ya kick undo nahi ho sakta.';
  if (plan.large) head += '\n⚠️ Plan bara hai (10 se zyada actions).';
  const id = plan.plan_id || 'pending';
  head += dm
    ? `\n\n**Plan ID:** \`${id}\`\nNeeche ke button se Approve ya Reject karo.`
    : `\n\n**Plan ID:** \`${id}\`\nSirf Owner is plan ke button se ya \`haan PLAN-ID\` / \`cancel PLAN-ID\` likh kar faisla kare.`;
  return head.slice(0, 1950);
}

module.exports = { SAFE_PERMS, ACTIONS, SIMPLE_ACTIONS, PLAN_SCHEMA, ACTION_HELP, validatePlan, describe, planMessage };
