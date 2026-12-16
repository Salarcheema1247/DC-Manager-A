'use strict';
require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const rt = require('../src/core/runtime');
const cfg = require('../src/config/config');
const db = require('../src/database/database');
const F = require('./fakes');
const { collectStats } = require('../src/reports/analytics');
const { renderChart } = require('../src/reports/charts');
const { ownerActivity, deliverOwnerReport } = require('../src/reports/ownerReports');
const { logIncident } = require('../src/moderation/incidents');

function env() {
  const guild = F.makeGuild(); const { client, ownerDMs } = F.makeClient(guild, cfg.OWNER_ID); rt.client = client;
  const m = F.makeMember(guild, { name: 'bob' }); const ch = F.makeChannel(guild);
  return { guild, ownerDMs, m, ch };
}

test('return report: sent once when owner comes back, no duplicates, history persisted', async () => {
  const e = env();
  global.fetch = async () => ({ status: 503, text: async () => '{}' });
  logIncident(e.guild, 'abuse', e.m, e.ch, 'warn', 'x', true);
  logIncident(e.guild, 'spam', e.m, e.ch, 'timeout', 'y', true);
  db.data.owner_upto = Math.floor(Date.now() / 1000) - 3600; db.data.last_return_report_at = 0; rt.lastReturnReport = 0; rt.ownerLastActive = 0;
  assert.equal(await ownerActivity(e.guild), true);
  assert.equal(e.ownerDMs.length, 1);
  rt.ownerLastActive = 1;
  assert.equal(await ownerActivity(e.guild), false, 'duplicate suppressed');
  assert.equal(e.ownerDMs.length, 1);
  assert.equal(db.data.report_history.at(-1).incidents, 2);
  assert.equal(db.data.report_history.at(-1).ok, true);
});

test('no report when nothing happened', async () => {
  const e = env(); rt.lastReturnReport = 0; db.data.last_return_report_at = 0; rt.ownerLastActive = 0;
  db.data.owner_upto = Math.floor(Date.now() / 1000) + 5;
  assert.equal(await ownerActivity(e.guild), false);
});

test('dashboard chart renders to a real PNG (needs sharp)', async (t) => {
  const e = env();
  for (let i = 0; i < 6; i += 1) logIncident(e.guild, i % 2 ? 'abuse' : 'spam', e.m, e.ch, i % 3 ? 'warn' : 'timeout', 'x');
  const now = Math.floor(Date.now() / 1000);
  const st = collectStats(e.guild, now - 36000, now + 10, 3600);
  assert.ok(st.incidents >= 6);
  const png = await renderChart(st, 'Test Guild - Report', 'subtitle');
  if (!png) { t.skip('sharp not installed here'); return; }
  assert.equal(png.subarray(1, 4).toString(), 'PNG');
  require('node:fs').writeFileSync(process.env.CHART_OUT || '/tmp/chart.png', png);
});
