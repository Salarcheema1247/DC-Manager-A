"""
JARVIS AI - Discord Server Bot (bot.py)
Administrator + Moderator + Security Guard + Community Manager + Monitoring

Install:
    pip install -U "discord.py>=2.4" google-genai aiohttp

Run:
    python bot.py

v2 — Independent mode: har message khud monitor hota hai (local gali-filter + Gemini context judge), warning/timeout/delete
automatic; BAN & KICK sirf Owner ki DM approval se. Pehle /modcheck chalayein (permissions + role hierarchy check).
Bot ke liye zaroori: Timeout Members, Manage Messages, View Audit Log, Kick/Ban Members aur bot ka role members se UPAR.

Keys: neeche CONFIG me paste karein ya environment variables use karein:
    DISCORD_TOKEN, GEMINI_API_KEY_1, GEMINI_API_KEY_2, OWNER_ID
Discord Developer Portal me Privileged Intents (Server Members, Message Content,
Presence optional) ON karna zaroori hai.
"""
import os
import io
import re
import json
import time
import random
import asyncio
import logging
import datetime as dt
import unicodedata
from collections import defaultdict, deque, OrderedDict

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from google import genai
from google.genai import types

# =====================================================================
#  CONFIG
# =====================================================================
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "YAHAN_DISCORD_BOT_TOKEN")
GEMINI_API_KEY_1 = os.getenv("GEMINI_API_KEY_1", "YAHAN_GEMINI_KEY_1")
GEMINI_API_KEY_2 = os.getenv("GEMINI_API_KEY_2", "YAHAN_GEMINI_KEY_2")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))  # apna Discord user ID (0 = server owner)

DATA_FILE = "jarvis_data.json"
TZ = dt.timezone(dt.timedelta(hours=5))  # Pakistan time

# Security thresholds
RAID_JOINS = 8            # itne joins ...
RAID_WINDOW = 10          # ... itne seconds me = raid
RAID_LOCKDOWN_MIN = 10    # auto lockdown kitni der (minutes)
NUKE_WINDOW = 60
NUKE_LIMITS = {"channel_delete": 3, "role_delete": 3, "ban": 4, "kick": 4}
# AutoMod thresholds
SPAM_MSGS, SPAM_SECONDS = 6, 5
REPEAT_COUNT, REPEAT_SECONDS = 3, 20
MENTION_LIMIT = 5
# Warning escalation
WARN_TIMEOUT_AT, WARN_KICK_AT, WARN_BAN_AT = 3, 5, 7

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("jarvis")


# =====================================================================
#  STORAGE (simple JSON)
# =====================================================================
DEFAULTS = {
    "log_channel": None, "welcome_channel": None, "goodbye_channel": None,
    "autorole": None, "ai_channel": None, "announce_channel": None,
    "voice_hub": None, "ticket_category": None,
    "mc_ip": "", "mc_alert_channel": None, "mc_status_vc": None,
    "mc_last_online": None, "mc_vc_name": "",
    "automod": True, "monitoring": True, "maintenance": False,
    "lockdown": False, "lockdown_until": 0, "locked_channels": [],
    "badwords": [], "whitelist": [],
    "warnings": {}, "mc_links": {}, "birthdays": {}, "voice_stats": {},
    "last_active": {}, "temp_voice": [], "tickets": {}, "tempbans": {},
    "reminders": [], "giveaways": [], "counters": {}, "history": [],
    # --- moderation v2 ---
    "mod_enabled": True, "ai_mod": True, "ai_answer": True, "exempt_staff": True, "exempt_channels": [],
    "min_conf": 0.75, "timeout_ladder": [10, 30, 60, 360, 1440], "rules": "", "strikes": {}, "cases": [],
    "case_seq": 0, "proposals": {},
}


class Store:
    def __init__(self, path):
        self.path = path
        self.data = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                log.exception("Data file load nahi hui, naya banega")

    def g(self, guild_id):
        gid = str(guild_id)
        cfg = self.data.setdefault(gid, {})
        for k, v in DEFAULTS.items():
            if k not in cfg:
                cfg[k] = json.loads(json.dumps(v))
        return cfg

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


store = Store(DATA_FILE)


def today_key():
    return dt.datetime.now(TZ).strftime("%Y-%m-%d")


def bump(guild, key, n=1):
    cfg = store.g(guild.id)
    day = cfg["counters"].setdefault(today_key(), {})
    day[key] = day.get(key, 0) + n
    # purane counters saaf (30 din rakho)
    if len(cfg["counters"]) > 30:
        for k in sorted(cfg["counters"])[:-30]:
            cfg["counters"].pop(k, None)


# =====================================================================
#  GEMINI (2 keys, automatic failover + load sharing)
# =====================================================================
class Gemini:
    """2 keys: ek quota/error par band ho to doosri khud chal paati hai; kharab key kuch der ke liye skip hoti hai."""

    def __init__(self, keys):
        self.keys = [k for k in keys if k and not k.startswith("YAHAN")]
        self.clients = [genai.Client(api_key=k) for k in self.keys]
        self.down = [0.0] * len(self.clients)
        self.fails = [0] * len(self.clients)
        self.idx = 0

    def status(self):
        now = time.time()
        return ", ".join(f"key{i + 1}:{'cooldown' if self.down[i] > now else 'ok'}" for i in range(len(self.clients))) or "no keys"

    async def generate(self, prompt, system=None, json_mode=False, temperature=0.4):
        if not self.clients:
            raise RuntimeError("Gemini API key set nahi hai")
        n = len(self.clients)
        now = time.time()
        order = sorted(((self.idx + k) % n for k in range(n)), key=lambda i: self.down[i] > now)
        last = None
        for i in order:
            try:
                cfg = types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json" if json_mode else None,
                    temperature=temperature,
                )
                resp = await asyncio.wait_for(
                    self.clients[i].aio.models.generate_content(model=GEMINI_MODEL, contents=prompt, config=cfg), timeout=30)
                self.fails[i] = 0
                self.idx = (i + 1) % n  # load share
                return resp.text or ""
            except Exception as e:  # quota / network / key error
                last = e
                self.fails[i] += 1
                quota = any(x in str(e) for x in ("429", "RESOURCE_EXHAUSTED", "quota", "503"))
                self.down[i] = time.time() + (60 if quota else min(600, 30 * self.fails[i]))
                log.warning("Gemini key #%s fail (%s) — doosri key try ho rahi hai", i + 1, str(e)[:120])
        raise last


ai = Gemini([GEMINI_API_KEY_1, GEMINI_API_KEY_2])
chat_history = defaultdict(lambda: deque(maxlen=8))


def parse_json(raw):
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {"reply": raw[:1800], "action": None}


# =====================================================================
#  BOT CLASS
# =====================================================================
class ActionError(Exception):
    """User ko dikhane wali action error."""


class JarvisTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Ye command sirf server me chalta hai.", ephemeral=True)
            return False
        cfg = store.g(interaction.guild.id)
        if cfg["maintenance"] and not is_owner(interaction.user):
            await interaction.response.send_message("🛠️ Maintenance mode ON hai. Thori der baad try karein.", ephemeral=True)
            return False
        return True


class Jarvis(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.all(),
            tree_cls=JarvisTree,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
            help_command=None,
        )
        self.session = None

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()
        self.add_view(TicketPanel())
        self.add_view(TicketControls())
        self.add_dynamic_items(EscButton)
        await self.tree.sync()
        maintenance_loop.start()
        mc_loop.start()
        daily_loop.start()

    async def close(self):
        if self.session:
            await self.session.close()
        await super().close()


bot = Jarvis()


# =====================================================================
#  HELPERS
# =====================================================================
def is_owner(user):
    if user is None:
        return False
    if OWNER_ID and user.id == OWNER_ID:
        return True
    g = getattr(user, "guild", None)
    return bool(g and user.id == g.owner_id)


def is_staff(member):
    if not isinstance(member, discord.Member):
        return False
    p = member.guild_permissions
    return is_owner(member) or p.administrator or p.manage_messages or p.moderate_members


def is_trusted(guild, user_id):
    cfg = store.g(guild.id)
    return user_id in (bot.user.id, guild.owner_id, OWNER_ID) or user_id in cfg["whitelist"]


def to_int(v, default, lo=None, hi=None):
    try:
        n = int(float(v))
    except Exception:
        n = default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def _id(s):
    m = re.search(r"\d{15,20}", str(s or ""))
    return int(m.group(0)) if m else None


def resolve_member(guild, s):
    uid = _id(s)
    if uid:
        m = guild.get_member(uid)
        if m:
            return m
    name = str(s or "").strip().lstrip("@").lower()
    for m in guild.members:
        if name and name in (m.name.lower(), m.display_name.lower()):
            return m
    raise ActionError(f"Member nahi mila: {s}")


def resolve_role(guild, s):
    rid = _id(s)
    if rid and guild.get_role(rid):
        return guild.get_role(rid)
    name = str(s or "").strip().lstrip("@").lower()
    for r in guild.roles:
        if name and r.name.lower() == name:
            return r
    raise ActionError(f"Role nahi mila: {s}")


def resolve_channel(guild, s, default=None):
    if not s:
        if default:
            return default
        raise ActionError("Channel batayein.")
    cid = _id(s)
    if cid and guild.get_channel(cid):
        return guild.get_channel(cid)
    name = str(s).strip().lstrip("#").lower()
    for c in guild.channels:
        if c.name.lower() == name:
            return c
    raise ActionError(f"Channel nahi mila: {s}")


def check_hierarchy(guild, actor, target):
    if target.id == guild.owner_id:
        raise ActionError("Server owner par action nahi ho sakta.")
    if target.id == bot.user.id:
        raise ActionError("Main khud par action nahi le sakta.")
    if target.top_role >= guild.me.top_role:
        raise ActionError("Us member ka role mere role se upar/barabar hai (role hierarchy).")
    if actor is not None and not is_owner(actor) and target.top_role >= actor.top_role:
        raise ActionError("Aap apne se upar/barabar role wale par action nahi le sakte.")


async def get_owner_user(guild):
    uid = OWNER_ID or guild.owner_id
    try:
        return await bot.fetch_user(uid)
    except Exception:
        return None


async def send_log(guild, title, desc="", color=None, fields=None, key=None):
    cfg = store.g(guild.id)
    if key:
        bump(guild, key)
        cfg["history"].append({"t": int(time.time()), "k": title, "d": desc[:200]})
        del cfg["history"][:-300]
        store.save()
    ch = guild.get_channel(cfg["log_channel"]) if cfg["log_channel"] else None
    if not ch:
        return
    e = discord.Embed(title=title, description=desc[:4000], color=color or discord.Color.blurple(),
                      timestamp=discord.utils.utcnow())
    for n, v in (fields or []):
        e.add_field(name=n, value=str(v)[:1000], inline=True)
    try:
        await ch.send(embed=e)
    except discord.HTTPException:
        pass


async def notify_owner(guild, text):
    """Security alert Owner ko DM + log channel."""
    await send_log(guild, "🚨 Security Alert", text, discord.Color.red(), key="security")
    owner = await get_owner_user(guild)
    if owner:
        try:
            await owner.send(f"🚨 **[{guild.name}]** {text}"[:1900])
        except Exception:
            pass


async def audit_executor(guild, action, target_id=None, within=15):
    try:
        async for entry in guild.audit_logs(limit=6, action=action):
            if (discord.utils.utcnow() - entry.created_at).total_seconds() > within:
                continue
            if target_id is not None and getattr(entry.target, "id", None) != target_id:
                continue
            return entry.user
    except (discord.Forbidden, discord.HTTPException):
        pass
    return None


# =====================================================================
#  APPROVAL SYSTEM (critical actions se pehle Owner ki ijazat)
# =====================================================================
class ApprovalView(discord.ui.View):
    def __init__(self, guild, runner, approve_label="Approve"):
        super().__init__(timeout=600)
        self.allowed = {OWNER_ID, guild.owner_id}
        self.runner = runner
        self.guild = guild
        self.approve.label = approve_label

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in self.allowed:
            return await interaction.response.send_message("Sirf Owner approve kar sakta hai.", ephemeral=True)
        self.stop()
        await interaction.response.defer()
        try:
            result = await self.runner()
        except ActionError as e:
            result = f"❌ {e}"
        except Exception as e:
            log.exception("Approved action fail")
            await send_log(self.guild, "Action Failed", str(e), discord.Color.red(), key="failed")
            result = f"❌ Action fail: {e}"
        await interaction.message.edit(content=f"✅ Approved → {result}"[:1900], view=None)

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, emoji="✖️")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in self.allowed:
            return await interaction.response.send_message("Sirf Owner reject kar sakta hai.", ephemeral=True)
        self.stop()
        await interaction.response.edit_message(content="✖️ Reject kar diya gaya.", view=None)


async def request_approval(guild, requester, channel, description, runner, label="Approve"):
    view = ApprovalView(guild, runner, label)
    content = f"⚠️ **Approval chahiye:** {description}"
    if requester is not None and is_owner(requester) and channel:
        await channel.send(content, view=view)
        return "Owner confirmation button bhej diya — Approve dabayein."
    owner = await get_owner_user(guild)
    try:
        await owner.send(f"[{guild.name}] {content}"[:1900], view=view)
        return "Ye critical action hai — Owner ko approval request bhej di gayi."
    except Exception:
        cfg = store.g(guild.id)
        ch = guild.get_channel(cfg["log_channel"]) if cfg["log_channel"] else None
        if ch:
            await ch.send(content, view=view)
            return "Owner ka DM band hai — approval request log channel me bhej di."
    return "Owner ko request nahi bhej saka (DM band + log channel set nahi)."


# =====================================================================
#  CORE ACTIONS (slash commands aur AI dono yehi use karte hain)
# =====================================================================
async def core_kick(guild, actor, target, reason):
    check_hierarchy(guild, actor, target)
    await target.kick(reason=f"{actor or 'JARVIS'}: {reason}"[:400])
    await send_log(guild, "👢 Member Kick", f"{target} ({target.id})", discord.Color.orange(),
                   [("By", actor or "AutoMod"), ("Reason", reason)], key="kick")
    return f"👢 {target} ko kick kar diya. Reason: {reason}"


async def core_ban(guild, actor, target, reason, minutes=0, delete_days=0):
    if isinstance(target, discord.Member):
        check_hierarchy(guild, actor, target)
    await guild.ban(target, reason=f"{actor or 'JARVIS'}: {reason}"[:400], delete_message_seconds=delete_days * 86400)
    # verification
    ok = True
    try:
        await guild.fetch_ban(discord.Object(id=target.id))
    except discord.NotFound:
        ok = False
    if minutes:
        cfg = store.g(guild.id)
        cfg["tempbans"][str(target.id)] = int(time.time()) + minutes * 60
        store.save()
    await send_log(guild, "🔨 Member Ban", f"{target} ({target.id})", discord.Color.red(),
                   [("By", actor or "AutoMod"), ("Reason", reason), ("Duration", f"{minutes} min" if minutes else "Permanent")],
                   key="ban")
    return f"🔨 {target} ban {'(verified)' if ok else '(verification fail)'}. " + (f"{minutes} min baad unban hoga." if minutes else "")


async def core_unban(guild, actor, user_id):
    uid = _id(user_id)
    if not uid:
        raise ActionError("Valid user ID dein.")
    try:
        await guild.unban(discord.Object(id=uid), reason=f"{actor or 'JARVIS'}")
    except discord.NotFound:
        raise ActionError("Ye user banned nahi hai.")
    store.g(guild.id)["tempbans"].pop(str(uid), None)
    await send_log(guild, "♻️ Member Unban", f"<@{uid}>", discord.Color.green(), [("By", actor)], key="unban")
    return f"♻️ <@{uid}> unban ho gaya."


async def core_timeout(guild, actor, target, minutes, reason):
    check_hierarchy(guild, actor, target)
    minutes = to_int(minutes, 10, 1, 40320)
    await target.timeout(dt.timedelta(minutes=minutes), reason=f"{actor or 'JARVIS'}: {reason}"[:400])
    await send_log(guild, "🔇 Timeout", f"{target} ({target.id})", discord.Color.orange(),
                   [("By", actor or "AutoMod"), ("Minutes", minutes), ("Reason", reason)], key="timeout")
    return f"🔇 {target.mention} ko {minutes} minute timeout mila. Reason: {reason}"


async def core_untimeout(guild, actor, target):
    await target.timeout(None, reason=f"{actor or 'JARVIS'}")
    await send_log(guild, "🔊 Timeout Removed", str(target), discord.Color.green(), [("By", actor)], key="timeout")
    return f"🔊 {target.mention} ka timeout khatam."


async def core_warn(guild, actor, target, reason):
    check_hierarchy(guild, actor, target)
    cfg = store.g(guild.id)
    w = cfg["warnings"].setdefault(str(target.id), [])
    w.append({"reason": reason, "by": actor.id if actor else 0, "ts": int(time.time())})
    store.save()
    n = len(w)
    msg = f"⚠️ {target.mention} ko warning #{n}: {reason}"
    await send_log(guild, "⚠️ Warning", f"{target} ({target.id})", discord.Color.gold(),
                   [("By", actor or "AutoMod"), ("Total", n), ("Reason", reason)], key="warn")
    # Routine: 3 warnings par 1 ghanta timeout (automatic). Kick/Ban sirf Owner ki approval se.
    if n >= WARN_TIMEOUT_AT:
        res, why = await try_timeout(guild, target, 60, f"Auto: {n} warnings")
        if res == "ok":
            msg += f"\n🔇 {n} warnings → 1 ghanta timeout."
        elif res == "fail":
            msg += f"\n⚠️ Timeout nahi lag saka: {why}"
    if n >= WARN_KICK_AT:
        await propose_escalation(guild, target, f"{n} warnings")
        msg += "\n📨 Ban/Kick ke liye Owner se approval maangi gayi."
    return msg

async def core_purge(guild, actor, channel, amount, member=None):
    amount = to_int(amount, 10, 1, 500)
    check = (lambda m: m.author.id == member.id) if member else None
    deleted = await channel.purge(limit=amount, check=check)
    await send_log(guild, "🧹 Bulk Purge", f"{len(deleted)} messages {channel.mention} me", discord.Color.orange(),
                   [("By", actor)], key="purge")
    return f"🧹 {len(deleted)} messages delete kiye."


async def core_lock(guild, actor, channel, lock=True):
    ow = channel.overwrites_for(guild.default_role)
    ow.send_messages = False if lock else None
    if isinstance(channel, discord.TextChannel):
        ow.send_messages_in_threads = False if lock else None
    await channel.set_permissions(guild.default_role, overwrite=ow, reason=f"{actor or 'JARVIS'}")
    await send_log(guild, "🔒 Channel Locked" if lock else "🔓 Channel Unlocked", channel.mention,
                   discord.Color.orange(), [("By", actor)], key="channel")
    return f"{'🔒 Lock' if lock else '🔓 Unlock'}: {channel.mention}"


async def core_slowmode(guild, actor, channel, seconds):
    seconds = to_int(seconds, 0, 0, 21600)
    await channel.edit(slowmode_delay=seconds)
    await send_log(guild, "🐢 Slowmode", f"{channel.mention}: {seconds}s", fields=[("By", actor)], key="channel")
    return f"🐢 Slowmode {seconds}s ({channel.mention})." if seconds else f"🐇 Slowmode band ({channel.mention})."


async def core_announce(guild, actor, channel, text, title="📢 Announcement"):
    e = discord.Embed(title=title, description=text, color=discord.Color.blurple(),
                      timestamp=discord.utils.utcnow())
    e.set_footer(text=f"By {actor}" if actor else "JARVIS")
    m = await channel.send(embed=e)
    if isinstance(channel, discord.TextChannel) and channel.is_news():
        try:
            await m.publish()
        except discord.HTTPException:
            pass
    return f"📢 Announcement {channel.mention} me bhej di."


# ---------------- Lockdown ----------------
async def enable_lockdown(guild, reason, auto=False, minutes=RAID_LOCKDOWN_MIN):
    cfg = store.g(guild.id)
    if cfg["lockdown"]:
        return "Lockdown pehle se ON hai."
    locked = []
    for ch in guild.text_channels:
        ow = ch.overwrites_for(guild.default_role)
        if ow.send_messages is False:
            continue
        try:
            ow.send_messages = False
            await ch.set_permissions(guild.default_role, overwrite=ow, reason=f"Lockdown: {reason}")
            locked.append(ch.id)
        except discord.HTTPException:
            pass
    cfg["lockdown"] = True
    cfg["locked_channels"] = locked
    cfg["lockdown_until"] = int(time.time()) + minutes * 60 if auto else 0
    store.save()
    await notify_owner(guild, f"🔒 **Emergency Lockdown ON** — {reason}\n{len(locked)} channels lock hue."
                              + (f" {minutes} min baad auto-unlock." if auto else ""))
    return f"🔒 Lockdown ON ({len(locked)} channels)."


async def disable_lockdown(guild, by="Owner"):
    cfg = store.g(guild.id)
    n = 0
    for cid in cfg["locked_channels"]:
        ch = guild.get_channel(cid)
        if ch:
            try:
                ow = ch.overwrites_for(guild.default_role)
                ow.send_messages = None
                await ch.set_permissions(guild.default_role, overwrite=ow, reason=f"Unlock by {by}")
                n += 1
            except discord.HTTPException:
                pass
    cfg["lockdown"] = False
    cfg["locked_channels"] = []
    cfg["lockdown_until"] = 0
    store.save()
    await send_log(guild, "🔓 Lockdown OFF", f"{n} channels unlock — by {by}", discord.Color.green(), key="security")
    return f"🔓 Lockdown OFF ({n} channels unlock)."


# =====================================================================
#  AI CHAT + AI ACTIONS
# =====================================================================
AI_SYSTEM = """Tum JARVIS ho — Discord server ka AI Administrator + Moderator + Security Guard + Community Manager.
User jis zubaan me likhe (Roman Urdu / English) usi me jawab do. Jawab chhota, dostana aur clear ho.
Output HAMESHA sirf valid JSON: {"reply": "<text>", "action": null ya {"name": "<action>", "args": {...}}}
Action sirf tab do jab user saaf taur par server par koi kaam karwana chahe. Warna action null.
Ek message me sirf ek action. Agar baat unclear ho to action null rakho aur sawal poocho.
Available actions (args):
kick {user, reason} | ban {user, reason, minutes(optional temp-ban)} | unban {user} | timeout {user, minutes, reason}
untimeout {user} | warn {user, reason} | purge {amount} | lock_channel {channel optional} | unlock_channel {channel optional}
slowmode {seconds, channel optional} | create_channel {name, type: text|voice} | delete_channel {channel}
create_role {name} | delete_role {role} | add_role {user, role} | remove_role {user, role} | nickname {user, nick}
announce {text, channel optional} | create_thread {name} | lockdown {} | unlockdown {}
user/role/channel = mention, ID ya naam. Permissions ka check code khud karta hai.
Server owner ya admins ke khilaf kabhi action mat lo."""

ACTION_PERMS = {
    "kick": "kick_members", "ban": "ban_members", "unban": "ban_members",
    "timeout": "moderate_members", "untimeout": "moderate_members", "warn": "moderate_members",
    "purge": "manage_messages", "lock_channel": "manage_channels", "unlock_channel": "manage_channels",
    "slowmode": "manage_channels", "create_channel": "manage_channels", "delete_channel": "manage_channels",
    "create_role": "manage_roles", "delete_role": "manage_roles", "add_role": "manage_roles",
    "remove_role": "manage_roles", "nickname": "manage_nicknames", "announce": "manage_guild",
    "create_thread": "manage_threads", "lockdown": "administrator", "unlockdown": "administrator",
}
ALWAYS_APPROVE = {"delete_channel", "delete_role"}      # Owner approval zaroori
NONOWNER_APPROVE = {"create_role", "kick", "ban"}                      # Owner-approved policy


async def ai_run(guild, channel, actor, name, args):
    a = args if isinstance(args, dict) else {}
    reason = str(a.get("reason") or f"AI request by {actor}")[:200]
    if name == "kick":
        return await core_kick(guild, actor, resolve_member(guild, a.get("user")), reason)
    if name == "ban":
        uid = _id(a.get("user"))
        try:
            target = resolve_member(guild, a.get("user"))
        except ActionError:
            if not uid:
                raise
            target = discord.Object(id=uid)
        return await core_ban(guild, actor, target, reason, to_int(a.get("minutes"), 0, 0, 43200))
    if name == "unban":
        return await core_unban(guild, actor, a.get("user"))
    if name == "timeout":
        return await core_timeout(guild, actor, resolve_member(guild, a.get("user")), a.get("minutes", 10), reason)
    if name == "untimeout":
        return await core_untimeout(guild, actor, resolve_member(guild, a.get("user")))
    if name == "warn":
        return await core_warn(guild, actor, resolve_member(guild, a.get("user")), reason)
    if name == "purge":
        return await core_purge(guild, actor, channel, a.get("amount", 10))
    if name in ("lock_channel", "unlock_channel"):
        return await core_lock(guild, actor, resolve_channel(guild, a.get("channel"), channel), name == "lock_channel")
    if name == "slowmode":
        return await core_slowmode(guild, actor, resolve_channel(guild, a.get("channel"), channel), a.get("seconds", 0))
    if name == "create_channel":
        nm = str(a.get("name") or "").strip()[:90]
        if not nm:
            raise ActionError("Channel ka naam batayein.")
        if str(a.get("type", "text")).lower().startswith("v"):
            ch = await guild.create_voice_channel(nm, reason=str(actor))
        else:
            ch = await guild.create_text_channel(nm, reason=str(actor))
        await send_log(guild, "📁 Channel Created", ch.mention, fields=[("By", actor)], key="channel")
        return f"📁 Channel ban gaya: {ch.mention}"
    if name == "delete_channel":
        ch = resolve_channel(guild, a.get("channel"))
        nm = ch.name
        await ch.delete(reason=str(actor))
        await send_log(guild, "🗑️ Channel Deleted", f"#{nm}", discord.Color.red(), [("By", actor)], key="channel")
        return f"🗑️ #{nm} delete ho gaya."
    if name == "create_role":
        r = await guild.create_role(name=str(a.get("name") or "New Role")[:90], reason=str(actor))
        await send_log(guild, "🎭 Role Created", r.mention, fields=[("By", actor)], key="role")
        return f"🎭 Role ban gaya: {r.mention}"
    if name == "delete_role":
        r = resolve_role(guild, a.get("role"))
        if r >= guild.me.top_role:
            raise ActionError("Ye role mere role se upar hai.")
        nm = r.name
        await r.delete(reason=str(actor))
        await send_log(guild, "🗑️ Role Deleted", nm, discord.Color.red(), [("By", actor)], key="role")
        return f"🗑️ Role '{nm}' delete."
    if name in ("add_role", "remove_role"):
        m = resolve_member(guild, a.get("user"))
        r = resolve_role(guild, a.get("role"))
        if r >= guild.me.top_role or (not is_owner(actor) and r >= actor.top_role):
            raise ActionError("Role hierarchy ki wajah se ye role assign/remove nahi ho sakta.")
        if name == "add_role":
            await m.add_roles(r, reason=str(actor))
        else:
            await m.remove_roles(r, reason=str(actor))
        await send_log(guild, "🎭 Role Change", f"{m} ← {r.name} ({name})", fields=[("By", actor)], key="role")
        return f"🎭 {r.name} {'add' if name == 'add_role' else 'remove'} → {m.mention}"
    if name == "nickname":
        m = resolve_member(guild, a.get("user"))
        check_hierarchy(guild, actor, m)
        await m.edit(nick=(str(a.get("nick") or "")[:32] or None))
        return f"✏️ {m} ka nickname change."
    if name == "announce":
        ch = resolve_channel(guild, a.get("channel"), channel)
        return await core_announce(guild, actor, ch, str(a.get("text") or "")[:3500])
    if name == "create_thread":
        t = await channel.create_thread(name=str(a.get("name") or "Discussion")[:90],
                                        type=discord.ChannelType.public_thread)
        return f"🧵 Thread ban gaya: {t.mention}"
    if name == "lockdown":
        return await enable_lockdown(guild, f"Manual by {actor}")
    if name == "unlockdown":
        return await disable_lockdown(guild, str(actor))
    raise ActionError(f"'{name}' action supported nahi.")


async def safe_run(guild, name, runner):
    """Action chalao, fail ho to log karo."""
    try:
        return await runner()
    except ActionError as e:
        return f"❌ {e}"
    except discord.Forbidden:
        await send_log(guild, "Action Failed", f"`{name}`: permission/role hierarchy", discord.Color.red(), key="failed")
        return "❌ Mere paas is kaam ki permission nahi (bot role upar karein / permissions dein)."
    except Exception as e:
        log.exception("Action %s fail", name)
        await send_log(guild, "Action Failed", f"`{name}`: {e}", discord.Color.red(), key="failed")
        return f"❌ Action fail hua: {e}"


async def ai_execute(message, name, args):
    guild, actor, channel = message.guild, message.author, message.channel
    perm = ACTION_PERMS.get(name)
    if not perm:
        return f"❓ '{name}' action mujhe nahi aata."
    if not (is_owner(actor) or getattr(actor.guild_permissions, perm, False)):
        return "⛔ Aapke paas is action ki permission nahi hai."

    async def runner():
        return await ai_run(guild, channel, actor, name, args)

    if name in ALWAYS_APPROVE or (name in NONOWNER_APPROVE and not is_owner(actor)):
        desc = f"{actor.mention} ne `{name}` maanga: `{json.dumps(args, ensure_ascii=False)[:300]}`"

        async def approved():
            return await safe_run(guild, name, runner)

        return await request_approval(guild, actor, channel, desc, approved)
    return await safe_run(guild, name, runner)


ai_cooldown = {}


async def handle_ai(message):
    guild, author = message.guild, message.author
    text = re.sub(rf"<@!?{bot.user.id}>", "", message.content).strip()
    if not text:
        return
    now = time.time()
    if now - ai_cooldown.get(author.id, 0) < 3:
        return
    ai_cooldown[author.id] = now
    hist = "\n".join(chat_history[message.channel.id])
    prompt = (
        f"Server: {guild.name}\nChannel: #{message.channel.name} (id {message.channel.id})\n"
        f"Requester: {author.display_name} (id {author.id}) owner={is_owner(author)} staff={is_staff(author)}\n"
        f"Recent chat:\n{hist}\n\nMessage: {text}"
    )
    async with message.channel.typing():
        try:
            raw = await ai.generate(prompt, system=AI_SYSTEM, json_mode=True)
        except Exception as e:
            log.warning("AI fail: %s", e)
            return await message.reply("😵 AI abhi busy hai, thori der baad try karein.", mention_author=False)
    data = parse_json(raw)
    reply = str(data.get("reply") or "").strip()
    action = data.get("action")
    result = ""
    if isinstance(action, dict) and action.get("name"):
        result = await ai_execute(message, str(action["name"]), action.get("args") or {})
    out = "\n".join(x for x in (reply, result) if x)[:1900] or "👍"
    chat_history[message.channel.id].append(f"{author.display_name}: {text[:200]}")
    chat_history[message.channel.id].append(f"JARVIS: {reply[:200]}")
    await message.reply(out, mention_author=False)


# =====================================================================
#  INDEPENDENT MODERATION ENGINE  (v2)
#  - har message khud monitor hota hai (local lexicon + Gemini context)
#  - warn / delete / timeout automatic, ban & kick sirf Owner ki approval se
# =====================================================================
MOD_CATS = ("abuse", "harassment", "hate", "nsfw", "scam", "spam", "threat")
DEFAULT_LADDER = [10, 30, 60, 360, 1440]          # timeout minutes (repeat offenders ke liye barhta hai)
STRIKE_WINDOW = 7 * 86400                         # offences ka record kitne din tak ginti mein
BURST_SECONDS = 6                                 # ek burst = ek offence
AI_CALLS_PER_MIN = 25                             # Gemini quota protection (per server)
AI_BATCH_DELAY = 1.0
DEFAULT_RULES = (
    "1. Sab members ki izzat karein — gali, insult, harassment aur nafrat allowed nahi.\n"
    "2. NSFW / ghalat content allowed nahi.\n"
    "3. Spam, flooding, bar bar same message aur invite/advertising allowed nahi.\n"
    "4. Scam, phishing ya suspicious links share na karein.\n"
    "5. Staff ki baat maanein. Masla ho to ticket kholein ya report karein.\n"
    "6. Har channel ka topic follow karein."
)

# ---------------------------------------------------------------------
# PURE-START  (network/discord ke baghair test hone wala hissa)
# ---------------------------------------------------------------------
_ZW = {ord(c): None for c in "​‌‍‎‏⁠﻿­"}
_AR = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ه": "ہ", "ە": "ہ", "ة": "ہ", "ۃ": "ہ", "ۓ": "ے"})
_LEET = str.maketrans({
    "0": "o", "1": "i", "!": "i", "|": "i", "3": "e", "4": "a", "@": "a", "5": "s", "$": "s", "7": "t",
    "+": "t", "8": "b", "€": "e", "£": "l",
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i",  # cyrillic lookalikes
})


def _norm(t):
    t = unicodedata.normalize("NFKC", t or "").translate(_ZW).lower()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return t.translate(_AR).translate(_LEET)


def _collapse(s):
    return re.sub(r"(.)\1+", r"\1", s)


def _letters(t):
    return re.findall(r"[^\W\d_]+", t)


def _nw(w):
    return _collapse(_norm(w))


# Seedhi gali (Roman Urdu / Hindi / Urdu) — exact token (collapse ke baad)
_DIRECT = {_nw(w) for w in (
    "madarchod bhenchod behenchod bhosdike bhosdi bhosda bhosadi chutiya chutiye chutia chootiya chutya gandu gaandu "
    "gand gaand lund lauda lawda loda randi raand kutti kuttiya harami haramzada haramzadi haramzade haramkhor "
    "bsdk bkl bhadwa bhadwe "
    "مادرچود بہنچود چوتیا چوتیے گانڈو حرامزادہ حرامزادی حرامی رنڈی کنجر بھڑوا بھڑوے کتی کتیا"
).split()}
_DIRECT_PREFIX = tuple(_nw(w) for w in ("madarch", "maderch", "bhench", "behench", "bhosd", "chutiy", "chootiy", "haramz", "haramk"))
_GENERIC_PREFIX = tuple(_nw(w) for w in ("fuck", "bitch", "cunt", "whore", "slut", "asshole", "motherfuck"))
_GENERIC_EXACT = {"fck", "fuk", "fuq", "phuck", "fcuk", "fvck"}
_SLUR = {_nw(w) for w in ("nigger", "niggers", "nigga", "niggas", "faggot", "faggots", "retard", "retards")}
_MILD = {_nw(w) for w in (
    "idiot stupid moron loser bewakoof bewaqoof bevkoof ullu pagal pagla gadha gadhe kutta kutte suar kameena kamina "
    "kamine nalayak jahil tatti dumbass noob trash"
).split()}
_SQUASH = tuple(_nw(w) for w in ("madarchod", "bhenchod", "behenchod", "motherfucker", "bhosdike", "chutiya", "haramzada",
                                 "haramzadi", "haramkhor", "مادرچود", "بہنچود"))
_SKELETON = {"mdrchd", "bhnchd", "bhsdk"}           # vowels ke baghair roop (spelling variations ke liye)
_TARGET_RE = re.compile(r"(?<![a-z])(tu|tum|tera|teri|tere|tumhara|tumhari|tumhare|tujhe|tujh|you|your|youre|ur|u|abe|oye)(?![a-z])")
_THREAT_RE = re.compile(
    r"kill\s*(your\s*self|ur\s*self|yourself|urself)|(?<![a-z])kys(?![a-z])|"
    r"(maar|mar)\s+(dunga|dalunga|dal\s*dunga|doonga|denge)|jaan\s+se\s+maar|(i\s*will|ill|i\s*ll)\s+kill\s+you|"
    r"tujhe\s+(maar|qatal)|qatal\s+kar")


def lex_scan(text):
    """Text me gali ke hits dhoondta hai. Spaces/symbols/leet/repeated letters/Roman Urdu variants handle karta hai."""
    t = _norm(text).replace("*", "")                         # f*ck -> fck
    raw = _letters(t)
    toks = [_collapse(x) for x in raw]
    run, extra = [], []
    for x in toks + [""]:                                  # "f u c k" / "m.a.d.a.r.c.h.o.d" jaise tricks
        if len(x) == 1:
            run.append(x)
        else:
            if len(run) >= 3:
                extra.append("".join(run))
            run = []
    toks = toks + [_collapse(e) for e in extra]
    hits = {"direct": [], "generic": [], "slur": [], "mild": [], "threat": False}
    for x in toks:
        if x in _SLUR:
            hits["slur"].append(x)
        elif x in _DIRECT or x.startswith(_DIRECT_PREFIX):
            hits["direct"].append(x)
        elif x.startswith(_GENERIC_PREFIX) or x in _GENERIC_EXACT:
            hits["generic"].append(x)
        elif len(x) >= 6 and re.sub(r"[aeiou]", "", x) in _SKELETON:
            hits["direct"].append(x)
        elif x in _MILD:
            hits["mild"].append(x)
    if not (hits["direct"] or hits["generic"] or hits["slur"]):
        squashed = _collapse("".join(raw))                 # "madar chod" jaise spaced words
        for w in _SQUASH:
            if w in squashed:
                hits["direct"].append(w)
                break
    if _THREAT_RE.search(t):
        hits["threat"] = True
    return hits


def clean_for_scan(text):
    """Code blocks aur > quotes hata do (quoted text par punish nahi)."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"`[^`]*`", " ", text)
    return "\n".join(l for l in text.split("\n") if not l.lstrip().startswith(">"))


def text_verdict(text, targeted=False):
    """Sirf text ki bunyaad par verdict (ya None). sev: 1 minor, 2 clear, 3 severe."""
    h = lex_scan(clean_for_scan(text))
    if h["slur"]:
        return {"cat": "hate", "sev": 3, "conf": 0.9, "reason": "Nafrat angez/slur language", "source": "local", "hits": h["slur"]}
    if h["threat"]:
        return {"cat": "threat", "sev": 2, "conf": 0.8, "reason": "Dhamki ya self-harm bhadkane wali baat", "source": "local", "hits": ["threat"]}
    if h["direct"]:
        return {"cat": "abuse", "sev": 2, "conf": 0.9, "reason": "Gali / abusive language", "source": "local", "hits": h["direct"]}
    if h["generic"]:
        return {"cat": "abuse", "sev": 2 if targeted else 1, "conf": 0.85 if targeted else 0.8,
                "reason": "Insult / abusive language" if targeted else "Bad language", "source": "local", "hits": h["generic"]}
    if h["mild"]:   # sirf AI ke review ke liye hint — akele par action nahi
        return {"cat": "abuse", "sev": 1, "conf": 0.5, "reason": "Mild insult word (AI review)", "source": "local", "hits": h["mild"], "mild_only": True}
    return None


def is_targeted_text(text, has_mention=False, has_reply=False):
    return bool(has_mention or has_reply or _TARGET_RE.search(_norm(clean_for_scan(text))))


def decide(strikes, v, ladder, now):
    """Punishment ladder. strikes = pichle 7 din ke offences. Pure function (test-able)."""
    sev = int(v["sev"])
    day = [s for s in strikes if now - s["t"] < 86400]
    timeouts7 = sum(1 for s in strikes if s.get("action") == "timeout")
    if sev <= 1 and not day:
        action, minutes = "warn", 0                                  # minor + pehli dafa = warning
    else:
        minutes = ladder[min(timeouts7, len(ladder) - 1)]            # repeat par muddat barhti hai
        if sev >= 3:
            minutes = max(minutes, 60)
        action = "timeout"
    offences = len(strikes) + 1
    severe = sum(1 for s in strikes if s.get("sev", 1) >= 3) + (1 if sev >= 3 else 0)
    timeouts_after = timeouts7 + (1 if action == "timeout" else 0)
    escalate = offences >= 6 or timeouts_after >= 4 or severe >= 2   # ban/kick ki sirf SIFARISH (Owner approval)
    return {"action": action, "minutes": minutes, "escalate": escalate, "offences": offences}
# PURE-END


# ---------------------------------------------------------------------
# Links / invites / spam (deterministic checks)
# ---------------------------------------------------------------------
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>]+", re.I)
INVITE_RE = re.compile(r"(?:discord\.gg|discord(?:app)?\.com/invite|dsc\.gg)/[\w-]+", re.I)
SHORTENERS = ("bit.ly", "tinyurl.com", "grabify.link", "iplogger.org", "cutt.ly", "is.gd", "shorturl.at", "rb.gy")
SAFE_DOMAINS = ("discord.com", "discordapp.com", "discord.gg", "discord.gift", "discordapp.net", "youtube.com",
                "youtu.be", "google.com", "github.com", "tenor.com", "giphy.com", "imgur.com", "twitter.com",
                "x.com", "reddit.com", "wikipedia.org", "spotify.com", "twitch.tv")
PHISH_WORDS = ("nitro", "free-", "airdrop", "steamcommunlty", "steamcomminuty", "discorcl", "dlscord",
               "discrod", "gift-", "claim", "giveaway")
SCAM_PHRASES = ("free nitro", "claim your gift", "claim your nitro", "steam gift", "airdrop", "you have been selected",
                "you won", "click to claim")

msg_times = defaultdict(lambda: deque(maxlen=30))
last_msgs = defaultdict(lambda: deque(maxlen=6))
chan_buf = defaultdict(lambda: deque(maxlen=8))       # channel context (AI ke liye)


def domain_of(url):
    d = re.sub(r"^https?://", "", url, flags=re.I).split("/")[0].split("?")[0].lower()
    return d[4:] if d.startswith("www.") else d


def is_safe_domain(d):
    return any(d == s or d.endswith("." + s) for s in SAFE_DOMAINS)


def local_message_check(message, cfg):
    """Local verdict (deterministic ya lexicon). {'det': True} = AI ke baghair seedha action."""
    content = message.content or ""
    low = content.lower()
    key = (message.guild.id, message.author.id)
    now = time.time()

    # counters hamesha update hon
    dq = msg_times[key]
    dq.append(now)
    flood = len([t for t in dq if now - t <= SPAM_SECONDS]) >= SPAM_MSGS
    lm = last_msgs[key]
    lm.append((now, low.strip()))
    repeated = bool(low.strip()) and len([1 for t, c in lm if c == low.strip() and now - t <= REPEAT_SECONDS]) >= REPEAT_COUNT

    urls = URL_RE.findall(content)
    for u in urls:
        d = domain_of(u)
        if any(d == s or d.endswith("." + s) for s in SHORTENERS):
            return {"cat": "scam", "sev": 3, "conf": 0.9, "reason": "Suspicious link (shortener/IP-logger)", "source": "local", "det": True}
        if not is_safe_domain(d) and any(w in d for w in PHISH_WORDS):
            return {"cat": "scam", "sev": 3, "conf": 0.95, "reason": "Phishing link", "source": "local", "det": True}
    if urls and any(p in low for p in SCAM_PHRASES) and any(not is_safe_domain(domain_of(u)) for u in urls):
        return {"cat": "scam", "sev": 3, "conf": 0.95, "reason": "Fake giveaway / scam message", "source": "local", "det": True}
    if flood:
        msg_times[key].clear()
        return {"cat": "spam", "sev": 2, "conf": 0.95, "reason": "Spam / flooding", "source": "local", "det": True, "purge": True}
    if len(message.mentions) + len(message.role_mentions) >= MENTION_LIMIT:
        return {"cat": "spam", "sev": 2, "conf": 0.95, "reason": "Mention spam", "source": "local", "det": True}
    if INVITE_RE.search(content):
        return {"cat": "spam", "sev": 1, "conf": 0.9, "reason": "Invite link allowed nahi", "source": "local", "det": True}
    for w in cfg["badwords"]:
        if w and re.search(rf"(?<!\w){re.escape(w.lower())}(?!\w)", low):
            return {"cat": "abuse", "sev": 2, "conf": 0.9, "reason": "Custom badword", "source": "local", "det": True}
    targeted = is_targeted_text(content, bool(message.mentions), message.reference is not None)
    v = text_verdict(content, targeted)
    if v:
        v["targeted"] = targeted
        return v
    if repeated:
        lm.clear()
        return {"cat": "spam", "sev": 1, "conf": 0.9, "reason": "Same message bar bar", "source": "local", "det": True}
    return None


# ---------------------------------------------------------------------
# State + helpers
# ---------------------------------------------------------------------
processed_msgs = OrderedDict()
user_locks = {}
last_action = {}
cfg_problem_at = {}
empty_content_hits = defaultdict(int)


def seen_before(mid):
    if mid in processed_msgs:
        return True
    processed_msgs[mid] = 1
    if len(processed_msgs) > 8000:
        processed_msgs.popitem(last=False)
    return False


async def config_problem(guild, key, text):
    """Permission/hierarchy masle — pehle silently ignore hote the, ab Owner + log channel ko batate hain (6 ghantay mein ek dafa)."""
    k = (guild.id, key)
    if time.time() - cfg_problem_at.get(k, 0) < 6 * 3600:
        return
    cfg_problem_at[k] = time.time()
    log.error("[MOD-CONFIG] %s: %s", guild.name, text)
    await notify_owner(guild, f"🛠️ **Moderation setup masla:** {text}")


async def safe_delete(message, why="moderation"):
    try:
        await message.delete()
        return True
    except discord.NotFound:
        return True
    except discord.Forbidden:
        await config_problem(message.guild, "del_perm", f"#{message.channel.name} me message delete nahi kar saka — bot ko **Manage Messages** permission dein.")
    except discord.HTTPException as e:
        log.warning("[MOD] delete fail (%s): %s", why, e)
    return False


async def try_timeout(guild, member, minutes, reason):
    me = guild.me
    if not isinstance(member, discord.Member):
        return "fail", "Member server me nahi mila."
    if not me.guild_permissions.moderate_members:
        return "fail", "Bot ke paas **Timeout Members** permission nahi."
    if member.id == guild.owner_id:
        return "fail", "Server owner ko timeout nahi kiya ja sakta."
    if member.guild_permissions.administrator:
        return "fail", f"{member} ke paas **Administrator** permission hai — Discord admins ko timeout karne nahi deta."
    if member.top_role >= me.top_role:
        return "fail", f"{member} ka top role bot ke role se upar/barabar hai — Server Settings → Roles me **bot ka role upar** karein."
    if member.is_timed_out():
        return "already", ""
    try:
        await member.timeout(dt.timedelta(minutes=minutes), reason=reason[:400])
        return "ok", ""
    except discord.Forbidden:
        return "fail", "Discord ne Forbidden diya (permission/hierarchy)."
    except discord.HTTPException as e:
        return "fail", f"Discord error: {e}"


def next_case_id(cfg):
    cfg["case_seq"] = cfg.get("case_seq", 0) + 1
    return cfg["case_seq"]


def add_case(cfg, **kw):
    kw.setdefault("t", int(time.time()))
    kw["id"] = next_case_id(cfg)
    cfg["cases"].append(kw)
    del cfg["cases"][:-3000]
    return kw["id"]


# ---------------------------------------------------------------------
# Apply a verdict (dedupe + ladder + log)
# ---------------------------------------------------------------------
async def apply_verdict(message, v):
    guild, member = message.guild, message.author
    cfg = store.g(guild.id)
    if v["conf"] < cfg["min_conf"]:
        log.info("[MOD] ignore low-confidence %.2f cat=%s user=%s msg=%s", v["conf"], v["cat"], member.id, message.id)
        return False
    if not isinstance(member, discord.Member):
        return False
    key = (guild.id, member.id)
    lock = user_locks.setdefault(key, asyncio.Lock())
    async with lock:
        now = time.time()
        if now - last_action.get(key, 0) < BURST_SECONDS:         # duplicate/burst: sirf delete
            await safe_delete(message, "burst")
            log.info("[MOD] burst coalesced user=%s msg=%s (naya offence count nahi hua)", member.id, message.id)
            return True
        strikes = [s for s in cfg["strikes"].get(str(member.id), []) if now - s["t"] < STRIKE_WINDOW]
        ladder = cfg.get("timeout_ladder") or DEFAULT_LADDER
        d = decide(strikes, v, ladder, now)
        reason = f"[AutoMod/{v['cat']}] {v['reason']}"
        deleted = await safe_delete(message)
        if v.get("purge"):
            try:
                msgs = [m async for m in message.channel.history(limit=30, after=discord.utils.utcnow() - dt.timedelta(seconds=30))
                        if m.author.id == member.id]
                if len(msgs) > 1:
                    await message.channel.delete_messages(msgs)
            except discord.HTTPException as e:
                log.warning("[MOD] purge fail: %s", e)

        status, detail = "warn", ""
        if d["action"] == "timeout":
            res, msg = await try_timeout(guild, member, d["minutes"], reason)
            if res == "ok":
                status = "timeout"
            elif res == "already":
                status, detail = "already-timed-out", "member pehle se timeout par hai"
            else:
                status, detail = "warn", f"timeout nahi lag saka: {msg}"
                await config_problem(guild, f"to_{member.id}", f"{member} ko timeout nahi lag saka. {msg}")
        last_action[key] = now
        entry = {"t": now, "cat": v["cat"], "sev": v["sev"], "action": status, "reason": v["reason"]}
        strikes.append(entry)
        cfg["strikes"][str(member.id)] = strikes
        cfg["warnings"].setdefault(str(member.id), []).append({"reason": reason, "by": 0, "ts": int(now)})
        cid = add_case(cfg, user=member.id, tag=str(member), cat=v["cat"], sev=v["sev"], conf=round(v["conf"], 2),
                       action=status, minutes=d["minutes"] if status == "timeout" else 0, reason=v["reason"],
                       channel=message.channel.id, msg=message.id, source=v.get("source", "?"),
                       content=(message.content or "")[:300], deleted=deleted)
        bump(guild, "automod")
        bump(guild, "timeout" if status == "timeout" else "warn")
        store.save()

        label = f"{d['minutes']} min timeout" if status == "timeout" else "warning"
        icon = "🔇" if status == "timeout" else "⚠️"
        log.info("[MOD] case#%s guild=%s user=%s cat=%s sev=%s conf=%.2f src=%s offences=%s -> %s %s",
                 cid, guild.id, member.id, v["cat"], v["sev"], v["conf"], v.get("source"), d["offences"], status, detail)
        try:
            await message.channel.send(
                f"{icon} {member.mention} — {v['reason']}. → **{label}** (offence #{d['offences']})",
                delete_after=12, allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException as e:
            log.warning("[MOD] notice fail: %s", e)
        try:
            await member.send(f"{icon} **{guild.name}**: aapka message hata diya gaya — {v['reason']}.\nAction: **{label}**. "
                              f"Rules ke liye server me `/rules` dekhein.")
        except (discord.Forbidden, discord.HTTPException):
            pass
        await send_log(guild, f"🧠 Auto Moderation — Case #{cid}",
                       f"{member.mention} (`{member.id}`) → **{label}**" + (f"\n⚠️ {detail}" if detail else ""),
                       discord.Color.red() if status == "timeout" else discord.Color.gold(),
                       [("Category", f"{v['cat']} (sev {v['sev']})"), ("Confidence", f"{v['conf']:.0%} · {v.get('source')}"),
                        ("Offence", f"#{d['offences']} (7 din)"), ("Channel", message.channel.mention),
                        ("Deleted", "yes" if deleted else "no"), ("Message", (message.content or "-")[:400])], key="automod")
        if d["escalate"]:
            try:
                await propose_escalation(guild, member, f"{d['offences']} offences / repeated timeouts (7 din)")
            except Exception:
                log.exception("[MOD] escalation proposal fail user=%s", member.id)
        return True


# ---------------------------------------------------------------------
# Ban / Kick: sirf SIFARISH — Owner ki approval ke baghair kuch nahi hota
# ---------------------------------------------------------------------
class EscButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"jv:esc:(?P<gid>\d+):(?P<uid>\d+):(?P<act>ban|kick|dismiss)"):
    LABELS = {"ban": ("Ban karo", discord.ButtonStyle.danger), "kick": ("Kick karo", discord.ButtonStyle.primary),
              "dismiss": ("Rehne do", discord.ButtonStyle.secondary)}

    def __init__(self, gid, uid, act):
        label, style = self.LABELS[act]
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"jv:esc:{gid}:{uid}:{act}"))
        self.gid, self.uid, self.act = int(gid), int(uid), act

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["gid"], match["uid"], match["act"])

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.client.get_guild(self.gid)
        if guild is None:
            return await interaction.response.send_message("Server nahi mila.", ephemeral=True)
        if interaction.user.id not in {OWNER_ID, guild.owner_id}:
            return await interaction.response.send_message("⛔ Sirf Owner is request ko approve kar sakta hai.", ephemeral=True)
        await interaction.response.defer()
        cfg = store.g(guild.id)
        p = cfg["proposals"].get(str(self.uid), {})
        if p.get("status") == "done":
            return await interaction.followup.send("Ye request pehle hi handle ho chuki hai.", ephemeral=True)
        why = p.get("why", "repeated violations")
        try:
            if self.act == "dismiss":
                result = "✖️ Dismiss — koi ban/kick nahi hua."
            elif self.act == "ban":
                member = guild.get_member(self.uid)
                result = await core_ban(guild, None, member or discord.Object(id=self.uid), f"Owner approved: {why}")
            else:
                member = guild.get_member(self.uid)
                if member is None:
                    raise ActionError("Member server me nahi hai.")
                result = await core_kick(guild, None, member, f"Owner approved: {why}")
        except ActionError as e:
            result = f"❌ {e}"
        except discord.HTTPException as e:
            result = f"❌ Discord error: {e}"
        p["status"] = "done"
        cfg["proposals"][str(self.uid)] = p
        add_case(cfg, user=self.uid, tag=str(self.uid), cat="owner", sev=0, conf=1, action=f"owner-{self.act}", minutes=0,
                 reason=why, channel=0, msg=0, source="owner", content="")
        store.save()
        emb = interaction.message.embeds[0] if interaction.message.embeds else None
        if emb:
            e = discord.Embed.from_dict(emb.to_dict())
            e.add_field(name=f"Natija ({interaction.user})", value=result[:1000], inline=False)
            await interaction.message.edit(embed=e, view=None)
        else:
            await interaction.message.edit(content=result, view=None)
        log.info("[MOD] owner decision user=%s act=%s -> %s", self.uid, self.act, result)


async def propose_escalation(guild, member, why):
    cfg = store.g(guild.id)
    uid = member.id
    p = cfg["proposals"].get(str(uid))
    if p and p.get("status") == "pending" and time.time() - p["t"] < 86400:
        return
    cfg["proposals"][str(uid)] = {"t": time.time(), "status": "pending", "why": why}
    store.save()
    cases = [c for c in cfg["cases"] if c["user"] == uid][-6:]
    lines = [f"<t:{c['t']}:R> `{c['cat']}` sev{c['sev']} → {c['action']}: {c['reason'][:60]} — “{c['content'][:80]}”" for c in cases]
    e = discord.Embed(title=f"🚨 Ban/Kick sifarish: {member}", color=discord.Color.red(),
                      description=f"**Wajah:** {why}\nBot ne khud sirf warning/timeout kiye hain. **Ban/Kick aapki ijazat ke baghair nahi hoga.**",
                      timestamp=discord.utils.utcnow())
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="Member", value=f"{member.mention}\n`{member.id}`", inline=True)
    e.add_field(name="Account / Joined", value=f"<t:{int(member.created_at.timestamp())}:R>\n"
                                               f"{('<t:%d:R>' % int(member.joined_at.timestamp())) if member.joined_at else '?'}", inline=True)
    e.add_field(name="Offences (7 din)", value=str(len(cfg['strikes'].get(str(uid), []))), inline=True)
    e.add_field(name="Evidence (aakhri cases)", value="\n".join(lines)[:1000] or "-", inline=False)
    e.set_footer(text=guild.name)
    view = discord.ui.View(timeout=None)
    for act in ("ban", "kick", "dismiss"):
        view.add_item(EscButton(guild.id, uid, act))
    sent = False
    owner = await get_owner_user(guild)
    if owner:
        try:
            await owner.send(embed=e, view=view)
            sent = True
        except (discord.Forbidden, discord.HTTPException):
            pass
    if not sent:
        ch = guild.get_channel(cfg["log_channel"]) if cfg["log_channel"] else None
        if ch:
            await ch.send(content="⚠️ Owner ko DM nahi ja saka (DMs band?). Sirf Owner button dabaye:", embed=e, view=view)
    log.info("[MOD] escalation proposed user=%s dm=%s why=%s", uid, sent, why)
    await send_log(guild, "🚨 Ban/Kick sifarish bheji gayi", f"{member.mention}: {why}", discord.Color.red(), key="security")


# ---------------------------------------------------------------------
# AI judge (context-aware) + question answering
# ---------------------------------------------------------------------
ai_queue = defaultdict(list)
ai_timer = {}
ai_budget = {}
answer_cd = {}


def ai_allow(gid):
    now = time.time()
    t, n = ai_budget.get(gid, (now, 0))
    if now - t > 60:
        t, n = now, 0
    if n >= AI_CALLS_PER_MIN:
        ai_budget[gid] = (t, n)
        return False
    ai_budget[gid] = (t, n + 1)
    return True


def judge_system(guild, cfg):
    return f"""Tum JARVIS ho — "{guild.name}" Discord server ke independent AI Moderator + Helper. Messages English / Urdu / Roman Urdu / mixed hote hain.

SERVER RULES:
{cfg.get('rules') or DEFAULT_RULES}

KAAM 1 — Moderation (context samajh kar, keywords nahi):
Categories: abuse (gali/insult), harassment (kisi ko targeted tang/bully karna), hate (nasal/mazhabi/jinsi nafrat), nsfw, scam (phishing/fake giveaway), spam, threat (dhamki ya self-harm bhadkana).
severity: 1 = minor (untargeted bad language), 2 = clear (kisi par seedhi gali/insult/harassment, explicit content), 3 = severe (dhamki, nafrat, scam).
Bypass tricks (spaces, symbols, leet, Roman Urdu spelling variants, Urdu script) pehchano.
FALSE POSITIVE se bacho — violation=false do agar: dost aapas mein halka mazaq jahan koi hurt nahi; kisi ki baat quote/report karna; lafz ka innocent istemal ("haram" = forbidden, "mc" = Minecraft, "ganda" = dirty); khud ko kuch kehna; gaming terms ("kill", "destroy", "noob" bina insult ke); sawal/discussion jisme gali sirf zikr ho. Guess par KABHI violation mat banao — evidence message me mojood ho. confidence 0-1 honestly do. local_hint sirf shak hai, tum faisla karo.

KAAM 2 — Madad: agar member server ke baare mein sawal poochhe (rules, ticket, kaise join, admin kaun, events, Minecraft server) ya "jarvis" ko address kare to "answer" me chhota dostana jawab do (1-3 lines, usi zubaan mein jisme sawal hai). Dosron ki aapas ki baat me dakhal na do. Violation par answer null.
KAAM 3 — intent: "complaint" agar member shikayat/masla/report ka zikr kare (ticket suggest hoga), "question" agar sawal, warna "none".

Output sirf JSON: {{"results":[{{"i":0,"violation":false,"cat":"none","severity":0,"confidence":0.0,"reason":"","answer":null,"intent":"none"}}]}}
Sirf un items ko list karo jahan violation ya answer ya intent != none ho. Baqi chhor do."""


def submit_ai(message, hint, addressed):
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    gid = message.guild.id
    ai_queue[gid].append((message, hint, addressed, fut))
    if gid not in ai_timer:
        ai_timer[gid] = loop.call_later(AI_BATCH_DELAY, lambda: loop.create_task(flush_ai(gid)))
    return fut


async def flush_ai(gid):
    ai_timer.pop(gid, None)
    items = ai_queue.pop(gid, [])
    if not items:
        return
    items, rest = items[:15], items[15:]
    if rest:
        ai_queue[gid].extend(rest)
        loop = asyncio.get_running_loop()
        ai_timer[gid] = loop.call_later(AI_BATCH_DELAY, lambda: loop.create_task(flush_ai(gid)))
    guild = bot.get_guild(gid)
    cfg = store.g(gid)
    results = None
    if guild and ai.clients and ai_allow(gid):
        payload = []
        for i, (m, hint, addressed, _f) in enumerate(items):
            ctx_lines = list(chan_buf[m.channel.id])[-5:-1]
            payload.append({
                "i": i, "author": m.author.display_name, "channel": m.channel.name,
                "prior_offences_7d": len(cfg["strikes"].get(str(m.author.id), [])),
                "addressed_to_bot": addressed, "replying": m.reference is not None,
                "mentions": [u.display_name for u in m.mentions][:5],
                "context_before": ctx_lines, "text": (m.content or "")[:400],
                "local_hint": (hint or {}).get("reason"),
            })
        try:
            raw = await ai.generate(json.dumps(payload, ensure_ascii=False), system=judge_system(guild, cfg), json_mode=True)
            data = parse_json(raw)
            results = {int(r["i"]): r for r in (data.get("results") or []) if isinstance(r, dict) and "i" in r}
        except Exception as e:
            log.warning("[MOD] AI judge fail (%s) — local verdict istemal hoga", e)
            results = None
    for i, (m, hint, addressed, fut) in enumerate(items):
        try:
            acted = await finalize(m, hint, None if results is None else results.get(i, {}), addressed, cfg)
        except Exception:
            log.exception("[MOD] finalize error msg=%s", m.id)
            acted = False
        if not fut.done():
            fut.set_result(acted)


async def finalize(message, hint, ai_res, addressed, cfg):
    """Local hint + AI faisla milakar final decision."""
    v = None
    ai_ok = ai_res is not None
    if not ai_ok:
        if hint and not hint.get("mild_only"):
            v = dict(hint)
            v["source"] = "local (AI unavailable)"
    else:
        conf = float(ai_res.get("confidence") or 0)
        if ai_res.get("violation") and ai_res.get("cat") in MOD_CATS:
            sev = max(1, min(3, int(ai_res.get("severity") or 2)))
            if hint and hint.get("cat") == ai_res["cat"] and not hint.get("mild_only"):
                sev = max(sev, hint["sev"])
            v = {"cat": ai_res["cat"], "sev": sev, "conf": conf, "reason": (ai_res.get("reason") or ai_res["cat"])[:140],
                 "source": "AI" + ("+local" if hint and not hint.get("mild_only") else "")}
        elif hint and not hint.get("mild_only"):
            if hint["sev"] >= 3 or conf < 0.8:                  # AI ne confidently veto nahi kiya
                v = dict(hint)
                v["source"] = "local (AI unsure)"
            else:
                log.info("[MOD] AI veto: local hit '%s' ko harmless maana (conf %.2f) user=%s msg=%s — %s",
                         hint["reason"], conf, message.author.id, message.id, ai_res.get("reason"))
    acted = False
    if v:
        acted = await apply_verdict(message, v)
    if ai_ok and not acted and not addressed:
        await maybe_answer(message, ai_res, cfg)
    return acted


async def maybe_answer(message, res, cfg):
    ans = (res.get("answer") or "").strip()
    intent = res.get("intent") or "none"
    if not ans or not cfg["ai_answer"]:
        return
    now = time.time()
    if now - answer_cd.get(message.channel.id, 0) < 15 or now - answer_cd.get(("u", message.author.id), 0) < 30:
        return
    answer_cd[message.channel.id] = answer_cd[("u", message.author.id)] = now
    view = TicketPanel() if intent == "complaint" else None
    try:
        await message.reply(ans[:1800], view=view, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as e:
        log.warning("[HELP] reply fail: %s", e)
    if intent == "complaint":
        await send_log(message.guild, "📣 Complaint detect hui", f"{message.author.mention} in {message.channel.mention}:\n{message.content[:500]}",
                       discord.Color.orange(), key="report")
    log.info("[HELP] answered user=%s intent=%s", message.author.id, intent)


def exempt_reason(message, cfg):
    m, g = message.author, message.guild
    if is_trusted(g, m.id):
        return "trusted/owner/whitelist"
    if message.channel.id in cfg["exempt_channels"]:
        return "exempt channel"
    if cfg["exempt_staff"] and is_staff(m):
        return "staff (Manage Messages / Timeout / Admin)"
    return None


async def moderation_entry(message, addressed=False):
    """Har message yahan se guzarta hai. True = violation par action hua."""
    cfg = store.g(message.guild.id)
    if not cfg["mod_enabled"] or not cfg["automod"] or not message.content:
        return False
    if seen_before((message.id, hash(message.content))):
        return False
    why = exempt_reason(message, cfg)
    if why:
        # silent failure ka sabab: exemption ki wajah se gali ignore hoti thi
        if text_verdict(message.content, True):
            log.info("[MOD] gali mili lekin user=%s exempt hai (%s) — action nahi", message.author.id, why)
        return False
    hint = local_message_check(message, cfg)
    if hint and hint.get("det"):
        return await apply_verdict(message, hint)
    text = message.content
    use_ai = cfg["ai_mod"] and bool(ai.clients) and len(text) >= 3 and re.search(r"[^\W\d_]", text) \
        and not re.fullmatch(r"\s*(?:https?://\S+\s*)+", text)
    if use_ai:
        fut = submit_ai(message, hint, addressed)
        return await fut if addressed else False
    if hint and not hint.get("mild_only"):
        return await apply_verdict(message, hint)
    return False


# =====================================================================
#  EVENTS
# =====================================================================
join_log = defaultdict(lambda: deque(maxlen=60))
nuke_events = defaultdict(lambda: deque(maxlen=30))
voice_join = {}


@bot.event
async def on_ready():
    log.info("JARVIS online: %s (%s servers) | Gemini keys: %s", bot.user, len(bot.guilds), len(ai.clients))
    ensure_loops()
    for g in bot.guilds:
        me = g.me
        if not (me.guild_permissions.moderate_members and me.guild_permissions.manage_messages):
            log.error("[%s] Bot ke paas Timeout Members / Manage Messages permission nahi — moderation adhoori rahegi (/modcheck dekhein)", g.name)
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name="Server Security 🛡️"))


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None:
        return
    guild = message.guild
    cfg = store.g(guild.id)
    try:
        cfg["last_active"][str(message.author.id)] = int(time.time())
        bump(guild, "messages")
        if (not message.content and not message.attachments and not message.embeds and not message.stickers
                and message.type in (discord.MessageType.default, discord.MessageType.reply)):
            empty_content_hits[guild.id] += 1       # Message Content Intent OFF ka saboot
            if empty_content_hits[guild.id] == 10:
                log.error("Message content khali aa raha hai — Developer Portal me MESSAGE CONTENT INTENT ON karein!")
                await notify_owner(guild, "❌ Bot ko message ka text nahi mil raha. Developer Portal → Bot → **Message Content Intent** ON karein.")
        if cfg["maintenance"] and not is_owner(message.author):
            return
        if message.content:
            chan_buf[message.channel.id].append(f"{message.author.display_name}: {message.content[:150]}")
        mentioned = bot.user in message.mentions
        chat = bool((cfg["ai_channel"] and message.channel.id == cfg["ai_channel"]) or mentioned)
        violated = False
        if cfg["automod"]:
            violated = await moderation_entry(message, addressed=chat)     # har message monitor hota hai
        if chat and not violated:
            await handle_ai(message)
    except Exception:
        log.exception("on_message error msg=%s guild=%s", message.id, guild.id)


@bot.event
async def on_message_edit(before, after):
    """Edit karke moderation bypass karne ki koshish bhi pakdi jati hai."""
    if after.author.bot or after.guild is None or before.content == after.content:
        return
    try:
        if store.g(after.guild.id)["automod"]:
            await moderation_entry(after)
    except Exception:
        log.exception("on_message_edit error msg=%s", after.id)


@bot.event
async def on_message_delete(message):
    if message.guild is None or message.author.bot:
        return
    cfg = store.g(message.guild.id)
    if cfg["monitoring"]:
        await send_log(message.guild, "🗑️ Message Deleted", (message.content or "[no text]")[:1500],
                       discord.Color.dark_grey(),
                       [("Author", f"{message.author} ({message.author.id})"), ("Channel", message.channel.mention)],
                       key="msg_delete")


@bot.event
async def on_member_join(member: discord.Member):
    guild = member.guild
    cfg = store.g(guild.id)
    bump(guild, "joins")
    now = time.time()
    age_days = (discord.utils.utcnow() - member.created_at).days

    # ---- Anti-Bot (suspicious bot addition) ----
    if member.bot:
        adder = await audit_executor(guild, discord.AuditLogAction.bot_add, member.id)
        if adder is None or not is_trusted(guild, adder.id):
            async def kick_bot():
                await member.kick(reason="Unauthorized bot")
                return f"Bot {member} kick ho gaya."
            await send_log(guild, "🤖 Suspicious Bot Added", f"{member} added by {adder}", discord.Color.red(), key="security")
            owner = await get_owner_user(guild)
            try:
                await owner.send(f"🤖 **[{guild.name}]** Naya bot **{member}** add hua (by {adder}). Kick karein?",
                                 view=ApprovalView(guild, kick_bot, "Bot ko kick karo"))
            except Exception:
                pass
        return

    # ---- Anti-Raid (lockdown reversible + auto-expire; kick sirf Owner approval se) ----
    dq = join_log[guild.id]
    dq.append((now, member.id, age_days))
    recent = [x for x in dq if now - x[0] <= RAID_WINDOW]
    if cfg["lockdown"]:
        await try_timeout(guild, member, 30, "Lockdown: new join")
    elif len(recent) >= RAID_JOINS:
        await enable_lockdown(guild, f"Anti-Raid: {len(recent)} joins in {RAID_WINDOW}s", auto=True)
        ids = [uid for _, uid, age in recent if age < 7 and guild.get_member(uid)]
        if ids:
            async def kick_raiders(ids=ids):
                n = 0
                for uid in ids:
                    m = guild.get_member(uid)
                    if m:
                        try:
                            await m.kick(reason="Anti-Raid (Owner approved)")
                            n += 1
                        except discord.HTTPException:
                            pass
                return f"{n} naye accounts kick kar diye."
            await request_approval(guild, None, None,
                                   f"Anti-Raid: {len(recent)} joins {RAID_WINDOW}s me. Lockdown laga diya gaya hai. "
                                   f"{len(ids)} naye accounts (<7 din) kick karun?", kick_raiders, "Raiders ko kick karo")

    # ---- Suspicious account flag ----
    if age_days < 3:
        await send_log(guild, "🕵️ Suspicious Account", f"{member.mention} — account sirf {age_days} din purana hai.",
                       discord.Color.gold(), key="suspicious")

    # ---- Auto role + welcome ----
    if cfg["autorole"]:
        r = guild.get_role(cfg["autorole"])
        if r:
            try:
                await member.add_roles(r, reason="Auto role")
            except discord.HTTPException:
                pass
    ch = guild.get_channel(cfg["welcome_channel"]) if cfg["welcome_channel"] else None
    if ch:
        e = discord.Embed(title="👋 Welcome!", color=discord.Color.green(),
                          description=await welcome_line(member))
        e.add_field(name="📜 Rules", value=(cfg.get("rules") or DEFAULT_RULES)[:700], inline=False)
        e.set_thumbnail(url=member.display_avatar.url)
        try:
            await ch.send(embed=e)
        except discord.HTTPException:
            pass
    await send_log(guild, "📥 Member Joined", f"{member} ({member.id})", discord.Color.green(),
                   [("Account age", f"{age_days} days")])


@bot.event
async def on_member_remove(member: discord.Member):
    guild = member.guild
    cfg = store.g(guild.id)
    bump(guild, "leaves")
    kicker = await audit_executor(guild, discord.AuditLogAction.kick, member.id, within=8)
    if kicker:
        await send_log(guild, "👢 Kick Detected", f"{member} ({member.id})", discord.Color.orange(), [("By", kicker)])
        await nuke_check(guild, discord.AuditLogAction.kick, "kick")
    else:
        ch = guild.get_channel(cfg["goodbye_channel"]) if cfg["goodbye_channel"] else None
        if ch:
            try:
                await ch.send(f"👋 **{member}** server chhor gaya. Allah hafiz!")
            except discord.HTTPException:
                pass
        await send_log(guild, "📤 Member Left", f"{member} ({member.id})", discord.Color.dark_grey())


@bot.event
async def on_member_ban(guild, user):
    await send_log(guild, "🔨 Ban Detected", f"{user} ({user.id})", discord.Color.red())
    await nuke_check(guild, discord.AuditLogAction.ban, "ban")


@bot.event
async def on_guild_channel_delete(channel):
    await send_log(channel.guild, "🗑️ Channel Deleted", f"#{channel.name}", discord.Color.red(), key="channel")
    await nuke_check(channel.guild, discord.AuditLogAction.channel_delete, "channel_delete")


@bot.event
async def on_guild_channel_create(channel):
    await send_log(channel.guild, "📁 Channel Created", channel.mention, discord.Color.green())


@bot.event
async def on_guild_channel_update(before, after):
    if before.name != after.name:
        await send_log(after.guild, "✏️ Channel Renamed", f"#{before.name} → {after.mention}")
    elif before.overwrites != after.overwrites:
        who = await audit_executor(after.guild, discord.AuditLogAction.overwrite_update, after.id)
        await send_log(after.guild, "🔐 Channel Permissions Changed", f"{after.mention}", discord.Color.gold(),
                       [("By", who or "?")], key="perm_change")


@bot.event
async def on_guild_role_delete(role):
    await send_log(role.guild, "🗑️ Role Deleted", role.name, discord.Color.red(), key="role")
    await nuke_check(role.guild, discord.AuditLogAction.role_delete, "role_delete")


@bot.event
async def on_guild_role_create(role):
    await send_log(role.guild, "🎭 Role Created", role.mention, key="role")


@bot.event
async def on_guild_role_update(before, after):
    guild = after.guild
    if not before.permissions.administrator and after.permissions.administrator:
        who = await audit_executor(guild, discord.AuditLogAction.role_update, after.id)
        if who and not is_trusted(guild, who.id):
            old_perms = before.permissions

            async def revert():
                await after.edit(permissions=old_perms, reason="Owner approved revert")
                return f"{after.name} ki permissions pehle jaisi ho gayin."
            await notify_owner(guild, f"Role **{after.name}** ko Administrator permission di gayi by {who}.")
            await request_approval(guild, None, None, f"Role **{after.name}** ki Administrator permission revert karun? (by {who})",
                                   revert, "Revert karo")


@bot.event
async def on_member_update(before, after):
    guild = after.guild
    added = set(after.roles) - set(before.roles)
    removed = set(before.roles) - set(after.roles)
    for r in added | removed:
        who = await audit_executor(guild, discord.AuditLogAction.member_role_update, after.id)
        await send_log(guild, "🎭 Role Change", f"{after} {'+' if r in added else '-'} {r.name}",
                       fields=[("By", who or "?")], key="role")
        dangerous = r.permissions.administrator or r.permissions.manage_guild or r.permissions.manage_roles
        if r in added and dangerous and who and not is_trusted(guild, who.id):
            async def strip_role(r=r, m=after):
                await m.remove_roles(r, reason="Owner approved")
                return f"{m} se {r.name} hata diya."
            await notify_owner(guild, f"{who} ne {after} ko dangerous role **{r.name}** diya.")
            await request_approval(guild, None, None, f"{after} se dangerous role **{r.name}** hata dun? (diya by {who})",
                                   strip_role, "Role hata do")
    if before.nick != after.nick:
        await send_log(guild, "✏️ Nickname Change", f"{after}: {before.nick} → {after.nick}")


@bot.event
async def on_voice_state_update(member, before, after):
    guild = member.guild
    cfg = store.g(guild.id)
    k = (guild.id, member.id)
    if before.channel is None and after.channel is not None:
        voice_join[k] = time.time()
        cfg["last_active"][str(member.id)] = int(time.time())
        if cfg["monitoring"]:
            await send_log(guild, "🎙️ Voice Join", f"{member} → {after.channel.name}")
    elif before.channel is not None and after.channel is None:
        t = voice_join.pop(k, None)
        if t:
            mins = int((time.time() - t) / 60)
            cfg["voice_stats"][str(member.id)] = cfg["voice_stats"].get(str(member.id), 0) + mins
            store.save()
        if cfg["monitoring"]:
            await send_log(guild, "🎙️ Voice Leave", f"{member} ← {before.channel.name}")
    # Temporary voice rooms
    if after.channel and cfg["voice_hub"] and after.channel.id == cfg["voice_hub"]:
        try:
            ow = {member: discord.PermissionOverwrite(manage_channels=True, move_members=True, connect=True)}
            vc = await guild.create_voice_channel(f"🔊 {member.display_name}", category=after.channel.category,
                                                  overwrites=ow, reason="Temp voice room")
            cfg["temp_voice"].append(vc.id)
            store.save()
            await member.move_to(vc)
        except discord.HTTPException as e:
            await send_log(guild, "Temp Voice Failed", str(e), discord.Color.red(), key="failed")
    if before.channel and before.channel.id in cfg["temp_voice"] and len(before.channel.members) == 0:
        try:
            await before.channel.delete(reason="Empty temp voice")
        except discord.HTTPException:
            pass
        cfg["temp_voice"].remove(before.channel.id)
        store.save()


# ---------------- Anti-Nuke (alert + Owner approval; false positive se bachne ke liye entry-dedupe) ----------------
nuke_seen = OrderedDict()


async def nuke_check(guild, action, label):
    entry = None
    try:
        async for e in guild.audit_logs(limit=6, action=action):
            if (discord.utils.utcnow() - e.created_at).total_seconds() > 10 or e.id in nuke_seen:
                continue
            entry = e
            break
    except (discord.Forbidden, discord.HTTPException):
        await config_problem(guild, "audit", "Audit log nahi parh sakta — Anti-Nuke ke liye bot ko **View Audit Log** permission dein.")
        return
    if entry is None or entry.user is None:
        return
    nuke_seen[entry.id] = 1
    if len(nuke_seen) > 500:
        nuke_seen.popitem(last=False)
    who = entry.user
    if is_trusted(guild, who.id):
        return
    dq = nuke_events[(guild.id, who.id, label)]
    now = time.time()
    dq.append(now)
    cnt = len([t for t in dq if now - t <= NUKE_WINDOW])
    if cnt < NUKE_LIMITS[label]:
        return
    dq.clear()
    await notify_owner(guild, f"**Anti-Nuke:** {who} ne {NUKE_WINDOW}s me {cnt} `{label}` kiye. "
                              f"Agar ye trusted admin hai to `/whitelist` karein. Neeche approval maangi ja rahi hai.")
    member = guild.get_member(who.id)
    if member is None:
        return

    async def strip_roles():
        roles = [r for r in member.roles if r != guild.default_role and not r.managed and r < guild.me.top_role]
        check_hierarchy(guild, None, member)
        await member.remove_roles(*roles, reason=f"Anti-Nuke: mass {label} (Owner approved)")
        return f"{member} ke {len(roles)} roles hata diye."
    await request_approval(guild, None, None, f"{who} ne {cnt}x `{label}` kiya ({NUKE_WINDOW}s). Iske roles hata dun?",
                           strip_roles, "Roles hata do")
    await propose_escalation(guild, member, f"Anti-Nuke: {cnt}x {label} in {NUKE_WINDOW}s")


# =====================================================================
#  TICKETS
# =====================================================================
class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Ticket Kholo", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="jarvis:ticket_open")
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild, user = interaction.guild, interaction.user
        cfg = store.g(guild.id)
        for cid, t in cfg["tickets"].items():
            if t["user"] == user.id and t["status"] == "open" and guild.get_channel(int(cid)):
                return await interaction.response.send_message(f"Aapka ticket pehle se khula hai: <#{cid}>", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        cat = guild.get_channel(cfg["ticket_category"]) if cfg["ticket_category"] else None
        if not cat:
            cat = await guild.create_category("🎫 Tickets", overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=False)})
            cfg["ticket_category"] = cat.id
        ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        for r in guild.roles:
            if r.permissions.manage_messages or r.permissions.administrator:
                ow[r] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        slug = re.sub(r"[^a-z0-9]", "", user.name.lower())[:12] or "user"
        ch = await guild.create_text_channel(f"ticket-{slug}", category=cat, overwrites=ow,
                                             topic=f"Ticket by {user} ({user.id})")
        cfg["tickets"][str(ch.id)] = {"user": user.id, "status": "open", "staff": None, "opened": int(time.time())}
        store.save()
        e = discord.Embed(title="🎫 Support Ticket", color=discord.Color.blurple(),
                          description=f"{user.mention}, apna masla likhein. Staff jald jawab dega.")
        await ch.send(user.mention, embed=e, view=TicketControls())
        await send_log(guild, "🎫 Ticket Opened", f"{ch.mention} by {user}", key="ticket")
        await interaction.followup.send(f"Ticket ban gaya: {ch.mention}", ephemeral=True)


class TicketControls(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _ticket(self, interaction):
        cfg = store.g(interaction.guild.id)
        t = cfg["tickets"].get(str(interaction.channel.id))
        if not t:
            await interaction.response.send_message("Ye ticket record me nahi hai.", ephemeral=True)
        return cfg, t

    @discord.ui.button(label="Claim", emoji="🙋", style=discord.ButtonStyle.secondary, custom_id="jarvis:ticket_claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg, t = await self._ticket(interaction)
        if not t:
            return
        if not is_staff(interaction.user):
            return await interaction.response.send_message("Sirf staff claim kar sakta hai.", ephemeral=True)
        t["staff"] = interaction.user.id
        store.save()
        await interaction.response.send_message(f"🙋 {interaction.user.mention} ne ye ticket assign/claim kar liya.")

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="jarvis:ticket_close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg, t = await self._ticket(interaction)
        if not t:
            return
        if not (is_staff(interaction.user) or interaction.user.id == t["user"]):
            return await interaction.response.send_message("Aap ye ticket close nahi kar sakte.", ephemeral=True)
        await interaction.response.defer()
        t["status"] = "closed"
        store.save()
        owner = interaction.guild.get_member(t["user"])
        if owner:
            await interaction.channel.set_permissions(owner, send_messages=False, view_channel=True)
        await interaction.followup.send("🔒 Ticket close ho gaya. Reopen ya Delete (archive) button use karein.")

    @discord.ui.button(label="Reopen", emoji="🔓", style=discord.ButtonStyle.success, custom_id="jarvis:ticket_reopen")
    async def reopen(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg, t = await self._ticket(interaction)
        if not t:
            return
        if not is_staff(interaction.user):
            return await interaction.response.send_message("Sirf staff reopen kar sakta hai.", ephemeral=True)
        t["status"] = "open"
        store.save()
        owner = interaction.guild.get_member(t["user"])
        if owner:
            await interaction.channel.set_permissions(owner, send_messages=True, view_channel=True)
        await interaction.response.send_message("🔓 Ticket dobara khul gaya.")

    @discord.ui.button(label="Archive & Delete", emoji="🗃️", style=discord.ButtonStyle.secondary, custom_id="jarvis:ticket_delete")
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg, t = await self._ticket(interaction)
        if not t:
            return
        if not is_staff(interaction.user):
            return await interaction.response.send_message("Sirf staff delete kar sakta hai.", ephemeral=True)
        await interaction.response.defer()
        lines = []
        async for m in interaction.channel.history(limit=None, oldest_first=True):
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author}: {m.content}")
        data = "\n".join(lines) or "(empty)"
        fname = f"transcript-{interaction.channel.name}.txt"
        log_ch = interaction.guild.get_channel(cfg["log_channel"]) if cfg["log_channel"] else None
        if log_ch:
            await log_ch.send(f"🗃️ Ticket archive — {interaction.channel.name}",
                              file=discord.File(io.BytesIO(data.encode("utf-8")), filename=fname))
        owner = interaction.guild.get_member(t["user"])
        if owner:
            try:
                await owner.send("Aapke ticket ka transcript:", file=discord.File(io.BytesIO(data.encode("utf-8")), filename=fname))
            except discord.HTTPException:
                pass
        cfg["tickets"].pop(str(interaction.channel.id), None)
        store.save()
        await send_log(interaction.guild, "🎫 Ticket Archived", interaction.channel.name, key="ticket")
        await interaction.channel.delete(reason="Ticket archived")


# =====================================================================
#  BACKGROUND LOOPS
# =====================================================================
@tasks.loop(minutes=1)
async def maintenance_loop():
    ensure_loops()
    now = int(time.time())
    for guild in bot.guilds:
        cfg = store.g(guild.id)
        try:
            # temp bans
            for uid, exp in list(cfg["tempbans"].items()):
                if now >= exp:
                    cfg["tempbans"].pop(uid, None)
                    try:
                        await guild.unban(discord.Object(id=int(uid)), reason="Temp ban khatam")
                        await send_log(guild, "♻️ Temp Ban Over", f"<@{uid}> unban", discord.Color.green(), key="unban")
                    except discord.HTTPException:
                        pass
            # lockdown auto-expiry
            if cfg["lockdown"] and cfg["lockdown_until"] and now >= cfg["lockdown_until"]:
                await disable_lockdown(guild, "auto-expiry")
            # reminders
            for r in list(cfg["reminders"]):
                if now >= r["ts"]:
                    cfg["reminders"].remove(r)
                    ch = guild.get_channel(r["channel"])
                    if ch:
                        await ch.send(f"⏰ <@{r['user']}> reminder: {r['text']}")
            # giveaways
            for gw in list(cfg["giveaways"]):
                if now >= gw["end"]:
                    cfg["giveaways"].remove(gw)
                    ch = guild.get_channel(gw["channel"])
                    if not ch:
                        continue
                    try:
                        msg = await ch.fetch_message(gw["message"])
                        react = discord.utils.get(msg.reactions, emoji="🎉")
                        users = [u async for u in react.users() if not u.bot] if react else []
                    except discord.HTTPException:
                        users = []
                    if users:
                        winners = random.sample(users, min(gw["winners"], len(users)))
                        await ch.send(f"🎉 Mubarak {', '.join(w.mention for w in winners)}! Aapne **{gw['prize']}** jeet liya!")
                    else:
                        await ch.send(f"😕 **{gw['prize']}** giveaway me kisi ne hissa nahi liya.")
            store.save()
        except Exception:
            log.exception("maintenance_loop error")


async def mc_query(ip):
    try:
        async with bot.session.get(f"https://api.mcsrvstat.us/3/{ip}", headers={"User-Agent": "JarvisBot/1.0"},
                                   timeout=aiohttp.ClientTimeout(total=12)) as r:
            return await r.json()
    except Exception as e:
        log.warning("MC query fail: %s", e)
        return None


@tasks.loop(minutes=3)
async def mc_loop():
    for guild in bot.guilds:
        cfg = store.g(guild.id)
        if not cfg["mc_ip"]:
            continue
        data = await mc_query(cfg["mc_ip"])
        if data is None:
            continue
        online = bool(data.get("online"))
        players = (data.get("players") or {}).get("online", 0)
        last = cfg["mc_last_online"]
        ch = guild.get_channel(cfg["mc_alert_channel"]) if cfg["mc_alert_channel"] else None
        if last is not None and last != online and ch:
            await ch.send("🟢 **Minecraft server ONLINE ho gaya!**" if online else "🔴 **Minecraft server OFFLINE ho gaya!**")
            if not online:
                await notify_owner(guild, f"Minecraft server `{cfg['mc_ip']}` offline hai.")
        cfg["mc_last_online"] = online
        vc = guild.get_channel(cfg["mc_status_vc"]) if cfg["mc_status_vc"] else None
        if vc:
            name = f"🟢 Players: {players}" if online else "🔴 MC Offline"
            if name != cfg["mc_vc_name"]:
                try:
                    await vc.edit(name=name)
                    cfg["mc_vc_name"] = name
                except discord.HTTPException:
                    pass
        store.save()


@tasks.loop(time=dt.time(hour=9, minute=0, tzinfo=TZ))
async def daily_loop():
    today = dt.datetime.now(TZ)
    for guild in bot.guilds:
        cfg = store.g(guild.id)
        if cfg["maintenance"]:
            continue
        try:
            await send_daily_report(guild)
            if today.weekday() == 6:
                await send_log(guild, "📈 Weekly Report", report_text(guild, 7), discord.Color.purple())
            ch = guild.get_channel(cfg["announce_channel"] or cfg["ai_channel"] or 0)
            if ch:
                if ai.clients:
                    try:
                        q = await ai.generate("Community ke liye ek mazedar daily discussion sawal likho. "
                                              "Roman Urdu me, sirf ek line, emoji ke sath.")
                        await ch.send(f"💬 **Daily Question:** {q.strip()[:500]}")
                    except Exception:
                        pass
                dd = today.strftime("%d-%m")
                for uid, d in cfg["birthdays"].items():
                    if d == dd:
                        await ch.send(f"🎂 Happy Birthday <@{uid}>! 🎉")
        except Exception:
            log.exception("daily_loop error")


def report_text(guild, days):
    cfg = store.g(guild.id)
    keys = sorted(cfg["counters"])[-days:]
    total = defaultdict(int)
    for k in keys:
        for a, b in cfg["counters"][k].items():
            total[a] += b
    names = {"messages": "Messages", "joins": "Joins", "leaves": "Leaves", "ban": "Bans", "kick": "Kicks",
             "timeout": "Timeouts", "warn": "Warnings", "automod": "AutoMod actions", "security": "Security alerts",
             "msg_delete": "Deleted msgs", "failed": "Failed actions", "ticket": "Ticket events"}
    lines = [f"• {v}: **{total.get(k, 0)}**" for k, v in names.items()]
    return f"Pichle {days} din ka khulasa:\n" + "\n".join(lines)


# =====================================================================
#  SLASH COMMANDS
# =====================================================================
async def respond(inter, coro, ephemeral=False):
    await inter.response.defer(ephemeral=ephemeral)
    res = await coro
    if isinstance(res, discord.Embed):
        await inter.followup.send(embed=res)
    else:
        await inter.followup.send(res[:1900])


def owner_only():
    async def pred(interaction: discord.Interaction):
        return is_owner(interaction.user)
    return app_commands.check(pred)


@bot.tree.error
async def on_app_error(interaction: discord.Interaction, error):
    orig = getattr(error, "original", error)
    if isinstance(error, app_commands.MissingPermissions):
        msg = "⛔ Aapke paas is command ki permission nahi hai."
    elif isinstance(error, app_commands.CheckFailure):
        msg = "⛔ Aapke paas is command ki permission nahi (Owner/Admin chahiye)."
    elif isinstance(orig, ActionError):
        msg = f"❌ {orig}"
    elif isinstance(orig, discord.Forbidden):
        msg = "❌ Mere paas permission nahi hai (bot role upar karein / permissions dein)."
    else:
        log.exception("Command error", exc_info=error)
        if interaction.guild:
            await send_log(interaction.guild, "Command Failed", f"/{interaction.command.name if interaction.command else '?'}: {orig}",
                           discord.Color.red(), key="failed")
        msg = f"❌ Error: {orig}"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


# ---------- Moderation ----------
@bot.tree.command(name="kick", description="Member ko kick karein")
@app_commands.checks.has_permissions(kick_members=True)
async def cmd_kick(i: discord.Interaction, member: discord.Member, reason: str = "No reason"):
    await respond(i, core_kick(i.guild, i.user, member, reason))


@bot.tree.command(name="ban", description="Member ko ban karein (optional temp-ban)")
@app_commands.checks.has_permissions(ban_members=True)
async def cmd_ban(i: discord.Interaction, member: discord.Member, reason: str = "No reason", minutes: int = 0):
    await respond(i, core_ban(i.guild, i.user, member, reason, max(0, minutes)))


@bot.tree.command(name="unban", description="User ID se unban karein")
@app_commands.checks.has_permissions(ban_members=True)
async def cmd_unban(i: discord.Interaction, user_id: str):
    await respond(i, core_unban(i.guild, i.user, user_id))


@bot.tree.command(name="timeout", description="Member ko timeout dein")
@app_commands.checks.has_permissions(moderate_members=True)
async def cmd_timeout(i: discord.Interaction, member: discord.Member, minutes: int = 10, reason: str = "No reason"):
    await respond(i, core_timeout(i.guild, i.user, member, minutes, reason))


@bot.tree.command(name="untimeout", description="Timeout hatayein")
@app_commands.checks.has_permissions(moderate_members=True)
async def cmd_untimeout(i: discord.Interaction, member: discord.Member):
    await respond(i, core_untimeout(i.guild, i.user, member))


@bot.tree.command(name="warn", description="Member ko warning dein")
@app_commands.checks.has_permissions(moderate_members=True)
async def cmd_warn(i: discord.Interaction, member: discord.Member, reason: str = "No reason"):
    await respond(i, core_warn(i.guild, i.user, member, reason))


@bot.tree.command(name="warnings", description="Member ki warnings dekhein")
@app_commands.checks.has_permissions(moderate_members=True)
async def cmd_warnings(i: discord.Interaction, member: discord.Member):
    w = store.g(i.guild.id)["warnings"].get(str(member.id), [])
    if not w:
        return await i.response.send_message(f"{member.mention} ki koi warning nahi.", ephemeral=True)
    lines = [f"`{n}.` <t:{x['ts']}:d> — {x['reason']}" for n, x in enumerate(w[-15:], 1)]
    await i.response.send_message(f"**{member}** ki warnings ({len(w)}):\n" + "\n".join(lines), ephemeral=True)


@bot.tree.command(name="clearwarnings", description="Member ki warnings saaf karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_clearwarnings(i: discord.Interaction, member: discord.Member):
    store.g(i.guild.id)["warnings"].pop(str(member.id), None)
    store.g(i.guild.id)["strikes"].pop(str(member.id), None)
    store.save()
    await i.response.send_message(f"✅ {member.mention} ki warnings saaf.")


@bot.tree.command(name="purge", description="Messages bulk delete karein")
@app_commands.checks.has_permissions(manage_messages=True)
async def cmd_purge(i: discord.Interaction, amount: int, member: discord.Member = None):
    await respond(i, core_purge(i.guild, i.user, i.channel, amount, member), ephemeral=True)


@bot.tree.command(name="slowmode", description="Slowmode set karein (0 = off)")
@app_commands.checks.has_permissions(manage_channels=True)
async def cmd_slowmode(i: discord.Interaction, seconds: int, channel: discord.TextChannel = None):
    await respond(i, core_slowmode(i.guild, i.user, channel or i.channel, seconds))


@bot.tree.command(name="lock", description="Channel lock karein")
@app_commands.checks.has_permissions(manage_channels=True)
async def cmd_lock(i: discord.Interaction, channel: discord.TextChannel = None):
    await respond(i, core_lock(i.guild, i.user, channel or i.channel, True))


@bot.tree.command(name="unlock", description="Channel unlock karein")
@app_commands.checks.has_permissions(manage_channels=True)
async def cmd_unlock(i: discord.Interaction, channel: discord.TextChannel = None):
    await respond(i, core_lock(i.guild, i.user, channel or i.channel, False))


@bot.tree.command(name="nick", description="Nickname change karein")
@app_commands.checks.has_permissions(manage_nicknames=True)
async def cmd_nick(i: discord.Interaction, member: discord.Member, nickname: str = ""):
    check_hierarchy(i.guild, i.user, member)
    await member.edit(nick=nickname[:32] or None)
    await i.response.send_message(f"✏️ {member.mention} ka nickname update.")


@bot.tree.command(name="roleadd", description="Member ko role dein")
@app_commands.checks.has_permissions(manage_roles=True)
async def cmd_roleadd(i: discord.Interaction, member: discord.Member, role: discord.Role):
    await respond(i, safe_run(i.guild, "add_role", lambda: ai_run(i.guild, i.channel, i.user, "add_role",
                                                                   {"user": member.id, "role": role.id})))


@bot.tree.command(name="roleremove", description="Member se role hatayein")
@app_commands.checks.has_permissions(manage_roles=True)
async def cmd_roleremove(i: discord.Interaction, member: discord.Member, role: discord.Role):
    await respond(i, safe_run(i.guild, "remove_role", lambda: ai_run(i.guild, i.channel, i.user, "remove_role",
                                                                      {"user": member.id, "role": role.id})))


@bot.tree.command(name="announce", description="Announcement bhejein")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_announce(i: discord.Interaction, text: str, channel: discord.TextChannel = None):
    await respond(i, core_announce(i.guild, i.user, channel or i.channel, text))


@bot.tree.command(name="thread", description="Naya thread banayein")
@app_commands.checks.has_permissions(manage_threads=True)
async def cmd_thread(i: discord.Interaction, name: str):
    t = await i.channel.create_thread(name=name[:90], type=discord.ChannelType.public_thread)
    await i.response.send_message(f"🧵 {t.mention}")


@bot.tree.command(name="report", description="Kisi member ki report staff ko bhejein")
async def cmd_report(i: discord.Interaction, member: discord.Member, reason: str):
    await send_log(i.guild, "🚩 Member Report", f"{member.mention} ({member.id})", discord.Color.red(),
                   [("By", i.user), ("Reason", reason), ("Channel", i.channel.mention)], key="report")
    await i.response.send_message("✅ Report staff ko bhej di gayi.", ephemeral=True)


# ---------- Community ----------
@bot.tree.command(name="poll", description="Poll banayein (options comma se alag karein)")
async def cmd_poll(i: discord.Interaction, question: str, options: str):
    opts = [o.strip() for o in options.split(",") if o.strip()][:9]
    if len(opts) < 2:
        return await i.response.send_message("Kam az kam 2 options dein.", ephemeral=True)
    nums = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"]
    e = discord.Embed(title=f"📊 {question}", description="\n".join(f"{nums[n]} {o}" for n, o in enumerate(opts)),
                      color=discord.Color.blurple())
    await i.response.send_message(embed=e)
    msg = await i.original_response()
    for n in range(len(opts)):
        await msg.add_reaction(nums[n])


@bot.tree.command(name="remind", description="Reminder lagayein")
async def cmd_remind(i: discord.Interaction, minutes: int, text: str):
    cfg = store.g(i.guild.id)
    cfg["reminders"].append({"user": i.user.id, "channel": i.channel.id, "ts": int(time.time()) + max(1, minutes) * 60, "text": text[:300]})
    store.save()
    await i.response.send_message(f"⏰ {minutes} minute baad yaad dilaunga.", ephemeral=True)


@bot.tree.command(name="giveaway", description="Giveaway shuru karein")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_giveaway(i: discord.Interaction, minutes: int, prize: str, winners: int = 1):
    end = int(time.time()) + max(1, minutes) * 60
    e = discord.Embed(title="🎉 GIVEAWAY", description=f"**{prize}**\nShamil hone ke liye 🎉 dabayein!\nKhatam: <t:{end}:R>",
                      color=discord.Color.gold())
    await i.response.send_message(embed=e)
    msg = await i.original_response()
    await msg.add_reaction("🎉")
    cfg = store.g(i.guild.id)
    cfg["giveaways"].append({"message": msg.id, "channel": i.channel.id, "end": end, "prize": prize, "winners": max(1, winners)})
    store.save()


@bot.tree.command(name="birthday", description="Apni birthday set karein")
async def cmd_birthday(i: discord.Interaction, day: int, month: int):
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return await i.response.send_message("Date ghalat hai.", ephemeral=True)
    store.g(i.guild.id)["birthdays"][str(i.user.id)] = f"{day:02d}-{month:02d}"
    store.save()
    await i.response.send_message("🎂 Birthday save ho gayi!", ephemeral=True)


@bot.tree.command(name="ask", description="JARVIS AI se kuch poochein")
async def cmd_ask(i: discord.Interaction, question: str):
    await i.response.defer()
    try:
        out = await ai.generate(question, system="Tum JARVIS ho, Discord server ka helpful AI. User ki zubaan me chhota jawab do.")
    except Exception:
        return await i.followup.send("😵 AI abhi busy hai.")
    await i.followup.send(out[:1900])


# ---------- Tickets ----------
@bot.tree.command(name="ticketpanel", description="Ticket panel post karein")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_ticketpanel(i: discord.Interaction, channel: discord.TextChannel = None):
    ch = channel or i.channel
    e = discord.Embed(title="🎫 Support", description="Madad chahiye? Neeche button dabayein, ticket khul jayega.",
                      color=discord.Color.blurple())
    await ch.send(embed=e, view=TicketPanel())
    await i.response.send_message("✅ Panel bhej diya.", ephemeral=True)


# ---------- Voice (temp room owner) ----------
@bot.tree.command(name="vcname", description="Apne temp voice room ka naam badlein")
async def cmd_vcname(i: discord.Interaction, name: str):
    vc = i.user.voice.channel if i.user.voice else None
    if not vc or vc.id not in store.g(i.guild.id)["temp_voice"]:
        return await i.response.send_message("Aap kisi temp voice room me nahi hain.", ephemeral=True)
    await vc.edit(name=name[:90])
    await i.response.send_message("✅ Naam badal gaya.", ephemeral=True)


@bot.tree.command(name="vclock", description="Apna temp voice room lock/unlock karein")
async def cmd_vclock(i: discord.Interaction, locked: bool):
    vc = i.user.voice.channel if i.user.voice else None
    if not vc or vc.id not in store.g(i.guild.id)["temp_voice"]:
        return await i.response.send_message("Aap kisi temp voice room me nahi hain.", ephemeral=True)
    await vc.set_permissions(i.guild.default_role, connect=False if locked else None)
    await i.response.send_message("🔒 Locked." if locked else "🔓 Unlocked.", ephemeral=True)


# ---------- Setup ----------
def _set(key):
    async def inner(i, value):
        cfg = store.g(i.guild.id)
        cfg[key] = value.id if value else None
        store.save()
        await i.response.send_message(f"✅ `{key}` set: {value.mention if value else 'off'}", ephemeral=True)
    return inner


@bot.tree.command(name="setlog", description="Log channel set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setlog(i: discord.Interaction, channel: discord.TextChannel):
    await _set("log_channel")(i, channel)


@bot.tree.command(name="setwelcome", description="Welcome channel set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setwelcome(i: discord.Interaction, channel: discord.TextChannel):
    await _set("welcome_channel")(i, channel)


@bot.tree.command(name="setgoodbye", description="Goodbye channel set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setgoodbye(i: discord.Interaction, channel: discord.TextChannel):
    await _set("goodbye_channel")(i, channel)


@bot.tree.command(name="setautorole", description="Naye members ka auto role")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setautorole(i: discord.Interaction, role: discord.Role):
    await _set("autorole")(i, role)


@bot.tree.command(name="setaichannel", description="AI chat channel set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setaichannel(i: discord.Interaction, channel: discord.TextChannel):
    await _set("ai_channel")(i, channel)


@bot.tree.command(name="setannounce", description="Announcement/daily question channel")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setannounce(i: discord.Interaction, channel: discord.TextChannel):
    await _set("announce_channel")(i, channel)


@bot.tree.command(name="setvoicehub", description="Join-to-create voice channel set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setvoicehub(i: discord.Interaction, channel: discord.VoiceChannel):
    await _set("voice_hub")(i, channel)


@bot.tree.command(name="badword", description="Abusive words list manage karein")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.choices(mode=[app_commands.Choice(name="add", value="add"), app_commands.Choice(name="remove", value="remove"),
                            app_commands.Choice(name="list", value="list")])
async def cmd_badword(i: discord.Interaction, mode: app_commands.Choice[str], word: str = ""):
    cfg = store.g(i.guild.id)
    w = word.lower().strip()
    if mode.value == "add" and w and w not in cfg["badwords"]:
        cfg["badwords"].append(w)
    elif mode.value == "remove" and w in cfg["badwords"]:
        cfg["badwords"].remove(w)
    store.save()
    await i.response.send_message(f"Words: ||{', '.join(cfg['badwords']) or 'none'}||", ephemeral=True)


# ---------- Minecraft ----------
@bot.tree.command(name="setmc", description="Minecraft server set karein")
@app_commands.checks.has_permissions(administrator=True)
async def cmd_setmc(i: discord.Interaction, ip: str, alert_channel: discord.TextChannel = None,
                    status_voice: discord.VoiceChannel = None):
    cfg = store.g(i.guild.id)
    cfg["mc_ip"] = ip.strip()
    cfg["mc_alert_channel"] = alert_channel.id if alert_channel else None
    cfg["mc_status_vc"] = status_voice.id if status_voice else None
    cfg["mc_last_online"] = None
    store.save()
    await i.response.send_message(f"🎮 Minecraft server set: `{ip}`", ephemeral=True)


@bot.tree.command(name="mcstatus", description="Minecraft server status")
async def cmd_mcstatus(i: discord.Interaction):
    cfg = store.g(i.guild.id)
    if not cfg["mc_ip"]:
        return await i.response.send_message("Pehle /setmc se server set karein.", ephemeral=True)
    await i.response.defer()
    d = await mc_query(cfg["mc_ip"])
    if not d:
        return await i.followup.send("Status nahi mil saka, baad me try karein.")
    online = d.get("online")
    p = d.get("players") or {}
    e = discord.Embed(title=f"🎮 {cfg['mc_ip']}", color=discord.Color.green() if online else discord.Color.red())
    e.add_field(name="Status", value="🟢 Online" if online else "🔴 Offline")
    if online:
        e.add_field(name="Players", value=f"{p.get('online', 0)}/{p.get('max', '?')}")
        e.add_field(name="Version", value=str(d.get("version", "?")))
        names = [x.get("name", "?") for x in (p.get("list") or [])][:25]
        if names:
            e.add_field(name="Online players", value=", ".join(names), inline=False)
    await i.followup.send(embed=e)


@bot.tree.command(name="mclink", description="Discord account ko Minecraft username se link karein")
async def cmd_mclink(i: discord.Interaction, username: str):
    if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", username):
        return await i.response.send_message("Valid Minecraft username dein.", ephemeral=True)
    store.g(i.guild.id)["mc_links"][str(i.user.id)] = username
    store.save()
    await i.response.send_message(f"🔗 Linked: {i.user.mention} ↔ `{username}`", ephemeral=True)


# ---------- Info / Reports ----------
@bot.tree.command(name="userinfo", description="Member ki info")
async def cmd_userinfo(i: discord.Interaction, member: discord.Member = None):
    m = member or i.user
    cfg = store.g(i.guild.id)
    e = discord.Embed(title=str(m), color=m.color)
    e.set_thumbnail(url=m.display_avatar.url)
    e.add_field(name="Account", value=f"<t:{int(m.created_at.timestamp())}:R>")
    e.add_field(name="Joined", value=f"<t:{int(m.joined_at.timestamp())}:R>" if m.joined_at else "?")
    e.add_field(name="Warnings", value=len(cfg["warnings"].get(str(m.id), [])))
    e.add_field(name="Voice minutes", value=cfg["voice_stats"].get(str(m.id), 0))
    e.add_field(name="MC", value=cfg["mc_links"].get(str(m.id), "-"))
    await i.response.send_message(embed=e)


@bot.tree.command(name="serverreport", description="Server health report")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_serverreport(i: discord.Interaction):
    g = i.guild
    cfg = store.g(g.id)
    bots = sum(1 for m in g.members if m.bot)
    e = discord.Embed(title=f"📋 {g.name} — Health Report", color=discord.Color.blurple(),
                      description=report_text(g, 1))
    e.add_field(name="Members", value=f"{g.member_count} (bots: {bots})")
    e.add_field(name="Channels", value=f"{len(g.text_channels)} text / {len(g.voice_channels)} voice")
    e.add_field(name="Roles", value=len(g.roles))
    e.add_field(name="AutoMod", value="ON" if cfg["automod"] else "OFF")
    e.add_field(name="Monitoring", value="ON" if cfg["monitoring"] else "OFF")
    e.add_field(name="Lockdown", value="ON" if cfg["lockdown"] else "OFF")
    e.add_field(name="Open tickets", value=sum(1 for t in cfg["tickets"].values() if t["status"] == "open"))
    miss = [k for k in ("log_channel", "welcome_channel", "autorole", "ai_channel") if not cfg[k]]
    if miss:
        e.add_field(name="⚠️ Missing config", value=", ".join(miss), inline=False)
    await i.response.send_message(embed=e)


@bot.tree.command(name="inactive", description="Inactive members dhoondein")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_inactive(i: discord.Interaction, days: int = 14):
    cfg = store.g(i.guild.id)
    cutoff = time.time() - days * 86400
    lst = [m for m in i.guild.members if not m.bot and cfg["last_active"].get(str(m.id), 0) < cutoff]
    txt = ", ".join(m.display_name for m in lst[:60]) or "koi nahi"
    await i.response.send_message(f"😴 {len(lst)} members {days} din se inactive (jab se bot ne track kiya):\n{txt}"[:1900],
                                  ephemeral=True)


@bot.tree.command(name="history", description="Bot action history")
@app_commands.checks.has_permissions(manage_guild=True)
async def cmd_history(i: discord.Interaction, count: int = 15):
    h = store.g(i.guild.id)["history"][-max(1, min(count, 30)):]
    txt = "\n".join(f"<t:{x['t']}:t> **{x['k']}** — {x['d'][:80]}" for x in reversed(h)) or "khali"
    await i.response.send_message(txt[:1900], ephemeral=True)


# ---------- Owner Control ----------
def _toggle(key, label):
    async def inner(i, state):
        cfg = store.g(i.guild.id)
        cfg[key] = state
        store.save()
        await send_log(i.guild, f"⚙️ {label}", f"{'ON' if state else 'OFF'} by {i.user}", key="owner")
        await i.response.send_message(f"⚙️ {label}: **{'ON' if state else 'OFF'}**", ephemeral=True)
    return inner


@bot.tree.command(name="automod", description="[Owner] AutoMod ON/OFF")
@owner_only()
async def cmd_automod(i: discord.Interaction, state: bool):
    await _toggle("automod", "AutoMod")(i, state)


@bot.tree.command(name="monitoring", description="[Owner] Monitoring ON/OFF")
@owner_only()
async def cmd_monitoring(i: discord.Interaction, state: bool):
    await _toggle("monitoring", "Monitoring")(i, state)


@bot.tree.command(name="maintenance", description="[Owner] Maintenance mode ON/OFF")
@owner_only()
async def cmd_maintenance(i: discord.Interaction, state: bool):
    await _toggle("maintenance", "Maintenance mode")(i, state)


@bot.tree.command(name="lockdown", description="[Owner] Emergency lockdown")
@owner_only()
async def cmd_lockdown(i: discord.Interaction, reason: str = "Manual"):
    await respond(i, safe_run(i.guild, "lockdown", lambda: enable_lockdown(i.guild, f"{reason} (by {i.user})")))


@bot.tree.command(name="unlockdown", description="[Owner] Emergency unlock")
@owner_only()
async def cmd_unlockdown(i: discord.Interaction):
    await respond(i, safe_run(i.guild, "unlockdown", lambda: disable_lockdown(i.guild, str(i.user))))


@bot.tree.command(name="whitelist", description="[Owner] Trusted user (anti-nuke/automod se bachao)")
@owner_only()
async def cmd_whitelist(i: discord.Interaction, user: discord.Member, add: bool = True):
    cfg = store.g(i.guild.id)
    if add and user.id not in cfg["whitelist"]:
        cfg["whitelist"].append(user.id)
    if not add and user.id in cfg["whitelist"]:
        cfg["whitelist"].remove(user.id)
    store.save()
    await i.response.send_message(f"{'✅ Added' if add else '➖ Removed'}: {user.mention}", ephemeral=True)


@bot.tree.command(name="backup", description="[Owner] Config backup")
@owner_only()
async def cmd_backup(i: discord.Interaction):
    data = json.dumps(store.g(i.guild.id), ensure_ascii=False, indent=1)
    await i.response.send_message("💾 Backup:", ephemeral=True,
                                  file=discord.File(io.BytesIO(data.encode("utf-8")), filename=f"jarvis-backup-{i.guild.id}.json"))


@bot.tree.command(name="restore", description="[Owner] Config restore (backup file attach karein)")
@owner_only()
async def cmd_restore(i: discord.Interaction, file: discord.Attachment):
    await i.response.defer(ephemeral=True)
    try:
        data = json.loads((await file.read()).decode("utf-8"))
        assert isinstance(data, dict)
    except Exception:
        return await i.followup.send("❌ File valid JSON backup nahi hai.")
    cfg = store.g(i.guild.id)
    for k in DEFAULTS:
        if k in data:
            cfg[k] = data[k]
    store.save()
    await send_log(i.guild, "♻️ Config Restored", f"by {i.user}", key="owner")
    await i.followup.send("✅ Config restore ho gayi.")


@bot.tree.command(name="permcheck", description="[Owner] Bot ki permissions check karein")
@owner_only()
async def cmd_permcheck(i: discord.Interaction):
    need = ["kick_members", "ban_members", "moderate_members", "manage_messages", "manage_channels", "manage_roles",
            "manage_nicknames", "manage_guild", "view_audit_log", "manage_threads", "move_members",
            "send_messages", "embed_links", "read_message_history", "add_reactions"]
    p = i.guild.me.guild_permissions
    lines = [f"{'✅' if getattr(p, n) else '❌'} {n}" for n in need]
    await i.response.send_message("\n".join(lines) + f"\n\nBot top role position: {i.guild.me.top_role.position}", ephemeral=True)


@bot.tree.command(name="scheduled", description="[Owner] Scheduled tasks dekhein (reminders/giveaways/tempbans)")
@owner_only()
async def cmd_scheduled(i: discord.Interaction):
    cfg = store.g(i.guild.id)
    lines = [f"⏰ <t:{r['ts']}:R> — {r['text'][:50]}" for r in cfg["reminders"]]
    lines += [f"🎉 <t:{g['end']}:R> — {g['prize']}" for g in cfg["giveaways"]]
    lines += [f"⛔ <t:{t}:R> — unban <@{u}>" for u, t in cfg["tempbans"].items()]
    await i.response.send_message("\n".join(lines)[:1900] or "Koi scheduled task nahi.", ephemeral=True)


# =====================================================================
#  MODERATION COMMANDS / DIAGNOSTICS / REPORT EXTRAS  (v2)
# =====================================================================
def admin_or_owner():
    async def pred(interaction: discord.Interaction):
        return is_owner(interaction.user) or interaction.user.guild_permissions.administrator
    return app_commands.check(pred)


def mod_diagnostics(guild):
    cfg = store.g(guild.id)
    me = guild.me
    p = me.guild_permissions
    perms = [("manage_messages", "Messages delete"), ("moderate_members", "Timeout"), ("kick_members", "Kick"),
             ("ban_members", "Ban"), ("view_audit_log", "Audit log (security)"), ("manage_channels", "Lockdown/channels"),
             ("manage_roles", "Roles"), ("send_messages", "Send messages"), ("embed_links", "Embeds")]
    lines = [f"{'✅' if getattr(p, k) else '❌'} {label}" for k, label in perms]
    above = [r for r in guild.roles if r > me.top_role and r != guild.default_role and (
        r.permissions.moderate_members or r.permissions.manage_messages or r.permissions.administrator)]
    admins = sum(1 for m in guild.members if not m.bot and m.guild_permissions.administrator)
    higher = sum(1 for m in guild.members if not m.bot and m.top_role >= me.top_role)
    tests = [("tu madarchod hai", True), ("bh3nch0d", True), ("f u c k you", True), ("mc server online hai?", False),
             ("haram hai ye", False)]
    ok = all(bool(text_verdict(t, True)) == exp for t, exp in tests)
    e = discord.Embed(title="🩺 Moderation Diagnostics", color=discord.Color.green() if p.moderate_members and p.manage_messages else discord.Color.red())
    e.add_field(name="Bot permissions", value="\n".join(lines), inline=True)
    e.add_field(name="Role hierarchy", value=f"Bot top role: **{me.top_role.name}** (#{me.top_role.position})\n"
                                              f"Mod/Admin roles bot se UPAR: {len(above)}\n"
                                              f"Members jinhe bot timeout NAHI kar sakta: **{higher}** (admins: {admins})\n"
                                              f"_Discord admins/owner ko kabhi timeout nahi karta; test kisi normal member se karein._", inline=True)
    e.add_field(name="Gemini AI", value=f"Keys: **{len(ai.clients)}** ({ai.status()})\nAI moderation: {'ON' if cfg['ai_mod'] and ai.clients else 'OFF (sirf local filter)'}\n"
                                        f"Answers: {'ON' if cfg['ai_answer'] else 'OFF'}", inline=False)
    e.add_field(name="Config", value=f"Moderation: {'ON' if cfg['mod_enabled'] and cfg['automod'] else 'OFF'} | Staff exempt: {cfg['exempt_staff']}\n"
                                     f"Min confidence: {cfg['min_conf']} | Ladder: {cfg.get('timeout_ladder') or DEFAULT_LADDER} min\n"
                                     f"Log channel: {'<#%s>' % cfg['log_channel'] if cfg['log_channel'] else '❌ set nahi (/setlog)'}\n"
                                     f"Exempt channels: {len(cfg['exempt_channels'])} | Whitelist: {len(cfg['whitelist'])}", inline=False)
    e.add_field(name="Self-test", value="✅ Gali lexicon theek chal raha hai" if ok else "❌ Lexicon self-test fail", inline=False)
    hits = sum(empty_content_hits.values())
    if hits >= 10:
        e.add_field(name="❌ Message Content Intent OFF lagta hai", value="Developer Portal → Bot → **Message Content Intent** ON karein, warna bot message nahi parh sakta.", inline=False)
    return e


@bot.tree.command(name="modcheck", description="[Admin] Moderation diagnostics (permissions, hierarchy, AI, config)")
@admin_or_owner()
async def cmd_modcheck(i: discord.Interaction):
    await i.response.send_message(embed=mod_diagnostics(i.guild), ephemeral=True)


@bot.tree.command(name="modtest", description="[Admin] Text ka moderation verdict dekhein (koi action nahi hota)")
@admin_or_owner()
async def cmd_modtest(i: discord.Interaction, text: str):
    await i.response.defer(ephemeral=True)
    targeted = is_targeted_text(text)
    v = text_verdict(text, targeted)
    out = [f"**Local:** {json.dumps(v, ensure_ascii=False) if v else 'koi violation nahi'}"]
    if ai.clients:
        try:
            raw = await ai.generate(json.dumps([{"i": 0, "author": "test", "channel": "test", "text": text, "local_hint": (v or {}).get("reason")}], ensure_ascii=False),
                                    system=judge_system(i.guild, store.g(i.guild.id)), json_mode=True)
            out.append(f"**Gemini:** {raw[:900]}")
        except Exception as e:
            out.append(f"**Gemini error:** {e}")
    else:
        out.append("**Gemini:** key set nahi")
    if v:
        d = decide([], v, store.g(i.guild.id).get("timeout_ladder") or DEFAULT_LADDER, time.time())
        out.append(f"**Pehle offence par action:** {d['action']} {d['minutes'] or ''}")
    await i.followup.send("\n".join(out)[:1900], ephemeral=True)


@bot.tree.command(name="modset", description="[Admin] Moderation settings badlein")
@admin_or_owner()
@app_commands.choices(setting=[
    app_commands.Choice(name="mod_enabled (on/off)", value="mod_enabled"),
    app_commands.Choice(name="ai_mod — Gemini monitoring (on/off)", value="ai_mod"),
    app_commands.Choice(name="ai_answer — sawalon ke jawab (on/off)", value="ai_answer"),
    app_commands.Choice(name="exempt_staff — staff par moderation nahi (on/off)", value="exempt_staff"),
    app_commands.Choice(name="min_conf — confidence 0.5-0.95", value="min_conf"),
    app_commands.Choice(name="timeout_ladder — e.g. 10,30,60,360,1440", value="timeout_ladder"),
])
async def cmd_modset(i: discord.Interaction, setting: app_commands.Choice[str], value: str):
    cfg = store.g(i.guild.id)
    k, v = setting.value, value.strip().lower()
    try:
        if k in ("mod_enabled", "ai_mod", "ai_answer", "exempt_staff"):
            if v not in ("on", "off", "true", "false", "1", "0"):
                raise ValueError("on ya off likhein")
            cfg[k] = v in ("on", "true", "1")
        elif k == "min_conf":
            cfg[k] = max(0.5, min(0.95, float(v)))
        else:
            lad = [max(1, min(40320, int(x))) for x in v.replace(" ", "").split(",") if x]
            if not lad:
                raise ValueError("kam az kam ek number")
            cfg["timeout_ladder"] = lad
    except ValueError as e:
        return await i.response.send_message(f"❌ Ghalat value: {e}", ephemeral=True)
    store.save()
    await send_log(i.guild, "⚙️ Moderation setting", f"`{k}` = `{cfg.get('timeout_ladder') if k == 'timeout_ladder' else cfg[k]}` by {i.user}", key="owner")
    await i.response.send_message(f"✅ `{k}` update ho gaya.", ephemeral=True)


@bot.tree.command(name="modchannel", description="[Admin] Channel ko moderation se exempt karein / dobara shamil karein")
@admin_or_owner()
@app_commands.choices(mode=[app_commands.Choice(name="exempt", value="exempt"), app_commands.Choice(name="include", value="include")])
async def cmd_modchannel(i: discord.Interaction, channel: discord.TextChannel, mode: app_commands.Choice[str]):
    cfg = store.g(i.guild.id)
    if mode.value == "exempt" and channel.id not in cfg["exempt_channels"]:
        cfg["exempt_channels"].append(channel.id)
    elif mode.value == "include" and channel.id in cfg["exempt_channels"]:
        cfg["exempt_channels"].remove(channel.id)
    store.save()
    await i.response.send_message(f"✅ {channel.mention}: {mode.value}", ephemeral=True)


@bot.tree.command(name="modcases", description="[Staff] Moderation cases dekhein")
@app_commands.checks.has_permissions(moderate_members=True)
async def cmd_modcases(i: discord.Interaction, member: discord.Member = None, count: int = 10):
    cfg = store.g(i.guild.id)
    cases = [c for c in cfg["cases"] if member is None or c["user"] == member.id][-max(1, min(count, 20)):]
    if not cases:
        return await i.response.send_message("Koi case nahi.", ephemeral=True)
    txt = "\n".join(f"`#{c['id']}` <t:{c['t']}:R> <@{c['user']}> **{c['action']}** `{c['cat']}` sev{c['sev']} ({c['conf']}) — {c['reason'][:70]}"
                    for c in reversed(cases))
    await i.response.send_message(txt[:1900], ephemeral=True)


@bot.tree.command(name="setrules", description="[Admin] Server rules set karein (AI inhi se jawab deta hai)")
@admin_or_owner()
async def cmd_setrules(i: discord.Interaction, rules: str):
    store.g(i.guild.id)["rules"] = rules.replace("\\n", "\n")[:1800]
    store.save()
    await i.response.send_message("✅ Rules save ho gaye.", ephemeral=True)


@bot.tree.command(name="rules", description="Server rules dekhein")
async def cmd_rules(i: discord.Interaction):
    e = discord.Embed(title=f"📜 {i.guild.name} — Rules", description=store.g(i.guild.id).get("rules") or DEFAULT_RULES,
                      color=discord.Color.blurple())
    await i.response.send_message(embed=e)


# ---------------- Welcome / Daily report extras ----------------
async def welcome_line(member):
    fallback = f"{member.mention}, **{member.guild.name}** me khush aamdeed! 🎉\nAap hamare **{member.guild.member_count}** wein member hain."
    if not ai.clients:
        return fallback
    try:
        t = await ai.generate(f"Naye member '{member.display_name}' ke liye server '{member.guild.name}' me ek chhota, dostana welcome "
                              f"(max 2 lines) Roman Urdu me likho. Emoji ke sath. Sirf message likho.", temperature=0.8)
        t = t.strip()[:300]
        return f"{member.mention} {t}" if t else fallback
    except Exception:
        return fallback


async def send_daily_report(guild):
    cfg = store.g(guild.id)
    await send_log(guild, "📊 Daily Report", report_text(guild, 1), discord.Color.blurple())
    day = time.time() - 86400
    cases = [c for c in cfg["cases"] if c["t"] >= day and c["cat"] != "owner"]
    by_user = defaultdict(int)
    for c in cases:
        by_user[c["user"]] += 1
    top = sorted(by_user.items(), key=lambda x: -x[1])[:5]
    txt = "\n".join(f"<@{u}> — {n} offences" for u, n in top) or "Koi nahi 🎉"
    suggestion = ""
    if ai.clients:
        try:
            ctr = cfg["counters"].get(today_key(), {})
            suggestion = await ai.generate(
                "Discord server ke daily numbers: " + json.dumps({"cases_24h": len(cases), "top_offenders": len(top), "counters": ctr,
                                                                 "open_tickets": sum(1 for t in cfg["tickets"].values() if t["status"] == "open"),
                                                                 "missing_config": [k for k in ("log_channel", "welcome_channel", "autorole") if not cfg[k]]}) +
                "\nRoman Urdu me 3 chhote bullet points me server behtar banane ke mashwaray do. Sirf diye gaye data par.", temperature=0.5)
        except Exception as e:
            log.warning("daily suggestion fail: %s", e)
    await send_log(guild, "🚩 Troublemakers (24h)", txt + (f"\n\n💡 **Suggestions**\n{suggestion[:900]}" if suggestion else ""),
                   discord.Color.orange())


def ensure_loops():
    for lp in (maintenance_loop, mc_loop, daily_loop):
        if not lp.is_running():
            try:
                lp.start()
                log.warning("Loop %s dobara start kiya", lp.coro.__name__)
            except RuntimeError:
                pass


# =====================================================================
#  RUN
# =====================================================================
if __name__ == "__main__":
    if DISCORD_TOKEN.startswith("YAHAN"):
        raise SystemExit("bot.py me DISCORD_TOKEN daalein (ya environment variable set karein).")
    if not ai.clients:
        log.warning("Koi Gemini key set nahi — AI features band rahenge.")
    bot.run(DISCORD_TOKEN, log_handler=None)
