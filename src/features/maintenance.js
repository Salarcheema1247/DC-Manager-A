'use strict';
/** Periodic jobs (started once): autosave + memory sweeps, approval expiry, announcements, reports. */
const rt = require('../core/runtime');
const { save } = require('../database/database');
const { expireOldApprovals } = require('../moderation/approval');
const { announceTick } = require('./announcements');
const { reportTick, dailyTick } = require('../reports/periodicReports');
const logger = require('../utils/logger');

function sweepMap(map, maxAgeSec, getTime) {
  const now = Date.now() / 1000;
  for (const [k, v] of map) if (now - getTime(v) > maxAgeSec) map.delete(k);
}

function autosave() {
  save();
  sweepMap(rt.spamHist, 3600, (a) => a[a.length - 1] || 0);
  for (const k of [...rt.dupHist.keys()]) if (!rt.spamHist.has(k)) rt.dupHist.delete(k);
  for (const m of [rt.xpLast, rt.recentTalk, rt.userAiLast, rt.afkNoticeLast, rt.lastWarnAt, rt.noticeLast, rt.fightCooldown, rt.lastProactive]) sweepMap(m, 3600, (t) => t);
  sweepMap(rt.heat, 3600, (a) => (a[a.length - 1] || [0])[0]);
  sweepMap(rt.joinHist, 3600, (a) => a[a.length - 1] || 0);
  sweepMap(rt.buf, 6 * 3600, (a) => (a[a.length - 1] || { ts: 0 }).ts);
  sweepMap(rt.suggested, 7 * 86400, (t) => t);
  for (const [k, v] of rt.raidUntil) if (v < Date.now() / 1000) rt.raidUntil.delete(k);
  rt.chanCounter.forEach((_, k) => { if (!rt.buf.has(k)) rt.chanCounter.delete(k); });
}

/** Runs a job without overlap and without ever throwing. */
function guarded(name, fn) {
  let running = false;
  return async () => {
    if (running || rt.shuttingDown) return;
    running = true;
    try { await fn(); } catch (e) { logger.error(`${name} error:`, e); } finally { running = false; }
  };
}

function startSchedulers() {
  if (rt.schedulersStarted) return; // reconnects must never create duplicate timers
  rt.schedulersStarted = true;
  const every = (ms, name, fn) => { const t = setInterval(guarded(name, fn), ms); if (t.unref) t.unref(); };
  every(5 * 60 * 1000, 'autosave', async () => { autosave(); await expireOldApprovals(); });
  every(30 * 1000, 'announce', announceTick);
  every(5 * 60 * 1000, 'report', reportTick);
  every(60 * 1000, 'daily report', dailyTick);
}

module.exports = { startSchedulers, autosave };
