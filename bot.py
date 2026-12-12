"""
Lost_Gang Manager AI - Discord Server Manager
FREE VERSION - bina API key ke chalta hai. (Optional: GEMINI_API_KEY dalo to AI bhi on ho jata hai)
"""
import os, json, time, re, io, random, asyncio, datetime as dt
from collections import defaultdict, deque
from typing import Optional

import discord
from discord import app_commands
from discord.ext import tasks
import aiohttp
from aiohttp import web
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.environ["DISCORD_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()   # optional, free tier
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip()   # optional; khali chhoro to bot khud chalta model dhoond leta hai

# ----------------------------------------------------------------- storage
DATA_FILE = "salar_data.json"
DEFAULTS = {
    "log_channel": None, "welcome_channel": None, "auto_role": None,
    "temp_vc_trigger": None, "temp_vcs": [], "chat_channels": [],
    "automod": True,
    "leave_channel": None, "levelup_channel": None, "ticket_category": None,
    "staff_role": None, "level_roles": {}, "xp": {},
    "rules": "1. Respect everyone.\n2. No gaali-galoch.\n3. No spam.\n4. No ads/links without permission.\n5. Owner aur mods ki baat maano.",
    "warnings": {}, "channel_activity": {},
    "stats": {"messages": 0, "joins": 0, "warns": 0, "timeouts": 0, "deleted": 0},
}


def load():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, encoding="utf-8") as f:
            d = json.load(f)
        for k, v in DEFAULTS.items():
            d.setdefault(k, json.loads(json.dumps(v)))
        return d
    return json.loads(json.dumps(DEFAULTS))


def save():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


data = load()

# ----------------------------------------------------------------- config
# Apni marzi se list barhao. Word-boundary match hota hai.
BAD_WORDS = [
    "madarchod", "behenchod", "bhenchod", "chutiya", "gandu", "harami", "kamina",
    "kutta", "kutti", "randi", "lund", "bhosdi", "bsdk", "mc", "bc", "fuck",
    "bitch", "bastard", "asshole", "shit", "dick",
]
BAD_RE = re.compile(r"\b(" + "|".join(map(re.escape, BAD_WORDS)) + r")\b", re.I)
LINK_RE = re.compile(r"(https?://|discord\.gg/)", re.I)

SPAM_COUNT, SPAM_SECONDS = 5, 6          # 5 messages in 6 sec
RAID_JOINS, RAID_SECONDS = 6, 15         # 6 joins in 15 sec
NEW_ACCOUNT_DAYS = 3
TIMEOUT_AFTER_WARNS = 3                  # 3rd warning pe timeout
PROACTIVE_EVERY = 8                      # chat channel me har 8 msgs pe AI soche
PROACTIVE_COOLDOWN = 60                  # seconds

START = time.time()
buf = defaultdict(lambda: deque(maxlen=15))          # channel context
user_mem = defaultdict(list)                         # /ask memory per user
spam_hist = defaultdict(lambda: deque(maxlen=SPAM_COUNT))
dup_hist = defaultdict(lambda: deque(maxlen=3))
heat = defaultdict(lambda: deque(maxlen=6))          # (time, user_id)
join_hist = deque(maxlen=RAID_JOINS)
chan_counter = defaultdict(int)
last_proactive = defaultdict(float)
raid_until = 0.0
fight_cooldown = defaultdict(float)


def persona(guild: discord.Guild | None):
    name = guild.name if guild else "server"
    return (
        f"Tum Lost_Gang Manager ho, Discord server '{name}' ke AI manager. Tum friendly, samajhdaar aur "
        "thoda desi ho. Members ki language (Roman Urdu/Hinglish/English) me chhota jawab do "
        "(1-4 lines). Gaali kabhi mat do. Robot ya assistant ki tarah mat likho: ek normal dost ki tarah casual likho, 'main ek AI hoon' ya 'kaise madad kar sakta hoon' jaise formal jumle mat use karo, emojis kam, kabhi kabhi chhota sa mazaaq. Rules ke mutabiq help karo.\n"
        f"Server rules:\n{data['rules']}\n"
        "Agar kisi ko moderator action chahiye ya serious masla ho to bolo ke Owner ko report "
        "kar diya jayega. Kisi ko ban/kick karne ka wada mat karo."
    )


GEMINI_MODELS = [m for m in [GEMINI_MODEL, "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash"] if m]
working_model = None
last_ai_error = ""


async def ask_ai(system, messages, max_tokens=400):
    """Gemini key ho to AI jawab deta hai, warna None (bot fallback use karta hai)."""
    global working_model, last_ai_error
    if not GEMINI_KEY:
        return None
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user" if m["role"] == "user" else "model",
                      "parts": [{"text": m["content"]}]} for m in messages],
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    order = ([working_model] if working_model else []) + [m for m in GEMINI_MODELS if m != working_model]
    for model in order:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.post(url, json=body, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    status = r.status
                    j = await r.json()
        except Exception as e:
            print("AI error:", e)
            last_ai_error = f"Network error: {e}"
            return None
        if status == 200 and isinstance(j, dict) and j.get("candidates"):
            working_model = model
            last_ai_error = ""
            try:
                return j["candidates"][0]["content"]["parts"][0]["text"].strip()
            except (KeyError, IndexError):
                return None
        err = ((j.get("error") or {}).get("message", "") if isinstance(j, dict) else str(j))[:200]
        print(f"Gemini [{model}] error {status}: {err}")
        last_ai_error = f"{model} -> {status}: {err}"
        if status in (404, 429, 500, 503):   # model nahi/busy/limit: agla model try karo
            if model == working_model:
                working_model = None
            await asyncio.sleep(1)
            continue
        return None                # key galat jaisa masla, aage try karne ka faida nahi
    return None


FAQ = [
    (("rule", "qanoon", "niyam"), lambda: "📜 Server rules:\n" + data["rules"]),
    (("salam", "assalam", "hello", "hi ", "hey", "kya hal"), lambda: "Walaikum Assalam! 👋 Main Lost_Gang Manager hoon, server ka manager. /help se commands dekh lo."),
    (("help", "madad", "command"), lambda: "Commands ke liye /help use karo. Rules ke liye /rules."),
    (("admin", "mod", "owner", "complain", "shikayat", "report"), lambda: "Complaint ya suggestion ke liye /feedback use karo, seedha Owner tak pohanchegi."),
    (("role",), lambda: "Role ke liye Owner/mods se rabta karo, wo de denge."),
    (("kon ho", "who are you", "tum kon", "kaun ho"), lambda: "Main Lost_Gang Manager hoon 🤖, is server ka 24/7 manager."),
]


def fallback_reply(text: str) -> str:
    t = text.lower() + " "
    for keys, fn in FAQ:
        if any(k in t for k in keys):
            return fn()
    return "Yaar iska pakka jawab mujhe nahi pata 😅 /help dekh lo ya /feedback se mods se pooch lo."


# ----------------------------------------------------------------- bot
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True


async def start_web():
    """Render/UptimeRobot ke liye chhota web server. Sirf tab chalta hai jab PORT set ho (Render par)."""
    port = os.getenv("PORT")
    if not port:
        return

    async def alive(request):
        return web.Response(text="Lost_Gang Manager zinda hai")

    app = web.Application()
    app.router.add_get("/", alive)
    app.router.add_get("/health", alive)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    print("Web server chal raha hai, port", port)


class Salar(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await start_web()
        await self.tree.sync()
        daily_report.start()
        autosave.start()
        self.add_view(TicketPanel())
        self.add_view(CloseView())


bot = Salar()


def is_owner(i: discord.Interaction):
    return i.user.id == OWNER_ID


@bot.tree.error
async def on_cmd_error(i: discord.Interaction, err):
    msg = "🔒 Ye command sirf Owner ke liye hai." if isinstance(err, app_commands.CheckFailure) \
        else "⚠️ Kuch masla ho gaya."
    if not isinstance(err, app_commands.CheckFailure):
        print("Command error:", err)
    if i.response.is_done():
        await i.followup.send(msg, ephemeral=True)
    else:
        await i.response.send_message(msg, ephemeral=True)


# ----------------------------------------------------------------- reporting
async def log_send(guild, **kw):
    cid = data["log_channel"]
    ch = guild.get_channel(cid) if cid else None
    if ch:
        try:
            await ch.send(**kw)
        except discord.HTTPException:
            pass


async def report_owner(guild, title, member, channel, problem, action, color=0xE74C3C):
    e = discord.Embed(title=f"🚨 {title}", color=color, timestamp=dt.datetime.now(dt.timezone.utc))
    e.add_field(name="Member", value=f"{member} (`{member.id}`)" if member else "N/A", inline=False)
    e.add_field(name="Channel", value=channel.mention if channel else "N/A", inline=True)
    e.add_field(name="Problem", value=problem[:1000], inline=False)
    e.add_field(name="Lost_Gang Manager ka action", value=action[:500], inline=False)
    try:
        owner = await bot.fetch_user(OWNER_ID)
        await owner.send(embed=e)
    except discord.HTTPException:
        pass
    await log_send(guild, embed=e)


# ----------------------------------------------------------------- moderation
async def warn_member(member: discord.Member, message: discord.Message | None, channel, reason: str):
    uid = str(member.id)
    w = data["warnings"].setdefault(uid, [])
    w.append({"t": int(time.time()), "reason": reason})
    data["stats"]["warns"] += 1
    n = len(w)
    action = f"Warning #{n}"
    if message:
        try:
            await message.delete()
            data["stats"]["deleted"] += 1
        except discord.HTTPException:
            pass
    if n >= TIMEOUT_AFTER_WARNS:
        minutes = min(10 * (n - TIMEOUT_AFTER_WARNS + 1), 1440)
        try:
            await member.timeout(dt.timedelta(minutes=minutes), reason=f"Lost_Gang Manager: {reason}")
            data["stats"]["timeouts"] += 1
            action = f"Warning #{n} + Timeout {minutes} min"
        except discord.HTTPException:
            action = f"Warning #{n} (timeout fail - permissions check karo)"
        await report_owner(member.guild, "Repeat offender", member, channel, reason, action)
    else:
        await log_send(member.guild, content=f"⚠️ {member.mention} warned ({reason}) - #{n}")
    try:
        await channel.send("⚠️ " + pick(WARN_LINES).format(m=member.mention, r=REASON_CASUAL.get(reason, reason), a=action),
                           delete_after=20)
    except discord.HTTPException:
        pass
    save()


def heated(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    caps = len(letters) > 8 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    return bool(BAD_RE.search(text)) or caps or text.count("!") >= 4


async def check_fight(message: discord.Message):
    now = time.time()
    ch = message.channel
    heat[ch.id].append((now, message.author.id))
    recent = [(t, u) for t, u in heat[ch.id] if now - t < 60]
    if len({u for _, u in recent}) < 2 or now - fight_cooldown[ch.id] < 120:
        return
    fight_cooldown[ch.id] = now
    if not GEMINI_KEY:
        await ch.send(pick(CALM_LINES))
        users = ", ".join(sorted({f"<@{u}>" for _, u in recent}))
        await report_owner(message.guild, "Possible fight", message.author, ch,
                           f"Garam mahol: {users}", "Warning message bheja", color=0xE67E22)
        return
    ctx = "\n".join(buf[ch.id])
    out = await ask_ai(
        "Tum moderation classifier ho. Chat padh kar sirf JSON do: "
        '{"fight": true/false, "severity": "low|high", "aggressor": "name", "summary": "1 line"}',
        [{"role": "user", "content": ctx}], 150)
    if not out:
        return
    try:
        j = json.loads(out[out.index("{"): out.rindex("}") + 1])
    except Exception:
        return
    if j.get("fight"):
        await ch.send(pick(CALM_LINES))
        if j.get("severity") == "high":
            await report_owner(message.guild, "Fight detected", message.author, ch,
                               j.get("summary", "Fight"), "Warning message bheja, nazar rakh raha hoon",
                               color=0xE67E22)


async def automod(message: discord.Message) -> bool:
    """True return kare to message handle ho chuka (delete/warn)."""
    m = message.author
    if m.guild_permissions.manage_messages or m.id == OWNER_ID:
        return False
    text = message.content
    now = time.time()

    if BAD_RE.search(text):
        await warn_member(m, message, message.channel, "Abusive language")
        return True

    sh = spam_hist[m.id]
    sh.append(now)
    dh = dup_hist[m.id]
    dh.append(text.lower().strip())
    is_spam = (len(sh) == SPAM_COUNT and now - sh[0] < SPAM_SECONDS) or \
              (len(dh) == 3 and len(set(dh)) == 1 and len(text) > 3) or \
              len(message.mentions) >= 6
    if is_spam:
        await warn_member(m, message, message.channel, "Spam")
        return True

    if LINK_RE.search(text) and m.joined_at and (discord.utils.utcnow() - m.joined_at).days < 1:
        await warn_member(m, message, message.channel, "Link from brand-new member")
        return True
    return False


# ----------------------------------------------------------------- events
@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching,
                                                        name="server 24/7 👀"))
    print(f"Lost_Gang Manager online as {bot.user}")
    print("Gemini key:", "mili" if GEMINI_KEY else "NAHI MILI (.env check karo)")


@bot.event
async def on_member_join(member: discord.Member):
    global raid_until
    data["stats"]["joins"] += 1
    now = time.time()
    join_hist.append(now)
    young = (discord.utils.utcnow() - member.created_at).days < NEW_ACCOUNT_DAYS

    if len(join_hist) == RAID_JOINS and now - join_hist[0] < RAID_SECONDS and now > raid_until:
        raid_until = now + 600
        await report_owner(member.guild, "RAID alert", member, None,
                           f"{RAID_JOINS} members {RAID_SECONDS}s me join hue. Raid mode 10 min ON.",
                           "Naye joiners ko timeout de raha hoon")
    if now < raid_until:
        try:
            await member.timeout(dt.timedelta(minutes=10), reason="Lost_Gang Manager raid mode")
        except discord.HTTPException:
            pass
        save()
        return
    if young:
        await log_send(member.guild, content=f"👀 Suspicious: {member.mention} ka account {NEW_ACCOUNT_DAYS} din se chhota hai.")

    if data["auto_role"]:
        role = member.guild.get_role(data["auto_role"])
        if role:
            try:
                await member.add_roles(role, reason="Lost_Gang Manager auto role")
            except discord.HTTPException:
                pass

    ch = member.guild.get_channel(data["welcome_channel"]) if data["welcome_channel"] else member.guild.system_channel
    if ch:
        e = discord.Embed(title=f"🎉 Welcome {member.display_name}!",
                          description=pick(WELCOME_LINES).format(s=member.guild.name, b=bot.user.mention),
                          color=0x2ECC71)
        e.set_thumbnail(url=member.display_avatar.url)
        e.set_footer(text=f"Tum {ordinal(member.guild.member_count)} member ho")
        try:
            await ch.send(content=member.mention, embed=e)
        except discord.HTTPException:
            pass
    save()


@bot.event
async def on_voice_state_update(member, before, after):
    trig = data["temp_vc_trigger"]
    if trig and after.channel and after.channel.id == trig:
        vc = await member.guild.create_voice_channel(f"🎧 {member.display_name}'s room",
                                                     category=after.channel.category)
        data["temp_vcs"].append(vc.id)
        save()
        try:
            await member.move_to(vc)
        except discord.HTTPException:
            pass
    if before.channel and before.channel.id in data["temp_vcs"] and not before.channel.members:
        try:
            await before.channel.delete(reason="Lost_Gang Manager temp room empty")
        except discord.HTTPException:
            pass
        data["temp_vcs"].remove(before.channel.id)
        save()


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return
    cid = message.channel.id
    data["stats"]["messages"] += 1
    data["channel_activity"][str(cid)] = data["channel_activity"].get(str(cid), 0) + 1
    buf[cid].append(f"{message.author.display_name}: {message.content[:300]}")

    if data["automod"]:
        if await automod(message):
            return
        if heated(message.content):
            await check_fight(message)

    await give_xp(message)

    addressed = bot.user in message.mentions
    if not addressed and message.reference and message.reference.resolved:
        ref = message.reference.resolved
        addressed = isinstance(ref, discord.Message) and ref.author.id == bot.user.id

    if addressed:
        async with message.channel.typing():
            text = message.content.replace(f"<@{bot.user.id}>", "").strip() or "Salam"
            out = await converse(message.author, message.guild, cid, text)
        await message.reply(out or "Abhi thora masla hai, baad me try karo 🙏", mention_author=False)
        return

    # proactive participation in chosen chat channels
    if cid in data["chat_channels"]:
        chan_counter[cid] += 1
        now = time.time()
        if (chan_counter[cid] >= PROACTIVE_EVERY or message.content.strip().endswith("?")) \
                and now - last_proactive[cid] > PROACTIVE_COOLDOWN:
            chan_counter[cid] = 0
            last_proactive[cid] = now
            out = await ask_ai(
                persona(message.guild) + "\nNeeche chat hai. Agar tumhara bolna helpful/natural ho "
                "(sawal ka jawab, guide, halka mazaaq) to chhota reply likho. Warna sirf SKIP likho.",
                [{"role": "user", "content": "\n".join(buf[cid])}], 200)
            if out and out.strip().upper() != "SKIP":
                await message.channel.send(out)


async def converse(user, guild, channel_id, text):
    hist = user_mem[user.id]
    hist.append({"role": "user", "content": f"{user.display_name}: {text}"})
    del hist[:-10]
    while hist and hist[0]["role"] != "user":
        hist.pop(0)
    sys = persona(guild) + "\nRecent channel chat:\n" + "\n".join(buf[channel_id])
    out = await ask_ai(sys, hist)
    if out:
        hist.append({"role": "assistant", "content": out})
    else:
        out = fallback_reply(text)
    return out


# ----------------------------------------------------------------- human-style lines
def pick(lines):
    return random.choice(lines)


WELCOME_LINES = [
    "**{s}** mein welcome! 🎉 Rules zaroor padh lena aur kuch poochna ho to mujhe ({b}) bol dena.",
    "**{s}** ka hissa banne par khush aamdeed! 🙌 Pehle rules parh lena, phir maze karo. Koi sawal ho to mujhe ({b}) bata dena.",
    "Aap **{s}** mein aa gaye, welcome! 😎 Rules ek nazar dekh lena aur madad chahiye to mujhe ({b}) bula lena.",
    "**{s}** mein khush aamdeed! 🤝 Gup shup karo, rules ka khayal rakho, aur kuch poochna ho to mujhe ({b}) bol dena.",
]
LEAVE_LINES = [
    "**{n}** ne server chhor diya 😔 jahan bhi rahe khush rahe.",
    "**{n}** ne alvida keh diya 🥲 darwaza khula hai, wapas aana chaho to aa jana 👋",
    "Alvida **{n}**! Umeed hai phir milenge 🤝",
    "**{n}** ab hamare saath nahi hai. Khuda hafiz!",
]
LEVELUP_LINES = [
    "Wah {m}! Level {l} ho gaya tumhara 🔥 chhaye hue ho!",
    "{m} ne level {l} cross kar liya 🎉 mubarak ho yaar!",
    "Oye hoye! {m} ab level {l} par hai 😎 chalo party do.",
    "{m} level {l}! Lagta hai yahan kaafi time laga rahe ho 😄",
    "Mubarak {m}, level {l} unlock 🙌",
]
CALM_LINES = [
    "Yaar thanda karo sab 😅 aaram se baat karo, warna mods ko beech me aana padega.",
    "Chalo chalo, mahol garam ho raha hai. Thori der saans lo aur pyaar se baat karo 🙏",
    "Dosto, jhagra mat karo, gussa dilane se kisi ko kuch nahi milta. Chill karo 🕊️",
    "Arre arre, sab theek? Baat ko normal rakho yaar, warna mujhe action lena parega.",
]
WARN_LINES = [
    "{m} yaar, {r} yahan nahi chalta. {a}.",
    "{m} thora dhyan se, {r} allowed nahi hai. {a}.",
    "Oye {m}, {r} wali cheez band karo please 🙏 ({a})",
    "{m} dobara ye mat karna, {r} se server ka mahol kharab hota hai. {a}.",
]
REASON_CASUAL = {
    "Abusive language": "gaali galoch",
    "Spam": "spam",
    "Link from brand-new member": "naye members ka link bhejna",
}


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    cid = data["leave_channel"] or data["welcome_channel"]
    ch = member.guild.get_channel(cid) if cid else member.guild.system_channel
    if not ch:
        return
    e = discord.Embed(title="👋 Ek member chala gaya",
                      description=pick(LEAVE_LINES).format(n=member.display_name),
                      color=0xE74C3C)
    e.set_thumbnail(url=member.display_avatar.url)
    e.set_footer(text=f"Ab server me {member.guild.member_count} members hain")
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


# ----------------------------------------------------------------- levels (XP)
XP_COOLDOWN = 45
xp_last = {}


def xp_needed(level: int) -> int:
    return 5 * level ** 2 + 50 * level + 100


def total_xp(u) -> int:
    return sum(xp_needed(l) for l in range(u["level"])) + u["xp"]


async def give_xp(message: discord.Message):
    uid = message.author.id
    now = time.time()
    if len(message.content.strip()) < 4 or now - xp_last.get(uid, 0) < XP_COOLDOWN:
        return
    xp_last[uid] = now
    u = data["xp"].setdefault(str(uid), {"xp": 0, "level": 0})
    u["xp"] += random.randint(15, 25)
    up = False
    while u["xp"] >= xp_needed(u["level"]):
        u["xp"] -= xp_needed(u["level"])
        u["level"] += 1
        up = True
    if not up:
        return
    save()
    cid = data["levelup_channel"]
    ch = (message.guild.get_channel(cid) if cid else None) or message.channel
    try:
        await ch.send(pick(LEVELUP_LINES).format(m=message.author.mention, l=u["level"]))
    except discord.HTTPException:
        pass
    for lvl, rid in data["level_roles"].items():
        if u["level"] >= int(lvl):
            role = message.guild.get_role(rid)
            if role and role not in message.author.roles:
                try:
                    await message.author.add_roles(role, reason="Level reward")
                except discord.HTTPException:
                    pass


@bot.tree.command(name="rank", description="Apna ya kisi ka level dekho")
async def rank(i: discord.Interaction, member: Optional[discord.Member] = None):
    m = member or i.user
    u = data["xp"].get(str(m.id))
    if not u:
        return await i.response.send_message(
            f"{m.display_name} ne abhi tak koi XP nahi kamaya, pehle thori baat cheet to karo 😄")
    board = sorted(data["xp"].items(), key=lambda x: -total_xp(x[1]))
    pos = next(n for n, (k, _) in enumerate(board, 1) if k == str(m.id))
    await i.response.send_message(
        f"{m.display_name} abhi **level {u['level']}** par hai, {u['xp']}/{xp_needed(u['level'])} XP, "
        f"aur server me #{pos} number par hai 🔥")


@bot.tree.command(name="leaderboard", description="Server ke top members")
async def leaderboard(i: discord.Interaction):
    board = sorted(data["xp"].items(), key=lambda x: -total_xp(x[1]))[:10]
    if not board:
        return await i.response.send_message("Abhi kisi ne XP nahi kamaya, baat cheet shuru karo 😄")
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for n, (k, u) in enumerate(board):
        tag = medals[n] if n < 3 else f"`{n + 1}.`"
        lines.append(f"{tag} <@{k}> - level {u['level']}")
    e = discord.Embed(title="🏆 Top members", description="\n".join(lines), color=0xF1C40F)
    await i.response.send_message(embed=e)


# ----------------------------------------------------------------- tickets
def ticket_owner_id(ch):
    t = ch.topic or ""
    return int(t.split(":")[1]) if t.startswith("ticket:") else None


class CloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Ticket band karo", emoji="🔒", style=discord.ButtonStyle.red,
                       custom_id="lgm_ticket_close")
    async def close(self, i: discord.Interaction, b: discord.ui.Button):
        ch = i.channel
        is_staff = bool(data["staff_role"]) and any(r.id == data["staff_role"] for r in i.user.roles)
        allowed = i.user.id in (ticket_owner_id(ch), OWNER_ID) or is_staff \
            or i.user.guild_permissions.manage_channels
        if not allowed:
            return await i.response.send_message(
                "Ye ticket sirf kholne wala ya staff band kar sakta hai 🙂", ephemeral=True)
        await i.response.send_message("Theek hai, 5 second me ticket band kar raha hoon. Shukriya! 👋")
        lines = []
        async for m in ch.history(limit=500, oldest_first=True):
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author}: {m.content}")
        txt = "\n".join(lines) or "(khali)"
        await log_send(i.guild, content=f"🎫 `{ch.name}` band hua, {i.user} ne band kiya.",
                       file=discord.File(io.BytesIO(txt.encode("utf-8")), filename=f"{ch.name}.txt"))
        await asyncio.sleep(5)
        try:
            await ch.delete(reason="Ticket closed")
        except discord.HTTPException:
            pass


class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Ticket kholo", emoji="🎫", style=discord.ButtonStyle.green,
                       custom_id="lgm_ticket_open")
    async def open_ticket(self, i: discord.Interaction, b: discord.ui.Button):
        g = i.guild
        for c in g.text_channels:
            if c.topic == f"ticket:{i.user.id}":
                return await i.response.send_message(
                    f"Tumhara ticket pehle se khula hua hai: {c.mention}", ephemeral=True)
        await i.response.defer(ephemeral=True)
        perms = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                            attach_files=True, read_message_history=True)
        ow = {
            g.default_role: discord.PermissionOverwrite(view_channel=False),
            i.user: perms,
            g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                              manage_channels=True, read_message_history=True),
        }
        staff = g.get_role(data["staff_role"]) if data["staff_role"] else None
        if staff:
            ow[staff] = perms
        owner = g.get_member(OWNER_ID)
        if owner:
            ow[owner] = perms
        cat = g.get_channel(data["ticket_category"]) if data["ticket_category"] else None
        slug = re.sub(r"[^a-z0-9]", "", i.user.name.lower()) or str(i.user.id)
        try:
            ch = await g.create_text_channel(f"ticket-{slug}", overwrites=ow, category=cat,
                                             topic=f"ticket:{i.user.id}")
        except discord.HTTPException:
            return await i.followup.send(
                "Yaar ticket nahi ban paya, bot ko Manage Channels ki permission chahiye 🙏", ephemeral=True)
        ping = staff.mention if staff else ""
        await ch.send(
            f"Hi {i.user.mention}! {ping}\nApna masla yahan likh do, thori der me koi aa jayega. "
            "Kaam ho jaye to neeche wala button daba ke ticket band kar dena 🙂", view=CloseView())
        await i.followup.send(f"Ho gaya, tumhara ticket ye raha: {ch.mention}", ephemeral=True)
        await log_send(g, content=f"🎫 {i.user.mention} ne ticket kholi: {ch.mention}")


@tasks.loop(minutes=5)
async def autosave():
    save()


# ----------------------------------------------------------------- slash commands
@bot.tree.command(name="ask", description="Lost_Gang Manager se baat karo")
async def ask(i: discord.Interaction, sawal: str):
    await i.response.defer()
    out = await converse(i.user, i.guild, i.channel_id, sawal)
    await i.followup.send(out or "Abhi AI available nahi, baad me try karo.")


@bot.tree.command(name="status", description="System status")
async def status(i: discord.Interaction):
    up = str(dt.timedelta(seconds=int(time.time() - START)))
    s = data["stats"]
    e = discord.Embed(title="🤖 Lost_Gang Manager Status", color=0x2ECC71)
    e.add_field(name="Uptime", value=up)
    e.add_field(name="Ping", value=f"{round(bot.latency * 1000)} ms")
    e.add_field(name="AutoMod", value="ON ✅" if data["automod"] else "OFF ❌")
    e.add_field(name="Raid mode", value="ON 🚨" if time.time() < raid_until else "OFF")
    e.add_field(name="Aaj ke stats", value=f"Msgs {s['messages']} | Warns {s['warns']} | Timeouts {s['timeouts']}", inline=False)
    await i.response.send_message(embed=e)


@bot.tree.command(name="help", description="Commands list")
async def help_cmd(i: discord.Interaction):
    await i.response.send_message(
        "**🤖 Lost_Gang Manager Commands**\n"
        "`/ask` - Lost_Gang Manager se baat\n`/status` - System status\n`/server` - Server info\n"
        "`/rules` - Rules\n`/poll` - Poll banao\n`/feedback` - Complaint/suggestion Owner tak\n`/rank` - Apna level\n`/leaderboard` - Top members\n"
        "`/clear` - Meri chat memory clear\n`/jarvis` - Manager controls (Owner)\n"
        "Ya mujhe @mention karo!", ephemeral=True)


@bot.tree.command(name="server", description="Server information")
async def server(i: discord.Interaction):
    g = i.guild
    e = discord.Embed(title=g.name, color=0x3498DB)
    e.add_field(name="Members", value=g.member_count)
    e.add_field(name="Channels", value=len(g.channels))
    e.add_field(name="Roles", value=len(g.roles))
    e.add_field(name="Owner", value=f"<@{g.owner_id}>")
    e.add_field(name="Created", value=discord.utils.format_dt(g.created_at, "D"))
    if g.icon:
        e.set_thumbnail(url=g.icon.url)
    await i.response.send_message(embed=e)


@bot.tree.command(name="clear", description="Chat memory clear")
async def clear(i: discord.Interaction):
    user_mem.pop(i.user.id, None)
    await i.response.send_message("🧹 Teri chat memory clear ho gayi.", ephemeral=True)


@bot.tree.command(name="rules", description="Server rules")
async def rules(i: discord.Interaction):
    await i.response.send_message(f"📜 **Rules**\n{data['rules']}")


@bot.tree.command(name="feedback", description="Complaint ya suggestion Owner ko bhejo")
@app_commands.choices(kind=[app_commands.Choice(name="Complaint", value="Complaint"),
                            app_commands.Choice(name="Suggestion", value="Suggestion")])
async def feedback(i: discord.Interaction, kind: app_commands.Choice[str], message: str):
    await report_owner(i.guild, kind.value, i.user, i.channel, message, "Owner ko forward kiya", color=0x3498DB)
    await i.response.send_message("✅ Owner tak pohanch gaya. Shukriya!", ephemeral=True)


@bot.tree.command(name="poll", description="Poll banao (options comma se alag)")
async def poll(i: discord.Interaction, sawal: str, options: str):
    opts = [o.strip() for o in options.split(",") if o.strip()][:10]
    if len(opts) < 2:
        return await i.response.send_message("Kam az kam 2 options do.", ephemeral=True)
    emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    e = discord.Embed(title=f"📊 {sawal}", description="\n".join(f"{emojis[n]} {o}" for n, o in enumerate(opts)),
                      color=0x9B59B6)
    await i.response.send_message(embed=e)
    msg = await i.original_response()
    for n in range(len(opts)):
        await msg.add_reaction(emojis[n])


# ---------------- /jarvis (Owner Mode)
jarvis = app_commands.Group(name="jarvis", description="Owner manager controls")


@jarvis.command(name="automod", description="Auto moderation on/off")
@app_commands.check(is_owner)
async def j_automod(i: discord.Interaction, on: bool):
    data["automod"] = on
    save()
    await i.response.send_message(f"🛡️ AutoMod {'ON' if on else 'OFF'}", ephemeral=True)


@jarvis.command(name="setlog", description="Log/report channel set karo")
@app_commands.check(is_owner)
async def j_setlog(i: discord.Interaction, channel: discord.TextChannel):
    data["log_channel"] = channel.id
    save()
    await i.response.send_message(f"Log channel: {channel.mention}", ephemeral=True)


@jarvis.command(name="setwelcome", description="Welcome channel set karo")
@app_commands.check(is_owner)
async def j_setwelcome(i: discord.Interaction, channel: discord.TextChannel):
    data["welcome_channel"] = channel.id
    save()
    await i.response.send_message(f"Welcome channel: {channel.mention}", ephemeral=True)


@jarvis.command(name="chatchannel", description="Channel jahan Lost_Gang Manager khud baat kare (toggle)")
@app_commands.check(is_owner)
async def j_chat(i: discord.Interaction, channel: discord.TextChannel):
    L = data["chat_channels"]
    if channel.id in L:
        L.remove(channel.id)
        msg = f"{channel.mention} se hata diya."
    else:
        L.append(channel.id)
        msg = f"Ab main {channel.mention} me khud participate karunga."
    save()
    await i.response.send_message(msg, ephemeral=True)


@jarvis.command(name="setrules", description="Server rules update karo")
@app_commands.check(is_owner)
async def j_rules(i: discord.Interaction, rules: str):
    data["rules"] = rules.replace("\\n", "\n")
    save()
    await i.response.send_message("📜 Rules update ho gaye.", ephemeral=True)


@jarvis.command(name="autorole", description="Naye members ko di jane wali role")
@app_commands.check(is_owner)
async def j_autorole(i: discord.Interaction, role: discord.Role):
    data["auto_role"] = role.id
    save()
    await i.response.send_message(f"Auto role: {role.mention}", ephemeral=True)


@jarvis.command(name="giverole", description="Member ko role do")
@app_commands.check(is_owner)
async def j_giverole(i: discord.Interaction, member: discord.Member, role: discord.Role):
    try:
        await member.add_roles(role, reason="Owner via Lost_Gang Manager")
        await i.response.send_message(f"✅ {member.mention} ko {role.mention} mil gayi.", ephemeral=True)
    except discord.HTTPException:
        await i.response.send_message("❌ Permission nahi (meri role us role se upar honi chahiye).", ephemeral=True)


@jarvis.command(name="tempvc", description="'Join to create' voice channel set karo")
@app_commands.check(is_owner)
async def j_tempvc(i: discord.Interaction, channel: discord.VoiceChannel):
    data["temp_vc_trigger"] = channel.id
    save()
    await i.response.send_message(f"Temp VC trigger: {channel.mention}", ephemeral=True)


@jarvis.command(name="warnings", description="Member ki warnings dekho")
@app_commands.check(is_owner)
async def j_warnings(i: discord.Interaction, member: discord.Member):
    w = data["warnings"].get(str(member.id), [])
    txt = "\n".join(f"- <t:{x['t']}:d> {x['reason']}" for x in w[-10:]) or "Koi warning nahi."
    await i.response.send_message(f"**{member}**\n{txt}", ephemeral=True)


@jarvis.command(name="clearwarns", description="Member ki warnings saaf karo")
@app_commands.check(is_owner)
async def j_clearwarns(i: discord.Interaction, member: discord.Member):
    data["warnings"].pop(str(member.id), None)
    save()
    await i.response.send_message("✅ Warnings clear.", ephemeral=True)


@jarvis.command(name="report", description="Abhi activity report lo")
@app_commands.check(is_owner)
async def j_report(i: discord.Interaction):
    await i.response.send_message(embed=build_report(i.guild), ephemeral=True)


@jarvis.command(name="setleave", description="Leave message wala channel set karo")
@app_commands.check(is_owner)
async def j_setleave(i: discord.Interaction, channel: discord.TextChannel):
    data["leave_channel"] = channel.id
    save()
    await i.response.send_message(f"Leave channel: {channel.mention}", ephemeral=True)


@jarvis.command(name="setlevelup", description="Level up message wala channel set karo")
@app_commands.check(is_owner)
async def j_setlevelup(i: discord.Interaction, channel: discord.TextChannel):
    data["levelup_channel"] = channel.id
    save()
    await i.response.send_message(f"Level up channel: {channel.mention}", ephemeral=True)


@jarvis.command(name="levelrole", description="Kisi level par role reward set karo")
@app_commands.check(is_owner)
async def j_levelrole(i: discord.Interaction, level: int, role: discord.Role):
    data["level_roles"][str(level)] = role.id
    save()
    await i.response.send_message(f"Level {level} par ab {role.mention} milegi.", ephemeral=True)


@jarvis.command(name="ticketpanel", description="Ticket button wala panel channel me bhejo")
@app_commands.check(is_owner)
async def j_ticketpanel(i: discord.Interaction, channel: discord.TextChannel):
    e = discord.Embed(
        title="🎫 Madad chahiye?",
        description="Koi masla, complaint ya sawal hai? Neeche wala button dabao, ek private ticket khul "
                    "jayega jahan sirf tum aur staff baat kar sakte ho.",
        color=0x2ECC71)
    await channel.send(embed=e, view=TicketPanel())
    await i.response.send_message("Panel bhej diya ✅", ephemeral=True)


@jarvis.command(name="ticketcategory", description="Tickets kis category me banen")
@app_commands.check(is_owner)
async def j_ticketcat(i: discord.Interaction, category: discord.CategoryChannel):
    data["ticket_category"] = category.id
    save()
    await i.response.send_message(f"Ab tickets **{category.name}** me banengi.", ephemeral=True)


@jarvis.command(name="staffrole", description="Tickets dekhne wali staff role")
@app_commands.check(is_owner)
async def j_staffrole(i: discord.Interaction, role: discord.Role):
    data["staff_role"] = role.id
    save()
    await i.response.send_message(f"Staff role: {role.mention}", ephemeral=True)


@jarvis.command(name="aitest", description="Check karo ke Gemini AI chal raha hai ya nahi")
@app_commands.check(is_owner)
async def j_aitest(i: discord.Interaction):
    await i.response.defer(ephemeral=True)
    if not GEMINI_KEY:
        try:
            from dotenv import find_dotenv, dotenv_values
            path = find_dotenv()
            names = list(dotenv_values(path).keys()) if path else []
            vals = dotenv_values(path) if path else {}
            lens = {k: len(v or "") for k, v in vals.items() if "GEMINI" in k.upper()}
        except Exception as e:
            path, names, lens = f"error: {e}", [], {}
        return await i.followup.send(
            "❌ Bot ko Gemini key nahi mili.\n"
            f"**Jo .env file bot parh raha hai:** `{path or 'KOI .env NAHI MILI'}`\n"
            f"**Us me ye naam mile:** `{', '.join(names) or 'kuch nahi'}`\n"
            f"**GEMINI wali line ki value ki lambai:** `{lens or 'GEMINI naam ki koi line nahi'}`\n"
            "(key khud nahi dikhai, sirf lambai.)", ephemeral=True)
    out = await ask_ai("Sirf 'ok' likho.", [{"role": "user", "content": "test"}], 20)
    if out:
        await i.followup.send(f"✅ Gemini chal raha hai (model: `{working_model}`).", ephemeral=True)
    else:
        await i.followup.send(f"❌ Gemini jawab nahi de raha.\nWajah: `{last_ai_error or 'pata nahi'}`", ephemeral=True)


bot.tree.add_command(jarvis)


# ----------------------------------------------------------------- daily report
def build_report(guild):
    s = data["stats"]
    top = sorted(data["channel_activity"].items(), key=lambda x: -x[1])[:5]
    lines = "\n".join(f"<#{c}> - {n} msgs" for c, n in top) or "-"
    e = discord.Embed(title="📊 Lost_Gang Manager Activity Report", color=0x1ABC9C, timestamp=dt.datetime.now(dt.timezone.utc))
    e.add_field(name="Messages", value=s["messages"])
    e.add_field(name="New joins", value=s["joins"])
    e.add_field(name="Warnings", value=s["warns"])
    e.add_field(name="Timeouts", value=s["timeouts"])
    e.add_field(name="Deleted msgs", value=s["deleted"])
    e.add_field(name="Members", value=guild.member_count)
    e.add_field(name="Top channels", value=lines, inline=False)
    return e


# 16:00 UTC = 9:00 PM Pakistan time
@tasks.loop(time=dt.time(hour=16, minute=0, tzinfo=dt.timezone.utc))
async def daily_report():
    for g in bot.guilds:
        e = build_report(g)
        await log_send(g, embed=e)
        try:
            owner = await bot.fetch_user(OWNER_ID)
            await owner.send(embed=e)
        except discord.HTTPException:
            pass
    data["stats"] = {k: 0 for k in data["stats"]}
    data["channel_activity"] = {}
    save()


bot.run(TOKEN)
