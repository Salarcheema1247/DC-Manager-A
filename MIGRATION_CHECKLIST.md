# Python -> Node.js feature checklist (bot__6_.py, 4019 lines)

| Original feature (Python) | Node.js location | Status |
|---|---|---|
| Gemini AI, key failover, models, rate limit, thinking config | `src/ai/gemini.js` (key1 -> key2 -> optional 3/4) | Migrated + unit-tested |
| Claude API / other providers | removed (as requested) | Removed |
| JSON DB, atomic save, .bak recovery, sanitize, migrations | `src/database/database.js` (same file name/schema; legacy int IDs preserved) | Migrated + tested |
| Abuse/NSFW detection (leet, spaced, Urdu, links, custom/allow words) | `src/moderation/words.js` | Migrated + tested |
| Spam/flood/dup/mass-mention, new-member links | `src/moderation/automod.js` | Migrated + tested |
| Harassment (targeted abuse) | `automod.js` (new, built on abuse detection) | New |
| Edited-message moderation | `events/handlers.js` onMessageUpdate | Migrated |
| Fight detection (AI, alert only) | `automod.js` checkFight | Migrated |
| NSFW image scan (optional) | `automod.js` imageIsNsfw | Migrated (not live-tested) |
| Warnings, expiry, escalating timeouts | `moderation/warnings.js`, `timeout.js` | Migrated + tested |
| Timeout protection (owner/admin/self/hierarchy) | `timeout.js` + `utils/permissions.js` | New/strengthened + tested |
| Kick/Ban suggestions + owner approval | `moderation/approval.js` | Migrated + hardened + tested |
| Pending approval persistence / interrupted recovery | `approval.js` | Migrated + tested |
| Owner alerts, burst summary chart, recipients | `reports/alerts.js`, `periodicReports.js` | Migrated |
| Return report on owner activity/presence | `reports/ownerReports.js` | Migrated + extended + tested |
| Periodic analysis report + chart | `reports/analytics.js`, `charts.js` (matplotlib -> SVG/sharp) | Migrated (chart visually verified) |
| Daily log report (16:00 UTC) | `periodicReports.js` dailyTick | Migrated |
| Owner `!` commands (11) | `commands/ownerCommands.js` | Migrated + tested |
| AI conversation, memory, follow-up, proactive, plans | `ai/conversation.js`, `events/messageCreate.js` | Migrated + tested |
| Owner text approvals (`haan ID`, `cancel ID`, `undo`) | `events/messageCreate.js` | Migrated + tested |
| AI action plans (38 actions) + undo | `management/plans.js`, `executor.js` | Migrated (Discord calls not live-tested) |
| Slash: ask afk status help server clear rules feedback poll rank leaderboard | `commands/generalCommands.js` | Migrated |
| Slash: /jarvis (25 subcommands) | `commands/moderationCommands.js` | Migrated |
| /panel (toggles, selects, modals) | `commands/panel.js` | Migrated (layout fixed to 5/row) |
| Tickets (panel, open, close + transcript) | `features/tickets.js` | Migrated |
| XP, levels, level roles | `features/xp.js` | Migrated |
| AFK | `features/afk.js` | Migrated |
| Welcome/leave, auto role, raid mode, new-account notice | `events/handlers.js` | Migrated |
| Temp voice channels | `events/handlers.js` onVoiceState | Migrated |
| Scheduled announcements | `features/announcements.js` | Migrated |
| Web health server, instance lock, graceful shutdown | `src/index.js` | Migrated + tested |

Behaviour changes: IDs are strings; panel row layout; DM notice newline bug fixed; BAN request supersedes pending KICK;
BAN/KICK requests live 7 days (AI plans 24 h); owner-DM fallback to log channel; raid mode is per server.
