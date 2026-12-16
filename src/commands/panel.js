'use strict';
/**
 * Owner control panel (/panel). Layout respects Discord's limit of 5 components per row
 * (the old Python panel had 6 buttons in row 0, which Discord rejects).
 * customIds: pnl:t:<key>[:top]  pnl:c:<key>  pnl:s:<key>  pnl:b:<action>  pnl:m:<modal>
 */
const { SlashCommandBuilder, ActionRowBuilder, ButtonBuilder, ButtonStyle, EmbedBuilder, ModalBuilder, TextInputBuilder, TextInputStyle,
  UserSelectMenuBuilder, MessageFlags } = require('discord.js');
const cfg = require('../config/config');
const { data, S, setSetting, save } = require('../database/database');
const { statusLines } = require('../ai/gemini');
const { recipientsIds } = require('../reports/alerts');
const { sendReport } = require('../reports/periodicReports');
const { tzLabel } = require('../reports/analytics');
const { NO_MENTIONS } = require('../utils/helpers');

const EPH = { flags: MessageFlags.Ephemeral };
const definition = new SlashCommandBuilder().setName('panel').setDescription('Owner control panel: settings, reports, recipients');

const mentions = (ids) => ids.map((u) => `<@${u}>`).join(', ') || '-';
const mark = (b) => (b ? '✅' : '❌');

function panelEmbed(guild) {
  const last = data.last_report_at || 0; const hours = S('report_hours');
  const nxt = last && hours ? `<t:${last + hours * 3600}:R>` : (hours ? 'pehli report ek period baad' : 'band');
  return new EmbedBuilder().setTitle('🎛️ Lost_Gang Manager — Control Panel').setColor(0x5865F2)
    .setDescription('Neeche ke buttons se sab kuch custom karo. Sirf Owner ye panel dekh/badal sakta hai.')
    .addFields(
      { name: '🛡️ Moderation', value: `AutoMod: ${mark(data.automod)}\nGaali par reaction ⚠️: ${mark(S('react_abuse'))}\nGaali wala message delete: ${mark(S('delete_abusive'))}\nNSFW filter: ${mark(S('nsfw_filter'))} (image scan ${mark(S('nsfw_image_scan'))})\nNaye member links: ${mark(S('link_filter'))}`, inline: true },
      { name: '⚖️ Saza', value: `**${S('warns_before_timeout')}** warning ke baad **${S('timeout_minutes')} min** timeout (har baar barhta hai, max ${S('max_timeout_minutes')} min)\nWarning expiry: ${S('warn_expiry_days')} din\nKICK request: ${S('kick_suggest_after')} timeouts ke baad | BAN request: ${S('ban_suggest_after')} timeouts ke baad (Owner approve karta hai)`, inline: true },
      { name: '💬 Baat-cheet', value: `Mode: **${S('talk_mode') === 'mention' ? 'sirf ping/naam/reply par' : 'active (khud bhi bolta hai)'}**\nLevel-up messages: ${mark(S('levelup_msgs'))}` },
      { name: '📬 Reports', value: `Analysis har **${hours}** ghante (agli: ${nxt})\nInstant alerts: **${S('alert_level')}**\nBurst: ${S('burst_limit')} alerts / ${S('burst_window_min')} min se zyada → sirf chart\nTimezone: ${tzLabel()}\nOwner ko bhi: ${mark(S('include_owner'))}` },
      { name: '👥 Analysis reports ye members ko jati hain', value: mentions(recipientsIds('report')) },
      { name: '🚨 Instant alerts ye members ko jate hain', value: mentions(recipientsIds('alert')) },
      { name: '🧠 AI', value: statusLines().join('\n').slice(0, 1000) },
    ).setFooter({ text: `Extra words: ${S('custom_words').length} | Allow words: ${S('allow_words').length}` });
}

function toggleBtn(label, key, top = false) {
  const on = top ? Boolean(data[key]) : Boolean(S(key));
  return new ButtonBuilder().setCustomId(`pnl:t:${key}${top ? ':top' : ''}`).setLabel(`${label}: ${on ? 'ON' : 'OFF'}`.slice(0, 80)).setStyle(on ? ButtonStyle.Success : ButtonStyle.Secondary);
}
const cycleBtn = (label, key) => new ButtonBuilder().setCustomId(`pnl:c:${key}`).setLabel(`${label}: ${S(key)}`).setStyle(ButtonStyle.Primary);
function userSelect(key, placeholder) {
  const m = new UserSelectMenuBuilder().setCustomId(`pnl:s:${key}`).setPlaceholder(placeholder).setMinValues(0).setMaxValues(10);
  const ids = S(key).slice(0, 10);
  if (ids.length) m.setDefaultUsers(ids);
  return new ActionRowBuilder().addComponents(m);
}
const actBtn = (label, action, style = ButtonStyle.Primary) => new ButtonBuilder().setCustomId(`pnl:b:${action}`).setLabel(label).setStyle(style);

function panelRows() {
  return [
    new ActionRowBuilder().addComponents(toggleBtn('Moderation', 'automod', true), toggleBtn('Reaction', 'react_abuse'), toggleBtn('Member DM notice', 'dm_moderation_notice'),
      toggleBtn('Delete gaali', 'delete_abusive'), toggleBtn('NSFW', 'nsfw_filter')),
    new ActionRowBuilder().addComponents(toggleBtn('Image scan', 'nsfw_image_scan'), toggleBtn('Links', 'link_filter'), toggleBtn('Level-up msg', 'levelup_msgs'),
      cycleBtn('Baat', 'talk_mode'), cycleBtn('Alerts', 'alert_level')),
    userSelect('alert_recipients', '🚨 Instant alerts kis kis ko jayen'),
    userSelect('report_recipients', '📊 Analysis reports kis kis ko jayen'),
    new ActionRowBuilder().addComponents(actBtn('Saza', 'punish'), actBtn('Reports', 'reports'), actBtn('Words', 'words'),
      actBtn('Report abhi', 'now', ButtonStyle.Success), actBtn('Refresh', 'refresh', ButtonStyle.Secondary)),
  ];
}
const panelPayload = (guild) => ({ embeds: [panelEmbed(guild)], components: panelRows() });

const field = (id, label, value, { paragraph = false, required = true, max = 5 } = {}) => new ActionRowBuilder().addComponents(
  new TextInputBuilder().setCustomId(id).setLabel(label.slice(0, 45)).setStyle(paragraph ? TextInputStyle.Paragraph : TextInputStyle.Short)
    .setValue(String(value).slice(0, paragraph ? 3000 : max)).setRequired(required).setMaxLength(paragraph ? 3000 : max));

function modal(kind) {
  if (kind === 'punish') {
    return new ModalBuilder().setCustomId('pnl:m:punish').setTitle('Saza settings').addComponents(
      field('f1', 'Timeout se pehle kitni warnings', S('warns_before_timeout'), { max: 2 }),
      field('f2', 'Pehla timeout (minutes)', S('timeout_minutes'), { max: 4 }),
      field('f3', 'Zyada se zyada timeout (minutes)', S('max_timeout_minutes'), { max: 5 }),
      field('f4', 'Warning expiry (din, 0=kabhi nahi)', S('warn_expiry_days'), { max: 3 }),
      field('f5', 'KICK,BAN request after N timeouts', `${S('kick_suggest_after')},${S('ban_suggest_after')}`, { max: 7 }));
  }
  if (kind === 'reports') {
    return new ModalBuilder().setCustomId('pnl:m:reports').setTitle('Report settings').addComponents(
      field('f1', 'Report har kitne ghante (0=band)', S('report_hours'), { max: 3 }),
      field('f2', 'Burst: itne alerts ke baad chart', S('burst_limit'), { max: 2 }),
      field('f3', 'Burst window (minutes)', S('burst_window_min'), { max: 3 }),
      field('f4', 'Timezone UTC offset (Pakistan = 5)', S('tz_offset'), { max: 3 }),
      field('f5', 'Owner ko bhi reports/alerts? (yes/no)', S('include_owner') ? 'yes' : 'no', { max: 3 }));
  }
  return new ModalBuilder().setCustomId('pnl:m:words').setTitle('Words settings').addComponents(
    field('f1', 'Extra gaali words (comma se alag)', S('custom_words').join(', '), { paragraph: true, required: false }),
    field('f2', 'Allow words (gaali na maane jayen)', S('allow_words').join(', '), { paragraph: true, required: false }));
}

const num = (text, key) => {
  const [lo, hi] = cfg.SETTING_LIMITS[key];
  const n = parseInt(String(text).trim(), 10);
  return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : S(key);
};
const words = (text) => [...new Set(String(text || '').split(/[,\n]+/).map((p) => p.trim().toLowerCase()).filter(Boolean))];

async function refresh(i) {
  if (i.isModalSubmit() && !i.isFromMessage()) { await i.reply({ content: '✅ Save ho gaya.', ...EPH }); return; }
  await i.update(panelPayload(i.guild));
}

/** Router for every `pnl:` interaction. The caller already verified OWNER_ID. */
async function handlePanelInteraction(i) {
  const [, type, key, extra] = i.customId.split(':');
  if (i.isButton() && type === 't') {
    if (extra === 'top') data[key] = !data[key]; else setSetting(key, !S(key));
    save(); await refresh(i); return;
  }
  if (i.isButton() && type === 'c') {
    const opts = cfg.SETTING_CHOICES[key]; if (!opts) return;
    setSetting(key, opts[(opts.indexOf(S(key)) + 1) % opts.length]);
    save(); await refresh(i); return;
  }
  if (i.isUserSelectMenu() && type === 's') {
    setSetting(key, [...i.values]); save(); await refresh(i); return;
  }
  if (i.isButton() && type === 'b') {
    if (key === 'punish' || key === 'reports' || key === 'words') { await i.showModal(modal(key)); return; }
    if (key === 'refresh') { await refresh(i); return; }
    if (key === 'now') {
      await i.deferReply(EPH);
      const { sent, failed } = await sendReport(i.guild, null, null, true);
      let msg = `✅ Report ${sent} member(s) ko DM kar di.`;
      if (failed.length) msg += ` DM nahi gayi: ${failed.map((u) => `<@${u}>`).join(', ')} (shayad unki DMs band hain).`;
      await i.editReply({ content: msg, allowedMentions: NO_MENTIONS });
    }
    return;
  }
  if (i.isModalSubmit() && type === 'm') {
    const v = (id) => i.fields.getTextInputValue(id);
    if (key === 'punish') {
      setSetting('warns_before_timeout', num(v('f1'), 'warns_before_timeout'));
      setSetting('timeout_minutes', num(v('f2'), 'timeout_minutes'));
      setSetting('max_timeout_minutes', num(v('f3'), 'max_timeout_minutes'));
      setSetting('warn_expiry_days', num(v('f4'), 'warn_expiry_days'));
      const [k, b] = v('f5').split(',');
      setSetting('kick_suggest_after', num(k, 'kick_suggest_after'));
      setSetting('ban_suggest_after', num(b === undefined ? S('ban_suggest_after') : b, 'ban_suggest_after'));
    } else if (key === 'reports') {
      setSetting('report_hours', num(v('f1'), 'report_hours'));
      setSetting('burst_limit', num(v('f2'), 'burst_limit'));
      setSetting('burst_window_min', num(v('f3'), 'burst_window_min'));
      setSetting('tz_offset', num(v('f4'), 'tz_offset'));
      setSetting('include_owner', /^(y|yes|haan|han|true|1|on)/i.test(v('f5').trim()));
    } else if (key === 'words') {
      setSetting('custom_words', words(v('f1')));
      setSetting('allow_words', words(v('f2')));
    }
    save(); await refresh(i);
  }
}

async function openPanel(i) { await i.reply({ ...panelPayload(i.guild), ...EPH }); }

module.exports = { definition, openPanel, handlePanelInteraction, panelPayload };
