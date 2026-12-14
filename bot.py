import os
import re
import json
import time
import random
import asyncio
import sqlite3
import datetime
from collections import defaultdict, deque
import aiohttp
import discord
from discord.ext import commands, tasks
from discord import app_commands
from google import genai
from google.genai import types

# ==============================================================================
# ⚙️ ENVIRONMENT VARIABLES CONFIGURATION (FADEHOST READY)
# ==============================================================================
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN") or os.getenv("TOKEN") or ""
OWNER_ID = int(os.getenv("OWNER_ID") or 0)

GEMINI_KEYS = [
    k.strip() for k in [
        os.getenv("GEMINI_KEY_1", ""),
        os.getenv("GEMINI_KEY_2", ""),
        os.getenv("GEMINI_KEY_3", ""),
        os.getenv("GEMINI_KEY_4", ""),
        os.getenv("GEMINI_API_KEY", ""),
    ] if k and k.strip()
]

MC_SERVER_IP = os.getenv("MC_SERVER_IP", "")
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
DB_FILE = "jarvis_brain.db"

# ==============================================================================
# 5️⃣ MEMORY BRAIN (PERSISTENT SQLITE DATABASE)
# ==============================================================================
class MemoryBrain:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.setup_tables()

    def setup_tables(self):
        cur = self.conn.cursor()
        cur.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            guild_id INTEGER PRIMARY KEY,
            auto_mod INTEGER DEFAULT 1,
            auto_chat INTEGER DEFAULT 1,
            anti_raid INTEGER DEFAULT 1,
            anti_nuke INTEGER DEFAULT 1,
            welcome_ch INTEGER DEFAULT 0,
            goodbye_ch INTEGER DEFAULT 0,
            log_ch INTEGER DEFAULT 0,
            ticket_cat INTEGER DEFAULT 0,
            temp_vc_trigger INTEGER DEFAULT 0,
            welcome_role INTEGER DEFAULT 0,
            mc_ip TEXT DEFAULT '',
            rules TEXT DEFAULT '1. Sab ki izzat karein.\n2. Gaali-galoch aur abuse sakht mana hai.\n3. Spam aur scam links mana hain.\n4. Staff aur JARVIS ki baat maanein.'
        );
        CREATE TABLE IF NOT EXISTS members (
            guild_id INTEGER,
            user_id INTEGER,
            warnings INTEGER DEFAULT 0,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            voice_mins INTEGER DEFAULT 0,
            last_daily TEXT DEFAULT '',
            birthday TEXT DEFAULT '',
            mc_username TEXT DEFAULT '',
            preferences TEXT DEFAULT '',
            PRIMARY KEY (guild_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS mod_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            user_id INTEGER,
            action TEXT,
            reason TEXT,
            timestamp TEXT
        );
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            user_id INTEGER,
            category TEXT,
            status TEXT DEFAULT 'OPEN',
            claimed_by INTEGER DEFAULT 0,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            user_id INTEGER,
            message_id INTEGER,
            content TEXT,
            status TEXT DEFAULT 'PENDING'
        );
        CREATE TABLE IF NOT EXISTS giveaways (
            message_id INTEGER PRIMARY KEY,
            guild_id INTEGER,
            channel_id INTEGER,
            prize TEXT,
            winners_count INTEGER,
            end_time REAL,
            ended INTEGER DEFAULT 0
        );
        """)
        self.conn.commit()

    def get_settings(self, guild_id: int) -> dict:
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM settings WHERE guild_id = ?", (guild_id,))
        row = cur.fetchone()
        if not row:
            cur.execute("INSERT INTO settings (guild_id, mc_ip) VALUES (?, ?)", (guild_id, MC_SERVER_IP))
            self.conn.commit()
            cur.execute("SELECT * FROM settings WHERE guild_id = ?", (guild_id,))
            row = cur.fetchone()
        return dict(row)

    def update_setting(self, guild_id: int, key: str, value):
        self.get_settings(guild_id)
        cur = self.conn.cursor()
        cur.execute(f"UPDATE settings SET {key} = ? WHERE guild_id = ?", (value, guild_id))
        self.conn.commit()

    def get_member(self, guild_id: int, user_id: int) -> dict:
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM members WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        row = cur.fetchone()
        if not row:
            cur.execute("INSERT INTO members (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id))
            self.conn.commit()
            cur.execute("SELECT * FROM members WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
            row = cur.fetchone()
        return dict(row)

    def update_member(self, guild_id: int, user_id: int, **kwargs):
        self.get_member(guild_id, user_id)
        cur = self.conn.cursor()
        for k, v in kwargs.items():
            cur.execute(f"UPDATE members SET {k} = ? WHERE guild_id = ? AND user_id = ?", (v, guild_id, user_id))
        self.conn.commit()

    def log_mod(self, guild_id: int, user_id: int, action: str, reason: str):
        cur = self.conn.cursor()
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        cur.execute(
            "INSERT INTO mod_logs (guild_id, user_id, action, reason, timestamp) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, action, reason, now)
        )
        self.conn.commit()

memory = MemoryBrain(DB_FILE)

# ==============================================================================
# 1️⃣ AI BRAIN (4-KEY FAILOVER + HUMAN-LIKE CONVERSATIONAL ENGINE)
# ==============================================================================
class AIBrain:
    def __init__(self, keys: list):
        self.keys = keys
        self.clients = [genai.Client(api_key=k) for k in self.keys]
        self.cooldowns = {}
        self.current_idx = 0

    def get_active_key_status(self) -> str:
        if not self.clients:
            return "No Keys Found in Env"
        return f"Key #{self.current_idx + 1} / {len(self.clients)}"

    def _pick_client(self):
        if not self.clients:
            return None, -1
        now = time.time()
        total = len(self.clients)
        for offset in range(total):
            idx = (self.current_idx + offset) % total
            if now >= self.cooldowns.get(idx, 0):
                self.current_idx = idx
                return self.clients[idx], idx
        self.current_idx = 0
        return self.clients[0], 0

    async def ask(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        if not self.clients:
            return ""
        for _ in range(len(self.clients)):
            client, idx = self._pick_client()
            try:
                cfg = types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.75,
                    response_mime_type="application/json" if json_mode else "text/plain"
                )
                resp = await asyncio.to_thread(
                    client.models.generate_content,
                    model=MODEL_NAME,
                    contents=user_prompt,
                    config=cfg
                )
                return (resp.text or "").strip()
            except Exception as e:
                print(f"[AI Brain Failover] Key #{idx + 1} error: {e}")
                self.cooldowns[idx] = time.time() + 60
                self.current_idx = (idx + 1) % len(self.clients)
        return ""

ai_brain = AIBrain(GEMINI_KEYS)

# ==============================================================================
# 🤖 BOT CORE & RUNTIME TRACKERS
# ==============================================================================
intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

chat_history = defaultdict(lambda: deque(maxlen=20))
user_notes = defaultdict(str)
spam_history = defaultdict(lambda: deque(maxlen=6))
last_msg_content = defaultdict(str)
join_timestamps = defaultdict(lambda: deque(maxlen=10))
nuke_tracker = defaultdict(lambda: deque(maxlen=5))
xp_cooldowns = defaultdict(float)
temp_voice_channels = set()
proactive_cooldowns = defaultdict(float)
daily_analytics = defaultdict(lambda: {"msgs": 0, "warns": 0, "timeouts": 0, "kicks": 0, "joins": 0, "leaves": 0})

HUMAN_SYSTEM_PROMPT = """
Tum JARVIS ho — is Discord server ke sab se smart, friendly, aur bharosemand human-like manager aur dost.
Tumhari baat-cheet ka andaaz bilkul ek asli insaan jaisa hona chahiye — kabhi bhi robot ya AI assistant ki tarah formal, stiff, ya lambi bullet-lists mein baat mat karo.
Rules for talking:
1. User jis zubaan mein baat kare (Roman Urdu, Urdu, ya English), usi mein natural, casual, aur respectful jawab do.
2. Chhotay aur seedhay jawab do (1 se 3 lines), jaise WhatsApp ya Discord par koi samajhdar dost ya admin baat karta hai.
3. Kabhi "Command executed", "As an AI", ya robotic templates mat bolo. Agar koi kaam kiya hai to pyaar se bolo "Done yaar, gaming category aur 3 channels bana diye hain!"
4. Agar koi normal sawal pooche to direct aur helpful jawab do.
"""

def is_owner_or_admin(member: discord.Member) -> bool:
    if OWNER_ID and member.id == OWNER_ID:
        return True
    if member.guild and member.id == member.guild.owner_id:
        return True
    return member.guild_permissions.administrator

async def notify_owner(guild: discord.Guild, title: str, description: str, color=discord.Color.red()):
    embed = discord.Embed(title=title, description=description, color=color, timestamp=datetime.datetime.now(datetime.timezone.utc))
    embed.set_footer(text=f"Server: {guild.name} | {ai_brain.get_active_key_status()}")
    target_owner_id = OWNER_ID if OWNER_ID else guild.owner_id
    try:
        owner = bot.get_user(target_owner_id) or await bot.fetch_user(target_owner_id)
        if owner:
            await owner.send(embed=embed)
    except Exception:
        pass
    cfg = memory.get_settings(guild.id)
    if cfg.get("log_ch"):
        ch = guild.get_channel(cfg["log_ch"])
        if ch:
            try:
                await ch.send(embed=embed)
            except Exception:
                pass

# ==============================================================================
# 3️⃣ MODERATION BRAIN (BYPASS-PROOF PROFANITY + 2 WARNS -> 5M TIMEOUT -> KICK)
# ==============================================================================
BAD_PATTERNS = [
    r"b\W*c", r"m\W*c", r"b\W*h\W*e\W*n\W*c\W*h\W*o\W*d", r"m\W*a\W*d\W*a\W*r\W*c\W*h\W*o\W*d",
    r"c\W*h\W*u\W*t\W*i\W*y\W*a", r"g\W*a\W*n\W*d\W*u", r"k\W*u\W*t\W*t\W*a", r"h\W*a\W*r\W*a\W*m\W*i",
    r"f\W*u\W*c\W*k", r"b\W*i\W*t\W*c\W*h", r"a\W*s\W*s\W*h\W*o\W*l\W*e", r"n\W*i\W*g\W*g",
    r"discord\.gg/", r"free\s*nitro", r"steam\s*gift"
]

def normalize_leetspeak(text: str) -> str:
    replacements = {"@": "a", "4": "a", "3": "e", "1": "i", "!": "i", "0": "o", "$": "s", "5": "s", "7": "t"}
    out = text.lower()
    for k, v in replacements.items():
        out = out.replace(k, v)
    return out

async def check_moderation(message: discord.Message) -> tuple[bool, str]:
    content = message.content
    norm = normalize_leetspeak(content)
    for pat in BAD_PATTERNS:
        if re.search(pat, norm):
            return True, "Abusive language / Blocked link"

    if len(content) >= 12 and len(set(content.lower().replace(" ", ""))) <= 2:
        return True, "Repeated character spam"

    if len(message.mentions) >= 5:
        return True, "Mass mention spam"

    if len(content.strip()) > 2:
        prompt = (
            "Check karo ke kya is Discord message mein koi gaali (Urdu, Roman Urdu, Hindi, English), "
            "harassment, serious larai, ya scam link hai. "
            'Sirf JSON do: {"bad": true/false, "reason": "short human reason"}'
        )
        raw = await ai_brain.ask(prompt, f"Message: {content}", json_mode=True)
        try:
            data = json.loads(re.sub(r"```json|```", "", raw).strip())
            if data.get("bad"):
                return True, data.get("reason") or "Rule violation"
        except Exception:
            pass
    return False, ""

async def execute_punishment(message: discord.Message, reason: str):
    guild = message.guild
    member = message.author
    try:
        await message.delete()
    except Exception:
        pass

    rec = memory.get_member(guild.id, member.id)
    warns = rec["warnings"] + 1
    memory.update_member(guild.id, member.id, warnings=warns)
    daily_analytics[guild.id]["warns"] += 1

    if warns <= 2:
        memory.log_mod(guild.id, member.id, f"WARNING_{warns}", reason)
        await message.channel.send(
            f"⚠️ {member.mention} yaar yeh **Warning {warns}/2** hai ({reason}). Agli baar rule toda to **5 minute ka timeout** aur phir seedha **kick** hoga!",
            delete_after=15
        )
        if warns == 2:
            await notify_owner(guild, "⚠️ Final Warning Issued", f"**Member:** {member.mention}
**Channel:** #{message.channel.name}
**Reason:** {reason}
**Status:** 2/2 Warnings (Next = 5m Timeout)")
    elif warns == 3:
        memory.log_mod(guild.id, member.id, "TIMEOUT_5M", reason)
        daily_analytics[guild.id]["timeouts"] += 1
        try:
            await member.timeout(datetime.timedelta(minutes=5), reason=f"JARVIS: {reason}")
            await message.channel.send(
                f"🔇 {member.mention} ko baat na manne par **5 minutes ke liye timeout** kar diya gaya hai ({reason}). Wapas aa kar phir kiya to kick ho jayega.",
                delete_after=20
            )
        except Exception:
            pass
        await notify_owner(guild, "🔇 Member Timed Out (5 Mins)", f"**Member:** {member.mention}
**Channel:** #{message.channel.name}
**Reason:** {reason}")
    else:
        memory.log_mod(guild.id, member.id, "AUTO_KICK", reason)
        memory.update_member(guild.id, member.id, warnings=0)
        daily_analytics[guild.id]["kicks"] += 1
        try:
            await member.send(f"👢 Yaar aapne **{guild.name}** mein bar-bar rules tode ({reason}), is liye mujhe aapko kick karna para.")
        except Exception:
            pass
        try:
            await member.kick(reason=f"JARVIS Auto-Kick: {reason}")
            await message.channel.send(f"👢 **{member.display_name}** ko bar-bar mana karne ke bawajood rules todne par server se **kick** kar diya gaya hai.")
        except Exception:
            pass
        await notify_owner(guild, "👢 Member Kicked", f"**Member:** {member.name} (`{member.id}`)
**Channel:** #{message.channel.name}
**Reason:** {reason}")

# ==============================================================================
# 2️⃣ MANAGEMENT BRAIN (NATURAL LANGUAGE HUMAN-TO-HUMAN EXECUTION)
# ==============================================================================
INTENT_PARSER_PROMPT = """
Tum JARVIS AI ka Intent & Action Brain ho. User ne chat mein normal insano ki tarah ek baat kahi hai.
Check karo ke kya user tumse koi server action karwana chahta hai, ya sirf normal baat/sawal kar raha hai.

Available Actions:
1. "create_structure": Category aur/ya channels banana. Params: {"category": "optional name", "text_channels": ["ch1", "ch2"], "voice_channels": ["vc1"]}
2. "delete_channel": Channel delete karna. Params: {"channel_name": "name"}
3. "rename_channel": Channel ka naam badalna. Params: {"new_name": "name"}
4. "lock_channel": Channel lock ya unlock karna. Params: {"lock": true/false}
5. "slowmode": Channel mein slowmode lagana ya hatana. Params: {"seconds": 0}
6. "create_role": Naya role banana. Params: {"role_name": "name"}
7. "assign_role": Kisi member ko role dena ya hatana. Params: {"mode": "add" or "remove", "role_name": "name"}
8. "announce": Announcement likh kar bhejna. Params: {"title": "title", "body": "formatted announcement text", "channel_name": "optional"}
9. "server_info": Server ki status/info report dena. Params: {}
10. "rules": Server ke rules batana. Params: {}
11. "reset_warnings": Kisi member ki warnings maaf/reset karna. Params: {}
12. "chat": Sirf normal human conversation ya sawal ka jawab dena. Params: {}

Sirf valid JSON return karo:
{
  "action": "action_name",
  "params": {},
  "human_reply": "Bilkul natural insano jaisa Roman Urdu/English jawab jo action ke saath ya chat mein bheja jayega"
}
"""

async def process_natural_request(message: discord.Message):
    guild = message.guild
    author = message.author
    is_boss = is_owner_or_admin(author)
    cfg = memory.get_settings(guild.id)

    recent_chat = "
".join(list(chat_history[message.channel.id])[-10:])
    user_context = user_notes.get(author.id, "")

    prompt = (
        f"Server: {guild.name} | Online Members: {sum(1 for m in guild.members if m.status != discord.Status.offline)}/{guild.member_count}
"
        f"Sender: {author.display_name} (Is Owner/Admin: {is_boss})
"
        f"Mentioned Users: {[m.display_name for m in message.mentions if m.id != bot.user.id]}
"
        f"Server Rules:
{cfg['rules']}
"
        f"Recent Chat:
{recent_chat}
"
        f"Sender Note: {user_context}

"
        f"Sender's Message: {message.content}"
    )

    raw = await ai_brain.ask(INTENT_PARSER_PROMPT, prompt, json_mode=True)
    try:
        parsed = json.loads(re.sub(r"```json|```", "", raw).strip())
    except Exception:
        fallback = await ai_brain.ask(HUMAN_SYSTEM_PROMPT, prompt)
        if fallback:
            await message.reply(fallback[:1900])
        return

    action = parsed.get("action", "chat")
    params = parsed.get("params", {})
    reply = parsed.get("human_reply", "")

    admin_actions = {
        "create_structure", "delete_channel", "rename_channel", "lock_channel",
        "slowmode", "create_role", "assign_role", "announce", "reset_warnings"
    }

    if action in admin_actions and not is_boss:
        await message.reply("Yaar yeh server settings wali cheez sirf Owner ya Admins hi karwa sakte hain, warna main foran kar deta!")
        return

    try:
        if action == "create_structure":
            cat_obj = None
            if params.get("category"):
                cat_obj = await guild.create_category(params["category"])
            for tc in params.get("text_channels", []):
                await guild.create_text_channel(tc.lower().replace(" ", "-"), category=cat_obj)
            for vc in params.get("voice_channels", []):
                await guild.create_voice_channel(vc, category=cat_obj)

        elif action == "delete_channel":
            target_name = params.get("channel_name", "").lower().replace("#", "").strip()
            target_ch = discord.utils.get(guild.channels, name=target_name) or message.channel
            if target_ch.id == message.channel.id:
                await message.channel.send("Thik hai, yeh channel delete kar raha hoon...")
                await asyncio.sleep(2)
            await target_ch.delete(reason=f"Requested by {author.display_name}")
            if target_ch.id == message.channel.id:
                return

        elif action == "rename_channel":
            new_name = params.get("new_name", "").lower().replace(" ", "-")
            if new_name:
                await message.channel.edit(name=new_name)

        elif action == "lock_channel":
            lock_state = bool(params.get("lock", True))
            await message.channel.set_permissions(guild.default_role, send_messages=not lock_state)

        elif action == "slowmode":
            secs = int(params.get("seconds", 5))
            await message.channel.edit(slowmode_delay=max(0, min(secs, 21600)))

        elif action == "create_role":
            r_name = params.get("role_name")
            if r_name:
                await guild.create_role(name=r_name, colour=discord.Colour.random())

        elif action == "assign_role":
            target_members = [m for m in message.mentions if m.id != bot.user.id]
            r_name = params.get("role_name", "").lower()
            role = discord.utils.find(lambda r: r.name.lower() == r_name, guild.roles)
            if target_members and role:
                for tm in target_members:
                    if params.get("mode") == "remove":
                        await tm.remove_roles(role)
                    else:
                        await tm.add_roles(role)
            else:
                reply = "Yaar jis member ko role dena hai usay mention karo aur role ka sahi naam batao taake main abhi laga doon."

        elif action == "announce":
            ann_ch = next((c for c in guild.text_channels if "announce" in c.name), message.channel)
            emb = discord.Embed(
                title=f"📢 {params.get('title', 'Server Announcement')}",
                description=params.get("body", reply),
                color=discord.Color.gold(),
                timestamp=datetime.datetime.now(datetime.timezone.utc)
            )
            emb.set_footer(text=f"Announced by {author.display_name}")
            await ann_ch.send(content="@everyone", embed=emb)

        elif action == "server_info":
            online = sum(1 for m in guild.members if m.status != discord.Status.offline)
            reply = f"Abhi **{guild.name}** mein total **{guild.member_count}** members hain jin mein se **{online}** online hain, aur **{len(guild.text_channels)}** text channels active chal rahe hain!"

        elif action == "rules":
            reply = f"Bilkul! Yeh rahe hamare server ke main rules:
{cfg['rules']}"

        elif action == "reset_warnings":
            target_members = [m for m in message.mentions if m.id != bot.user.id]
            if target_members:
                for tm in target_members:
                    memory.update_member(guild.id, tm.id, warnings=0)
            else:
                reply = "Jis member ki warnings maaf karni hain usay message mein mention kar do."

    except discord.Forbidden:
        reply = "Yaar mere paas is kaam ki Discord permission nahi hai — mera role thora upar kar do!"
    except Exception as e:
        print(f"[Action Execution Error] {e}")

    if reply:
        await message.reply(reply[:1950])

# ==============================================================================
# 6️⃣ TICKET SYSTEM (PERSISTENT BUTTONS & TRANSCRIPTS)
# ==============================================================================
class TicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim Ticket", style=discord.ButtonStyle.primary, custom_id="jarvis_ticket_claim")
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_channels:
            await interaction.response.send_message("Sirf staff members ticket claim kar sakte hain.", ephemeral=True)
            return
        await interaction.response.send_message(f"✅ Yeh ticket ab **{interaction.user.mention}** handle kar rahe hain.")

    @discord.ui.button(label="Close & Save Transcript", style=discord.ButtonStyle.danger, custom_id="jarvis_ticket_close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔒 Ticket band ho raha hai aur transcript save ki ja rahi hai...")
        msgs = [f"[{m.created_at.strftime('%H:%M')}] {m.author.display_name}: {m.content}" async for m in interaction.channel.history(limit=100, oldest_first=True)]
        transcript = "
".join(msgs) or "No messages."
        await notify_owner(interaction.guild, f"🎫 Ticket Closed: #{interaction.channel.name}", f"Closed by {interaction.user.mention}
```
{transcript[:3500]}
```", discord.Color.orange())
        await asyncio.sleep(3)
        await interaction.channel.delete(reason="Ticket Closed")

class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _create_ticket(self, interaction: discord.Interaction, kind: str):
        guild = interaction.guild
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        ch = await guild.create_text_channel(f"ticket-{kind}-{interaction.user.name[:12]}", overwrites=overwrites)
        await interaction.response.send_message(f"🎫 Aapka **{kind}** ticket khul gaya hai: {ch.mention}", ephemeral=True)
        await ch.send(
            f"Salam {interaction.user.mention}! Apna masla ya detail yahan likhein, staff aur main (JARVIS) aapki help ke liye hazir hain.",
            view=TicketCloseView()
        )

    @discord.ui.button(label="Support", style=discord.ButtonStyle.green, emoji="🛠️", custom_id="jarvis_t_support")
    async def t_support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._create_ticket(interaction, "support")

    @discord.ui.button(label="Complaint / Report", style=discord.ButtonStyle.danger, emoji="🚨", custom_id="jarvis_t_report")
    async def t_report(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._create_ticket(interaction, "report")

    @discord.ui.button(label="Staff Apply", style=discord.ButtonStyle.blurple, emoji="👑", custom_id="jarvis_t_staff")
    async def t_staff(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._create_ticket(interaction, "staff")

# ==============================================================================
# 👀 4️⃣ & 5️⃣ EVENTS: 24/7 MONITORING, ANTI-RAID, ANTI-NUKE, TEMP VC, AUTO-CHAT
# ==============================================================================
@bot.event
async def on_ready():
    bot.add_view(TicketPanelView())
    bot.add_view(TicketCloseView())
    print(f"✅ JARVIS AI Online as {bot.user} | {ai_brain.get_active_key_status()}")
    try:
        await bot.tree.sync()
    except Exception as e:
        print(f"Sync note: {e}")

    if not autonomous_chat_pulse.is_running():
        autonomous_chat_pulse.start()
    if not giveaway_watcher.is_running():
        giveaway_watcher.start()
    if not daily_owner_digest.is_running():
        daily_owner_digest.start()

    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name="Server 24/7 | Baat karne ke liye likho"))

@bot.event
async def on_member_join(member: discord.Member):
    if member.bot:
        return
    guild = member.guild
    cfg = memory.get_settings(guild.id)
    daily_analytics[guild.id]["joins"] += 1

    now = time.time()
    join_timestamps[guild.id].append(now)
    if cfg["anti_raid"] and len(join_timestamps[guild.id]) >= 5 and (now - join_timestamps[guild.id][0] <= 10):
        await notify_owner(guild, "🚨 ANTI-RAID ALERT", f"10 seconds mein 5+ members ne join kiya hai! Latest: {member.mention} (Account Age: {(datetime.datetime.now(datetime.timezone.utc) - member.created_at).days} days)")

    if cfg["welcome_role"]:
        role = guild.get_role(cfg["welcome_role"])
        if role:
            try:
                await member.add_roles(role)
            except Exception:
                pass

    w_ch = guild.get_channel(cfg["welcome_ch"]) if cfg["welcome_ch"] else (
        guild.system_channel or next((c for c in guild.text_channels if "welcome" in c.name or "general" in c.name), None)
    )
    if w_ch:
        age_days = (datetime.datetime.now(datetime.timezone.utc) - member.created_at).days
        msg = await ai_brain.ask(HUMAN_SYSTEM_PROMPT, f"Naya member '{member.display_name}' server '{guild.name}' mein aaya hai (Account {age_days} din purana hai). Ek warm, dostana human welcome message likho.")
        if msg:
            await w_ch.send(f"👋 {member.mention} {msg}")

@bot.event
async def on_member_remove(member: discord.Member):
    if member.bot:
        return
    guild = member.guild
    cfg = memory.get_settings(guild.id)
    daily_analytics[guild.id]["leaves"] += 1
    g_ch = guild.get_channel(cfg["goodbye_ch"]) if cfg["goodbye_ch"] else guild.system_channel
    if g_ch:
        await g_ch.send(f"👋 **{member.display_name}** server chhor kar chale gaye hain. Khush rahein!")

@bot.event
async def on_guild_channel_delete(channel):
    guild = channel.guild
    cfg = memory.get_settings(guild.id)
    if not cfg["anti_nuke"]:
        return
    now = time.time()
    nuke_tracker[guild.id].append(now)
    if len(nuke_tracker[guild.id]) >= 3 and (now - nuke_tracker[guild.id][0] <= 15):
        async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.channel_delete):
            actor = entry.user
            if actor and actor.id != bot.user.id and actor.id != guild.owner_id and actor.id != OWNER_ID:
                try:
                    await actor.timeout(datetime.timedelta(hours=1), reason="JARVIS Anti-Nuke Protection")
                except Exception:
                    pass
                await notify_owner(guild, "🚨 ANTI-NUKE TRIGGERED", f"**{actor.mention}** ne 15 seconds mein 3+ channels delete kiye! Maine unhe 1 ghante ke liye timeout kar diya hai.")

@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    cfg = memory.get_settings(member.guild.id)
    if after.channel and cfg["temp_vc_trigger"] and after.channel.id == cfg["temp_vc_trigger"]:
        temp_ch = await member.guild.create_voice_channel(name=f"🔊 {member.display_name}'s Room", category=after.channel.category)
        temp_voice_channels.add(temp_ch.id)
        await member.move_to(temp_ch)

    if before.channel and before.channel.id in temp_voice_channels and len(before.channel.members) == 0:
        temp_voice_channels.discard(before.channel.id)
        try:
            await before.channel.delete(reason="Empty Temp VC")
        except Exception:
            pass

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    guild = message.guild
    author = message.author
    ch_id = message.channel.id
    cfg = memory.get_settings(guild.id)
    is_boss = is_owner_or_admin(author)

    daily_analytics[guild.id]["msgs"] += 1
    chat_history[ch_id].append(f"{author.display_name}: {message.content}")

    # 7️⃣ XP & Leveling (Anti-farming 45s cooldown)
    now = time.time()
    if now - xp_cooldowns[author.id] >= 45:
        xp_cooldowns[author.id] = now
        rec = memory.get_member(guild.id, author.id)
        new_xp = rec["xp"] + random.randint(10, 20)
        new_lvl = int((new_xp / 100) ** 0.5) + 1
        memory.update_member(guild.id, author.id, xp=new_xp, level=new_lvl)
        if new_lvl > rec["level"]:
            await message.channel.send(f"🎉 Mubarak ho {author.mention}! Aap baat-cheet karte karte **Level {new_lvl}** par pohanch gaye hain!")

    # 3️⃣ Anti-Spam & Profanity Moderation (Exempt Owner/Admins)
    if cfg["auto_mod"] and not is_boss:
        spam_history[author.id].append(now)
        is_flood = len(spam_history[author.id]) >= 5 and (now - spam_history[author.id][0] <= 5.0)
        is_dup = (message.content.strip().lower() == last_msg_content[author.id]) and len(message.content.strip()) > 3
        last_msg_content[author.id] = message.content.strip().lower()

        if is_flood or is_dup:
            spam_history[author.id].clear()
            await execute_punishment(message, "Spamming / Duplicate messages")
            return

        is_bad, bad_reason = await check_moderation(message)
        if is_bad:
            await execute_punishment(message, bad_reason)
            return

    # 1️⃣ & 2️⃣ Direct Call ("jarvis" naam lena, mention karna, ya reply karna)
    lowered = message.content.lower()
    addressed_to_jarvis = (
        bot.user in message.mentions
        or "jarvis" in lowered
        or (message.reference and message.reference.resolved and getattr(message.reference.resolved, "author", None) == bot.user)
    )

    if addressed_to_jarvis:
        async with message.channel.typing():
            await process_natural_request(message)
        return

    # 5️⃣ Automatic AI Chat System (Bina mention ke khud samajhna aur participate karna)
    if cfg["auto_chat"] and (now - proactive_cooldowns[ch_id] >= 90):
        # Check if someone is asking about server, rules, or reporting abuse
        trigger_hints = ["rule", "spam", "gaali", "help", "kya chal raha", "admin", "owner", "minecraft", "ip", "server"]
        should_check = any(h in lowered for h in trigger_hints) or (len(chat_history[ch_id]) >= 6 and random.random() < 0.25)

        if should_check:
            context = "
".join(list(chat_history[ch_id])[-6:])
            check_prompt = (
                f"Recent server chat:
{context}

"
                "Tum JARVIS ho (server ke dostana manager). Kya kisi member ne rules pooche hain, koi spam/gaali ki shikayat kar raha hai, "
                "ya koi aisi baat chal rahi hai jahan tumhara khud bolna natural aur helpful lagega? "
                "Agar haan to bilkul insano jaisa chhota jawab do (1-2 lines). Agar zaroorat nahi to sirf 'SKIP' likho."
            )
            auto_reply = await ai_brain.ask(HUMAN_SYSTEM_PROMPT, check_prompt)
            if auto_reply and "SKIP" not in auto_reply.upper():
                proactive_cooldowns[ch_id] = now
                await message.channel.send(auto_reply[:1800])

    await bot.process_commands(message)

# ==============================================================================
# ⏰ 24/7 BACKGROUND LOOPS (SELF-INITIATED CHAT, GIVEAWAYS, DAILY REPORTS)
# ==============================================================================
@tasks.loop(hours=3)
async def autonomous_chat_pulse():
    for guild in bot.guilds:
        cfg = memory.get_settings(guild.id)
        if not cfg["auto_chat"]:
            continue
        ch = next((c for c in guild.text_channels if any(w in c.name for w in ["general", "chat", "lobby"]) and c.permissions_for(guild.me).send_messages), None)
        if ch:
            starter = await ai_brain.ask(HUMAN_SYSTEM_PROMPT, "Server mein thori khamoshi hai. Members se dostana andaaz mein koi chhota sa interesting gaming ya daily life ka sawal pooch kar baat shuru karo (1 line).")
            if starter:
                await ch.send(starter)

@tasks.loop(seconds=30)
async def giveaway_watcher():
    now = time.time()
    cur = memory.conn.cursor()
    cur.execute("SELECT * FROM giveaways WHERE ended = 0 AND end_time <= ?", (now,))
    rows = cur.fetchall()
    for row in rows:
        cur.execute("UPDATE giveaways SET ended = 1 WHERE message_id = ?", (row["message_id"],))
        memory.conn.commit()
        ch = bot.get_channel(row["channel_id"])
        if ch:
            try:
                msg = await ch.fetch_message(row["message_id"])
                reaction = discord.utils.get(msg.reactions, emoji="🎉")
                users = [u async for u in reaction.users() if not u.bot] if reaction else []
                if users:
                    winners = random.sample(users, min(len(users), row["winners_count"]))
                    mentions = ", ".join(w.mention for w in winners)
                    await ch.send(f"🎉 Giveaway khatam! **{row['prize']}** ke winner hain: {mentions} — Mubarak ho!")
                else:
                    await ch.send(f"🎉 **{row['prize']}** ka giveaway khatam ho gaya, lekin kisi ne participate nahi kiya.")
            except Exception:
                pass

@tasks.loop(hours=24)
async def daily_owner_digest():
    for guild in bot.guilds:
        stats = daily_analytics[guild.id]
        desc = (
            f"💬 **Messages:** {stats['msgs']}
"
            f"👋 **Joins / Leaves:** +{stats['joins']} / -{stats['leaves']}
"
            f"⚠️ **Warnings:** {stats['warns']} | 🔇 **Timeouts:** {stats['timeouts']} | 👢 **Kicks:** {stats['kicks']}"
        )
        await notify_owner(guild, "📊 JARVIS 24-Hour Server Report", desc, discord.Color.blue())
        daily_analytics[guild.id] = {"msgs": 0, "warns": 0, "timeouts": 0, "kicks": 0, "joins": 0, "leaves": 0}

# ==============================================================================
# ⚡ OPTIONAL SLASH UTILITIES (TICKETS, RANK, GIVEAWAY, MC, BIRTHDAY, SETUP)
# ==============================================================================
@bot.tree.command(name="setup_tickets", description="Is channel mein Support/Report/Staff Ticket panel lagayein")
async def setup_tickets(interaction: discord.Interaction):
    if not is_owner_or_admin(interaction.user):
        await interaction.response.send_message("Sirf Owner ya Admin yeh panel laga sakte hain.", ephemeral=True)
        return
    emb = discord.Embed(title="🎫 Help & Support Desk", description="Neeche diye gaye buttons mein se apni zaroorat ka ticket kholein:", color=discord.Color.blurple())
    await interaction.channel.send(embed=emb, view=TicketPanelView())
    await interaction.response.send_message("✅ Ticket panel lag gaya hai!", ephemeral=True)

@bot.tree.command(name="rank", description="Apna XP aur Level dekhein")
async def rank_cmd(interaction: discord.Interaction):
    rec = memory.get_member(interaction.guild.id, interaction.user.id)
    await interaction.response.send_message(f"🎮 **{interaction.user.display_name}** — Level **{rec['level']}** | Total XP: **{rec['xp']}**")

@bot.tree.command(name="daily", description="Rozana ka free XP reward claim karein")
async def daily_cmd(interaction: discord.Interaction):
    today = datetime.date.today().isoformat()
    rec = memory.get_member(interaction.guild.id, interaction.user.id)
    if rec["last_daily"] == today:
        await interaction.response.send_message("Yaar aap aaj ka daily reward pehle hi le chuke ho, kal aana!", ephemeral=True)
        return
    bonus = random.randint(100, 250)
    memory.update_member(interaction.guild.id, interaction.user.id, xp=rec["xp"] + bonus, last_daily=today)
    await interaction.response.send_message(f"🎁 Zabardast! Aapko **{bonus} XP** daily reward mil gaya hai!")

@bot.tree.command(name="giveaway", description="Server mein giveaway shuru karein")
async def giveaway_cmd(interaction: discord.Interaction, minutes: int, winners: int, prize: str):
    if not is_owner_or_admin(interaction.user):
        await interaction.response.send_message("Sirf Admins giveaway shuru kar sakte hain.", ephemeral=True)
        return
    end_ts = time.time() + (minutes * 60)
    emb = discord.Embed(title=f"🎉 GIVEAWAY: {prize}", description=f"Participate karne ke liye 🎉 par react karein!
**Winners:** {winners}
**Ends:** <t:{int(end_ts)}:R>", color=discord.Color.magenta())
    await interaction.response.send_message(embed=emb)
    msg = await interaction.original_response()
    await msg.add_reaction("🎉")
    cur = memory.conn.cursor()
    cur.execute("INSERT INTO giveaways VALUES (?, ?, ?, ?, ?, ?, 0)", (msg.id, interaction.guild.id, interaction.channel.id, prize, winners, end_ts))
    memory.conn.commit()

@bot.tree.command(name="birthday", description="Apni birthday set karein (Format: DD-MM)")
async def birthday_cmd(interaction: discord.Interaction, date_dd_mm: str):
    memory.update_member(interaction.guild.id, interaction.user.id, birthday=date_dd_mm.strip())
    await interaction.response.send_message(f"🎂 Done! Maine aapki birthday **{date_dd_mm}** note kar li hai.")

@bot.tree.command(name="mcstatus", description="Minecraft server ka live status dekhein")
async def mcstatus_cmd(interaction: discord.Interaction, server_ip: str = None):
    await interaction.response.defer()
    cfg = memory.get_settings(interaction.guild.id)
    ip = server_ip or cfg.get("mc_ip") or MC_SERVER_IP
    if not ip:
        await interaction.followup.send("Yaar pehle server IP batao ya `MC_SERVER_IP` variable set karo!")
        return
    async with aiohttp.ClientSession() as session:
        async with session.get(f"https://api.mcsrvstat.us/3/{ip}") as resp:
            data = await resp.json()
            if data.get("online"):
                players = data.get("players", {})
                await interaction.followup.send(f"🟢 **Minecraft Server Online** (`{ip}`)
👥 Players: **{players.get('online', 0)}/{players.get('max', 0)}** | Version: `{data.get('version', 'Unknown')}`")
            else:
                await interaction.followup.send(f"🔴 Minecraft server (`{ip}`) abhi offline lag raha hai.")

# ==============================================================================
# 🚀 START BOT
# ==============================================================================
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("❌ ERROR: FadeHost Environment Variables mein 'DISCORD_TOKEN' set nahi hai!")
    else:
        print(f"🚀 Starting JARVIS AI | Loaded {len(GEMINI_KEYS)} Gemini Keys from Environment...")
        bot.run(DISCORD_TOKEN)
