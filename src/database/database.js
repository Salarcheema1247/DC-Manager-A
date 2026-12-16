'use strict';
/**
 * Persistent JSON database (atomic writes + rolling backup).
 *
 * - Same schema/file name as the old Python bot (salar_data.json), so existing data loads directly.
 * - Discord IDs are strings. Legacy numeric IDs (>= 2^53) are quoted BEFORE JSON.parse so no precision is lost.
 * - A corrupt main file falls back to the .bak file. If both are corrupt, saving is blocked so nothing is overwritten.
 */
const fs = require('node:fs');
const path = require('node:path');
const logger = require('../utils/logger');
const cfg = require('../config/config');

const { DATA_FILE, SETTING_DEFAULTS, SETTING_LIMITS, SETTING_CHOICES } = cfg;

const DEFAULT_RULES = '1. Respect everyone.\n2. No gaali-galoch.\n3. No spam.\n4. No ads/links without permission.\n5. Owner aur mods ki baat maano.';
const ID_FIELDS = ['log_channel', 'welcome_channel', 'auto_role', 'temp_vc_trigger', 'leave_channel', 'levelup_channel',
  'ticket_category', 'staff_role', 'announce_channel'];

function makeDefaults() {
  return {
    log_channel: null, welcome_channel: null, auto_role: null, temp_vc_trigger: null, temp_vcs: [], chat_channels: [],
    automod: true, leave_channel: null, levelup_channel: null, ticket_category: null, staff_role: null,
    level_roles: {}, xp: {}, rules: DEFAULT_RULES, warnings: {}, channel_activity: {},
    stats: { messages: 0, joins: 0, leaves: 0, warns: 0, timeouts: 0, deleted: 0 },
    ai_memory: {}, undo_history: [], pending_approvals: {}, afk: {}, announce_channel: null,
    scheduled_announcements: [], settings: {}, incidents: [], hourly: {}, last_report_at: 0, owner_upto: 0, migr_v: 0,
    // Node migration additions
    timeout_history: {}, report_history: [], last_return_report_at: 0, last_daily_day: '',
    reaction_roles: {}, button_replies: {},
  };
}

// ---------------------------------------------------------------- id + type helpers
const isInt = (v) => typeof v === 'number' && Number.isInteger(v);
function toId(v) {
  if (typeof v === 'string' && /^\d{5,25}$/.test(v)) return v;
  if (typeof v === 'number' && Number.isSafeInteger(v) && v > 0) return String(v);
  return null;
}
const idOrZero = (v) => (v === '0' || v === 0 ? '0' : toId(v) || '0');
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const nonNegInt = (v, d = 0) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? Math.floor(v) : d);

// ---------------------------------------------------------------- settings
function cleanSettings(raw) {
  raw = isObj(raw) ? raw : {};
  const out = {};
  for (const [key, def] of Object.entries(SETTING_DEFAULTS)) {
    let val = Object.prototype.hasOwnProperty.call(raw, key) ? raw[key] : def;
    if (typeof def === 'boolean') {
      val = typeof val === 'boolean' ? val : def;
    } else if (SETTING_CHOICES[key]) {
      val = SETTING_CHOICES[key].includes(val) ? val : def;
    } else if (typeof def === 'number') {
      const [lo, hi] = SETTING_LIMITS[key];
      val = isInt(val) ? Math.max(lo, Math.min(hi, val)) : def;
    } else if (Array.isArray(def)) {
      if (!Array.isArray(val)) val = [];
      else if (key.endsWith('_recipients')) val = [...new Set(val.map(toId).filter(Boolean))].slice(0, 10);
      else val = val.map((x) => String(x).trim().toLowerCase().slice(0, 40)).filter(Boolean).slice(0, 200);
    }
    out[key] = val;
  }
  return out;
}

// ---------------------------------------------------------------- legacy-safe JSON parse
/** Quote integer tokens with >= 16 digits (Discord snowflakes) outside of strings, then JSON.parse. */
function parseJsonPreservingIds(text) {
  const out = [];
  const n = text.length;
  let i = 0;
  let inStr = false;
  while (i < n) {
    const ch = text[i];
    if (inStr) {
      out.push(ch);
      if (ch === '\\') { out.push(text[i + 1] ?? ''); i += 2; continue; }
      if (ch === '"') inStr = false;
      i += 1;
      continue;
    }
    if (ch === '"') { inStr = true; out.push(ch); i += 1; continue; }
    if (ch === '-' || (ch >= '0' && ch <= '9')) {
      let j = i;
      if (text[j] === '-') j += 1;
      while (j < n && text[j] >= '0' && text[j] <= '9') j += 1;
      const intEnd = j;
      if (text[j] === '.' || text[j] === 'e' || text[j] === 'E') {
        while (j < n && /[0-9eE+\-.]/.test(text[j])) j += 1;
        out.push(text.slice(i, j));
        i = j;
        continue;
      }
      const tok = text.slice(i, intEnd);
      out.push(tok.replace('-', '').length >= 16 ? `"${tok}"` : tok);
      i = intEnd;
      continue;
    }
    out.push(ch);
    i += 1;
  }
  return JSON.parse(out.join(''));
}

// ---------------------------------------------------------------- sanitize (on load)
function sanitizeData(raw) {
  if (!isObj(raw)) raw = {};
  const d = { ...raw };
  const defaults = makeDefaults();
  for (const [key, def] of Object.entries(defaults)) {
    let v = d[key] === undefined ? def : d[key];
    if (Array.isArray(def) && !Array.isArray(v)) v = def;
    else if (isObj(def) && !isObj(v)) v = def;
    else if (typeof def === 'boolean' && typeof v !== 'boolean') v = def;
    else if (typeof def === 'string' && typeof v !== 'string') v = def;
    else if (typeof def === 'number' && typeof v !== 'number') v = def;
    d[key] = v;
  }
  for (const f of ID_FIELDS) d[f] = d[f] == null ? null : toId(d[f]);

  const st = isObj(d.stats) ? d.stats : {};
  for (const [k, def] of Object.entries(defaults.stats)) st[k] = nonNegInt(st[k], def);
  d.stats = st;

  d.temp_vcs = d.temp_vcs.map(toId).filter(Boolean);
  d.chat_channels = d.chat_channels.map(toId).filter(Boolean);

  d.scheduled_announcements = d.scheduled_announcements
    .filter((x) => isObj(x) && typeof x.text === 'string' && isInt(x.id) && isInt(x.at))
    .map((x) => ({ id: x.id, guild_id: toId(x.guild_id), channel_id: toId(x.channel_id), text: x.text, at: x.at, ping: x.ping || null }))
    .filter((x) => x.guild_id && x.channel_id);

  d.undo_history = d.undo_history
    .filter((x) => isObj(x) && toId(x.guild_id) && Array.isArray(x.created || []) && Array.isArray(x.irreversible || []))
    .map((x) => ({
      ...x, guild_id: toId(x.guild_id),
      created: (x.created || []).filter(isObj).map((it) => stringifyIds(it)),
      irreversible: (x.irreversible || []).map((v) => String(v).slice(0, 300)),
    })).slice(-50);

  const approvals = {};
  for (const [key, e] of Object.entries(d.pending_approvals)) {
    if (!isObj(e) || !isObj(e.plan) || !Array.isArray(e.plan.actions)) continue;
    const guild = toId(e.guild_id); const channel = toId(e.channel_id); const message = toId(e.message_id);
    if (!guild || !channel || !message) continue;
    const entry = { ...e, guild_id: guild, channel_id: channel, message_id: message, requester_id: toId(e.requester_id) };
    entry.plan = { ...e.plan };
    entry.plan.summary = String(entry.plan.summary || 'Server plan').slice(0, 900);
    entry.plan.actions = e.plan.actions.filter((a) => isObj(a) && typeof a.action === 'string');
    entry.status = ['pending', 'executing', 'interrupted'].includes(e.status) ? e.status : 'pending';
    entry.plan_id = String(e.plan_id || '').slice(0, 16).toUpperCase();
    approvals[String(key)] = entry;
  }
  d.pending_approvals = approvals;

  const afk = {};
  for (const [k, v] of Object.entries(d.afk)) {
    if (isObj(v) && typeof v.since === 'number') afk[String(k)] = { reason: String(v.reason || 'AFK').slice(0, 100), since: Math.floor(v.since) };
  }
  d.afk = afk;

  const xp = {};
  for (const [k, v] of Object.entries(d.xp)) {
    if (isObj(v) && Number.isFinite(Number(v.xp)) && Number.isFinite(Number(v.level))) {
      xp[String(k)] = { xp: Math.max(0, Math.floor(Number(v.xp))), level: Math.max(0, Math.floor(Number(v.level))) };
    }
  }
  d.xp = xp;

  const warnings = {};
  for (const [k, v] of Object.entries(d.warnings)) if (Array.isArray(v)) warnings[String(k)] = v.filter(isObj);
  d.warnings = warnings;

  const mem = {};
  for (const [k, v] of Object.entries(d.ai_memory)) {
    if (Array.isArray(v)) {
      mem[String(k)] = v.slice(-16).filter((m) => isObj(m) && ['user', 'assistant', 'model'].includes(m.role) && typeof m.content === 'string');
    }
  }
  d.ai_memory = mem;

  const lr = {};
  for (const [k, v] of Object.entries(d.level_roles)) {
    const id = toId(v);
    if (/^\d+$/.test(String(k)) && id) lr[String(k)] = id;
  }
  d.level_roles = lr;

  const ca = {};
  for (const [k, v] of Object.entries(d.channel_activity)) if (/^\d+$/.test(String(k)) && isInt(v) && v >= 0) ca[String(k)] = v;
  d.channel_activity = ca;

  d.settings = cleanSettings(d.settings);

  d.incidents = d.incidents.map(sanitizeIncident).filter(Boolean).slice(-cfg.INCIDENT_CAP);

  const hourly = {};
  for (const [k, v] of Object.entries(d.hourly)) {
    if (/^\d+$/.test(String(k)) && isObj(v)) hourly[String(k)] = { m: nonNegInt(v.m), j: nonNegInt(v.j), l: nonNegInt(v.l) };
  }
  d.hourly = Object.fromEntries(Object.keys(hourly).sort((a, b) => a - b).slice(-cfg.HOURLY_CAP).map((k) => [k, hourly[k]]));

  d.last_report_at = nonNegInt(d.last_report_at);
  d.owner_upto = nonNegInt(d.owner_upto);
  d.migr_v = nonNegInt(d.migr_v);
  d.last_return_report_at = nonNegInt(d.last_return_report_at);
  d.last_daily_day = typeof d.last_daily_day === 'string' ? d.last_daily_day : '';

  // timeout history: keep valid entries; if missing (old Python data) rebuild it from incidents.
  const th = {};
  const hasHistory = isObj(raw.timeout_history);
  if (hasHistory) {
    for (const [uid, list] of Object.entries(d.timeout_history)) {
      if (!toId(uid) || !Array.isArray(list)) continue;
      th[uid] = list.filter(isObj).map((x) => ({
        t: nonNegInt(x.t), g: toId(x.g) || '0', m: nonNegInt(x.m), r: String(x.r || '').slice(0, 120),
      })).slice(-cfg.PER_USER_HISTORY_CAP);
    }
  } else {
    for (const x of d.incidents) {
      if (x.a === 'timeout' && x.u !== '0') {
        (th[x.u] = th[x.u] || []).push({ t: x.t, g: x.g, m: 0, r: x.d });
      }
    }
  }
  d.timeout_history = th;

  d.report_history = d.report_history.filter(isObj).map((x) => ({
    t: nonNegInt(x.t), g: toId(x.g) || '0', kind: String(x.kind || '').slice(0, 20), since: nonNegInt(x.since),
    incidents: nonNegInt(x.incidents), ok: Boolean(x.ok),
  })).slice(-cfg.REPORT_HISTORY_CAP);
  return d;
}

function stringifyIds(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj)) {
    if (typeof v === 'number' && !Number.isSafeInteger(v)) out[k] = String(v);
    else out[k] = v;
  }
  return out;
}

function sanitizeIncident(x) {
  if (!isObj(x) || !isInt(x.t) || typeof x.k !== 'string') return null;
  const g = toId(x.g); const u = idOrZero(x.u);
  if (!g) return null;
  return {
    t: x.t, g, k: x.k.slice(0, 20), u, n: String(x.n || '').slice(0, 40), c: idOrZero(x.c),
    a: String(x.a || '').slice(0, 40), d: String(x.d || '').slice(0, 120), x: x.x ? 1 : 0,
  };
}

// ---------------------------------------------------------------- load / save
const state = { loadedFromBackup: false, recoveryBlocked: false, lastBak: 0, lastSaveError: '' };
let data = makeDefaults();

function readFileData(file) {
  const text = fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '');
  const loaded = parseJsonPreservingIds(text);
  if (!isObj(loaded)) throw new Error('JSON root object nahi hai');
  return sanitizeData(loaded);
}

function load() {
  try { fs.mkdirSync(path.dirname(DATA_FILE), { recursive: true }); } catch (e) { logger.warn('Data folder nahi ban saka:', e.message); }
  const bak = `${DATA_FILE}.bak`;
  const anyExisting = [DATA_FILE, bak].some((p) => fs.existsSync(p));
  for (const file of [DATA_FILE, bak]) {
    if (!fs.existsSync(file)) continue;
    try {
      const result = readFileData(file);
      if (file !== DATA_FILE) {
        state.loadedFromBackup = true;
        logger.warn('Main data file kharab thi, backup se load kiya. Valid backup ko overwrite nahi karunga.');
      }
      replaceData(result);
      return data;
    } catch (e) {
      logger.error(`Data file '${file}' parh/validate nahi hui: ${e.message}`);
    }
  }
  if (anyExisting) {
    state.recoveryBlocked = true;
    logger.error('CRITICAL: Main aur backup data dono invalid. Safety ke liye save band; purani files overwrite nahi hongi.');
  }
  replaceData(sanitizeData({}));
  return data;
}

function replaceData(next) {
  for (const k of Object.keys(data)) delete data[k];
  Object.assign(data, next);
}

/** Cheap in-place bounds enforcement (does not replace nested objects, so live references stay valid). */
function enforceCaps() {
  if (data.incidents.length > cfg.INCIDENT_CAP) data.incidents.splice(0, data.incidents.length - cfg.INCIDENT_CAP);
  const hk = Object.keys(data.hourly);
  if (hk.length > cfg.HOURLY_CAP) {
    for (const k of hk.sort((a, b) => a - b).slice(0, hk.length - cfg.HOURLY_CAP)) delete data.hourly[k];
  }
  for (const list of Object.values(data.warnings)) if (list.length > cfg.PER_USER_HISTORY_CAP) list.splice(0, list.length - cfg.PER_USER_HISTORY_CAP);
  for (const list of Object.values(data.timeout_history)) if (list.length > cfg.PER_USER_HISTORY_CAP) list.splice(0, list.length - cfg.PER_USER_HISTORY_CAP);
  if (data.undo_history.length > 50) data.undo_history.splice(0, data.undo_history.length - 50);
  if (data.report_history.length > cfg.REPORT_HISTORY_CAP) data.report_history.splice(0, data.report_history.length - cfg.REPORT_HISTORY_CAP);
  const mk = Object.keys(data.ai_memory);
  if (mk.length > 400) for (const k of mk.slice(0, mk.length - 300)) delete data.ai_memory[k];
  data.settings = cleanSettings(data.settings);
}

/** Atomic synchronous save. Returns true on success. Never overwrites corrupt/valid backups wrongly. */
function save() {
  if (state.recoveryBlocked) {
    logger.warn('Save skipped: data recovery required; existing files protected.');
    return false;
  }
  const tmp = `${DATA_FILE}.tmp`;
  try {
    enforceCaps();
    const json = JSON.stringify(data, null, 1);
    const fd = fs.openSync(tmp, 'w');
    try { fs.writeSync(fd, json); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
    const nowMs = Date.now();
    if (fs.existsSync(DATA_FILE) && !state.loadedFromBackup && nowMs - state.lastBak > 300000) {
      try { fs.copyFileSync(DATA_FILE, `${DATA_FILE}.bak`); state.lastBak = nowMs; } catch { /* backup is best-effort */ }
    }
    fs.renameSync(tmp, DATA_FILE);
    state.loadedFromBackup = false;
    state.lastSaveError = '';
    return true;
  } catch (e) {
    state.lastSaveError = e.message;
    logger.error('Save failed:', e);
    return false;
  }
}

let saveTimer = null;
/** Debounced save for frequent, low-importance writes (XP, memory). */
function scheduleSave(delayMs = 3000) {
  if (saveTimer) return;
  saveTimer = setTimeout(() => { saveTimer = null; save(); }, delayMs);
  if (saveTimer.unref) saveTimer.unref();
}

// ---------------------------------------------------------------- settings accessors
function S(name) {
  const v = data.settings && Object.prototype.hasOwnProperty.call(data.settings, name) ? data.settings[name] : undefined;
  return v === undefined ? SETTING_DEFAULTS[name] : v;
}
function setSetting(name, value) {
  data.settings = cleanSettings({ ...(data.settings || {}), [name]: value });
}

/** One-time upgrade of legacy settings (same as the Python bot's migr_v < 1 step). */
function runMigrations() {
  if ((data.migr_v || 0) < 1) {
    data.settings = cleanSettings({
      ...(data.settings || {}), talk_mode: 'active', chat_everywhere: true, warns_before_timeout: 1,
      timeout_minutes: 60, delete_abusive: true,
    });
    data.migr_v = 1;
    save();
    logger.info('Settings migrate hui: bina mention chat ON, 1 warning ke baad 60 min timeout.');
  }
}

load();

module.exports = {
  data, load, save, scheduleSave, S, setSetting, cleanSettings, sanitizeData, parseJsonPreservingIds, makeDefaults,
  toId, runMigrations, state, DATA_FILE,
};
