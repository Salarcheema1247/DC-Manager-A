'use strict';
/**
 * In-memory runtime state shared between modules. Everything here is
 * bounded or periodically swept (see features/maintenance.js) so it cannot leak.
 */
const { BoundedSet } = require('../utils/helpers');

const rt = {
  client: null,
  START: Date.now() / 1000,
  buf: new Map(),            // channelId -> [{uid, name, text, ts, bot}] (max 15)
  spamHist: new Map(),       // userId -> [timestamps] (max SPAM_COUNT)
  dupHist: new Map(),        // userId -> [texts] (max 3)
  heat: new Map(),           // channelId -> [[ts, uid]] (max 6)
  joinHist: new Map(),       // guildId -> [timestamps] (max RAID_JOINS)
  raidUntil: new Map(),      // guildId -> ts
  chanCounter: new Map(),
  lastProactive: new Map(),
  fightCooldown: new Map(),
  lastWarnAt: new Map(),
  seenIds: new BoundedSet(1000),
  seenEdits: new BoundedSet(500),
  recentTalk: new Map(),     // `${channelId}:${userId}` -> ts
  userAiLast: new Map(),
  noticeLast: new Map(),
  afkNoticeLast: new Map(),
  xpLast: new Map(),
  alertTimes: [],
  burstUntil: 0,
  suggested: new Map(),      // `${kind}:${memberId}` -> ts
  ownerLastActive: 0,
  lastReturnReport: 0,
  startupChecked: false,
  approvalRecoveryDone: false,
  handlersRegistered: false,
  schedulersStarted: false,
  shuttingDown: false,
};

module.exports = rt;
