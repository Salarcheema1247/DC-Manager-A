'use strict';
/**
 * Central configuration: environment variables, constants and the owner-editable
 * setting defaults. Secrets only ever come from environment variables.
 */
const path = require('node:path');
require('dotenv').config();
const logger = require('../utils/logger');

function envStr(name, def = '') {
  const v = process.env[name];
  return v === undefined || v === null ? def : String(v).trim();
}
function envInt(name, def) {
  const n = parseInt(envStr(name), 10);
  return Number.isFinite(n) ? n : def;
}

const TOKEN = envStr('DISCORD_TOKEN');
const OWNER_ID = envStr('OWNER_ID');

// ------------------------------------------------------------------ Gemini
const GEMINI_BASE = envStr('GEMINI_API_BASE', 'https://generativelanguage.googleapis.com/v1beta/models').replace(/\/+$/, '');
const DEFAULT_MODEL = 'gemini-3.5-flash-lite';
const DEFAULT_FALLBACK = 'gemini-3.8-flash';
const GEMINI_MODEL = envStr('GEMINI_MODEL') || DEFAULT_MODEL;
const GEMINI_FALLBACK = envStr('GEMINI_FALLBACK_MODEL', DEFAULT_FALLBACK);
let GEMINI_THINKING = envStr('GEMINI_THINKING', 'low').toLowerCase();
if (['off', 'none', 'no', '0'].includes(GEMINI_THINKING)) GEMINI_THINKING = '';
const AI_RPM = Math.max(1, envInt('AI_RPM', 12));
const GEMINI_RPM = Math.max(1, envInt('GEMINI_RPM', AI_RPM));

function usableModel(m) {
  // gemini-2.0-* was shut down by Google; never use it.
  if (m.startsWith('gemini-2.0')) {
    logger.warn(`Model '${m}' band ho chuka hai, ignore kar raha hoon.`);
    return false;
  }
  return Boolean(m);
}
let AI_MODELS = [...new Set([GEMINI_MODEL, GEMINI_FALLBACK, DEFAULT_MODEL])].filter(usableModel);
if (!AI_MODELS.length) AI_MODELS = [DEFAULT_MODEL];

function loadGeminiKeys() {
  const found = [];
  const seen = new Set();
  // Key 1 = primary, key 2 = automatic backup. 3 and 4 are optional extras (legacy support).
  for (let n = 1; n <= 4; n += 1) {
    const value = envStr(`GEMINI_API_KEY_${n}`);
    if (value && !seen.has(value)) {
      seen.add(value);
      found.push({ n, key: value, label: `Gemini key ${n}` });
      logger.addSecret(value);
    }
  }
  return found;
}
const GEMINI_KEYS = loadGeminiKeys();
logger.addSecret(TOKEN);

// ------------------------------------------------------------------ storage
const DATA_FILE = path.resolve(envStr('DATA_FILE') || 'salar_data.json');
const INCIDENT_CAP = 3000;
const HOURLY_CAP = 24 * 14;
const PER_USER_HISTORY_CAP = 100;
const REPORT_HISTORY_CAP = 200;

// ------------------------------------------------------------------ behaviour constants
const C = {
  SPAM_COUNT: 5,
  SPAM_SECONDS: 6,
  RAID_JOINS: 6,
  RAID_SECONDS: 15,
  RAID_MODE_SECONDS: 600,
  NEW_ACCOUNT_DAYS: 3,
  PROACTIVE_EVERY: 3,
  PROACTIVE_COOLDOWN: 15,
  FOLLOWUP_WINDOW: 600,
  USER_AI_COOLDOWN: 3,
  NOTICE_COOLDOWN: 90,
  WARN_COOLDOWN: 8,
  XP_COOLDOWN: 45,
  CONVO_WINDOW: 45,            // seconds: 2+ humans talking within this window = a human conversation
  APPROVAL_TTL: 24 * 3600,     // AI server plans expire after 24h
  REMOVAL_APPROVAL_TTL: 7 * 24 * 3600, // BAN/KICK requests wait up to 7 days for the owner
  SUGGEST_COOLDOWN: 86400,     // one BAN/KICK request per member/kind per day
  OWNER_IDLE_SECONDS: 900,     // owner counts as "returned" after 15 minutes of silence
  RETURN_REPORT_GAP: 1800,     // never send two return reports within 30 minutes
};

// Owner editable settings (control panel).
const SETTING_DEFAULTS = {
  react_abuse: true,
  dm_moderation_notice: true,
  delete_abusive: true,
  nsfw_filter: true,
  nsfw_image_scan: false,
  link_filter: true,
  levelup_msgs: true,
  include_owner: true,
  ai_analysis: true,
  fight_public_reply: false,
  daily_dm: false,
  talk_mode: 'active',
  alert_level: 'all',
  warns_before_timeout: 1,
  timeout_minutes: 60,
  max_timeout_minutes: 1440,
  warn_expiry_days: 30,
  chat_everywhere: true,
  return_report: true,
  kick_suggest_after: 2,
  ban_suggest_after: 3,
  report_hours: 10,
  burst_limit: 5,
  burst_window_min: 10,
  tz_offset: 5,
  report_recipients: [],
  alert_recipients: [],
  custom_words: [],
  allow_words: [],
};
const SETTING_LIMITS = {
  warns_before_timeout: [0, 20], timeout_minutes: [1, 1440], max_timeout_minutes: [1, 40320],
  warn_expiry_days: [0, 365], ban_suggest_after: [0, 50], kick_suggest_after: [0, 50], report_hours: [0, 168],
  burst_limit: [1, 50], burst_window_min: [1, 120], tz_offset: [-12, 14],
};
const SETTING_CHOICES = { talk_mode: ['mention', 'active'], alert_level: ['all', 'important', 'off'] };

function validateEnv() {
  const errors = [];
  const warnings = [];
  if (!TOKEN) errors.push('DISCORD_TOKEN set nahi hai.');
  if (!OWNER_ID) errors.push('OWNER_ID set nahi hai.');
  else if (!/^\d{15,25}$/.test(OWNER_ID)) errors.push('OWNER_ID sirf numeric Discord user ID honi chahiye.');
  if (!GEMINI_KEYS.length) warnings.push('Koi GEMINI_API_KEY_* nahi mili: AI features band rahenge (moderation phir bhi chalegi).');
  else if (!GEMINI_KEYS.some((k) => k.n === 1)) warnings.push('GEMINI_API_KEY_1 (primary) set nahi hai.');
  else if (GEMINI_KEYS.length < 2) warnings.push('GEMINI_API_KEY_2 (backup) set nahi hai: automatic failover nahi hoga.');
  return { errors, warnings };
}

module.exports = {
  TOKEN, OWNER_ID, GEMINI_BASE, GEMINI_MODEL, GEMINI_FALLBACK, GEMINI_THINKING, AI_MODELS, GEMINI_RPM, GEMINI_KEYS,
  DATA_FILE, INCIDENT_CAP, HOURLY_CAP, PER_USER_HISTORY_CAP, REPORT_HISTORY_CAP, C,
  SETTING_DEFAULTS, SETTING_LIMITS, SETTING_CHOICES, validateEnv,
  PORT: envStr('PORT'),
  PRESENCE_INTENT: envStr('PRESENCE_INTENT', '0') === '1',
  envStr, envInt,
};
