'use strict';
const { dir, dataFile } = require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const db = require('../src/database/database');

test('legacy Python JSON: 18-digit ids keep full precision, ints become strings', () => {
  const legacy = `{
 "log_channel": 1234567890123456789,
 "chat_channels": [987654321098765432, 111222333444555666],
 "warnings": {"333444555666777888": [{"t": 1700000000, "reason": "Spam"}]},
 "pending_approvals": {"555": {"guild_id": 222333444555666777, "channel_id": 222333444555666778, "message_id": 222333444555666779,
    "requester_id": 111111111111111111, "plan": {"summary": "x 1234567890123456789 y", "actions": [{"action": "kick_member", "target": "333444555666777888"}]},
    "plan_id": "ABCD1234", "status": "pending"}},
 "incidents": [{"t": 1700000000, "g": 222333444555666777, "k": "abuse", "u": 333444555666777888, "n": "Bob", "c": 0, "a": "timeout", "d": "fuck"}],
 "settings": {"timeout_minutes": 30, "report_recipients": [111111111111111111]}
}`;
  const parsed = db.parseJsonPreservingIds(legacy);
  assert.equal(parsed.log_channel, '1234567890123456789');
  const clean = db.sanitizeData(parsed);
  assert.equal(clean.log_channel, '1234567890123456789');
  assert.deepEqual(clean.chat_channels, ['987654321098765432', '111222333444555666']);
  assert.equal(clean.pending_approvals['555'].guild_id, '222333444555666777');
  assert.equal(clean.pending_approvals['555'].plan.summary, 'x 1234567890123456789 y'); // strings untouched
  assert.equal(clean.settings.timeout_minutes, 30);
  assert.deepEqual(clean.settings.report_recipients, ['111111111111111111']);
  // timeout history rebuilt from old incidents so kick/ban thresholds keep working after migration
  assert.equal(clean.timeout_history['333444555666777888'].length, 1);
});

test('save/load round trip persists warnings, timeouts and settings across "restarts"', () => {
  db.data.warnings['42424'] = [{ t: 1, reason: 'Spam' }];
  db.data.timeout_history['42424'] = [{ t: 5, g: '222333444555666777', m: 60, r: 'x' }];
  db.setSetting('timeout_minutes', 77);
  assert.equal(db.save(), true);
  db.data.warnings = {}; db.data.timeout_history = {};
  db.load();
  assert.equal(db.data.warnings['42424'][0].reason, 'Spam');
  assert.equal(db.data.timeout_history['42424'][0].m, 60);
  assert.equal(db.S('timeout_minutes'), 77);
});

test('settings are validated (bad values fall back / clamp)', () => {
  const s = db.cleanSettings({ timeout_minutes: 99999, talk_mode: 'nope', include_owner: 'yes', report_recipients: ['abc', '123456789012345678'] });
  assert.equal(s.timeout_minutes, 1440);
  assert.equal(s.talk_mode, 'active');
  assert.equal(s.include_owner, true);
  assert.deepEqual(s.report_recipients, ['123456789012345678']);
});

test('corrupt main file -> loads backup and does not clobber it; both corrupt -> saving blocked', () => {
  db.data.rules = 'BACKUP RULES';
  db.save();
  db.state.lastBak = 0; db.save();                                   // forces .bak copy of a good file
  assert.ok(fs.existsSync(`${dataFile}.bak`));
  fs.writeFileSync(dataFile, '{ this is not json');
  db.load();
  assert.equal(db.data.rules, 'BACKUP RULES');
  assert.equal(db.state.loadedFromBackup, true);
  fs.writeFileSync(`${dataFile}.bak`, 'garbage');
  fs.writeFileSync(dataFile, 'garbage too');
  db.load();
  assert.equal(db.state.recoveryBlocked, true);
  assert.equal(db.save(), false);
  assert.equal(fs.readFileSync(dataFile, 'utf8'), 'garbage too');    // untouched
  db.state.recoveryBlocked = false; db.state.loadedFromBackup = false;
  fs.rmSync(dataFile); fs.rmSync(`${dataFile}.bak`); db.load();
});

test('no temp file left behind after atomic save', () => {
  db.save();
  assert.equal(fs.existsSync(`${dataFile}.tmp`), false);
  assert.ok(path.dirname(dataFile) === dir);
});

test('caps are enforced in place', () => {
  for (let i = 0; i < 3300; i += 1) db.data.incidents.push({ t: i, g: '1'.repeat(18), k: 'spam', u: '0', n: '', c: '0', a: 'warn', d: '', x: 0 });
  db.save();
  assert.ok(db.data.incidents.length <= 3000);
});
