'use strict';
require('./setup');
const test = require('node:test');
const assert = require('node:assert/strict');
const { PermissionFlagsBits } = require('discord.js');
const rt = require('../src/core/runtime');
const cfg = require('../src/config/config');
const db = require('../src/database/database');
const F = require('./fakes');
const { automod } = require('../src/moderation/automod');
const approval = require('../src/moderation/approval');
const { handleOwnerPrefix } = require('../src/commands/ownerCommands');
const { timeoutsFor } = require('../src/moderation/incidents');

const OWNER = cfg.OWNER_ID;
function setup() {
  const guild = F.makeGuild();
  const channel = F.makeChannel(guild);
  const { client, ownerDMs } = F.makeClient(guild, OWNER);
  rt.client = client;
  db.data.log_channel = null;
  rt.alertTimes.length = 0; rt.burstUntil = 0; rt.suggested.clear();
  return { guild, channel, ownerDMs };
}
const flush = () => new Promise((r) => setTimeout(r, 30));
const say = async (env, member, content) => {
  rt.lastWarnAt.clear(); // the 8s anti-double-count window is tested separately
  const msg = F.makeMessage({ guild: env.guild, channel: env.channel, member, content });
  const handled = await automod(msg);
  return { msg, handled };
};

test('1st violation: message deleted + Warning 1, NO timeout; warning persisted', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  const { msg, handled } = await say(env, bob, 'tu chutiya hai');
  assert.equal(handled, true);
  assert.equal(msg.deleted, true);
  assert.equal(db.data.warnings[bob.id].length, 1);
  assert.equal(bob.calls.timeout.length, 0);
  assert.equal(timeoutsFor(env.guild.id, bob.id).length, 0);
  assert.ok(env.channel.sent.some((o) => /Warning 1/.test(o.content)) || msg.replies.some((o) => /Warning 1/.test(o.content)));
  assert.equal(db.save(), true);
});

test('2nd violation: Warning 2 + 60 minute timeout + timeout history recorded', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  await say(env, bob, 'chutiya');
  const { msg } = await say(env, bob, 'madarchod');
  assert.equal(msg.deleted, true);
  assert.equal(db.data.warnings[bob.id].length, 2);
  assert.equal(bob.calls.timeout.length, 1);
  assert.equal(bob.calls.timeout[0][0], 60 * 60 * 1000);
  assert.equal(timeoutsFor(env.guild.id, bob.id).length, 1);
  assert.equal(timeoutsFor(env.guild.id, bob.id)[0].m, 60);
});

test('rapid duplicate violations inside the cooldown are not double counted', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  rt.lastWarnAt.clear();
  const a = F.makeMessage({ guild: env.guild, channel: env.channel, member: bob, content: 'chutiya' });
  const b = F.makeMessage({ guild: env.guild, channel: env.channel, member: bob, content: 'gandu' });
  await automod(a); await automod(b);
  assert.equal(db.data.warnings[bob.id].length, 1);
  assert.equal(b.deleted, true); // still removed
});

test('already timed-out member is not timed out again (no loop)', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  await say(env, bob, 'chutiya'); await say(env, bob, 'chutiya');
  assert.equal(bob.calls.timeout.length, 1);
  await say(env, bob, 'chutiya');           // still timed out
  assert.equal(bob.calls.timeout.length, 1);
  assert.equal(timeoutsFor(env.guild.id, bob.id).length, 1);
});

test('NEVER timed out: server owner, bot owner, administrators, higher-role members; staff are skipped by automod', async () => {
  const env = setup();
  const { applyTimeout } = require('../src/moderation/timeout');
  const guildOwner = F.makeMember(env.guild, { id: env.guild.ownerId, name: 'gowner', pos: 1 });
  const botOwner = F.makeMember(env.guild, { id: OWNER, name: 'owner', pos: 1 });
  const admin = F.makeMember(env.guild, { name: 'admin', admin: true, pos: 1 });
  const senior = F.makeMember(env.guild, { name: 'senior', pos: 80 });
  const peer = F.makeMember(env.guild, { name: 'peer', pos: 50 });
  const self = env.guild.members.me;
  for (const m of [guildOwner, botOwner, admin, senior, peer, self]) {
    const r = await applyTimeout(m, 60, 'test');
    assert.equal(r.ok, false, `${m.displayName} must be protected`);
    assert.equal(m.calls.timeout.length, 0);
  }
  const mod = F.makeMember(env.guild, { name: 'mod', pos: 2, perms: [PermissionFlagsBits.ManageMessages] });
  assert.equal((await say(env, mod, 'chutiya')).handled, false);
  assert.equal(db.data.warnings[mod.id], undefined);
});

test('KICK/BAN are only REQUESTED (after 2 / 3 timeouts), never executed automatically', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  const expire = () => { bob.communicationDisabledUntilTimestamp = null; };
  await say(env, bob, 'chutiya'); await say(env, bob, 'chutiya');                  // timeout #1
  await flush();
  assert.equal(env.ownerDMs.length >= 1, true);                                    // alert DMs only
  assert.equal(approval.pendingRemovals(env.guild.id).length, 0);
  expire(); await say(env, bob, 'chutiya');                                        // timeout #2 -> KICK request
  const kicks = approval.pendingRemovals(env.guild.id, 'kick');
  assert.equal(kicks.length, 1);
  assert.equal(approval.pendingRemovals(env.guild.id, 'ban').length, 0);
  assert.equal(bob.calls.kick.length, 0);
  const dm = env.ownerDMs.find((d) => d.components && d.embeds);
  assert.ok(dm, 'owner got an approval request DM with buttons + embed');
  assert.equal(timeoutsFor(env.guild.id, bob.id).length, 2);
  expire(); await say(env, bob, 'chutiya');                                        // timeout #3 -> BAN request
  assert.equal(approval.pendingRemovals(env.guild.id, 'ban').length, 1);
  assert.equal(approval.pendingRemovals(env.guild.id, 'kick').length, 0, 'ban request supersedes kick request');
  assert.equal(bob.calls.kick.length, 0);
  assert.equal(env.guild.calls.filter((c) => c[0] === 'ban').length, 0, 'no automatic ban');
});

test('owner approval executes KICK; unauthorized users cannot approve; wrong command kind is refused', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  const expire = () => { bob.communicationDisabledUntilTimestamp = null; };
  await say(env, bob, 'chutiya'); await say(env, bob, 'chutiya'); expire(); await say(env, bob, 'chutiya');
  const entry = approval.pendingRemovals(env.guild.id, 'kick')[0];
  assert.ok(entry);
  assert.deepEqual(Object.keys(entry.plan.actions[0]).sort(), ['action', 'reason', 'target']);

  // 1) random member presses approve
  const replies = [];
  const evil = { customId: 'jv_approve', user: { id: '123123123123123123' }, message: { id: entry.message_id }, guildId: env.guild.id,
    reply: async (o) => replies.push(o), channel: env.channel };
  await approval.handleApprovalButton(evil);
  assert.match(replies[0].content, /sirf Owner/);
  assert.equal(bob.calls.kick.length, 0);

  // 2) owner types !approveban while only a KICK is pending -> refused
  const ownerUser = F.makeMember(env.guild, { id: OWNER, name: 'owner', pos: 90 });
  const m1 = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: '!approveban' });
  assert.equal(await handleOwnerPrefix(m1), true);
  assert.match(m1.replies[0].content, /Plan nahi mila/);
  assert.equal(bob.calls.kick.length, 0);

  // 3) non-owner typing !approvekick is ignored entirely
  const m2 = F.makeMessage({ guild: env.guild, channel: env.channel, member: F.makeMember(env.guild, { name: 'sneaky', admin: true }), content: `!approvekick ${entry.plan_id}` });
  assert.equal(await handleOwnerPrefix(m2), false);
  assert.equal(bob.calls.kick.length, 0);

  // 4) owner approves with the proper command -> executed exactly once
  const m3 = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: `!approvekick ${entry.plan_id}` });
  await handleOwnerPrefix(m3);
  assert.equal(bob.calls.kick.length, 1);
  assert.equal(approval.pendingRemovals(env.guild.id).length, 0);
  // double approval is impossible
  const m4 = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: `!approvekick ${entry.plan_id}` });
  await handleOwnerPrefix(m4);
  assert.equal(bob.calls.kick.length, 1);
});

test('owner rejection leaves the member untouched', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  const expire = () => { bob.communicationDisabledUntilTimestamp = null; };
  await say(env, bob, 'chutiya'); await say(env, bob, 'chutiya'); expire(); await say(env, bob, 'chutiya');
  const entry = approval.pendingRemovals(env.guild.id, 'kick')[0];
  const ownerUser = F.makeMember(env.guild, { id: OWNER, name: 'owner', pos: 90 });
  await handleOwnerPrefix(F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: `!reject ${entry.plan_id}` }));
  assert.equal(approval.pendingRemovals(env.guild.id).length, 0);
  assert.equal(bob.calls.kick.length, 0);
});

test('pending requests and warnings survive a restart (reload from disk)', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  await say(env, bob, 'chutiya'); await say(env, bob, 'chutiya'); bob.communicationDisabledUntilTimestamp = null; await say(env, bob, 'chutiya');
  db.save();
  const before = JSON.stringify(Object.keys(db.data.pending_approvals));
  db.data.pending_approvals = {}; db.data.warnings = {}; db.data.timeout_history = {};
  db.load();
  assert.equal(JSON.stringify(Object.keys(db.data.pending_approvals)), before);
  assert.equal(db.data.warnings[bob.id].length, 3);
  assert.equal(db.data.timeout_history[bob.id].length, 2);
});

test('an approval that was executing during a crash is marked interrupted, never replayed', async () => {
  const env = setup();
  db.data.pending_approvals['1'.repeat(18)] = { guild_id: env.guild.id, channel_id: '2'.repeat(18), message_id: '1'.repeat(18), requester_id: OWNER,
    plan: { summary: 's', actions: [{ action: 'kick_member', target: '3'.repeat(18) }] }, plan_id: 'DEADBEEF', status: 'executing' };
  rt.approvalRecoveryDone = false;
  approval.recoverInterrupted();
  assert.equal(db.data.pending_approvals['1'.repeat(18)].status, 'interrupted');
  const e = db.data.pending_approvals['1'.repeat(18)];
  const ch = env.channel;
  await approval.approveEntry(env.guild, ch, e);          // must refuse (not pending)
  const last = ch.sent[ch.sent.length - 1];
  assert.match(typeof last === 'string' ? last : last.content, /pending nahi/);
});

test('owner-only "!" commands: non-owner is ignored, owner works', async () => {
  const env = setup();
  const stranger = F.makeMember(env.guild, { name: 'x', admin: true });
  assert.equal(await handleOwnerPrefix(F.makeMessage({ guild: env.guild, channel: env.channel, member: stranger, content: '!status' })), false);
  const ownerUser = F.makeMember(env.guild, { id: OWNER, name: 'owner' });
  const m = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: '!status' });
  assert.equal(await handleOwnerPrefix(m), true);
  assert.match(m.replies[0].content, /Online/);
  assert.ok(!m.replies[0].content.includes('AIza'));
  const h = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: '!ohelp' });
  await handleOwnerPrefix(h);
  for (const c of ['!report', '!warnings', '!userinfo', '!modlogs', '!pending', '!approveban', '!approvekick', '!reject', '!resetwarnings', '!status']) assert.ok(h.replies[0].content.includes(c), c);
});

test('!resetwarnings / !warnings / !modlogs / !userinfo work for the owner', async () => {
  const env = setup();
  const bob = F.makeMember(env.guild, { name: 'bob', pos: 2 });
  await say(env, bob, 'chutiya');
  const ownerUser = F.makeMember(env.guild, { id: OWNER, name: 'owner' });
  const run = async (c) => { const m = F.makeMessage({ guild: env.guild, channel: env.channel, member: ownerUser, content: c }); await handleOwnerPrefix(m); return m.replies[0].content; };
  assert.match(await run(`!warnings ${bob.id}`), /warnings: 1/);
  assert.match(await run(`!userinfo ${bob.id}`), /Warnings: 1/);
  assert.match(await run(`!modlogs ${bob.id}`), /abuse/);
  assert.match(await run(`!resetwarnings ${bob.id}`), /reset/);
  assert.equal(db.data.warnings[bob.id], undefined);
});

test('spam / flood detection triggers a warning', async () => {
  const env = setup();
  const sp = F.makeMember(env.guild, { name: 'spammer', pos: 2 });
  let handled = false;
  rt.spamHist.clear(); rt.dupHist.clear(); rt.lastWarnAt.clear();
  for (let i = 0; i < 5; i += 1) {
    const m = F.makeMessage({ guild: env.guild, channel: env.channel, member: sp, content: `hello ${i}` });
    handled = await automod(m);
  }
  assert.equal(handled, true);
  assert.equal(db.data.warnings[sp.id].length, 1);
  assert.equal(db.data.warnings[sp.id][0].reason, 'Spam');
});

test('targeted abuse is classified as harassment', async () => {
  const env = setup();
  const a = F.makeMember(env.guild, { name: 'a', pos: 2 }); const b = F.makeMember(env.guild, { name: 'b', pos: 2 });
  rt.lastWarnAt.clear();
  const m = F.makeMessage({ guild: env.guild, channel: env.channel, member: a, content: `<@${b.id}> tu chutiya hai`, mentions: [b.user] });
  await automod(m);
  assert.match(db.data.warnings[a.id][0].reason, /Harassment/);
  assert.ok(db.data.incidents.some((x) => x.k === 'harassment' && x.u === a.id));
});

test('AI context check: insult NOT in word list, no mention -> harassment warning (high confidence only)', async () => {
  const env = setup();
  const a = F.makeMember(env.guild, { name: 'a', pos: 2 });
  const reply = (j) => { global.fetch = async () => ({ status: 200, text: async () => JSON.stringify({ candidates: [{ content: { parts: [{ text: JSON.stringify(j) }] } }] }) }); };
  reply({ abusive: true, confidence: 'high', reason: 'insult' });
  rt.lastWarnAt.clear();
  const m = F.makeMessage({ guild: env.guild, channel: env.channel, member: a, content: 'tu bohat ganda aur bekaar insan hai' });
  assert.equal(await automod(m), true);
  assert.match(db.data.warnings[a.id][0].reason, /Harassment/);
  // low confidence / not abusive -> nothing
  const b = F.makeMember(env.guild, { name: 'b', pos: 2 });
  reply({ abusive: true, confidence: 'low' });
  const m2 = F.makeMessage({ guild: env.guild, channel: env.channel, member: b, content: 'tu bohat acha insan hai yaar' });
  assert.equal(await automod(m2), false);
  assert.equal(db.data.warnings[b.id], undefined);
});
