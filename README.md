# Lost_Gang Manager - Node.js (Stage 1: Core)

Python bot (`bot.py`, 4,019 lines) ka Node.js (discord.js v14) port. **Yeh pehla hissa hai, poora nahi.**
Data file wahi `salar_data.json` hai jo Python bot use karti hai (19-digit Discord IDs bilkul sahi rehti hain).

## Is hisse me kya hai (offline tests pass)
- Gemini client: 4 keys tak failover, har key/model ka alag cooldown, local RPM limit, `/jarvis aitest`
- Chat: mention/naam/reply par jawab, followup aur proactive mode, image samajhna, chat memory, duplicate-reply guard
- AFK (`afk ...` likho ya `/afk`), tag karne par bot batata hai
- Welcome / Leave cards, auto role, temp voice rooms
- XP, levels, `/rank`, `/leaderboard`, level reward roles
- Tickets (button, private channel, close, transcript, log)
- Commands: `/ask /afk /status /help /server /clear /rules /feedback /poll /rank /leaderboard`
- Owner `/jarvis`: `setlog setwelcome setleave setlevelup chatchannel setrules autorole tempvc levelrole ticketpanel ticketcategory staffrole aitest`

## Abhi Python me hai, Node me nahi aaya (agle stages)
- Stage 2: automod (gaali/NSFW/spam/links), warnings + timeout, fight check, anti-raid, owner reports
- Stage 3: Jarvis plans (server banana), approvals, undo, announcements (schedule)
- Stage 4: analysis reports + charts, owner panel (modals), owner `!` commands, instance lock

**Jab tak Stage 2-4 nahi aate, Python bot hi asli bot hai.** Node version ko Python ki jagah mat lagao.
**Python aur Node dono ek hi token se ek saath mat chalao** (duplicate jawab aayenge).

## Chalane ka tareeqa (alag test bot token ke saath behtar)
1. Node.js 18 ya naya install karo.
2. Is folder me: `npm install`
3. `.env.example` ko `.env` banao aur `DISCORD_TOKEN`, `OWNER_ID`, `GEMINI_API_KEY_1` bharo.
4. `npm start`
5. Discord Developer Portal me **Message Content** aur **Server Members** intents ON hone chahiye.

## Hosting (Node chalane wali)
- Install: `npm install` | Start: `node index.js`
- Environment Variables: `DISCORD_TOKEN`, `OWNER_ID`, `GEMINI_API_KEY_1..4` (optional `GEMINI_MODEL`, `GEMINI_RPM`, `DATA_FILE`, `PORT`)
- `DATA_FILE` ko aise folder me rakho jo restart par bhi bacha rahe.

## Tests
`npm test` (nakli discord.js ke saath: storage, AI failover, chat, AFK, XP, commands, tickets, welcome/leave).
Asli Discord par abhi test nahi hua.
