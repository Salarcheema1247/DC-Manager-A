'use strict';
const cfg = require('../config/config');
const rt = require('../core/runtime');
const { data } = require('../database/database');
const { automod, isExempt, checkFight, heated, IMG_TYPES, fetchBase64 } = require('../moderation/automod');
const { bumpHourly } = require('../moderation/incidents');
const { handleOwnerPrefix } = require('../commands/ownerCommands');
const { ownerActivity } = require('../reports/ownerReports');
const { afkHandler } = require('../features/afk');
const { giveXp } = require('../features/xp');
const { addressedMode, jarvisRespond } = require('../ai/conversation');
const { bufPush } = require('../ai/memory');
const { AIError } = require('../ai/gemini');
const { handleOffense } = require('../moderation/warnings');
const { SIMPLE_ACTIONS } = require('../management/plans');
const { executePlan, undoLast } = require('../management/executor');
const { findPendingById, pendingForGuild, approveEntry, rejectEntry, postPlan } = require('../moderation/approval');
const { isOwnerId, isAdminMember, canSend } = require('../utils/permissions');
const { spawn, sleep, randInt } = require('../utils/helpers');
const logger = require('../utils/logger');

const APPROVE_WORDS = new Set(['haan', 'han', 'approve', 'approved', 'kar do', 'execute', 'haan kar do']);
const REJECT_WORDS = new Set(['cancel', 'cancel karo', 'rehne do', 'nahi', 'reject']);
const UNDO_WORDS = new Set(['undo', 'undo karo', 'pichla kaam wapas', 'wapis karo', 'rollback']);
const REPLY_OPTS = { parse: [], repliedUser: false };

async function withTyping(channel, fn) {
  let timer;
  try {
    await channel.sendTyping().catch(() => {});
    timer = setInterval(() => channel.sendTyping().catch(() => {}), 8000);
    return await fn();
  } finally { clearInterval(timer); }
}

/** If another instance already answered this message, do not answer twice. */
async function alreadyReplied(message) {
  await sleep(randInt(200, 900));
  try {
    const batch = await message.channel.messages.fetch({ after: message.id, limit: 8 });
    return batch.some((m) => m.author.id === rt.client.user.id && m.reference && m.reference.messageId === message.id);
  } catch { return false; }
}

async function ownerTextApproval(message, textLower) {
  const guildId = message.guild.id;
  const am = textLower.match(/^(?:haan|han|approve|approved|execute|kar do|haan kar do)\s+([a-f0-9]{8})$/i);
  const rm = textLower.match(/^(?:cancel|cancel karo|rehne do|nahi|reject)\s+([a-f0-9]{8})$/i);
  if (am || rm) {
    const planId = (am || rm)[1].toUpperCase();
    const entry = findPendingById(guildId, planId);
    if (!entry) { await message.reply({ content: `Plan ID \`${planId}\` pending list mein nahi mila. \`!pending\` dekho.`, allowedMentions: REPLY_OPTS }); return true; }
    if ((entry.status || 'pending') !== 'pending') { await message.reply({ content: `Is plan ka status \`${entry.status}\` hai; dobara execute nahi hoga.`, allowedMentions: REPLY_OPTS }); return true; }
    if (rm) {
      await rejectEntry(entry);
      await message.reply({ content: `Plan \`${planId}\` cancel kar diya. Koi action nahi hua.`, allowedMentions: REPLY_OPTS });
    } else {
      await message.reply({ content: `Plan \`${planId}\` approve. Execution shuru kar raha hoon.`, allowedMentions: REPLY_OPTS });
      await approveEntry(message.guild, message.channel, entry);
    }
    return true;
  }
  if (APPROVE_WORDS.has(textLower) || REJECT_WORDS.has(textLower)) {
    // A bare "haan" never selects a plan by itself (ambiguity = no action).
    const choices = pendingForGuild(guildId).filter((e) => (e.status || 'pending') === 'pending');
    let msg;
    if (choices.length === 1) msg = `Safety ke liye plan ID bhi likho: \`haan ${choices[0].plan_id}\` ya \`cancel ${choices[0].plan_id}\`.`;
    else if (choices.length > 1) msg = `Ek se zyada plans pending hain (${choices.map((e) => `\`${e.plan_id}\``).join(', ')}). Kisi ek ka ID likho: \`haan PLAN-ID\` ya \`cancel PLAN-ID\`. Koi action execute nahi hua.`;
    else msg = 'Koi pending plan nahi mila. `!pending` check karo.';
    await message.reply({ content: msg, allowedMentions: REPLY_OPTS });
    return true;
  }
  if (UNDO_WORDS.has(textLower)) { await undoLast(message.channel); return true; }
  return false;
}

async function onMessageCreate(message) {
  if (message.author.bot || message.webhookId) return;
  if (rt.seenIds.has(message.id)) return; // duplicate event guard
  rt.seenIds.add(message.id);

  const ownerMsg = isOwnerId(message.author.id);
  if (ownerMsg) {
    if (await handleOwnerPrefix(message)) return;
    if (message.guild) spawn(() => ownerActivity(message.guild), 'owner activity');
  }
  if (!message.guild) return;

  const cid = message.channel.id;
  data.stats.messages += 1;
  bumpHourly('m');
  data.channel_activity[cid] = (data.channel_activity[cid] || 0) + 1;
  const name = message.member ? message.member.displayName : message.author.username;
  bufPush(cid, { uid: message.author.id, name, text: (message.content || '[attachment]').slice(0, 300), ts: Date.now() / 1000, bot: false });

  if (data.automod) {
    if (await automod(message)) return;
    if (heated(message.content || '')) await checkFight(message);
  }
  if (await afkHandler(message)) return;
  await giveXp(message);

  const textLower = (message.content || '').trim().toLowerCase();
  if (ownerMsg && await ownerTextApproval(message, textLower)) return;

  if (!canSend(message.channel)) return;
  const mode = await addressedMode(message);
  if (!mode) return;
  const nowS = Date.now() / 1000;
  if (nowS - (rt.userAiLast.get(message.author.id) || 0) < cfg.C.USER_AI_COOLDOWN) {
    if (mode === 'direct') await message.react('⏳').catch(() => {}); // tell the user to wait a moment
    return;
  }
  rt.userAiLast.set(message.author.id, nowS);

  let text = (message.content || '');
  const me = rt.client.user.id;
  text = text.split(`<@${me}>`).join('').split(`<@!${me}>`).join('').trim();
  const imageParts = [];
  if (mode === 'direct' || mode === 'followup') {
    for (const att of [...message.attachments.values()].slice(0, 3)) {
      const ctype = String(att.contentType || '').split(';')[0];
      if (IMG_TYPES.includes(ctype) && att.size <= 4800000) {
        try { imageParts.push({ inline_data: { mime_type: ctype, data: await fetchBase64(att, 5000000) } }); } catch (e) { logger.debug('Image read failed:', e.message); }
      }
    }
  }
  if (!text && !imageParts.length) return;
  const admin = isAdminMember(message.member);
  const prompt = text || 'Is image ko dekho.';

  let result;
  try {
    result = mode === 'direct'
      ? await withTyping(message.channel, () => jarvisRespond(message, prompt, mode, admin, imageParts))
      : await jarvisRespond(message, prompt, mode, admin, imageParts);
  } catch (e) {
    if (e instanceof AIError) {
      const last = rt.noticeLast.get(cid) || 0;
      if (mode === 'direct' && nowS - last >= cfg.C.NOTICE_COOLDOWN) {
        rt.noticeLast.set(cid, nowS);
        await message.reply({ content: e.userMsg, allowedMentions: REPLY_OPTS }).catch(() => {});
      }
    } else logger.error('Jarvis error:', e);
    return;
  }

  if (result.abuse && data.automod && !isExempt(message)) { // AI saw an insult: normal warning -> timeout -> owner report flow
    try { await handleOffense(message, 'harassment', `ai-chat: ${text.slice(0, 80)}`); } catch (e) { logger.error('AI abuse action failed:', e); }
    return;
  }
  try {
    const { kind, out } = result;
    if (kind === 'chat' && out) {
      if (await alreadyReplied(message)) return;
      await message.reply({ content: out, allowedMentions: REPLY_OPTS });
      rt.recentTalk.set(`${cid}:${message.author.id}`, Date.now() / 1000);
      bufPush(cid, { uid: me, name: 'Jarvis', text: out.slice(0, 300), ts: Date.now() / 1000, bot: true });
    } else if (kind === 'plan') {
      if (mode === 'proactive') return; // never run plans from unsolicited chatter
      // Authority is decided HERE from Discord permissions, never from AI output or message text.
      const simple = out.actions.every((a) => SIMPLE_ACTIONS.has(a.action));
      if (!admin) {
        await message.reply({ content: 'Main plan bana sakta hoon, lekin server changes Owner/admin hi maang sakte hain, aur dangerous cheezon (ban/kick/delete) ki approval sirf Owner deta hai.', allowedMentions: REPLY_OPTS });
      } else if (!out.danger && !out.large && (ownerMsg || simple)) {
        await withTyping(message.channel, () => executePlan(message.guild, message.channel, out));
        rt.recentTalk.set(`${cid}:${message.author.id}`, Date.now() / 1000);
      } else {
        if (await alreadyReplied(message)) return;
        await postPlan(message, out); // BAN/KICK/delete and big plans always wait for the owner's approval
        rt.recentTalk.set(`${cid}:${message.author.id}`, Date.now() / 1000);
      }
    }
  } catch (e) { logger.warn('Reply failed:', e.message); }
}

module.exports = { onMessageCreate };
