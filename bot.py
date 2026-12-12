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
PROACTIVE_EVERY = 12                     # chat channel me har 12 msgs pe AI soche
PROACTIVE_COOLDOWN = 90                  # seconds

START = time.time()
buf = defaultdict(lambda: deque(maxlen=25))          # channel context
user_mem = defaultdict(list)                         # /ask memory per user
spam_hist = defaultdict(lambda: deque(maxlen=SPAM_COUNT))
dup_hist = defaultdict(lambda: deque(maxlen=3))
heat = defaultdict(lambda: deque(maxlen=6))          # (time, user_id)
join_hist = deque(maxlen=RAID_JOINS)
chan_counter = defaultdict(int)
last_proactive = defaultdict(float)
raid_until = 0.0
fight_cooldown = defaultdict(float)


BOT_NAME = "Lost_Gang Manager"
NO_PING = discord.AllowedMentions(everyone=False, roles=False, users=False, replied_user=False)


def persona(guild, channel=None):
    gname = guild.name if guild else "server"
    where = ""
    if channel is not None and getattr(channel, "name", None):
        topic = getattr(channel, "topic", None) or ""
        where = f"Abhi baat #{channel.name} channel me ho rahi hai"
        where += f" (channel ka maqsad: {topic}).\n" if topic else ".\n"
    return (
        f"Tum '{BOT_NAME}' ho, '{gname}' Discord server ke manager. Tum ek asli insaan dost jaise ho, bot jaise nahi.\n"
        "STYLE:\n"
        "- Jis zaban aur lehje me samne wala likhe (Roman Urdu/Hinglish/English) usi me jawab do. Chhota likho: aam taur par 1-2 lines.\n"
        "- Desi dost ki tarah baat karo: halka mazaaq aur slang theek hai, lekin tameez se. Emojis kam.\n"
        "- Kabhi mat likho 'main AI/bot hoon', 'kaise madad kar sakta hoon', 'mujhe pakka nahi pata', ya koi tayyar-shuda greeting. "
        "Har baar apne alfaaz me, baat ke hisaab se jawab do.\n"
        "- Pehle recent chat aur us message ko dhyan se samjho jis ka reply kiya gaya hai, phir jo pucha gaya hai usi ka jawab do.\n"
        "- Agar baat sach me samajh na aaye to ek chhota sa sawal pooch lo (jaise 'kis cheez ki baat kar raha hai?'). Ghuma kar jawab mat do.\n"
        "- Dosto ka aapas ka mazaaq aur chhera chhaari normal hai, uska jawab mazaaq me do. Sach me gandi gaali ya dhamki par shaanti se tok do.\n"
        "- Kisi ko ban/kick/timeout ka wada mat karo. Serious masla ho to bolo ke Owner aur mods ko bata doge.\n"
        "- Jo cheez tumhe pakka nahi pata (kisi ki personal detail, server ki chhupi baat) uska andaza mat lagao, seedha bol do ke pata nahi.\n"
        "TUM KYA KAR SAKTE HO (sirf yahi, isse zyada wada mat karo):\n"
        "- Spam/gaali/raid pakadna, warning aur timeout dena, welcome/leave messages, XP aur levels (/rank, /leaderboard), tickets, polls (/poll).\n"
        "- Announcement: tum khud se announcement nahi karte. Owner ya mods /jarvis announce se karte hain. Koi pooche to yahi batao.\n"
        "- AFK: koi 'afk' likhe to tum yaad rakhte ho aur koi usay tag kare to bata dete ho. /afk command bhi hai.\n"
        "- Complaint ya suggestion: /feedback se seedha Owner tak.\n"
        f"{where}"
        f"SERVER RULES:\n{data['rules']}\n"
    )


GEMINI_MODELS = [m for m in [GEMINI_MODEL, "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash"] if m]
working_model = None
last_ai_error = ""
SAFETY = [{"category": c, "threshold": "BLOCK_ONLY_HIGH"} for c in (
    "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")]


async def ask_ai(system, messages, max_tokens=300):
    """Gemini se jawab. Key na ho ya sab models fail hon to None."""
    global working_model, last_ai_error
    if not GEMINI_KEY:
        return None
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user" if m["role"] == "user" else "model",
                      "parts": [{"text": m["content"]}]} for m in messages],
        # thinking wale models token kha jate hain, isliye limit badi rakhi hai (jawab chhota hi aata hai)
        "generationConfig": {"maxOutputTokens": max(max_tokens, 1024), "temperature": 0.9},
        "safetySettings": SAFETY,
    }
    for attempt in range(2):
        order = ([working_model] if working_model else []) + [m for m in GEMINI_MODELS if m != working_model]
        for model in order:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
            try:
                async with aiohttp.ClientSession() as sess:
                    async with sess.post(url, json=body, timeout=aiohttp.ClientTimeout(total=25)) as r:
                        status = r.status
                        j = await r.json()
            except Exception as e:
                print("AI error:", e)
                last_ai_error = f"Network error: {e}"
                continue
            if status == 200 and isinstance(j, dict) and j.get("candidates"):
                cand = j["candidates"][0]
                parts = (cand.get("content") or {}).get("parts") or []
                text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if text:
                    working_model = model
                    last_ai_error = ""
                    return text
                last_ai_error = f"{model} -> khali jawab (finish: {cand.get('finishReason')})"
                print(last_ai_error)
                continue
            if isinstance(j, dict):
                err = (j.get("error") or {}).get("message") or str(j.get("promptFeedback", ""))
            else:
                err = str(j)
            err = err[:200]
            print(f"Gemini [{model}] error {status}: {err}")
            last_ai_error = f"{model} -> {status}: {err}"
            if model == working_model and status in (404, 429, 500, 503):
                working_model = None
            if status in (404, 429, 500, 503, 200):
                continue
            return None   # key ya request ka masla, aage try karne ka faida nahi
        await asyncio.sleep(2)
    return None


RULES_RE = re.compile(r"\b(rules?|qanoon|niyam)\b", re.I)
SALAM_RE = re.compile(r"\b(assalam\w*|salam|aoa)\b", re.I)
BUSY_LINES = [
    "Yaar abhi dimaag thora atka hua hai 😅 do minute baad dobara bol.",
    "Ruk zara, abhi meri soch band hai, thori der baad pooch.",
    "Network ne dhoka de diya yaar, thori der me wapas aa ke bol 🙏",
]


def fallback_reply(text: str) -> str:
    """Sirf tab jab AI jawab na de. Har baat par tayyar jawab nahi deta."""
    if RULES_RE.search(text):
        return "📜 Server rules:\n" + data["rules"]
    if SALAM_RE.search(text):
        return "Walaikum Assalam! 👋"
    return pick(BUSY_LINES)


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


# ----------------------------------------------------------------- AFK
afk = {}   # user_id -> {"text", "since", "until", "name", "notified"}
AFK_RE = re.compile(r"\bafk\b", re.I)
BACK_RE = re.compile(r"\b(back|wapas|aa\s?gaya|aa\s?gayi|aa\s?gaye)\b", re.I)
MIN_RE = re.compile(r"(\d{1,3})\s*(?:min|minute)", re.I)
HOUR_RE = re.compile(r"(\d{1,2})\s*(?:hour|hr|ghant)", re.I)
BACK_LINES = [
    "Welcome back {m} 😄",
    "{m} wapas aa gaye, chalo shukar hai 😅",
    "O ho, {m} ki entry wapas ho gayi 😎",
]


def parse_afk_minutes(text: str) -> int:
    m = MIN_RE.search(text)
    h = HOUR_RE.search(text)
    mins = int(m.group(1)) if m else (int(h.group(1)) * 60 if h else 15)
    return max(1, min(mins, 720))


async def afk_notice(guild, channel, info, mentioner, msg_text, left_min):
    when = "bas aane hi wala hai" if left_min <= 0 else f"lagbhag {left_min} min me aayega"
    out = await ask_ai(
        persona(guild, channel),
        [{"role": "user", "content":
            f"{info['name']} ne kuch der pehle ye likha tha: \"{info['text']}\". "
            f"Wo abhi AFK hai ({when}). {mentioner} ne usay tag kiya: \"{msg_text[:200]}\". "
            f"Ek chhoti dost jaisi line me {mentioner} ko bata do ke {info['name']} abhi AFK hai aur kab tak wapas aayega. "
            "Kisi ko @ping mat karo."}], 120)
    return clean_reply(out) if out else f"{info['name']} abhi AFK hai, {when}."


# ----------------------------------------------------------------- chat helpers
seen_ids = deque(maxlen=300)


def ref_text(message):
    ref = message.reference.resolved if message.reference else None
    if isinstance(ref, discord.Message):
        return f"{ref.author.display_name}: {(ref.content or '[photo/file]')[:200]}"
    return None


def clean_reply(text: str) -> str:
    text = text.strip()
    if text.lower().startswith(BOT_NAME.lower() + ":"):
        text = text[len(BOT_NAME) + 1:].strip()
    return text[:1500]


async def already_replied(message) -> bool:
    """Agar isi message ka jawab bot pehle de chuka ho (jaise doosra instance), to True."""
    await asyncio.sleep(random.uniform(0.3, 1.3))
    try:
        async for m in message.channel.history(limit=8, after=message):
            if m.author.id == bot.user.id and m.reference and m.reference.message_id == message.id:
                return True
    except discord.HTTPException:
        pass
    return False


async def send_reply(message, text):
    if await already_replied(message):
        return
    try:
        await message.reply(text[:1900], mention_author=False, allowed_mentions=NO_PING)
    except discord.HTTPException:
        pass


async def converse(user, guild, channel, text, note="", reply_to=None):
    transcript = "\n".join(list(buf[channel.id])[-20:])
    parts = [f"Recent chat (purani se nayi):\n{transcript}"]
    if reply_to:
        parts.append(f"Ye message is message ke jawab me hai -> {reply_to}")
    if note:
        parts.append(note)
    parts.append(f"{user.display_name} ne tumhe ye bola:\n{text}\n\nAb sirf apna jawab likho, apna naam likhe bina.")
    out = await ask_ai(persona(guild, channel), [{"role": "user", "content": "\n\n".join(parts)}], 300)
    if out:
        return clean_reply(out)
    return fallback_reply(text)


@bot.event
async def on_message(message: discord.Message):
    if not message.guild:
        return
    cid = message.channel.id
    content = message.content or ("[photo/file]" if message.attachments else "")

    # apne hi messages: sirf context me yaad rakho
    if message.author.id == bot.user.id:
        if content:
            buf[cid].append(f"{BOT_NAME}: {content[:300]}")
        return
    if message.author.bot or message.id in seen_ids:
        return
    seen_ids.append(message.id)

    data["stats"]["messages"] += 1
    data["channel_activity"][str(cid)] = data["channel_activity"].get(str(cid), 0) + 1
    if content:
        buf[cid].append(f"{message.author.display_name}: {content[:300]}")

    if data["automod"]:
        if await automod(message):
            return
        if heated(message.content):
            await check_fight(message)

    await give_xp(message)

    addressed = bot.user in message.mentions
    if not addressed and message.reference and isinstance(message.reference.resolved, discord.Message):
        addressed = message.reference.resolved.author.id == bot.user.id

    # ---- AFK: khud ka afk batana / wapas aana
    now = time.time()
    uid = message.author.id
    afk_note = ""
    if AFK_RE.search(message.content) and not BACK_RE.search(message.content):
        mins = parse_afk_minutes(message.content)
        clean = re.sub(r"<@!?\d+>", "", message.content).strip()[:150]
        afk[uid] = {"text": clean, "since": now, "until": now + mins * 60,
                    "name": message.author.display_name, "notified": {}}
        afk_note = (f"[Note: {message.author.display_name} ne khud ko AFK bataya (~{mins} min), tum ne yaad kar liya. "
                    "Jab koi usay tag karega to tum bata doge ke wo AFK hai. Agar wo kisi aur ko batane ko keh raha hai "
                    "to saaf bolo ke jab wo tag karega to main bata dunga.]")
        try:
            await message.add_reaction("⏳")
        except discord.HTTPException:
            pass
    elif uid in afk:
        info = afk.pop(uid)
        if now - info["since"] > 120:
            try:
                await message.channel.send(pick(BACK_LINES).format(m=message.author.display_name),
                                           allowed_mentions=NO_PING)
            except discord.HTTPException:
                pass

    # ---- bot ko bulaya gaya (tag ya reply)
    if addressed:
        text = re.sub(rf"<@!?{bot.user.id}>", "", message.content).strip() or "(sirf tag kiya)"
        async with message.channel.typing():
            out = await converse(message.author, message.guild, message.channel, text, afk_note, ref_text(message))
        await send_reply(message, out)
        return

    # ---- kisi AFK member ko tag kiya gaya
    notices = []
    for u in message.mentions:
        info = afk.get(u.id)
        if not info or u.bot or u.id == uid:
            continue
        if now > info["until"] + 1800:      # bohat purana afk, hata do
            afk.pop(u.id, None)
            continue
        if now - info["notified"].get(cid, 0) < 90:
            continue
        info["notified"][cid] = now
        left = int((info["until"] - now) / 60)
        notices.append(await afk_notice(message.guild, message.channel, info,
                                        message.author.display_name, content, left))
    if notices:
        await send_reply(message, "\n".join(notices))
        return

    # ---- chat channels me khud hissa lena (AI khud faisla karta hai)
    if cid in data["chat_channels"]:
        chan_counter[cid] += 1
        if (chan_counter[cid] >= PROACTIVE_EVERY or message.content.strip().endswith("?")) \
                and now - last_proactive[cid] > PROACTIVE_COOLDOWN:
            chan_counter[cid] = 0
            last_proactive[cid] = now
            out = await ask_ai(
                persona(message.guild, message.channel) +
                "\nNeeche chat hai. Tum tabhi bolo jab kisi sawal ka jawab dena ho, madad karni ho, ya natural mazaaq ka "
                "mauqa ho. Dosto ki aapas ki baat me mat ghuso. Bolna ho to chhota reply likho, warna sirf SKIP likho.",
                [{"role": "user", "content": "\n".join(list(buf[cid])[-15:])}], 200)
            if out and not out.strip().upper().startswith("SKIP"):
                try:
                    await message.channel.send(clean_reply(out), allowed_mentions=NO_PING)
                except discord.HTTPException:
                    pass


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
    out = await converse(i.user, i.guild, i.channel, sawal)
    await i.followup.send(out, allowed_mentions=NO_PING)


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
        "`/rules` - Rules\n`/poll` - Poll banao\n`/feedback` - Complaint/suggestion Owner tak\n`/afk` - AFK ho jao\n`/rank` - Apna level\n`/leaderboard` - Top members\n"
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
    buf.pop(i.channel_id, None)
    await i.response.send_message("🧹 Is channel ka chat context saaf kar diya.", ephemeral=True)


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


@bot.tree.command(name="afk", description="AFK ho jao, koi tag kare to main bata dunga")
async def afk_cmd(i: discord.Interaction, minutes: int = 15, reason: str = ""):
    mins = max(1, min(minutes, 720))
    now = time.time()
    afk[i.user.id] = {"text": reason or "AFK", "since": now, "until": now + mins * 60,
                      "name": i.user.display_name, "notified": {}}
    extra = f" ({reason})" if reason else ""
    await i.response.send_message(
        f"Theek hai, {mins} min ke liye AFK likh diya{extra}. Wapas aa ke kuch bhi likh dena, main hata dunga.")


@jarvis.command(name="announce", description="Kisi channel me announcement bhejo")
@app_commands.check(is_owner)
@app_commands.choices(ping=[app_commands.Choice(name="Koi ping nahi", value="none"),
                            app_commands.Choice(name="@everyone", value="everyone"),
                            app_commands.Choice(name="@here", value="here")])
async def j_announce(i: discord.Interaction, channel: discord.TextChannel, message: str,
                     ping: Optional[app_commands.Choice[str]] = None, title: str = "📢 Announcement"):
    text = message.replace("\\n", "\n")
    e = discord.Embed(title=title, description=text, color=0xF39C12,
                      timestamp=dt.datetime.now(dt.timezone.utc))
    e.set_footer(text=i.guild.name)
    content = {"everyone": "@everyone", "here": "@here"}.get(ping.value) if ping else None
    try:
        await channel.send(content=content, embed=e,
                           allowed_mentions=discord.AllowedMentions(everyone=True))
        await i.response.send_message("Announcement bhej di ✅", ephemeral=True)
    except discord.HTTPException:
        await i.response.send_message("❌ Bhej nahi paya, bot ko us channel me likhne ki permission do.",
                                      ephemeral=True)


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
