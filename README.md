# DC AI Manager (Jarvis) - Node.js

Autonomous Discord AI manager: Gemini chat, auto-moderation (two-warning system, auto timeouts), owner-approved BAN/KICK,
owner reports, XP, tickets, panels and server tools. Node.js 20+, discord.js v14, no Python.

## 1. Setup
1. Discord Developer Portal -> your bot -> **Privileged Gateway Intents**: enable **Server Members** and **Message Content**
   (enable **Presence** only if you set `PRESENCE_INTENT=1`).
2. Invite with permissions integer **1099932232823** (View Channels, Send Messages, Embed Links, Attach Files, Read History, Add Reactions,
   Manage Messages, Moderate Members, Kick, Ban, Manage Channels, Manage Roles, Manage Nicknames, Move Members, Create Invite,
   Manage Server, Connect) and scopes `bot applications.commands`:
   `https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot%20applications.commands&permissions=1099932232823`
3. Put the bot's role **above** the roles it should moderate (Discord hierarchy).
4. Copy `.env.example` to `.env` and fill it in (or set the same variables in the FadeHost panel).
5. `npm install` then `npm start`. (`npm install` creates `package-lock.json`; commit it.)

## 2. Environment variables
DISCORD_TOKEN, OWNER_ID, GEMINI_API_KEY_1 (primary), GEMINI_API_KEY_2 (backup), GEMINI_MODEL, GEMINI_FALLBACK_MODEL, DATA_FILE.
Optional: PORT, PRESENCE_INTENT, GEMINI_RPM, GEMINI_THINKING, GEMINI_API_KEY_3/4. Secrets are never logged.
Your existing `salar_data.json` works as-is: set DATA_FILE to it (Discord IDs are converted safely). Back it up first;
after Node saves it, the old Python bot should not be used on that file again.

## 3. FadeHost
- Language/egg: **Node.js** (version 20 or newer). Startup command: `npm install --omit=dev && npm start`
  (or startup file `src/index.js` with auto-install). Put variables in the **Startup/Environment** tab.
- Keep DATA_FILE on persistent storage (default is the project folder). Only run **one** instance (a lock file enforces it).
- Charts need `sharp` (optional dependency). If it fails to install, reports still work as text.

## 4. GitHub deploy
`git init && git add . && git commit -m "Node migration" && git remote add origin <repo> && git push -u origin main`
(`.env` and data files are git-ignored). On the host: pull, `npm install`, restart.

## 5. How moderation works
- 1st violation: message deleted + Warning 1. 2nd: delete + Warning 2 + 60 min timeout (then 120, 180... up to the max).
- After **2 timeouts** the owner gets a **KICK** request, after **3** a **BAN** request (DM with user info, history, evidence, timestamps, reason).
  Nothing is executed until the owner presses Approve, or types `!approvekick ID` / `!approveban ID`. `!reject ID` cancels.
- Never timed out: server owner, OWNER_ID, administrators, the bot, members whose role is >= the bot's role.
- Owner commands: !report !warnings !userinfo !modlogs !pending !approveban !approvekick !reject !resetwarnings !status !ohelp (OWNER_ID only).
- Slash: /ask /afk /status /help /server /clear /rules /feedback /poll /rank /leaderboard, owner-only /jarvis ... and /panel.

## 6. Tests
`npm run check` (syntax) and `npm test` (55 offline tests with mocks; no Discord connection needed).

## 7. NOT live-tested
No real Discord/Gemini connection was possible while building this (no network). Verified only with mocks: Discord API calls
(slash registration, buttons/modals/selects, channel/role creation, ticket flow, voice, bulk delete), real Gemini responses,
model names (check `/jarvis aitest`), sharp installation on FadeHost. Test on a private server first.
