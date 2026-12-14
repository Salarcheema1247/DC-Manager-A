'use strict';
// Data file: Python bot wali salar_data.json se bilkul compatible (wahi keys).
// Atomic save + backup + kharab file par safety.
const fs = require('fs');
const path = require('path');

const SETTING_DEFAULTS = {
  react_abuse: true, dm_moderation_notice: true, delete_abusive: true, nsfw_filter: true, nsfw_image_scan: false,
  link_filter: true, levelup_msgs: true, include_owner: true, ai_analysis: true, fight_public_reply: false,
  daily_dm: false, talk_mode: 'active', alert_level: 'all', warns_before_timeout: 1, timeout_minutes: 60,
  max_timeout_minutes: 1440, warn_expiry_days: 30, chat_everywhere: true, return_report: true,
  kick_suggest_after: 2, ban_suggest_after: 3, report_hours: 10, burst_limit: 5, burst_window_min: 10,
  tz_offset: 5, report_recipients: [], alert_recipients: [], custom_words: [], allow_words: [],
};
const SETTING_LIMITS = {
  warns_before_timeout: [0, 20], timeout_minutes: [1, 1440], max_timeout_minutes: [1, 40320],
  warn_expiry_days: [0, 365], ban_suggest_after: [0, 50], kick_suggest_after: [0, 50], report_hours: [0, 168],
  burst_limit: [1, 50], burst_window_min: [1, 120], tz_offset: [-12, 14],
};
const SETTING_CHOICES = { talk_mode: ['mention', 'active'], alert_level: ['all', 'important', 'off'] };

function cleanSettings(raw) {
  raw = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  const out = {};
  for (const [key, def] of Object.entries(SETTING_DEFAULTS)) {
    let val = key in raw ? raw[key] : def;
    if (typeof def === 'boolean') val = typeof val === 'boolean' ? val : def;
    else if (SETTING_CHOICES[key]) val = SETTING_CHOICES[key].includes(val) ? val : def;
    else if (typeof def === 'number') {
      const [lo, hi] = SETTING_LIMITS[key];
      val = Number.isInteger(val) ? Math.max(lo, Math.min(hi, val)) : def;
    } else if (Array.isArray(def)) {
      if (!Array.isArray(val)) val = [];
      else if (key.endsWith('_recipients')) val = val.filter((x) => Number.isInteger(x) && x > 0).slice(0, 10);
      else val = val.map((x) => String(x).trim().toLowerCase().slice(0, 40)).filter(Boolean).slice(0, 200);
    }
    out[key] = val;
  }
  return out;
}

const DEFAULTS = {
  log_channel: null, welcome_channel: null, auto_role: null, temp_vc_trigger: null, temp_vcs: [], chat_channels: [],
  automod: true, leave_channel: null, levelup_channel: null, ticket_category: null, staff_role: null,
  level_roles: {}, xp: {},
  rules: '1. Respect everyone.\n2. No gaali-galoch.\n3. No spam.\n4. No ads/links without permission.\n5. Owner aur mods ki baat maano.',
  warnings: {}, channel_activity: {},
  stats: { messages: 0, joins: 0, leaves: 0, warns: 0, timeouts: 0, deleted: 0 },
  ai_memory: {}, undo_history: [], pending_approvals: {}, afk: {}, announce_channel: null,
  scheduled_announcements: [], settings: {}, incidents: [], hourly: {}, last_report_at: 0, owner_upto: 0, migr_v: 0,
};
const clone = (v) => JSON.parse(JSON.stringify(v));
const isId = (x) => (Number.isInteger(x) && x > 0) || (typeof x === 'string' && /^\d{15,25}$/.test(x));


// ---- bari IDs (19 digit) ke liye apna JSON parser/writer.
// JS ka JSON.parse 17+ digit ke number ko round kar deta hai, to Discord IDs kharab ho jati hain.
// Yahan 16+ digit ke integers string ban jate hain, aur save par wapas bina quotes ke likhe jate hain
// (taake Python bot ki data file ke saath compatible rahe).
const ID_STR_RE = /^\d{16,25}$/;

function parseJson(text) {
  let i = 0;
  const ws = () => { while (i < text.length && ' \t\n\r'.includes(text[i])) i++; };
  const str = () => {
    if (text[i] !== '"') throw new Error(`position ${i}: string chahiye`);
    let j = i + 1;
    while (j < text.length) { if (text[j] === '\\') j += 2; else if (text[j] === '"') break; else j++; }
    const raw = text.slice(i, j + 1);
    i = j + 1;
    return JSON.parse(raw);
  };
  const val = () => {
    ws();
    const c = text[i];
    if (c === '{') {
      i++; const o = {}; ws();
      if (text[i] === '}') { i++; return o; }
      for (;;) {
        ws(); const k = str(); ws();
        if (text[i++] !== ':') throw new Error('":" chahiye');
        o[k] = val(); ws();
        const d = text[i++];
        if (d === '}') return o;
        if (d !== ',') throw new Error('"," chahiye');
      }
    }
    if (c === '[') {
      i++; const a = []; ws();
      if (text[i] === ']') { i++; return a; }
      for (;;) {
        a.push(val()); ws();
        const d = text[i++];
        if (d === ']') return a;
        if (d !== ',') throw new Error('"," chahiye');
      }
    }
    if (c === '"') return str();
    for (const [w, v] of [['true', true], ['false', false], ['null', null]]) {
      if (text.startsWith(w, i)) { i += w.length; return v; }
    }
    const re = /-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/y;
    re.lastIndex = i;
    const m = re.exec(text);
    if (!m) throw new Error(`position ${i}: galat value`);
    i = re.lastIndex;
    return /^\d{16,}$/.test(m[0]) ? m[0] : Number(m[0]);
  };
  const v = val(); ws();
  if (i !== text.length) throw new Error('JSON ke baad faltu text');
  return v;
}

function stringifyJson(v, indent = 1, lvl = 0) {
  const pad = (n) => ' '.repeat(indent * n);
  if (v === null || v === undefined) return 'null';
  if (typeof v === 'string') return ID_STR_RE.test(v) ? v : JSON.stringify(v);
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : 'null';
  if (typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) {
    if (!v.length) return '[]';
    return `[\n${v.map((x) => pad(lvl + 1) + stringifyJson(x, indent, lvl + 1)).join(',\n')}\n${pad(lvl)}]`;
  }
  const keys = Object.keys(v);
  if (!keys.length) return '{}';
  return `{\n${keys.map((k) => `${pad(lvl + 1)}${JSON.stringify(k)}: ${stringifyJson(v[k], indent, lvl + 1)}`).join(',\n')}\n${pad(lvl)}}`;
}

function sanitize(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) raw = {};
  const d = { ...raw };   // Python ki jo keys hum nahi jaante unhe bhi bacha ke rakho
  for (const [key, def] of Object.entries(DEFAULTS)) {
    let v = key in d ? d[key] : clone(def);
    if (Array.isArray(def)) v = Array.isArray(v) ? v : clone(def);
    else if (def && typeof def === 'object') v = v && typeof v === 'object' && !Array.isArray(v) ? v : clone(def);
    else if (def === null) v = v === null || isId(v) ? v : null;
    else if (typeof def === 'boolean') v = typeof v === 'boolean' ? v : def;
    else if (typeof def === 'string') v = typeof v === 'string' ? v : def;
    else if (typeof def === 'number') v = Number.isFinite(v) && v >= 0 ? Math.floor(v) : def;
    d[key] = v;
  }
  for (const [k, def] of Object.entries(DEFAULTS.stats)) {
    d.stats[k] = Number.isInteger(d.stats[k]) && d.stats[k] >= 0 ? d.stats[k] : def;
  }
  d.xp = Object.fromEntries(Object.entries(d.xp).filter(([, v]) => v && Number.isFinite(v.xp) && Number.isFinite(v.level))
    .map(([k, v]) => [String(k), { xp: Math.max(0, Math.floor(v.xp)), level: Math.max(0, Math.floor(v.level)) }]));
  d.afk = Object.fromEntries(Object.entries(d.afk).filter(([, v]) => v && Number.isFinite(v.since))
    .map(([k, v]) => [String(k), { reason: String(v.reason || 'AFK').slice(0, 100), since: Math.floor(v.since) }]));
  d.ai_memory = Object.fromEntries(Object.entries(d.ai_memory).filter(([, v]) => Array.isArray(v)).map(([k, v]) => [String(k),
    v.slice(-10).filter((m) => m && ['user', 'assistant', 'model'].includes(m.role) && typeof m.content === 'string')]));
  d.warnings = Object.fromEntries(Object.entries(d.warnings).filter(([, v]) => Array.isArray(v))
    .map(([k, v]) => [String(k), v.filter((w) => w && typeof w === 'object')]));
  d.level_roles = Object.fromEntries(Object.entries(d.level_roles).filter(([k, v]) => /^\d+$/.test(k) && isId(v)));
  d.temp_vcs = d.temp_vcs.filter(isId);
  d.chat_channels = d.chat_channels.filter(isId);
  d.settings = cleanSettings(d.settings);
  return d;
}

class Store {
  constructor(file) {
    this.file = file || process.env.DATA_FILE || 'salar_data.json';
    this.lastBak = 0;
    this.blocked = false;          // dono files kharab hon to purani files overwrite nahi karte
    this.fromBackup = false;
    this.data = this.load();
  }

  load() {
    const paths = [this.file, `${this.file}.bak`];
    const existing = paths.some((p) => fs.existsSync(p));
    for (const p of paths) {
      if (!fs.existsSync(p)) continue;
      try {
        const loaded = parseJson(fs.readFileSync(p, 'utf8'));
        if (!loaded || typeof loaded !== 'object' || Array.isArray(loaded)) throw new Error('JSON root object nahi hai');
        if (p !== this.file) { this.fromBackup = true; console.log('Main data file kharab thi, backup se load kiya.'); }
        return sanitize(loaded);
      } catch (e) { console.log(`Data file '${p}' parh nahi hui: ${e.message}`); }
    }
    if (existing) {
      this.blocked = true;
      console.log('CRITICAL: Main aur backup dono kharab. Safety ke liye save band; purani files overwrite nahi hongi.');
    }
    return sanitize({});
  }

  save() {
    if (this.blocked) { console.log('Save skipped: data recovery chahiye.'); return false; }
    const tmp = `${this.file}.tmp`;
    try {
      const dir = path.dirname(path.resolve(this.file));
      fs.mkdirSync(dir, { recursive: true });
      const safe = sanitize(this.data);
      for (const k of Object.keys(this.data)) delete this.data[k];
      Object.assign(this.data, safe);
      const fd = fs.openSync(tmp, 'w');
      try { fs.writeSync(fd, stringifyJson(this.data, 1)); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
      if (fs.existsSync(this.file) && !this.fromBackup && Date.now() - this.lastBak > 300000) {
        try { fs.copyFileSync(this.file, `${this.file}.bak`); this.lastBak = Date.now(); } catch (_) { /* koi baat nahi */ }
      }
      fs.renameSync(tmp, this.file);
      this.fromBackup = false;
      return true;
    } catch (e) { console.log('Save failed:', e.message); return false; }
  }

  S(name) { const v = (this.data.settings || {})[name]; return v === undefined ? SETTING_DEFAULTS[name] : v; }
  setSetting(name, value) { this.data.settings = cleanSettings({ ...this.data.settings, [name]: value }); }
}

module.exports = { Store, sanitize, cleanSettings, parseJson, stringifyJson, DEFAULTS, SETTING_DEFAULTS };
