"""
DC Manager AI / Lost_Gang Manager (Jarvis) - Discord Server Manager
Python 3 + discord.py + Gemini (2 API keys, automatic failover)

Secrets sirf environment variables se aate hain:
  DISCORD_TOKEN, OWNER_ID
  GEMINI_API_KEY_1 .. GEMINI_API_KEY_4 (ek key fail/limit ho to agli try hoti hai; kam keys bhi chalti hain)
Optional:
  GEMINI_MODEL / GEMINI_FALLBACK_MODEL / GEMINI_THINKING / GEMINI_RPM (ya AI_RPM)
"""
import os, sys, json, time, re, io, random, asyncio, shutil, datetime as dt, base64, uuid, unicodedata
from collections import defaultdict, deque, Counter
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


def env_int(name, default):
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


# ----------------------------------------------------------------- Gemini config
GEMINI_BASE = os.getenv("GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta/models").rstrip("/")
DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
GEMINI_FALLBACK = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash").strip()
GEMINI_THINKING = (os.getenv("GEMINI_THINKING", "low").strip().lower())
if GEMINI_THINKING in ("off", "none", "no", "0"):
    GEMINI_THINKING = ""
AI_RPM = max(1, env_int("AI_RPM", 5))


def _usable(m):
    # gemini-2.0-* Google ne June 2026 me band kar diye; unhein kabhi use nahi karte.
    if m.startswith("gemini-2.0"):
        print(f"WARNING: model '{m}' band ho chuka hai, use ignore kar raha hoon.")
        return False
    return bool(m)


AI_MODELS = [m for m in dict.fromkeys([GEMINI_MODEL, GEMINI_FALLBACK, "gemini-3.5-flash-lite"]) if _usable(m)]
if not AI_MODELS:
    AI_MODELS = [DEFAULT_MODEL]

# ----------------------------------------------------------------- Gemini config (2 API keys, automatic failover)
GEMINI_RPM = max(1, env_int("GEMINI_RPM", AI_RPM))
def _load_gemini_keys():
    found, seen = [], set()
    for n, name in enumerate(("GEMINI_API_KEY_1", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3", "GEMINI_API_KEY_4"), start=1):
        value = os.getenv(name, "").strip()
        if value and value not in seen:
            seen.add(value)
            found.append({"n": n, "key": value, "label": f"Gemini key {n}"})
    return found
GEMINI_KEYS = _load_gemini_keys()

# ----------------------------------------------------------------- storage
INCIDENT_CAP = 3000      # kitne purane incidents report ke liye yaad rakhne hain
HOURLY_CAP = 24 * 14     # 14 din ka ghanta-war activity data

# Owner ke custom settings (panel se badalti hain). Naya key add karna ho to yahin add karo.
SETTING_DEFAULTS = {
    "react_abuse": True,          # gaali par reaction lagao
    "dm_moderation_notice": True, # warning/timeout ki private DM member ko
    "delete_abusive": True,      # gaali wala message delete karo (NSFW/spam/link hamesha delete hote hain)
    "nsfw_filter": True,
    "nsfw_image_scan": False,     # AI se images check (API use hoti hai, isliye default band)
    "link_filter": True,          # naye member (1 din se kam) ke links
    "levelup_msgs": True,
    "include_owner": True,        # owner ko bhi reports/alerts milen
    "ai_analysis": True,          # report ka analysis AI se likhwao
    "fight_public_reply": False,  # jhagre par channel me "thanda karo" message
    "daily_dm": False,            # purani roz ki report bhi DM me
    "talk_mode": "active",       # mention = sirf ping/naam/reply par | active = purana behavior
    "alert_level": "all",         # all | important | off
    "warns_before_timeout": 1,       # 2 warnings; 3rd violation par timeout
    "timeout_minutes": 60,
    "max_timeout_minutes": 1440,
    "warn_expiry_days": 30,       # 0 = warning kabhi expire nahi
    "chat_everywhere": True,      # chat channel set na ho tab bhi har text channel me natural baat-cheet
    "return_report": True,        # owner wapas aaye to naya moderation report DM me
    "kick_suggest_after": 2,      # itne timeouts ke baad owner se KICK ki permission mango (0 = band)
    "ban_suggest_after": 3,       # itne timeouts ke baad owner se ban ki permission mango (0 = band)
    "report_hours": 10,           # analysis report har itne ghante (0 = band)
    "burst_limit": 5,
    "burst_window_min": 10,
    "tz_offset": 5,               # Pakistan = UTC+5
    "report_recipients": [],
    "alert_recipients": [],
    "custom_words": [],
    "allow_words": [],
}
SETTING_LIMITS = {
    "warns_before_timeout": (0, 20), "timeout_minutes": (1, 1440), "max_timeout_minutes": (1, 40320),
    "warn_expiry_days": (0, 365), "ban_suggest_after": (0, 50), "kick_suggest_after": (0, 50), "report_hours": (0, 168),
    "burst_limit": (1, 50), "burst_window_min": (1, 120), "tz_offset": (-12, 14),
}
SETTING_CHOICES = {"talk_mode": ("mention", "active"), "alert_level": ("all", "important", "off")}


def clean_settings(raw):
    """Settings ko validate karta hai; galat value ho to default laga deta hai."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for key, default in SETTING_DEFAULTS.items():
        val = raw.get(key, default)
        if isinstance(default, bool):
            val = val if isinstance(val, bool) else default
        elif key in SETTING_CHOICES:
            val = val if val in SETTING_CHOICES[key] else default
        elif isinstance(default, int):
            lo, hi = SETTING_LIMITS[key]
            val = max(lo, min(hi, val)) if isinstance(val, int) and not isinstance(val, bool) else default
        elif isinstance(default, list):
            if not isinstance(val, list):
                val = []
            elif key.endswith("_recipients"):
                val = [x for x in val if isinstance(x, int) and not isinstance(x, bool) and x > 0][:10]
            else:
                val = [str(x).strip().lower()[:40] for x in val if str(x).strip()][:200]
        out[key] = val
    return out


DATA_FILE = os.getenv("DATA_FILE", "salar_data.json").strip() or "salar_data.json"   # persistent volume par e.g. /data/salar_data.json
try:
    os.makedirs(os.path.dirname(os.path.abspath(DATA_FILE)), exist_ok=True)
except OSError as _e:
    print("WARNING: data folder nahi ban saka:", _e)
DEFAULTS = {
    "log_channel": None, "welcome_channel": None, "auto_role": None,
    "temp_vc_trigger": None, "temp_vcs": [], "chat_channels": [],
    "automod": True,
    "leave_channel": None, "levelup_channel": None, "ticket_category": None,
    "staff_role": None, "level_roles": {}, "xp": {},
    "rules": "1. Respect everyone.\n2. No gaali-galoch.\n3. No spam.\n4. No ads/links without permission.\n5. Owner aur mods ki baat maano.",
    "warnings": {}, "channel_activity": {},
    "stats": {"messages": 0, "joins": 0, "leaves": 0, "warns": 0, "timeouts": 0, "deleted": 0},
    "ai_memory": {}, "undo_history": [],
    # naye keys (purane data ke saath compatible; load() unhein khud add kar deta hai)
    "pending_approvals": {}, "afk": {}, "announce_channel": None,
    "scheduled_announcements": [],
    # moderation/report system (naya)
    "settings": {}, "incidents": [], "hourly": {}, "last_report_at": 0, "owner_upto": 0, "migr_v": 0,
}


def fresh_defaults():
    return json.loads(json.dumps(DEFAULTS))


def _copy_default(value):
    return json.loads(json.dumps(value))


_loaded_from_backup = False
_data_recovery_blocked = False


def sanitize_data(raw):
    """Existing data ko preserve karte hue har known section ki type validate karo."""
    if not isinstance(raw, dict):
        raw = {}
    clean_data = dict(raw)  # new top-level mapping; save() can safely replace the live dict
    for key, default in DEFAULTS.items():
        value = clean_data.get(key, _copy_default(default))
        if isinstance(default, dict) and not isinstance(value, dict):
            value = _copy_default(default)
        elif isinstance(default, list) and not isinstance(value, list):
            value = _copy_default(default)
        elif default is None and value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            value = None
        elif isinstance(default, bool) and not isinstance(value, bool):
            value = default
        elif isinstance(default, str) and not isinstance(value, str):
            value = default
        clean_data[key] = value

    # Nested stats must be a dictionary with safe integer counters.
    stats = clean_data.get("stats")
    if not isinstance(stats, dict):
        stats = _copy_default(DEFAULTS["stats"])
    for key, default in DEFAULTS["stats"].items():
        value = stats.get(key, default)
        stats[key] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default
    clean_data["stats"] = stats

    # Keep valid records; discard only malformed individual entries.
    clean_data["temp_vcs"] = [x for x in clean_data["temp_vcs"] if isinstance(x, int) and not isinstance(x, bool) and x > 0]
    clean_data["chat_channels"] = [x for x in clean_data["chat_channels"] if isinstance(x, int) and not isinstance(x, bool) and x > 0]
    clean_data["scheduled_announcements"] = [
        x for x in clean_data["scheduled_announcements"]
        if isinstance(x, dict) and all(k in x for k in ("id", "guild_id", "channel_id", "text", "at"))
        and isinstance(x.get("id"), int) and isinstance(x.get("guild_id"), int)
        and isinstance(x.get("channel_id"), int) and isinstance(x.get("text"), str)
        and isinstance(x.get("at"), int)
    ]
    clean_data["undo_history"] = [
        {**x, "created": [it for it in x.get("created", []) if isinstance(it, dict)],
         "irreversible": [str(v)[:300] for v in x.get("irreversible", [])]}
        for x in clean_data["undo_history"]
        if isinstance(x, dict) and isinstance(x.get("guild_id"), int)
        and isinstance(x.get("created", []), list)
        and isinstance(x.get("irreversible", []), list)
    ][-50:]
    valid_approvals = {}
    for key, entry in clean_data["pending_approvals"].items():
        if not (isinstance(entry, dict) and isinstance(entry.get("guild_id"), int)
                and isinstance(entry.get("channel_id"), int) and isinstance(entry.get("message_id"), int)
                and isinstance(entry.get("plan"), dict) and isinstance(entry["plan"].get("actions"), list)):
            continue
        plan = dict(entry["plan"])
        plan["summary"] = str(plan.get("summary") or "Server plan")[:400]
        plan["actions"] = [a for a in plan["actions"] if isinstance(a, dict) and isinstance(a.get("action"), str)]
        entry = dict(entry)
        entry["plan"] = plan
        entry["status"] = entry.get("status") if entry.get("status") in ("pending", "executing", "interrupted") else "pending"
        entry["plan_id"] = str(entry.get("plan_id") or "")[:16].upper()
        valid_approvals[str(key)] = entry
    clean_data["pending_approvals"] = valid_approvals
    clean_data["afk"] = {
        str(k): {"reason": str(v.get("reason") or "AFK")[:100], "since": int(v["since"])}
        for k, v in clean_data["afk"].items()
        if isinstance(v, dict) and isinstance(v.get("since"), (int, float))
    }
    clean_data["xp"] = {
        str(k): {"xp": max(0, int(v.get("xp", 0))), "level": max(0, int(v.get("level", 0)))}
        for k, v in clean_data["xp"].items()
        if isinstance(v, dict) and str(v.get("xp", 0)).lstrip("-").isdigit()
        and str(v.get("level", 0)).lstrip("-").isdigit()
    }
    clean_data["warnings"] = {
        str(k): [w for w in v if isinstance(w, dict)]
        for k, v in clean_data["warnings"].items() if isinstance(v, list)
    }
    clean_data["ai_memory"] = {
        str(k): [m for m in v[-10:] if isinstance(m, dict) and m.get("role") in ("user", "assistant", "model")
                 and isinstance(m.get("content"), str)]
        for k, v in clean_data["ai_memory"].items() if isinstance(v, list)
    }
    clean_data["level_roles"] = {str(k): v for k, v in clean_data["level_roles"].items()
                                  if str(k).isdigit() and isinstance(v, int)}
    clean_data["channel_activity"] = {str(k): v for k, v in clean_data["channel_activity"].items()
                                      if str(k).isdigit() and isinstance(v, int) and v >= 0}
    clean_data["settings"] = clean_settings(clean_data.get("settings"))
    incidents = []
    for x in clean_data.get("incidents", []):
        if (isinstance(x, dict) and isinstance(x.get("t"), int) and isinstance(x.get("g"), int)
                and isinstance(x.get("k"), str) and isinstance(x.get("u"), int)):
            incidents.append({"t": x["t"], "g": x["g"], "k": x["k"][:20], "u": x["u"],
                              "n": str(x.get("n", ""))[:40], "c": x["c"] if isinstance(x.get("c"), int) else 0,
                              "a": str(x.get("a", ""))[:40], "d": str(x.get("d", ""))[:120]})
    clean_data["incidents"] = incidents[-INCIDENT_CAP:]
    hourly = {}
    for k, v in clean_data.get("hourly", {}).items():
        if str(k).isdigit() and isinstance(v, dict):
            hourly[str(k)] = {f: (v[f] if isinstance(v.get(f), int) and not isinstance(v.get(f), bool) and v[f] >= 0 else 0)
                              for f in ("m", "j", "l")}
    clean_data["hourly"] = {k: hourly[k] for k in sorted(hourly, key=int)[-HOURLY_CAP:]}
    lra = clean_data.get("last_report_at", 0)
    clean_data["last_report_at"] = int(lra) if isinstance(lra, (int, float)) and not isinstance(lra, bool) and lra >= 0 else 0
    ou = clean_data.get("owner_upto", 0)
    mv = clean_data.get("migr_v", 0)
    clean_data["migr_v"] = int(mv) if isinstance(mv, int) and not isinstance(mv, bool) and mv >= 0 else 0
    clean_data["owner_upto"] = int(ou) if isinstance(ou, (int, float)) and not isinstance(ou, bool) and ou >= 0 else 0
    return clean_data


def load():
    global _loaded_from_backup, _data_recovery_blocked
    any_existing = any(os.path.exists(path) for path in (DATA_FILE, DATA_FILE + ".bak"))
    for path in (DATA_FILE, DATA_FILE + ".bak"):
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, dict):
                raise ValueError("JSON root object/dictionary nahi hai")
            result = sanitize_data(loaded)
            if path != DATA_FILE:
                _loaded_from_backup = True
                print("Main data file kharab thi, backup se load kiya. Valid backup ko overwrite nahi karunga.")
            return result
        except Exception as e:
            print(f"Data file '{path}' parh/validate nahi hui: {e}")
    if any_existing:
        _data_recovery_blocked = True
        print("CRITICAL: Main aur backup data dono invalid. Safety ke liye autosave band; purani files overwrite nahi hongi. Valid data backup restore karo.")
    return fresh_defaults()


_last_bak = 0.0


def save():
    """Atomic save; corrupt source ya valid backup ko kabhi overwrite nahi karta."""
    global _last_bak, _loaded_from_backup
    if _data_recovery_blocked:
        print("Save skipped: data recovery required; existing files protected.")
        return False
    tmp = DATA_FILE + ".tmp"
    try:
        safe_data = sanitize_data(data)
        data.clear()
        data.update(safe_data)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(DATA_FILE) and not _loaded_from_backup and time.time() - _last_bak > 300:
            try:
                shutil.copyfile(DATA_FILE, DATA_FILE + ".bak")
                _last_bak = time.time()
            except OSError:
                pass
        os.replace(tmp, DATA_FILE)
        _loaded_from_backup = False
        return True
    except Exception as e:
        print("Save failed:", repr(e))
        return False


data = load()


def S(name):
    """Custom setting padho (panel se badalti hain)."""
    return data.get("settings", {}).get(name, SETTING_DEFAULTS[name])


def set_setting(name, value):
    cur = dict(data.get("settings") or {})
    cur[name] = value
    data["settings"] = clean_settings(cur)


# ----------------------------------------------------------------- config
# ----------------------------------------------------------------- gaali / NSFW detection
# Words ko custom karna ho to panel ke "Words" button se extra words add karo ya allow-list banao.
ABUSE_WORDS = [
    "madarchod", "madrchod", "maderchod", "madharchod", "behenchod", "bhenchod", "behnchod", "bhnchod",
    "bhosdike", "bhosdi", "bhosda", "bhosdika", "bsdk", "chutiya", "chutiye", "chutia", "chutiyapa",
    "gandu", "gaandu", "gaand", "harami", "haramzada", "haramzadi", "haramkhor", "kamina", "kamine", "kameena",
    "kutta", "kutti", "kutte", "kuttay", "randi", "randwa", "lund", "lauda", "lawda",
    "fuck", "motherfucker", "bitch", "bastard", "asshole", "shit", "dick", "dickhead", "cunt", "whore",
    "slut", "douchebag", "wanker", "twat", "nigger", "nigga", "faggot", "retard",
]
NSFW_WORDS = [
    "porn", "porno", "pornhub", "xvideos", "xnxx", "xhamster", "redtube", "brazzers", "onlyfans", "hentai",
    "nude", "nudes", "blowjob", "handjob", "pussy", "dildo", "masturbate", "masturbation", "orgasm",
    "cumshot", "sexting", "sexchat", "chudai", "chudayi", "chodai", "xxx",
]
NSFW_PHRASES = ["sex video", "sex videos", "sex chat", "sex story", "sex stories", "send nudes",
                "nude pic", "nude pics", "blue film", "porn video"]
URDU_ABUSE = {"حرامی", "حرامزادہ", "رنڈی", "چوتیا", "گانڈو", "مادرچود", "بہنچود", "کمینہ"}

_ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_LEET = {"@": "a", "4": "a", "0": "o", "1": "i", "3": "e", "$": "s", "5": "s", "7": "t"}
_SUFFIXES = ("s", "es", "ed", "er", "ers", "ing", "in", "y", "ty", "z")


def _squash(s):
    """fuuuck -> fuck, kutta -> kuta (dono taraf same rule lagta hai)."""
    return re.sub(r"(.)\1+", r"\1", s)


def _wordset(words):
    out = set(words)
    out.update(_squash(w) for w in words if len(_squash(w)) >= 4)
    return out


ABUSE_SET = _wordset(ABUSE_WORDS)
NSFW_SET = _wordset(NSFW_WORDS)
NSFW_PHRASE_RE = re.compile(r"\b(" + "|".join(re.escape(_squash(p)) for p in NSFW_PHRASES) + r")\b")
ADULT_LINK_RE = re.compile(r"https?://\S*?(porn|xvideo|xnxx|xhamster|redtube|brazzers|onlyfans|hentai|rule34|erome)", re.I)
SPACED_RE = re.compile(r"(?:\b[a-z]\b[\s.\-_*,]*){4,}")


def _deleet(t):
    """m@darchod -> madarchod. Sirf un digits/symbols ko badalta hai jinke paas koi letter ho."""
    out, n = [], len(t)
    for i, ch in enumerate(t):
        if ch in _LEET and ((i > 0 and t[i - 1].isalpha()) or (i + 1 < n and t[i + 1].isalpha())):
            out.append(_LEET[ch])
        else:
            out.append(ch)
    return "".join(out)


def _hit(token, words):
    cands = {token, _squash(token)}
    for c in list(cands):
        for suf in _SUFFIXES:
            if c.endswith(suf) and len(c) - len(suf) >= 3:
                cands.add(c[:-len(suf)])
    return any(c in words for c in cands)


def find_offense(text, nsfw=True):
    """(kind, matched) - kind 'abuse' | 'nsfw' | None. Reaction/warning ke liye turant (bina AI) check."""
    if not text:
        return None, ""
    t = unicodedata.normalize("NFKC", text).translate(_ZW).lower()
    for tok in re.findall(r"[\u0600-\u06ff]+", t):
        if tok in URDU_ABUSE:
            return "abuse", tok
    t = _deleet(t)
    allow = set(S("allow_words"))
    custom = set(S("custom_words"))
    abuse = ABUSE_SET | custom | {_squash(w) for w in custom if len(_squash(w)) >= 4}
    for tok in re.findall(r"[a-z]+", t):
        if tok in allow or _squash(tok) in allow:
            continue
        if _hit(tok, abuse):
            return "abuse", tok
        if nsfw and _hit(tok, NSFW_SET):
            return "nsfw", tok
    for m in SPACED_RE.finditer(t):
        joined = re.sub(r"[^a-z]", "", m.group(0))
        if joined in allow:
            continue
        if _hit(joined, abuse):
            return "abuse", joined
        if nsfw and _hit(joined, NSFW_SET):
            return "nsfw", joined
    if nsfw:
        sq = _squash(re.sub(r"[^a-z]+", " ", t))
        pm = NSFW_PHRASE_RE.search(sq)
        if pm:
            return "nsfw", pm.group(0)
        if ADULT_LINK_RE.search(text):
            return "nsfw", "adult link"
    return None, ""


LINK_RE = re.compile(r"(https?://|discord\.gg/)", re.I)

SPAM_COUNT, SPAM_SECONDS = 5, 6
RAID_JOINS, RAID_SECONDS = 6, 15
NEW_ACCOUNT_DAYS = 3
PROACTIVE_EVERY = 3          # chat channel me itne messages ke baad AI soche
PROACTIVE_COOLDOWN = 15      # chat channel me bot ke khud bolne ke beech kam az kam itne second
FOLLOWUP_WINDOW = 240         # bot ke jawab ke baad usi user ki agli baat itni der tak "baat-cheet" maani jati hai
USER_AI_COOLDOWN = 5         # ek user ke AI messages ke beech kam az kam itne second
NOTICE_COOLDOWN = 90         # AI error ka message ek channel me itni der me ek hi baar
WARN_COOLDOWN = 8            # ek user ko itni der me ek hi warn message

START = time.time()
NO_MENTIONS = discord.AllowedMentions.none()
buf = defaultdict(lambda: deque(maxlen=15))
user_mem = defaultdict(list)  # purana naam; /clear ke liye rakha
spam_hist = defaultdict(lambda: deque(maxlen=SPAM_COUNT))
dup_hist = defaultdict(lambda: deque(maxlen=3))
heat = defaultdict(lambda: deque(maxlen=6))
join_hist = deque(maxlen=RAID_JOINS)
chan_counter = defaultdict(int)
last_proactive = defaultdict(float)
raid_until = 0.0
fight_cooldown = defaultdict(float)
last_warn_at = defaultdict(float)
seen_ids = deque(maxlen=1000)        # duplicate event se bachne ke liye
recent_talk = {}                     # (channel_id, user_id) -> last time bot ne jawab diya
user_ai_last = {}                    # user_id -> last AI use
notice_last = defaultdict(float)     # channel_id -> last AI-error notice
afk_notice_last = {}                 # (channel_id, afk_user_id) -> time
xp_last = {}
bg_tasks = set()
alert_times = deque()                # report_owner ke recent times (burst check)
burst_until = 0.0
ban_suggested = {}                   # member_id -> time (ban ki permission ek din me ek baar)
seen_edits = deque(maxlen=500)
render_lock = None                   # setup_hook me banta hai
_startup_checked = False


def spawn(coro):
    """Background task jo error par traceback print kare (khamosh na marey)."""
    t = asyncio.create_task(coro)
    bg_tasks.add(t)

    def _done(task):
        bg_tasks.discard(task)
        if not task.cancelled() and task.exception():
            print("Background task error:", repr(task.exception()))
    t.add_done_callback(_done)
    return t


def bump_hourly(field):
    """Ghante-war activity (messages/joins/leaves) - 10 ghante ki report isi se banti hai."""
    key = str(int(time.time() // 3600))
    h = data["hourly"].setdefault(key, {"m": 0, "j": 0, "l": 0})
    h[field] = h.get(field, 0) + 1


def pick(lines):
    return random.choice(lines)


def fmt_dur(sec):
    sec = int(max(0, sec))
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, _ = divmod(r, 60)
    parts = []
    if d:
        parts.append(f"{d} din")
    if h:
        parts.append(f"{h} ghanta")
    if m or not parts:
        parts.append(f"{m} minute")
    return " ".join(parts)


def persona(guild):
    name = guild.name if guild else "server"
    return (
        f"Tum Jarvis ho (DC Manager AI / Lost_Gang Manager), Discord server '{name}' ke AI manager. "
        "Tumhari zimmedari: members ki help, server ko organize karna, owner/admin ke instructions follow karna. "
        "Tum friendly, samajhdaar aur thoda desi ho. Members ki language (Roman Urdu/Hinglish/English) me chhota jawab do "
        "(1-4 lines). Gaali kabhi mat do. Robot ki tarah mat likho: ek normal dost ki tarah casual likho, "
        "'main ek AI hoon' ya 'kaise madad kar sakta hoon' jaise formal jumle mat use karo, emojis kam, "
        "kabhi kabhi chhota sa mazaaq. Ek hi baat repeat mat karo.\n"
        f"Server rules:\n{data['rules']}\n"
        "Agar kisi ko moderator action chahiye ya serious masla ho to bolo ke Owner ko report "
        "kar diya jayega. Kisi ko ban/kick karne ka wada khud se mat karo."
    )


# ----------------------------------------------------------------- Gemini client
class AIError(Exception):
    """AI call fail hui. kind: config|quota|busy|model|auth|overload|network|empty|other"""

    def __init__(self, kind, detail=""):
        super().__init__(kind)
        self.kind = kind
        self.detail = detail

    @property
    def user_msg(self):
        return {
            "config": "AI abhi set nahi hai (GEMINI_API_KEY_1..4 nahi mili). Owner `/jarvis aitest` chalaye.",
            "quota": "AI ki limit abhi poori hai, thori der baad try karo. Owner `/jarvis aitest` se dekh sakta hai.",
            "busy": "Thora ruko, ek minute me AI requests ki limit poori ho gayi. Chand second baad dobara poochho.",
            "model": "AI ka model abhi available nahi hai. Owner `/jarvis aitest` se wajah dekh sakta hai.",
            "auth": "AI ki API key ya permission me masla hai. Owner `/jarvis aitest` se wajah dekh sakta hai.",
            "overload": "AI abhi busy hai, thori der baad dobara try karo.",
            "network": "AI tak pohanch nahi paya (network masla). Thori der baad try karo.",
            "empty": "AI ne is dafa koi jawab nahi diya. Dobara try karo.",
        }.get(self.kind, "AI abhi jawab nahi de saka. Owner `/jarvis aitest` se wajah dekh sakta hai.")


ai_calls = defaultdict(deque)   # key number -> Gemini HTTP requests ke time (local RPM limiter, har key ka alag)
model_block = {}            # (key number, model) -> (until_time, reason)
no_thinking = set()         # jin models ne thinkingConfig reject kiya
last_ai_error = ""
last_ok_model = None
model_check_result = "abhi check nahi hua"
ai_sem = None               # setup_hook me banta hai
_session = None


def http():
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    return _session


def _retry_seconds(result, status_text):
    blob = json.dumps(result) if isinstance(result, dict) else str(result)
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', blob) or re.search(r"retry in (\d+(?:\.\d+)?)s", blob, re.I)
    if m:
        return min(max(float(m.group(1)), 5), 900)
    if "perday" in blob.lower().replace("_", "").replace(" ", ""):
        return 1800
    return 60


def _extract_text(result):
    """(text, reason) - thought parts ko ignore karta hai."""
    if not isinstance(result, dict):
        return None, "invalid response"
    cands = result.get("candidates") or []
    if not cands:
        fb = (result.get("promptFeedback") or {}).get("blockReason")
        return None, f"Gemini ne request block ki ({fb})" if fb else "Gemini ne koi candidate nahi diya"
    c = cands[0]
    parts = ((c.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if p.get("text") and not p.get("thought")).strip()
    if text:
        return text, ""
    return None, f"khali jawab (finishReason={c.get('finishReason', '?')})"


async def _ask_gemini(system, messages, max_tokens=400, image_parts=None, json_mode=False, api_key=None, key_n=1):
    """Gemini generateContent. Text return karta hai ya AIError raise karta hai. Fake jawab kabhi nahi."""
    global last_ai_error, last_ok_model
    if not api_key:
        last_ai_error = "Gemini API key missing (GEMINI_API_KEY_1 .. GEMINI_API_KEY_4)"
        raise AIError("config", last_ai_error)

    msgs = [m for m in messages if str(m.get("content", "")).strip()]
    while msgs and msgs[0]["role"] != "user":   # Gemini history user se shuru honi chahiye
        msgs.pop(0)
    if not msgs:
        raise AIError("other", "empty conversation")
    contents = []
    for n, m in enumerate(msgs):
        parts = [{"text": str(m["content"])}]
        if n == len(msgs) - 1 and image_parts:
            parts.extend(image_parts)
        contents.append({"role": "user" if m["role"] == "user" else "model", "parts": parts})

    problems = []      # [(kind, text)]
    async with ai_sem:
        for model in AI_MODELS:
            now = time.time()
            bkey = (key_n, model)
            until, why = model_block.get(bkey, (0, ""))
            if until > now:
                problems.append((why.split("|")[0], f"key{key_n} {model}: {why.split('|')[1]} (~{int(until - now)}s baad dobara)"))
                continue
            calls = ai_calls[key_n]
            while calls and now - calls[0] > 60:
                calls.popleft()
            if len(calls) >= GEMINI_RPM:
                problems.append(("busy", f"key{key_n}: local limit, ek minute me {GEMINI_RPM} se zyada requests nahi bhejta"))
                break

            for attempt in (1, 2):
                # Gemini 3.x deprecated temperature/topK/topP; thinkingLevel controls reasoning.
                gen = {"maxOutputTokens": min(max_tokens + 1500, 8192)}
                if json_mode:
                    gen["responseMimeType"] = "application/json"
                if GEMINI_THINKING and model not in no_thinking:
                    gen["thinkingConfig"] = {"thinkingLevel": GEMINI_THINKING}
                body = {"system_instruction": {"parts": [{"text": system}]},
                        "contents": contents, "generationConfig": gen}
                calls.append(time.time())
                try:
                    async with http().post(f"{GEMINI_BASE}/{model}:generateContent", json=body,
                                           headers={"x-goog-api-key": api_key}) as r:
                        status = r.status
                        try:
                            result = await r.json(content_type=None)
                        except Exception:
                            result = {"error": {"message": (await r.text())[:200]}}
                except asyncio.TimeoutError:
                    model_block[bkey] = (time.time() + 45, "network|Gemini ne time par jawab nahi diya")
                    problems.append(("network", f"key{key_n} {model}: timeout"))
                    break
                except aiohttp.ClientError as e:
                    model_block[bkey] = (time.time() + 15, f"network|{type(e).__name__}")
                    problems.append(("network", f"key{key_n} {model}: network error {type(e).__name__}"))
                    break

                if status == 200:
                    text, reason = _extract_text(result)
                    if text:
                        last_ok_model = model
                        last_ai_error = ""
                        model_block.pop(bkey, None)
                        return text
                    problems.append(("empty", f"key{key_n} {model}: {reason}"))
                    break

                err = ((result.get("error") or {}).get("message", "") if isinstance(result, dict) else str(result))
                err = " ".join(err.split())[:200]
                if status == 400 and attempt == 1 and "thinking" in err.lower() and model not in no_thinking:
                    no_thinking.add(model)      # is model ko thinkingConfig pasand nahi, bina uske dobara
                    continue
                if status in (401, 403) or (status == 400 and "api key" in err.lower()):
                    detail = f"key{key_n} {model} -> HTTP {status}: {err}"
                    last_ai_error = detail
                    print(f"Gemini auth error (key {key_n}):", detail)
                    raise AIError("auth", detail)
                if status == 429:
                    wait = _retry_seconds(result, err)
                    model_block[bkey] = (time.time() + wait, "quota|quota/rate limit")
                    problems.append(("quota", f"key{key_n} {model} -> HTTP 429: {err or 'quota khatam'}"))
                elif status == 404:
                    model_block[bkey] = (time.time() + 600, "model|model nahi mila")
                    problems.append(("model", f"key{key_n} {model} -> HTTP 404: {err or 'model nahi mila'}"))
                elif status in (500, 502, 503, 504):
                    if attempt == 1:
                        await asyncio.sleep(1.5)     # Google spike aksar 1-2 second me khatam ho jata hai
                        continue
                    model_block[bkey] = (time.time() + 20, "overload|Gemini busy")
                    problems.append(("overload", f"key{key_n} {model} -> HTTP {status}: {err or 'server busy'}"))
                else:
                    problems.append(("other", f"key{key_n} {model} -> HTTP {status}: {err}"))
                break

    last_ai_error = " | ".join(t for _, t in problems)[:700] or "pata nahi"
    print("Gemini error:", last_ai_error)
    raise AIError(problems[0][0] if problems else "other", last_ai_error)


def _ai_chain(only=None):
    """Key order: 1 -> 2 -> 3 -> 4. only='gemini1'..'gemini4' sirf /jarvis aitest ke liye."""
    if only in ("gemini1", "gemini2", "gemini3", "gemini4"):
        n = int(only[-1])
        return [k for k in GEMINI_KEYS if k["n"] == n]
    return list(GEMINI_KEYS)


def ai_available():
    return bool(GEMINI_KEYS)


def ai_status_lines():
    """Key values kabhi nahi dikhate; sirf configured/not configured."""
    lines = []
    for n in (1, 2, 3, 4):
        slot = next((k for k in GEMINI_KEYS if k["n"] == n), None)
        if not slot:
            lines.append(f"Gemini key {n}: ❌ set nahi")
            continue
        used = len([t for t in ai_calls[n] if time.time() - t <= 60])
        blocked = [f"{m} (~{int(u - time.time())}s)" for (kn, m), (u, _) in model_block.items()
                   if kn == n and u > time.time()]
        lines.append(f"Gemini key {n}: ✅ set | {used}/{GEMINI_RPM} req/min" + (f" | blocked: {', '.join(blocked)}" if blocked else ""))
    lines.append(f"Model: {last_ok_model or AI_MODELS[0]}")
    return lines


async def ask_ai(system, messages, max_tokens=400, image_parts=None, json_mode=False, only=None):
    """Key 1 -> fail ho to key 2 -> 3 -> 4 -> sab fail ho to AIError. Koi infinite retry nahi (har key max 1 baar)."""
    global last_ai_error
    chain = _ai_chain(only)
    if not chain:
        last_ai_error = "Gemini API key nahi mili (GEMINI_API_KEY_1 .. GEMINI_API_KEY_4)"
        raise AIError("config", last_ai_error)
    errors = []
    started = time.time()
    for slot in chain:
        if errors and time.time() - started > 25:
            break                          # bahut der ho gayi: user ko lamba intezar nahi karate
        try:
            return await _ask_gemini(system, messages, max_tokens, image_parts, json_mode,
                                     api_key=slot["key"], key_n=slot["n"])
        except AIError as e:
            errors.append(e)
            if len(chain) > 1 and slot is not chain[-1]:
                print(f"Gemini key {slot['n']} fail ({e.kind}); key {chain[chain.index(slot) + 1]['n']} try kar raha hoon.")
    last_ai_error = " | ".join((e.detail or e.kind) for e in errors)[:700] or "pata nahi"
    # sab keys fail: clear error; agar sirf ek kind hai to wahi, warna "other"-style generic
    kinds = {e.kind for e in errors}
    kind = errors[0].kind if len(kinds) == 1 else ("quota" if "quota" in kinds else errors[-1].kind)
    raise AIError(kind, f"Saari {len(chain)} Gemini keys fail: {last_ai_error}" if len(chain) > 1 else last_ai_error)


async def check_model_once():
    """Startup par har key + model check (models.get free call hai, tokens kharch nahi hote)."""
    global model_check_result
    lines = []
    for slot in GEMINI_KEYS:
        for model in AI_MODELS:
            try:
                async with http().get(f"{GEMINI_BASE}/{model}", headers={"x-goog-api-key": slot["key"]}) as r:
                    try:
                        j = await r.json(content_type=None)
                    except Exception:
                        j = {}
                    if r.status == 200:
                        ok = "generateContent" in (j.get("supportedGenerationMethods") or ["generateContent"])
                        lines.append(f"key{slot['n']} {model}: OK" if ok else f"key{slot['n']} {model}: generateContent support nahi")
                    else:
                        msg = " ".join(((j.get("error") or {}).get("message", "")).split())[:120] if isinstance(j, dict) else ""
                        lines.append(f"key{slot['n']} {model}: HTTP {r.status} {msg}")
            except Exception as e:
                lines.append(f"key{slot['n']} {model}: check fail ({type(e).__name__})")
    model_check_result = " | ".join(lines) or "koi Gemini key nahi hai"
    print("Model check:", model_check_result)


def ai_notice_ok(cid):
    now = time.time()
    if now - notice_last[cid] < NOTICE_COOLDOWN:
        return False
    notice_last[cid] = now
    return True


def user_ai_ok(uid):
    now = time.time()
    if now - user_ai_last.get(uid, 0) < USER_AI_COOLDOWN:
        return False
    user_ai_last[uid] = now
    return True


# ----------------------------------------------------------------- bot
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True
intents.presences = os.getenv("PRESENCE_INTENT", "0").strip() == "1"   # sirf tab 1 karo jab Developer Portal me Presence Intent ON ho


async def start_web():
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
        global ai_sem, render_lock
        ai_sem = asyncio.Semaphore(2)
        render_lock = asyncio.Lock()
        await start_web()
        await self.tree.sync()
        daily_report.start()
        autosave.start()
        announce_loop.start()
        report_loop.start()
        self.add_view(TicketPanel())
        self.add_view(CloseView())
        self.add_view(ApprovalView())

    async def close(self):
        save()
        if _session and not _session.closed:
            await _session.close()
        await super().close()


bot = Salar()


def is_owner(i: discord.Interaction):
    return i.user.id == OWNER_ID


def is_admin_member(m):
    return m.id == OWNER_ID or bool(getattr(m, "guild_permissions", None) and m.guild_permissions.administrator)


@bot.tree.error
async def on_cmd_error(i: discord.Interaction, err):
    msg = "🔒 Ye command sirf Owner ke liye hai." if isinstance(err, app_commands.CheckFailure) \
        else "⚠️ Kuch masla ho gaya."
    if not isinstance(err, app_commands.CheckFailure):
        print("Command error:", repr(err))
    try:
        if i.response.is_done():
            await i.followup.send(msg, ephemeral=True)
        else:
            await i.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


# ----------------------------------------------------------------- reporting
async def log_send(guild, **kw):
    cid = data["log_channel"]
    ch = guild.get_channel(cid) if cid else None
    if ch:
        try:
            await ch.send(**kw)
        except discord.HTTPException:
            pass


def recipients_ids(kind):
    """Kis kis ko DM jayegi. kind = 'alert' (turant) ya 'report' (analysis). Panel se custom hota hai."""
    ids = list(S("alert_recipients" if kind == "alert" else "report_recipients"))
    if S("include_owner") or not ids:
        ids.insert(0, OWNER_ID)
    return list(dict.fromkeys(ids))


async def dm_many(user_ids, make):
    """Har user ko DM. make() har baar naye kwargs deta hai (File ek hi baar use ho sakti hai). Fail hue ids return."""
    failed = []
    for uid in user_ids:
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(**make())
        except Exception as e:
            failed.append(uid)
            print(f"DM fail {uid}: {type(e).__name__} {e}")
        await asyncio.sleep(0.4)
    return failed


async def dm_text(user_ids, text):
    return await dm_many(user_ids, lambda: {"content": text[:1900], "allowed_mentions": NO_MENTIONS})


def log_incident(guild, kind, member, channel, action, detail=""):
    """Har moderation event yahan likha jata hai; report/chart isi se bante hain."""
    inc = data.setdefault("incidents", [])
    inc.append({"t": int(time.time()), "g": guild.id if guild else 0, "k": kind,
                "u": member.id if member else 0, "n": clean(getattr(member, "display_name", "") or "", 40),
                "c": channel.id if channel is not None and getattr(channel, "guild", None) else 0, "a": action[:40], "d": clean(detail, 120)})
    if len(inc) > INCIDENT_CAP + 200:
        del inc[:len(inc) - INCIDENT_CAP]


async def report_owner(guild, title, member, channel, problem, action, color=0xE74C3C, force=False):
    """Alert: log channel + DM (owner + jin members ko panel me chuna). Bohat zyada ho to sirf chart bhejta hai."""
    global burst_until
    e = discord.Embed(title=f"🚨 {title}", color=color, timestamp=dt.datetime.now(dt.timezone.utc))
    e.add_field(name="Member", value=f"{member} (`{member.id}`)" if member else "N/A", inline=False)
    e.add_field(name="Channel", value=channel.mention if channel else "N/A", inline=True)
    e.add_field(name="Problem", value=problem[:1000], inline=False)
    e.add_field(name="Lost_Gang Manager ka action", value=action[:500], inline=False)
    await log_send(guild, embed=e)
    if S("alert_level") == "off" and not force:
        return
    now = time.time()
    window = S("burst_window_min") * 60
    alert_times.append(now)
    while alert_times and now - alert_times[0] > window:
        alert_times.popleft()
    if not force:
        if now < burst_until:
            return                               # burst chal raha hai: alag alag DM nahi, chart pehle hi ja chuka
        if len(alert_times) > S("burst_limit"):
            burst_until = now + window
            spawn(send_burst_report(guild))
            return
    spawn(dm_many(recipients_ids("alert"), lambda: {"embed": e}))


# ----------------------------------------------------------------- moderation
OFFENSE_LABEL = {"abuse": "Abusive language", "nsfw": "NSFW content", "spam": "Spam",
                 "link": "Link from brand-new member"}


async def safe_react(message, emoji="⚠️"):
    try:
        await message.add_reaction(emoji)
        return True
    except discord.HTTPException:
        return False


async def safe_delete(message):
    try:
        await message.delete()
        data["stats"]["deleted"] += 1
        return True
    except discord.HTTPException:
        return False


async def handle_offense(message, kind, detail=""):
    """Gaali/NSFW/spam/link milne par: reaction, warning ya timeout. Owner se permission nahi maangta."""
    m = message.author
    delete = kind != "abuse" or S("delete_abusive")
    if time.time() - last_warn_at[m.id] < WARN_COOLDOWN:
        # abhi abhi warning ho chuki: dobara count nahi karte, bas message par asar daalo
        if delete:
            await safe_delete(message)
        elif S("react_abuse"):
            await safe_react(message)
        return
    if kind == "spam":
        spam_hist[m.id].clear()
        dup_hist[m.id].clear()
    await warn_member(m, message, message.channel, OFFENSE_LABEL[kind], kind=kind, delete=delete, detail=detail)


async def warn_member(member: discord.Member, message, channel, reason: str, kind="manual", delete=None, detail=""):
    """Warning deta hai; warns_before_timeout ke baad timeout. Warning ka time (undo ke liye) return karta hai."""
    now = int(time.time())
    w = data["warnings"].setdefault(str(member.id), [])
    w.append({"t": now, "reason": reason})
    del w[:-100]
    data["stats"]["warns"] += 1
    expiry = S("warn_expiry_days") * 86400
    n = sum(1 for x in w if not expiry or now - x.get("t", 0) <= expiry)
    limit = S("warns_before_timeout")
    base = S("timeout_minutes")
    action, code, timed_out = (f"Warning {n}/{limit}" if n <= limit else f"Warning #{n}"), "warn", False
    if limit and n == limit:
        action += f" (agli baar {base} min timeout)"

    deleted = False
    if message is not None:
        if (True if delete is None else delete):
            deleted = await safe_delete(message)
        elif S("react_abuse"):
            await safe_react(message)

    if n > limit:
        minutes = min(base * (n - limit), S("max_timeout_minutes"))
        try:
            await member.timeout(dt.timedelta(minutes=minutes), reason=f"Lost_Gang Manager: {reason}")
            data["stats"]["timeouts"] += 1
            action, code, timed_out = f"Warning #{n} + Timeout {minutes} min", "timeout", True
        except discord.HTTPException:
            action = f"Warning #{n} (timeout fail - bot ki role/permission check karo)"
    last_warn_at[member.id] = time.time()
    log_incident(member.guild, kind, member, channel, code, detail or reason)

    # channel me chhota sa notice: ping nahi, 20 second baad khud hat jata hai
    who = member.mention if message is None else f"**{member.display_name}**"
    line = "⚠️ " + pick(WARN_LINES).format(m=who, r=REASON_CASUAL.get(reason, reason), a=action)
    try:
        if message is not None and not deleted:
            await message.reply(line, mention_author=False, delete_after=20, allowed_mentions=NO_MENTIONS)
        else:
            mentions = NO_MENTIONS if message is not None else discord.AllowedMentions(users=[member])
            await channel.send(line, delete_after=20, allowed_mentions=mentions)
    except discord.HTTPException:
        pass

    if not timed_out:
        await log_send(member.guild, content=f"⚠️ {member.mention} warned ({reason}) - {action}",
                       allowed_mentions=NO_MENTIONS)
    if kind != "manual":
        level = S("alert_level")
        if level == "all" or (level == "important" and (timed_out or kind == "nsfw")):
            problem = reason + (f": `{detail}`" if detail else "")
            await report_owner(member.guild, "Repeat offender" if timed_out else reason, member, channel,
                               problem, action, color=0xE74C3C if timed_out else 0xF1C40F)
    if timed_out:
        await maybe_suggest_ban(member.guild, member, reason)

    # Member ko private, clear moderation notice; DMs closed hon to silently skip.
    if S("dm_moderation_notice"):
        try:
            dm_embed = discord.Embed(
                title="⛔ Server moderation notice" if timed_out else "⚠️ Server warning",
                description=(
                    f"**Server:** {member.guild.name}\\n"
                    f"**Reason:** {reason}\\n"
                    f"**Action:** {action}\\n"
                    f"**Warnings:** {n}\\n\\n"
                    "Agar aapko lagta hai action ghalat hua hai, server staff se respectfully contact karein."
                ),
                color=0xE74C3C if timed_out else 0xF1C40F,
                timestamp=dt.datetime.now(dt.timezone.utc))
            await member.send(embed=dm_embed)
        except (discord.Forbidden, discord.HTTPException):
            pass
    save()
    return now


def evidence_lines(guild, member, n=5):
    inc = [x for x in data.get("incidents", []) if x.get("u") == member.id and x.get("g") == guild.id][-n:]
    return "\n".join(f"<t:{x.get('t', 0)}:d> {x.get('k', '?')}/{x.get('a', '?')}: {x.get('d', '')[:70]}" for x in inc) or "-"


async def maybe_suggest_ban(guild, member, reason):
    """Repeat offender ke liye owner se DM me BAN ya KICK ki permission mangta hai. Khud kabhi ban/kick nahi karta."""
    ban_need, kick_need = S("ban_suggest_after"), S("kick_suggest_after")
    count = sum(1 for x in data["incidents"] if x.get("u") == member.id and x.get("g") == guild.id
                and x.get("a") == "timeout")
    if ban_need and count >= ban_need:
        kind = "ban"
    elif kick_need and count >= kick_need:
        kind = "kick"
    else:
        return
    if time.time() - ban_suggested.get((kind, member.id), 0) < 86400:
        return
    if any(e.get("status", "pending") == "pending" and any(a.get("target") == str(member.id) and a.get("action") in ("ban_member", "kick_member")
           for a in (e.get("plan") or {}).get("actions", [])) for e in pending_for_guild(guild.id)):
        return                            # is member ka request pehle se pending hai
    ban_suggested[(kind, member.id)] = time.time()
    plan_id = uuid.uuid4().hex[:8].upper()
    plan = {"summary": (f"[{guild.name}] {member} ko {kind.upper()} karna? ({count} dafa timeout, wajah: {reason})\n"
                        f"Saboot:\n{evidence_lines(guild, member)}")[:900],
            "actions": [{"action": f"{kind}_member", "target": str(member.id),
                         "reason": clean(f"{reason} (repeat offender)", 150)}],
            "danger": True, "large": False, "plan_id": plan_id}
    try:
        owner = await bot.fetch_user(OWNER_ID)
        msg = await owner.send(plan_message(plan, OWNER_ID, dm=True)[:1990], view=ApprovalView())
    except discord.HTTPException as e:
        print("Ban/kick proposal DM fail:", repr(e))
        return
    data["pending_approvals"][str(msg.id)] = {
        "guild_id": guild.id, "channel_id": msg.channel.id, "message_id": msg.id,
        "requester_id": OWNER_ID, "plan": plan, "plan_id": plan_id,
        "status": "pending", "created": int(time.time()), "completed_actions": [],
    }
    save()


def heated(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    caps = len(letters) > 8 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    return bool(find_offense(text, nsfw=False)[0]) or caps or text.count("!") >= 4


async def check_fight(message: discord.Message):
    now = time.time()
    ch = message.channel
    heat[ch.id].append((now, message.author.id))
    recent = [(t, u) for t, u in heat[ch.id] if now - t < 60]
    if len({u for _, u in recent}) < 2 or now - fight_cooldown[ch.id] < 120:
        return
    fight_cooldown[ch.id] = now
    users = ", ".join(sorted({f"<@{u}>" for _, u in recent}))

    async def handled(summary, high):
        if S("fight_public_reply"):
            try:
                await ch.send(pick(CALM_LINES))
            except discord.HTTPException:
                pass
        log_incident(message.guild, "fight", message.author, ch, "monitor", summary)
        if high:
            await report_owner(message.guild, "Fight detected", message.author, ch, summary,
                               "Nazar rakh raha hoon", color=0xE67E22)

    if not ai_available():
        return await handled(f"Garam mahol: {users}", True)
    ctx = "\n".join(buf[ch.id])
    try:
        out = await ask_ai(
            "Tum moderation classifier ho. Dosti ke mazaak aur asli jhagre/bullying me farq karo. Chat padh kar sirf JSON do: "
            '{"fight": true/false, "severity": "low|high", "aggressor": "name", "summary": "1 line"}',
            [{"role": "user", "content": ctx}], 150, json_mode=True)
    except AIError:
        return await handled(f"Garam mahol: {users}", True)     # AI nahi chala to simple rule se kaam
    j = extract_json(out)
    if isinstance(j, dict) and j.get("fight"):
        await handled(str(j.get("summary", "Fight")), j.get("severity") == "high")


IMG_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif")


async def image_is_nsfw(message):
    """Optional (panel me Image scan ON ho to): AI se image check. Error aaye to False (message nahi chhuta)."""
    for a in message.attachments[:2]:
        ctype = (a.content_type or "").split(";")[0]
        if ctype not in IMG_TYPES or a.size > 4_500_000:
            continue
        try:
            raw = await a.read()
            part = {"inline_data": {"mime_type": ctype, "data": base64.b64encode(raw).decode("ascii")}}
            out = await ask_ai(
                "Tum image safety classifier ho. Kya image me saaf explicit nudity ya sexual content hai? "
                'Sirf JSON do: {"nsfw": true/false}. Shak ho to false do.',
                [{"role": "user", "content": "Is image ko check karo."}], 40, image_parts=[part], json_mode=True)
        except (AIError, discord.HTTPException):
            return False
        j = extract_json(out)
        if isinstance(j, dict) and j.get("nsfw") is True:
            return True
    return False


async def automod(message: discord.Message, edited=False) -> bool:
    """True return kare to message handle ho chuka (reaction/delete/warn)."""
    m = message.author
    if not hasattr(m, "guild_permissions") or m.guild_permissions.manage_messages or m.id == OWNER_ID:
        return False
    text = message.content or ""
    now = time.time()
    nsfw_channel = bool(getattr(message.channel, "is_nsfw", lambda: False)())
    check_nsfw = S("nsfw_filter") and not nsfw_channel

    kind, word = find_offense(text, nsfw=check_nsfw)
    if kind:
        detail = word if kind == "nsfw" else f"{word} | {text[:100]}"
        await handle_offense(message, kind, detail)
        return True
    if edited:
        return False
    if check_nsfw and S("nsfw_image_scan") and message.attachments and ai_available():
        if await image_is_nsfw(message):
            await handle_offense(message, "nsfw", "image")
            return True

    sh = spam_hist[m.id]
    sh.append(now)
    dh = dup_hist[m.id]
    dh.append(text.lower().strip())
    is_spam = (len(sh) == SPAM_COUNT and now - sh[0] < SPAM_SECONDS) or \
              (len(dh) == 3 and len(set(dh)) == 1 and len(text) > 3) or \
              len(message.mentions) >= 6
    if is_spam:
        await handle_offense(message, "spam")
        return True

    if S("link_filter") and LINK_RE.search(text) and m.joined_at and (discord.utils.utcnow() - m.joined_at).days < 1:
        await handle_offense(message, "link")
        return True
    return False


# ----------------------------------------------------------------- events
_approval_recovery_done = False


@bot.event
async def on_ready():
    global _approval_recovery_done
    if not _approval_recovery_done:
        # Process restart ke baad in-flight plans ko interrupted mark karo; kabhi auto-replay nahi.
        recovered = False
        for entry in data.get("pending_approvals", {}).values():
            if entry.get("status") == "executing":
                entry["status"] = "interrupted"
                entry["interrupted_at"] = int(time.time())
                entry["interrupt_reason"] = "process_restart_during_execution"
                recovered = True
        if recovered:
            save()
            print("WARNING: In-flight approval(s) interrupted mark ki gayi; safety ke liye auto-retry nahi hoga.")
        _approval_recovery_done = True
    if data.get("migr_v", 0) < 1:
        # purani saved settings (talk_mode=mention wagera) ko ek baar naye defaults par laao; baad me panel se badal sakte ho
        data.setdefault("settings", {}).update({"talk_mode": "active", "chat_everywhere": True, "warns_before_timeout": 1,
                                                "timeout_minutes": 60, "delete_abusive": True})
        data["migr_v"] = 1
        save()
        print("Settings migrate hui: bina mention chat ON, 1 warning ke baad 60 min timeout.")
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching,
                                                        name="server 24/7 👀"))
    print(f"Discord bot online as {bot.user}")
    print(f"Gemini keys: {len(GEMINI_KEYS)}")
    print(f"Gemini model: {AI_MODELS[0]}" + (f" (fallback: {', '.join(AI_MODELS[1:])})" if len(AI_MODELS) > 1 else ""))
    if GEMINI_KEYS:
        print("AI status: Ready")
    else:
        print("WARNING: Koi Gemini key set nahi! GEMINI_API_KEY_1 (aur 2/3/4) environment variables daalo. AI status: Disabled")
    global _startup_checked
    if not _startup_checked:
        _startup_checked = True
        spawn(check_model_once())


@bot.event
async def on_member_join(member: discord.Member):
    global raid_until
    data["stats"]["joins"] += 1
    bump_hourly("j")
    now = time.time()
    join_hist.append(now)
    young = (discord.utils.utcnow() - member.created_at).days < NEW_ACCOUNT_DAYS

    if len(join_hist) == RAID_JOINS and now - join_hist[0] < RAID_SECONDS and now > raid_until:
        raid_until = now + 600
        await report_owner(member.guild, "RAID alert", member, None,
                           f"{RAID_JOINS} members {RAID_SECONDS}s me join hue. Raid mode 10 min ON.",
                           "Naye joiners ko timeout de raha hoon", force=True)
        log_incident(member.guild, "raid", member, None, "raid-mode", "mass join")
    if now < raid_until:
        try:
            await member.timeout(dt.timedelta(minutes=10), reason="Lost_Gang Manager raid mode")
        except discord.HTTPException:
            pass
        return
    if young:
        await log_send(member.guild, content=f"👀 Suspicious: {member.mention} ka account {NEW_ACCOUNT_DAYS} din se chhota hai.",
                       allowed_mentions=NO_MENTIONS)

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
            await ch.send(content=member.mention, embed=e,
                          allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException:
            pass


@bot.event
async def on_voice_state_update(member, before, after):
    trig = data["temp_vc_trigger"]
    try:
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
            if before.channel.id in data["temp_vcs"]:
                data["temp_vcs"].remove(before.channel.id)
            save()
    except discord.HTTPException as e:
        print("Temp VC error:", repr(e))


# ----------------------------------------------------------------- AFK
AFK_RE = re.compile(
    r"^\s*(?:(?:jarvis|dc manager)[,\s]+)?(?:i\s*am\s+|i'm\s+|main\s+|mein\s+|me\s+)?afk\b[\s:,\-]*(.*)$",
    re.I | re.S)


def set_afk(uid, reason):
    reason = re.sub(r"^(hoon|hun|hu|ho|hai|raha|rahi)\b[\s,:\-]*", "", (reason or "").strip(), flags=re.I)
    reason = reason.replace("@", "@\u200b")[:100] or "AFK"
    data["afk"][str(uid)] = {"reason": reason, "since": int(time.time())}
    save()
    return reason


async def afk_handler(message: discord.Message) -> bool:
    """True = ye message AFK set karne wala tha (aage AI/XP ki zaroorat nahi)."""
    uid = str(message.author.id)
    content = message.content or ""
    m = AFK_RE.match(content)
    if m and len(content) <= 150 and not re.match(r"(nahi|nhi|not|no)\b", m.group(1).strip(), re.I):
        reason = set_afk(message.author.id, m.group(1))
        try:
            await message.reply(f"Theek hai, tumhe AFK kar diya: {reason}. Wapas aao to bas kuch likh dena.",
                                mention_author=False, delete_after=20, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            pass
        return True
    if uid in data["afk"]:
        info = data["afk"].pop(uid)
        save()
        try:
            await message.channel.send(
                f"Wapas aa gaye {message.author.mention}! {fmt_dur(time.time() - info['since'])} AFK rahe.",
                delete_after=15, allowed_mentions=discord.AllowedMentions(users=[message.author]))
        except discord.HTTPException:
            pass
    now = time.time()
    for u in message.mentions:
        if u.bot or u.id == message.author.id:
            continue
        info = data["afk"].get(str(u.id))
        if not info or now - afk_notice_last.get((message.channel.id, u.id), 0) < 60:
            continue
        afk_notice_last[(message.channel.id, u.id)] = now
        try:
            await message.reply(f"**{u.display_name}** AFK hai ({fmt_dur(now - info['since'])} se): {info['reason']}",
                                mention_author=False, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            pass
    return False


# ----------------------------------------------------------------- conversation helpers
NAME_RE = re.compile(r"\b(jarvis|dc manager|lost[_ ]?gang manager)\b", re.I)
QUESTION_RE = re.compile(r"\?|\b(kaise|kaun|kya|kyun|kyu|kab|kahan|kidhar|how|what|why|when|where|who|help|madad)\b", re.I)
APPROVE_WORDS = {"haan", "han", "approve", "approved", "kar do", "execute", "haan kar do"}
REJECT_WORDS = {"cancel", "cancel karo", "rehne do", "nahi", "reject"}
UNDO_WORDS = {"undo", "undo karo", "pichla kaam wapas", "wapis karo", "rollback"}


def addressed_mode(message: discord.Message):
    """direct = mujhse baat (ping/naam/reply); followup/proactive sirf talk_mode=active me; None = chup raho."""
    text = (message.content or "").strip()
    cid, uid = message.channel.id, message.author.id
    now = time.time()
    if bot.user and bot.user in message.mentions:
        return "direct"
    ref = message.reference.resolved if message.reference else None
    if isinstance(ref, discord.Message) and bot.user and ref.author.id == bot.user.id:
        return "direct"
    if NAME_RE.search(text):
        return "direct"
    if S("talk_mode") != "active":
        return None                       # talk_mode=mention: bina ping/naam ke nahi bolta
    others = [m for m in message.mentions if bot.user is None or m.id != bot.user.id]
    if others or (isinstance(ref, discord.Message) and bot.user and ref.author.id != bot.user.id):
        return None                       # ye message kisi aur insaan ke liye hai
    if text and now - recent_talk.get((cid, uid), 0) < FOLLOWUP_WINDOW and len(text) >= 3:
        return "followup"
    if cid in data["chat_channels"] or S("chat_everywhere"):
        chan_counter[cid] += 1
        if len(text) >= 8 and now - last_proactive[cid] >= PROACTIVE_COOLDOWN and \
                ((QUESTION_RE.search(text) and not text.startswith(("http", "<"))) or chan_counter[cid] >= PROACTIVE_EVERY):
            last_proactive[cid] = now
            chan_counter[cid] = 0
            return "proactive"
    return None


async def already_replied(message):
    """Agar kisi aur instance ne is message ka jawab de diya ho to dobara nahi dete (duplicate reply guard)."""
    await asyncio.sleep(random.uniform(0.2, 0.9))
    try:
        async for m in message.channel.history(limit=8, after=message):
            if m.author.id == bot.user.id and m.reference and m.reference.message_id == message.id:
                return True
    except discord.HTTPException:
        pass
    return False


def mem_get(key):
    return list(data.setdefault("ai_memory", {}).get(key, []))


def mem_put(key, user_text, reply):
    mem = data.setdefault("ai_memory", {})
    h = mem.pop(key, [])
    h.append({"role": "user", "content": user_text[:800]})
    h.append({"role": "assistant", "content": reply[:1200]})
    mem[key] = h[-10:]
    if len(mem) > 400:
        for k in list(mem)[:100]:
            mem.pop(k, None)
    save()


def extract_json(text):
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.I | re.M).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass
    return None


def server_snapshot(g: discord.Guild):
    lines = [f"Server: {g.name}, members: {g.member_count}"]
    for c in g.categories[:15]:
        names = ", ".join(f"{ch.name}<{ch.id}>" for ch in c.channels[:12])
        lines.append(f"[{c.name}<{c.id}>] {names}")
    loose = [f"{ch.name}<{ch.id}>" for ch in g.channels if ch.category is None and not isinstance(ch, discord.CategoryChannel)][:12]
    if loose:
        lines.append("Bina category: " + ", ".join(loose))
    lines.append("Roles: " + ", ".join(r.name for r in g.roles[1:26]))
    s = data["stats"]
    lines.append(f"Aaj ke stats: messages {s['messages']}, joins {s['joins']}, leaves {s.get('leaves', 0)}, "
                 f"warnings {s['warns']}, timeouts {s['timeouts']}, deleted {s['deleted']}")
    top = sorted(data["channel_activity"].items(), key=lambda x: -x[1])[:3]
    if top:
        lines.append("Active channels: " + ", ".join(f"<#{c}> ({n})" for c, n in top))
    return "\n".join(lines)[:1800]


# ----------------------------------------------------------------- action plans
ACTIONS = {
    "create_category": {"perm": "manage_channels"},
    "create_text_channel": {"perm": "manage_channels"},
    "create_voice_channel": {"perm": "manage_channels"},
    "create_role": {"perm": "manage_roles"},
    "set_welcome_channel": {"setting": "welcome_channel"},
    "set_leave_channel": {"setting": "leave_channel"},
    "set_log_channel": {"setting": "log_channel"},
    "set_levelup_channel": {"setting": "levelup_channel"},
    "set_announcement_channel": {"setting": "announce_channel"},
    "set_auto_role": {"setting": "auto_role"},
    "announce": {},
    "warn_member": {},
    "give_role": {"perm": "manage_roles"},
    "remove_role": {"perm": "manage_roles"},
    "delete_messages": {"perm": "manage_messages"},
    "timeout_member": {"perm": "moderate_members"},
    "kick_member": {"perm": "kick_members", "danger": True},
    "ban_member": {"perm": "ban_members", "danger": True},
    "delete_channel": {"perm": "manage_channels", "danger": True},
    "delete_category": {"perm": "manage_channels", "danger": True},
    "delete_role": {"perm": "manage_roles", "danger": True},
    # --- naye: insaan/owner jo kuch kar sakta hai (kisi bhi channel me hote hue, dusre channel par bhi)
    "send_message": {}, "dm_member": {},
    "rename_channel": {"perm": "manage_channels"}, "set_channel_topic": {"perm": "manage_channels"},
    "set_slowmode": {"perm": "manage_channels"}, "move_channel": {"perm": "manage_channels"},
    "lock_channel": {"perm": "manage_roles"}, "unlock_channel": {"perm": "manage_roles"},
    "rename_role": {"perm": "manage_roles"}, "set_nickname": {"perm": "manage_nicknames"},
    "untimeout_member": {"perm": "moderate_members"}, "unban_member": {"perm": "ban_members"},
    "move_member_voice": {"perm": "move_members"}, "disconnect_member_voice": {"perm": "move_members"},
    "create_invite": {"perm": "create_instant_invite"}, "rename_server": {"perm": "manage_guild"},
}
SIMPLE_ACTIONS = {"warn_member", "timeout_member", "delete_messages"}   # admin ye bina approval ke chala sakta hai
PLAN_SCHEMA = (
    '{"type":"plan","summary":"...","actions":[{"action":"<naam>", "name":"...", "target":"...", '
    '"category":"...", "topic":"...", "text":"...", "reason":"...", "role":"...", "count":10, "minutes":10, "in_minutes":0, "channel":"..."}]}'
)
ACTION_HELP = (
    "Allowed actions: "
    "create_category(name), create_text_channel(name, category?, topic?), create_voice_channel(name, category?), create_role(name), "
    "set_welcome_channel(target=channel), set_leave_channel(target), set_log_channel(target), set_levelup_channel(target), "
    "set_announcement_channel(target), set_auto_role(target=role), announce(text, target=channel?, in_minutes?), "
    "warn_member(target=member, reason), give_role(target=member, role), remove_role(target=member, role), "
    "delete_messages(count=1-50, target=member optional; isi channel ke messages delete), timeout_member(target, minutes, reason), kick_member(target, reason), "
    "ban_member(target, reason), delete_channel(target), delete_category(target), delete_role(target). "
    "send_message(target=channel naam ya id, text) = us channel me normal message bhejo (user ko wahan jaane ki zaroorat nahi; "
    "agar target na ho to isi channel me), dm_member(target=member, text), rename_channel(target, name), set_channel_topic(target, text), "
    "set_slowmode(target=channel, count=seconds 0-21600), move_channel(target, category), lock_channel(target), unlock_channel(target), "
    "rename_role(target=role, name), set_nickname(target=member, name; khali = reset), untimeout_member(target), unban_member(target=user id), "
    "move_member_voice(target=member, channel=voice channel), disconnect_member_voice(target), create_invite(target=channel optional), "
    "rename_server(name). delete_messages me channel=dusra channel bhi de sakte ho. "
    "Channel ke liye server snapshot me likhi numeric id ya naam target me likho. "
    "Delete/kick/ban/timeout sirf tab propose karo jab user ne saaf kaha ho."
)


def clean(s, n=90):
    s = re.sub(r"[\x00-\x1f]", " ", str(s or ""))
    s = re.sub(r"[@#`<>]", "", s)
    return " ".join(s.split())[:n]


def clean_text(s, n=1500):
    s = str(s or "").replace("@", "@\u200b")
    return s.strip()[:n]


def validate_plan(raw):
    """AI ke proposed actions ko strict allow-list se filter karta hai."""
    if not isinstance(raw, dict) or raw.get("type") != "plan":
        return None
    actions = []
    items = raw.get("actions")
    if not isinstance(items, list):
        return None
    for item in items[:25]:
        if not isinstance(item, dict) or item.get("action") not in ACTIONS:
            continue
        kind = item["action"]
        a = {"action": kind}
        name, target = clean(item.get("name")), clean(item.get("target"))
        if kind.startswith("create_"):
            if not name:
                continue
            a["name"] = name
            if item.get("category"):
                a["category"] = clean(item["category"])
            if item.get("topic") and kind == "create_text_channel":
                a["topic"] = clean(item["topic"], 200)
        elif kind == "announce":
            text = clean_text(item.get("text"))
            if not text:
                continue
            a["text"] = text
            if target:
                a["target"] = target
            try:
                a["in_minutes"] = max(0, min(int(item.get("in_minutes") or 0), 10080))
            except (TypeError, ValueError):
                a["in_minutes"] = 0
        elif kind in ("give_role", "remove_role"):
            role = clean(item.get("role"))
            if not target or not role:
                continue
            a["target"], a["role"] = target, role
        elif kind == "delete_messages":
            try:
                a["count"] = max(1, min(int(item.get("count") or 10), 50))
            except (TypeError, ValueError):
                a["count"] = 10
            if target:
                a["target"] = target
            if item.get("channel"):
                a["channel"] = clean(item["channel"])
        elif kind == "send_message":
            text = clean_text(item.get("text"))
            if not text:
                continue
            a["text"] = text
            if target:
                a["target"] = target
        elif kind == "dm_member":
            text = clean_text(item.get("text"))
            if not target or not text:
                continue
            a["target"], a["text"] = target, text
        elif kind in ("rename_channel", "rename_role", "move_channel", "rename_server", "set_channel_topic", "set_slowmode"):
            if kind != "rename_server" and not target:
                continue
            if target:
                a["target"] = target
            if kind in ("rename_channel", "rename_role", "rename_server"):
                if not name:
                    continue
                a["name"] = name
            elif kind == "move_channel":
                a["category"] = clean(item.get("category") or name)
            elif kind == "set_channel_topic":
                a["text"] = clean(item.get("text") or item.get("topic"), 1000)
            else:
                try:
                    a["count"] = max(0, min(int(item.get("count") or 0), 21600))
                except (TypeError, ValueError):
                    a["count"] = 0
        elif kind == "set_nickname":
            if not target:
                continue
            a["target"], a["name"] = target, name[:32]
        elif kind == "move_member_voice":
            if not target or not clean(item.get("channel")):
                continue
            a["target"], a["channel"] = target, clean(item.get("channel"))
        elif kind == "create_invite":
            if target:
                a["target"] = target
        else:
            if not target:
                continue
            a["target"] = target
            if kind in ("warn_member", "timeout_member", "kick_member", "ban_member"):
                a["reason"] = clean(item.get("reason") or "Owner ke kehne par", 150)
            if kind == "timeout_member":
                try:
                    a["minutes"] = max(1, min(int(item.get("minutes") or 10), 40320))
                except (TypeError, ValueError):
                    a["minutes"] = 10
        actions.append(a)
    if not actions:
        return None
    danger = any(ACTIONS[a["action"]].get("danger") for a in actions)
    return {"summary": clean_text(raw.get("summary") or "Server plan", 400), "actions": actions,
            "danger": danger, "large": len(actions) > 10}


def describe(a):
    k = a["action"]
    label = k.replace("_", " ")
    who = a.get("name") or a.get("target") or ""
    s = f"**{label}**" + (f" — `{who}`" if who else "")
    if a.get("category"):
        s += f" (category: `{a['category']}`)"
    if k in ("give_role", "remove_role"):
        s += f" → role `{a['role']}`"
    if k == "delete_messages":
        s += f" ({a['count']} messages" + (")" if not a.get("target") else f", sirf `{a['target']}` ke)")
    if k == "timeout_member":
        s += f" {a.get('minutes', 10)} min"
    if k in ("send_message", "dm_member", "set_channel_topic"):
        s += f": {a.get('text', '')[:60]}"
    if k == "announce":
        s += f": {a['text'][:60]}" + (f" ({a['in_minutes']} min baad)" if a.get("in_minutes") else "")
    if ACTIONS[k].get("danger"):
        s = "⚠️ " + s
    return s


def plan_message(plan, requester_id, dm=False):
    lines = "\n".join(f"{n}. {describe(a)}" for n, a in enumerate(plan["actions"], 1))
    head = f"**Plan ready:** {plan['summary']}\n\n{lines}"
    if plan["danger"]:
        head += "\n\n🚨 **Is plan mein dangerous actions hain** (kick/ban/delete). Delete ya kick undo nahi ho sakta."
    if plan["large"]:
        head += "\n⚠️ Plan bara hai (10 se zyada actions)."
    if dm:
        head += f"\n\n**Plan ID:** `{plan.get('plan_id', 'pending')}`\nNeeche ke button se Approve ya Reject karo."
    else:
        head += f"\n\n**Plan ID:** `{plan.get('plan_id', 'pending')}`\nSirf Owner is plan ke button se ya `haan PLAN-ID` / `cancel PLAN-ID` likh kar faisla kare."
    return head[:1950]


async def post_plan(message: discord.Message, plan):
    plan = dict(plan)
    plan_id = uuid.uuid4().hex[:8].upper()
    plan["plan_id"] = plan_id
    text = plan_message(plan, message.author.id)
    mentions = discord.AllowedMentions(users=[discord.Object(OWNER_ID)]) if message.author.id != OWNER_ID else NO_MENTIONS
    prefix = f"<@{OWNER_ID}> " if message.author.id != OWNER_ID else ""
    msg = await message.reply((prefix + text)[:1990], view=ApprovalView(), mention_author=False, allowed_mentions=mentions)
    data["pending_approvals"][str(msg.id)] = {
        "guild_id": message.guild.id, "channel_id": message.channel.id, "message_id": msg.id,
        "requester_id": message.author.id, "plan": plan, "plan_id": plan_id,
        "status": "pending", "created": int(time.time()), "completed_actions": [],
    }
    save()


async def jarvis_respond(message, text, mode, is_admin, image_parts=None):
    """Return ("chat", text) | ("plan", plan) | ("skip", None). AI fail par AIError raise hota hai."""
    g = message.guild
    role = "Owner" if message.author.id == OWNER_ID else ("Admin" if is_admin else "Member")
    ctx = "\n".join(list(buf[message.channel.id])[-8:])
    must = ("Ye message seedha tumse hai, isliye type=skip mat do." if mode == "direct" else
            "Ye message shayad tumse nahi; agar tumse related ya madad wala sawal nahi to type=skip do.")
    system = (
        persona(g) +
        f"\nBaat karne wala: {message.author.display_name} ({role}). Mode: {mode}. {must}\n"
        "Normal baat-cheet me type=chat. Server me kuch banane/badalne ka kaha jaye to type=plan (khud execute mat karo, "
        "Owner approve karega). Agar baat tumse nahi to type=skip.\n"
        "Sirf JSON do: "
        '{"type":"chat","reply":"..."} YA {"type":"skip"} YA ' + PLAN_SCHEMA + "\n" + ACTION_HELP + "\n"
        "Plan ke liye sirf upar likhe actions. Plan me mentions ho to member ki numeric id target me likho. "
        "Server ka haal pooche to neeche snapshot se jawab do, andaza mat lagao. Screenshot ho to usse milta julta safe layout ka plan do. "
        "Sawal ka seedha jawab do, ek baat ko repeat mat karo.\n"
        "Tum Discord me wo sab kar sakte ho jo ek insaan/server owner kar sakta hai (upar ke actions se). Kisi ko dusre channel me "
        "bulane ki zaroorat nahi: 'falan channel me ye likh do' par send_message plan banao aur channel snapshot se dhoondo. "
        "Owner ka har jayaz hukm seedha maano, faltu sawal mat pucho; sirf tab pucho jab channel/member ka pata hi na chale.\n"
        f"--- Server snapshot ---\n{server_snapshot(g)}\n--- Is channel ki recent chat ---\n{ctx}"
    )
    key = f"{g.id}:{message.author.id}"
    user_line = f"{message.author.display_name}: {text}"
    msgs = mem_get(key) + [{"role": "user", "content": user_line}]
    out = await ask_ai(system, msgs, 1000, image_parts=image_parts, json_mode=True)
    parsed = extract_json(out)
    if not isinstance(parsed, dict):
        # JSON nahi aaya: sirf direct baat me prose ko chat maano; baaqi mode me chup
        if mode == "direct" and out:
            mem_put(key, user_line, out[:1800])
            return "chat", out[:1800]
        return "skip", None
    kind = parsed.get("type")
    if kind == "skip":
        return "skip", None
    if kind == "plan":
        plan = validate_plan(parsed)
        if not plan:
            return ("chat", "Samajh gaya, lekin safe aur clear plan nahi bana. Thora detail bata do.") if mode != "proactive" else ("skip", None)
        return "plan", plan
    reply = str(parsed.get("reply", "")).strip()[:1800]
    if not reply:
        return "skip", None
    mem_put(key, user_line, reply)
    return "chat", reply


async def converse(user, guild, text):
    """/ask ke liye. AIError raise kar sakta hai."""
    key = f"{guild.id}:{user.id}"
    line = f"{user.display_name}: {text}"
    sys_prompt = persona(guild) + "\nPichli conversation ka context yaad rakho. User ki language mein natural jawab do.\n" \
        + "--- Server snapshot ---\n" + server_snapshot(guild)
    out = await ask_ai(sys_prompt, mem_get(key) + [{"role": "user", "content": line}], 450)
    mem_put(key, line, out)
    return out[:1900]


# ----------------------------------------------------------------- executor + undo
class ActionError(Exception):
    pass


REASON = "Jarvis approved action"


class ExecCtx:
    def __init__(self, guild, channel):
        self.guild, self.channel, self.me = guild, channel, guild.me
        self.categories = {}
        self.undo, self.irreversible = [], []


def _ref_id(ref):
    m = re.fullmatch(r"<?[@#]?!?&?(\d{15,25})>?", (ref or "").strip())
    return int(m.group(1)) if m else None


def find_channel(guild, ref, kinds=("text", "voice", "category")):
    ref = (ref or "").strip()
    cid = _ref_id(ref)
    pools = []
    if "text" in kinds:
        pools += guild.text_channels
    if "voice" in kinds:
        pools += guild.voice_channels
    if "category" in kinds:
        pools += guild.categories
    if cid:
        return next((c for c in pools if c.id == cid), None)
    low, norm = ref.lower(), ref.lower().replace(" ", "-")
    hit = next((c for c in pools if c.name.lower() in (low, norm)), None)
    if hit:
        return hit
    # emoji/separator wale naam ("💬┃general-chat") ke liye: sirf letters/digits compare karo
    def squash(t):
        return re.sub(r"[^a-z0-9\u0600-\u06ff]", "", t.lower())
    want = squash(ref)
    if not want:
        return None
    exact = [c for c in pools if squash(c.name) == want]
    if len(exact) == 1:
        return exact[0]
    part = [c for c in pools if want in squash(c.name)]
    return part[0] if len(part) == 1 else None


def find_role(guild, ref):
    rid = _ref_id(ref)
    roles = [r for r in guild.roles if not r.is_default()]
    if rid:
        return next((r for r in roles if r.id == rid), None)
    return next((r for r in roles if r.name.lower() == (ref or "").strip().lower()), None)


def find_member(guild, ref):
    mid = _ref_id(ref)
    if mid:
        return guild.get_member(mid)
    low = (ref or "").strip().lower().lstrip("@")
    exact = [m for m in guild.members if low in (m.display_name.lower(), m.name.lower())]
    if len(exact) == 1:
        return exact[0]
    if not exact:
        starts = [m for m in guild.members if m.display_name.lower().startswith(low) or m.name.lower().startswith(low)]
        if len(starts) == 1:
            return starts[0]
    return None


def check_target_member(ctx, member):
    if member.id == OWNER_ID or member.id == ctx.guild.owner_id:
        raise ActionError("server Owner par ye action allowed nahi")
    if member.id == ctx.me.id:
        raise ActionError("main khud par ye action nahi kar sakta")
    if member.top_role >= ctx.me.top_role:
        raise ActionError("us member ka role mere role se upar ya barabar hai (Discord hierarchy). Mera role upar karo")


def resolve_category(ctx, name):
    if not name:
        return None, ""
    cat = ctx.categories.get(name.lower()) or find_channel(ctx.guild, name, ("category",))
    if cat:
        return cat, ""
    return None, f" (category `{name}` nahi mili, bina category ke bana di)"


async def run_action(ctx: ExecCtx, a):
    g, me, k = ctx.guild, ctx.me, a["action"]
    spec = ACTIONS[k]
    perm = spec.get("perm")
    if perm and not getattr(me.guild_permissions, perm, False):
        raise ActionError(f"bot ke paas `{perm}` permission nahi")

    if k == "create_category":
        obj = await g.create_category(a["name"], reason=REASON)
        ctx.categories[a["name"].lower()] = obj
        ctx.undo.append({"type": "category", "id": obj.id, "name": obj.name})
        return f"Category `{obj.name}` bani"
    if k in ("create_text_channel", "create_voice_channel"):
        cat, note = resolve_category(ctx, a.get("category"))
        if k == "create_text_channel":
            obj = await g.create_text_channel(a["name"], category=cat, topic=a.get("topic"), reason=REASON)
            ctx.undo.append({"type": "text", "id": obj.id, "name": obj.name})
            return f"Text channel `{obj.name}` bana{note}"
        obj = await g.create_voice_channel(a["name"], category=cat, reason=REASON)
        ctx.undo.append({"type": "voice", "id": obj.id, "name": obj.name})
        return f"Voice channel `{obj.name}` bana{note}"
    if k == "create_role":
        obj = await g.create_role(name=a["name"], reason=REASON)
        ctx.undo.append({"type": "role", "id": obj.id, "name": obj.name})
        return f"Role `{obj.name}` bana"

    if spec.get("setting"):
        key = spec["setting"]
        if k == "set_auto_role":
            obj = find_role(g, a["target"])
            if not obj:
                raise ActionError(f"role `{a['target']}` nahi mila")
            if obj >= me.top_role:
                raise ActionError("ye role mere role se upar hai, main nahi de sakta")
        else:
            obj = find_channel(g, a["target"], ("text",))
            if not obj:
                raise ActionError(f"text channel `{a['target']}` nahi mila")
        ctx.undo.append({"type": "setting", "key": key, "old": data.get(key)})
        data[key] = obj.id
        return f"`{key}` ab {obj.name} par set hai"

    if k == "announce":
        ch = find_channel(g, a["target"], ("text",)) if a.get("target") else \
            (g.get_channel(data["announce_channel"]) if data.get("announce_channel") else ctx.channel)
        if not ch:
            raise ActionError("announcement channel nahi mila")
        if a.get("in_minutes"):
            sid = schedule_announcement(g.id, ch.id, a["text"], int(time.time()) + a["in_minutes"] * 60, None)
            ctx.undo.append({"type": "schedule", "id": sid})
            return f"Announcement #{sid} {a['in_minutes']} min baad {ch.mention} me jayegi"
        msg = await send_announcement(ch, a["text"], None)
        ctx.undo.append({"type": "message", "channel_id": ch.id, "id": msg.id})
        return f"Announcement {ch.mention} me bhej di"

    # members / delete
    if k in ("warn_member", "timeout_member", "kick_member", "ban_member"):
        member = find_member(g, a["target"])
        if not member:
            raise ActionError(f"member `{a['target']}` nahi mila (mention ya id use karo)")
        if k != "warn_member":
            check_target_member(ctx, member)
        reason = a.get("reason", REASON)
        if k == "warn_member":
            t = await warn_member(member, None, ctx.channel, reason)
            ctx.undo.append({"type": "warn", "member_id": member.id, "t": t})
            return f"{member.display_name} ko warning di"
        if k == "timeout_member":
            await member.timeout(dt.timedelta(minutes=a.get("minutes", 10)), reason=reason)
            ctx.undo.append({"type": "timeout", "member_id": member.id})
            data["stats"]["timeouts"] += 1
            log_incident(g, "manual", member, ctx.channel, "timeout", reason)
            return f"{member.display_name} ko {a.get('minutes', 10)} min timeout diya"
        if k == "kick_member":
            await member.kick(reason=reason)
            log_incident(g, "manual", member, ctx.channel, "kick", reason)
            ctx.irreversible.append(f"{member.display_name} kick hua (wapas nahi aa sakta jab tak khud join na kare)")
            return f"{member.display_name} ko kick kiya"
        await g.ban(member, reason=reason, delete_message_days=0)
        ctx.undo.append({"type": "ban", "user_id": member.id})
        log_incident(g, "manual", member, ctx.channel, "ban", reason)
        return f"{member.display_name} ban kiya"

    if k in ("give_role", "remove_role"):
        member = find_member(g, a["target"])
        if not member:
            raise ActionError(f"member `{a['target']}` nahi mila (mention ya id use karo)")
        role = find_role(g, a["role"])
        if not role:
            raise ActionError(f"role `{a['role']}` nahi mila")
        if role.managed or role >= me.top_role:
            raise ActionError("ye role managed hai ya mere role se upar/barabar hai (Discord hierarchy). Mera role upar karo")
        if member.id != g.owner_id and member.top_role >= me.top_role:
            raise ActionError("us member ka role mere role se upar ya barabar hai (Discord hierarchy)")
        p = role.permissions
        if p.administrator or p.manage_guild or p.manage_roles or p.ban_members or p.kick_members or p.manage_channels:
            raise ActionError("is role mein admin/manage jaisi powerful permissions hain, main khud nahi deta/leta. "
                              "`/jarvis giverole` ya Discord se khud karo")
        if k == "give_role":
            if role in member.roles:
                return f"{member.display_name} ke paas `{role.name}` pehle se hai"
            await member.add_roles(role, reason=REASON)
            ctx.undo.append({"type": "role_given", "member_id": member.id, "role_id": role.id, "name": role.name})
            return f"{member.display_name} ko `{role.name}` role de diya"
        if role not in member.roles:
            return f"{member.display_name} ke paas `{role.name}` tha hi nahi"
        await member.remove_roles(role, reason=REASON)
        ctx.undo.append({"type": "role_removed", "member_id": member.id, "role_id": role.id, "name": role.name})
        return f"{member.display_name} se `{role.name}` role le liya"

    if k == "delete_messages":
        who = None
        if a.get("target"):
            who = find_member(g, a["target"])
            if not who:
                raise ActionError(f"member `{a['target']}` nahi mila")
        left = {"n": a["count"]}

        def chk(m):
            if left["n"] <= 0 or (who and m.author.id != who.id):
                return False
            left["n"] -= 1
            return True

        tch = find_channel(g, a["channel"], ("text",)) if a.get("channel") else ctx.channel
        if not tch:
            raise ActionError(f"text channel `{a['channel']}` nahi mila")
        deleted = await tch.purge(limit=200 if who else a["count"], check=chk, reason=REASON)
        ctx.irreversible.append(f"{len(deleted)} messages delete hue")
        return f"{len(deleted)} messages delete kiye"

    if k == "delete_role":
        role = find_role(g, a["target"])
        if not role:
            raise ActionError(f"role `{a['target']}` nahi mila")
        if role.managed or role >= me.top_role:
            raise ActionError("ye role managed hai ya mere role se upar hai")
        name = role.name
        await role.delete(reason=REASON)
        ctx.irreversible.append(f"role `{name}` delete hua")
        return f"Role `{name}` delete kiya"
    if k in ("delete_channel", "delete_category"):
        kinds = ("category",) if k == "delete_category" else ("text", "voice")
        ch = find_channel(g, a["target"], kinds)
        if not ch:
            raise ActionError(f"`{a['target']}` nahi mila")
        name = ch.name
        await ch.delete(reason=REASON)
        ctx.irreversible.append(f"`{name}` delete hua")
        return f"`{name}` delete kiya"
    if k == "send_message":
        ch = find_channel(g, a["target"], ("text",)) if a.get("target") else ctx.channel
        if not ch:
            raise ActionError(f"text channel `{a['target']}` nahi mila")
        if not ch.permissions_for(me).send_messages:
            raise ActionError(f"{ch.mention} me mere paas message bhejne ki permission nahi")
        msg = await ch.send(a["text"], allowed_mentions=NO_MENTIONS)
        ctx.undo.append({"type": "message", "channel_id": ch.id, "id": msg.id})
        return f"{ch.mention} me message bhej diya"
    if k == "dm_member":
        member = find_member(g, a["target"])
        if not member:
            raise ActionError(f"member `{a['target']}` nahi mila (mention ya id use karo)")
        try:
            await member.send(a["text"])
        except discord.Forbidden:
            raise ActionError(f"{member.display_name} ke DM band hain")
        return f"{member.display_name} ko DM bhej diya"
    if k in ("rename_channel", "set_channel_topic", "set_slowmode", "move_channel", "lock_channel", "unlock_channel"):
        ch = find_channel(g, a["target"], ("text", "voice", "category") if k in ("rename_channel", "move_channel") else ("text", "voice"))
        if not ch:
            raise ActionError(f"channel `{a['target']}` nahi mila")
        if k == "rename_channel":
            old = ch.name
            await ch.edit(name=a["name"], reason=REASON)
            return f"`{old}` ka naam ab `{a['name']}` hai"
        if k == "set_channel_topic":
            if not isinstance(ch, discord.TextChannel):
                raise ActionError("topic sirf text channel ka hota hai")
            await ch.edit(topic=a.get("text") or None, reason=REASON)
            return f"{ch.mention} ka topic badal diya"
        if k == "set_slowmode":
            if not isinstance(ch, discord.TextChannel):
                raise ActionError("slowmode sirf text channel par hota hai")
            await ch.edit(slowmode_delay=a.get("count", 0), reason=REASON)
            return f"{ch.mention} slowmode {a.get('count', 0)}s"
        if k == "move_channel":
            cat, note = resolve_category(ctx, a.get("category"))
            if not cat:
                raise ActionError(f"category `{a.get('category')}` nahi mili")
            await ch.edit(category=cat, reason=REASON)
            return f"`{ch.name}` ko `{cat.name}` me move kiya"
        ow = ch.overwrites_for(g.default_role)
        if isinstance(ch, discord.VoiceChannel):
            ow.connect = False if k == "lock_channel" else None
        else:
            ow.send_messages = False if k == "lock_channel" else None
        await ch.set_permissions(g.default_role, overwrite=ow, reason=REASON)
        return f"`{ch.name}` {'lock' if k == 'lock_channel' else 'unlock'} kar diya"
    if k == "rename_role":
        role = find_role(g, a["target"])
        if not role:
            raise ActionError(f"role `{a['target']}` nahi mila")
        if role.managed or role >= me.top_role:
            raise ActionError("ye role managed hai ya mere role se upar/barabar hai")
        old = role.name
        await role.edit(name=a["name"], reason=REASON)
        return f"Role `{old}` ka naam `{a['name']}` kar diya"
    if k == "rename_server":
        await g.edit(name=a["name"], reason=REASON)
        return f"Server ka naam `{a['name']}` kar diya"
    if k in ("set_nickname", "untimeout_member", "move_member_voice", "disconnect_member_voice"):
        member = find_member(g, a["target"])
        if not member:
            raise ActionError(f"member `{a['target']}` nahi mila (mention ya id use karo)")
        if k != "untimeout_member":
            check_target_member(ctx, member)
        if k == "set_nickname":
            await member.edit(nick=a.get("name") or None, reason=REASON)
            return f"{member.name} ka nickname " + (f"`{a['name']}` kar diya" if a.get("name") else "reset kar diya")
        if k == "untimeout_member":
            await member.timeout(None, reason=REASON)
            return f"{member.display_name} ka timeout khatam kiya"
        if not member.voice or not member.voice.channel:
            raise ActionError(f"{member.display_name} abhi voice channel me nahi hai")
        if k == "disconnect_member_voice":
            await member.move_to(None, reason=REASON)
            return f"{member.display_name} ko voice se nikal diya"
        vc = find_channel(g, a["channel"], ("voice",))
        if not vc:
            raise ActionError(f"voice channel `{a['channel']}` nahi mila")
        await member.move_to(vc, reason=REASON)
        return f"{member.display_name} ko `{vc.name}` me move kiya"
    if k == "unban_member":
        uid = _ref_id(a["target"])
        if not uid:
            raise ActionError("unban ke liye user ki numeric id do")
        await g.unban(discord.Object(id=uid), reason=REASON)
        return f"User `{uid}` unban ho gaya"
    if k == "create_invite":
        ch = find_channel(g, a["target"], ("text", "voice")) if a.get("target") else ctx.channel
        if not ch:
            raise ActionError(f"channel `{a.get('target')}` nahi mila")
        inv = await ch.create_invite(max_age=86400, max_uses=0, unique=True, reason=REASON)
        return f"Invite link (24 ghante): {inv.url}"
    raise ActionError("unknown action")


def push_history(guild_id, undo, irreversible, summary):
    if not undo and not irreversible:
        return
    data.setdefault("undo_history", []).append({
        "guild_id": guild_id, "created": undo, "irreversible": irreversible,
        "summary": summary[:200], "time": int(time.time())})
    data["undo_history"] = data["undo_history"][-15:]


async def execute_plan(guild, channel, plan, approval_entry=None):
    ctx = ExecCtx(guild, channel)
    done, failed = [], []
    for index, a in enumerate(plan["actions"]):
        if approval_entry is not None:
            # Write-ahead marker: crash ke baad is action ko andha-dhundh dobara nahi chalana.
            approval_entry["current_action"] = index
            approval_entry["current_action_status"] = "running_uncertain_until_recorded"
            if not save():
                raise RuntimeError("approval progress could not be saved; action was not started")
        try:
            result = await run_action(ctx, a)
            done.append(result)
            if approval_entry is not None:
                approval_entry.setdefault("completed_actions", []).append({"index": index, "result": result})
                approval_entry["current_action_status"] = "completed"
                save()
        except ActionError as e:
            failed.append(f"{describe(a)}: {e}")
            if approval_entry is not None:
                approval_entry["current_action_status"] = "failed"
                approval_entry.setdefault("failed_actions", []).append({"index": index, "error": str(e)[:300]})
                save()
        except discord.Forbidden:
            failed.append(f"{describe(a)}: Discord ne permission nahi di (bot permission ya role hierarchy check karo)")
            if approval_entry is not None:
                approval_entry["current_action_status"] = "failed"
                approval_entry.setdefault("failed_actions", []).append({"index": index, "error": "Forbidden"})
                save()
        except discord.HTTPException as e:
            failed.append(f"{describe(a)}: Discord error {e.status} {str(e.text)[:100]}")
            if approval_entry is not None:
                approval_entry["current_action_status"] = "failed"
                approval_entry.setdefault("failed_actions", []).append({"index": index, "error": f"HTTP {e.status}"})
                save()
        except Exception as e:
            print("Plan action error:", repr(e))
            failed.append(f"{describe(a)}: andruni error `{type(e).__name__}`")
            if approval_entry is not None:
                approval_entry["current_action_status"] = "failed"
                approval_entry.setdefault("failed_actions", []).append({"index": index, "error": type(e).__name__})
                save()
        await asyncio.sleep(0.4)     # Discord rate limit ka khayal
    push_history(guild.id, ctx.undo, ctx.irreversible, plan["summary"])
    save()
    out = []
    if done:
        out.append("✅ **Ho gaya:**\n" + "\n".join(f"• {x}" for x in done))
    if failed:
        out.append("❌ **Ye nahi ho saka (wajah ke saath):**\n" + "\n".join(f"• {x}" for x in failed))
    if ctx.irreversible:
        out.append("ℹ️ Ye undo nahi ho sakta: " + "; ".join(ctx.irreversible))
    if ctx.undo:
        out.append("Wapas karna ho to `undo` likho.")
    await send_long(channel, "\n\n".join(out) or "Kuch nahi hua.")


async def send_long(channel, text):
    while text:
        chunk, text = text[:1900], text[1900:]
        await channel.send(chunk, allowed_mentions=NO_MENTIONS)


async def rollback_one(guild, it):
    t = it.get("type")
    try:
        if t in ("category", "text", "voice"):
            obj = guild.get_channel(it["id"])
            if obj:
                await obj.delete(reason="Jarvis Undo")
        elif t == "role":
            obj = guild.get_role(it["id"])
            if obj:
                await obj.delete(reason="Jarvis Undo")
        elif t == "setting":
            data[it["key"]] = it.get("old")
        elif t == "timeout":
            m = guild.get_member(it["member_id"])
            if m:
                await m.timeout(None, reason="Jarvis Undo")
        elif t == "ban":
            await guild.unban(discord.Object(id=it["user_id"]), reason="Jarvis Undo")
        elif t in ("role_given", "role_removed"):
            m, r = guild.get_member(it["member_id"]), guild.get_role(it["role_id"])
            if m and r:
                if t == "role_given":
                    await m.remove_roles(r, reason="Jarvis Undo")
                else:
                    await m.add_roles(r, reason="Jarvis Undo")
        elif t == "warn":
            w = data["warnings"].get(str(it["member_id"]), [])
            for x in w:
                if x.get("t") == it.get("t"):
                    w.remove(x)
                    break
        elif t == "message":
            ch = guild.get_channel(it["channel_id"])
            if ch:
                await (await ch.fetch_message(it["id"])).delete()
        elif t == "schedule":
            data["scheduled_announcements"] = [x for x in data["scheduled_announcements"] if x["id"] != it["id"]]
    except discord.NotFound:
        pass     # pehle se maujood nahi, yaani undo ho chuka
    return True


async def rollback_items(guild, items):
    """(remaining_items, error_notes). Jo fail ho wo remaining me rehta hai."""
    remaining, notes = [], []
    for it in reversed(items):
        try:
            await rollback_one(guild, it)
        except discord.Forbidden:
            remaining.append(it)
            notes.append(f"`{it.get('name') or it.get('type')}`: permission nahi")
        except discord.HTTPException as e:
            remaining.append(it)
            notes.append(f"`{it.get('name') or it.get('type')}`: Discord error {e.status}")
        except Exception as e:
            remaining.append(it)
            notes.append(f"`{it.get('name') or it.get('type')}`: internal error {type(e).__name__}")
        await asyncio.sleep(0.3)
    remaining.reverse()
    return remaining, notes


async def undo_last(channel):
    history = data.setdefault("undo_history", [])
    idx = next((n for n in range(len(history) - 1, -1, -1) if history[n]["guild_id"] == channel.guild.id), None)
    if idx is None:
        return await channel.send("Undo karne ke liye is server ka koi recent Jarvis action nahi mila.")
    batch = history[idx]
    remaining, notes = await rollback_items(channel.guild, batch["created"])
    if remaining:
        batch["created"] = remaining       # fail hone par history delete nahi karte
        save()
        return await channel.send("⚠️ Undo adhoora raha. Ye abhi baqi hain:\n" + "\n".join(f"• {n}" for n in notes) +
                                  "\nMasla theek karke dobara `undo` likho.", allowed_mentions=NO_MENTIONS)
    history.pop(idx)
    save()
    extra = ("\nℹ️ Ye wapas nahi ho sakta tha: " + "; ".join(batch["irreversible"])) if batch.get("irreversible") else ""
    await channel.send("↩️ Last Jarvis action undo kar diya." + extra, allowed_mentions=NO_MENTIONS)


# ----------------------------------------------------------------- approvals (restart-safe, unique plan IDs)
APPROVAL_TTL = 24 * 3600


async def finish_approval_message(entry, text):
    try:
        ch = bot.get_channel(entry["channel_id"]) or await bot.fetch_channel(entry["channel_id"])
        if ch:
            msg = await ch.fetch_message(entry["message_id"])
            await msg.edit(content=(msg.content + "\n\n" + text)[:2000], view=None, allowed_mentions=NO_MENTIONS)
    except discord.HTTPException:
        pass


async def approve_entry(guild, channel, entry):
    if entry.get("status", "pending") != "pending":
        await channel.send("Ye plan pending nahi hai. Agar bot restart hua tha to `/jarvis pending` mein status dekho; uncertain action automatic repeat nahi hoga.")
        return
    entry["status"] = "executing"
    entry["execution_started"] = int(time.time())
    entry["current_action"] = None
    entry["current_action_status"] = "starting"
    if not save():  # durable state BEFORE first Discord change
        entry["status"] = "pending"
        await channel.send("❌ Data file save nahi hui. Safety ke liye koi action execute nahi kiya; storage fix karke dobara try karo.")
        return
    await finish_approval_message(entry, "⏳ Owner approval mil gayi. Execution shuru...")
    try:
        await execute_plan(guild, channel, entry["plan"], approval_entry=entry)
        entry["status"] = "completed"
        entry["completed_at"] = int(time.time())
        save()
        data["pending_approvals"].pop(str(entry["message_id"]), None)
        save()
        await finish_approval_message(entry, "✅ Plan execution complete. Details channel mein di gayi hain.")
    except Exception as e:
        entry["status"] = "interrupted"
        entry["interrupted_at"] = int(time.time())
        entry["interrupt_reason"] = type(e).__name__
        save()
        await finish_approval_message(entry, "⚠️ Execution interrupt ho gayi. Safety ke liye automatic retry band hai; `/jarvis pending` mein status check karo.")
        raise


class ApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Approve", emoji="✅", style=discord.ButtonStyle.green, custom_id="jv_approve")
    async def approve(self, i: discord.Interaction, b: discord.ui.Button):
        if i.user.id != OWNER_ID:
            return await i.response.send_message("Approval sirf Owner de sakta hai.", ephemeral=True)
        entry = data["pending_approvals"].get(str(i.message.id))
        if not entry or (i.guild_id is not None and entry.get("guild_id") != i.guild_id):
            return await i.response.send_message("Ye plan expire ho chuka ya pehle hi handle ho gaya.", ephemeral=True)
        if entry.get("status", "pending") != "pending":
            return await i.response.send_message(f"Ye plan pending nahi. Status: `{entry.get('status')}`", ephemeral=True)
        await i.response.send_message(f"Plan `{entry.get('plan_id', 'unknown')}` approve kar diya. Execution shuru.", ephemeral=True)
        guild = bot.get_guild(entry["guild_id"])
        if not guild:
            return await i.followup.send("Bot us server me nahi mila, plan execute nahi hua.", ephemeral=True)
        await approve_entry(guild, i.channel, entry)

    @discord.ui.button(label="Reject", emoji="✖️", style=discord.ButtonStyle.red, custom_id="jv_reject")
    async def reject(self, i: discord.Interaction, b: discord.ui.Button):
        if i.user.id != OWNER_ID:
            return await i.response.send_message("Reject sirf Owner kar sakta hai.", ephemeral=True)
        key = str(i.message.id)
        entry = data["pending_approvals"].get(key)
        if not entry or (i.guild_id is not None and entry.get("guild_id") != i.guild_id):
            return await i.response.send_message("Ye plan pehle hi handle ho chuka.", ephemeral=True)
        if entry.get("status", "pending") != "pending":
            return await i.response.send_message(f"Executing/interrupted plan reject nahi ho sakta. Status: `{entry.get('status')}`", ephemeral=True)
        entry["status"] = "rejected"
        entry["rejected_at"] = int(time.time())
        save()
        data["pending_approvals"].pop(key, None)
        save()
        await i.response.send_message("Plan cancel, kuch change nahi kiya.", ephemeral=True)
        await finish_approval_message(entry, "✖️ Owner ne reject kar diya.")


def find_pending_by_id(guild_id, plan_id):
    wanted = str(plan_id or "").strip().upper()
    for entry in data["pending_approvals"].values():
        if entry.get("guild_id") == guild_id and str(entry.get("plan_id", "")).upper() == wanted:
            return entry
    return None


def pending_for_guild(guild_id):
    return [e for e in data["pending_approvals"].values() if e.get("guild_id") == guild_id]


# ----------------------------------------------------------------- announcements
def schedule_announcement(guild_id, channel_id, text, at, ping):
    used = {x["id"] for x in data["scheduled_announcements"]}
    sid = random.randint(1000, 9999)
    while sid in used:
        sid = random.randint(1000, 9999)
    data["scheduled_announcements"].append({"id": sid, "guild_id": guild_id, "channel_id": channel_id,
                                            "text": text, "at": int(at), "ping": ping})
    save()
    return sid


async def send_announcement(channel, text, ping):
    e = discord.Embed(title="📢 Announcement", description=text[:3500], color=0x3498DB,
                      timestamp=dt.datetime.now(dt.timezone.utc))
    content = {"everyone": "@everyone", "here": "@here"}.get(ping)
    allowed = discord.AllowedMentions(everyone=True) if content else NO_MENTIONS
    return await channel.send(content=content, embed=e, allowed_mentions=allowed)


@tasks.loop(seconds=30)
async def announce_loop():
    now = int(time.time())
    due = [a for a in data["scheduled_announcements"] if a["at"] <= now]
    if not due:
        return
    for a in due:
        data["scheduled_announcements"].remove(a)   # pehle hatao, taake fail hone par bar bar na bheje
    save()
    for a in due:
        g = bot.get_guild(a["guild_id"])
        ch = g.get_channel(a["channel_id"]) if g else None
        if not ch:
            continue
        try:
            await send_announcement(ch, a["text"], a.get("ping"))
        except discord.HTTPException as e:
            print("Scheduled announcement fail:", repr(e))


@announce_loop.before_loop
async def _wait_ready_a():
    await bot.wait_until_ready()


# ----------------------------------------------------------------- on_message
# ----------------------------------------------------------------- owner "!" commands + return report
BOT_START = time.time()
owner_last_active = 0.0
last_return_report = 0.0


def pending_removals(guild_id, kind=None):
    want = {"ban": ("ban_member",), "kick": ("kick_member",)}.get(kind, ("ban_member", "kick_member"))
    return [e for e in pending_for_guild(guild_id) if e.get("status", "pending") == "pending"
            and any(a.get("action") in want for a in (e.get("plan") or {}).get("actions", []))]


def build_return_report(guild, since):
    inc = [x for x in data.get("incidents", []) if x.get("g") == guild.id and x.get("t", 0) >= since]
    by_action, by_kind, by_user = defaultdict(int), defaultdict(int), defaultdict(lambda: [0, 0, ""])
    for x in inc:
        by_action[x.get("a", "?")] += 1
        by_kind[x.get("k", "?")] += 1
        u = by_user[x.get("u", 0)]
        u[2] = x.get("n") or str(x.get("u"))
        if x.get("a") == "warn":
            u[0] += 1
        elif x.get("a") == "timeout":
            u[1] += 1
    e = discord.Embed(title=f"📋 {guild.name} — moderation report", color=0x3498DB, timestamp=dt.datetime.now(dt.timezone.utc))
    e.description = f"<t:{int(since)}:f> se ab tak | incidents: **{len(inc)}** | warnings: **{by_action.get('warn', 0)}** | timeouts: **{by_action.get('timeout', 0)}**"
    if by_kind:
        e.add_field(name="Kis type ke", value=", ".join(f"{KIND_LABEL.get(k, k)} x{v}" for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1]))[:1000], inline=False)
    if by_user:
        rows = sorted(by_user.items(), key=lambda kv: -(kv[1][0] + kv[1][1] * 3))[:10]
        e.add_field(name="Users (warns / timeouts)", value="\n".join(f"<@{uid}> ({u[2]}): {u[0]} / {u[1]}  | total warns: {len(data['warnings'].get(str(uid), []))}" for uid, u in rows)[:1000], inline=False)
    pend = pending_removals(guild.id)
    if pend:
        lines = []
        for p in pend[:8]:
            a = (p["plan"].get("actions") or [{}])[0]
            lines.append(f"`{p.get('plan_id')}` **{a.get('action', '?').replace('_member', '').upper()}** <@{a.get('target')}> — `!approve{a.get('action', '')[:4]}` {p.get('plan_id')}")
        e.add_field(name="⏳ Owner approval pending (BAN/KICK)", value="\n".join(lines)[:1000], inline=False)
    if inc:
        e.add_field(name="Aakhri events", value="\n".join(f"<t:{x['t']}:t> {x.get('n', '?')} — {x.get('k', '?')}/{x.get('a', '?')}: {x.get('d', '')[:60]}" for x in inc[-8:])[:1000], inline=False)
    return e, inc


async def deliver_owner_report(guild, since, manual=False):
    e, inc = build_return_report(guild, since)
    if inc and S("ai_analysis") and ai_available():
        payload = [{"user": x.get("n"), "kind": x.get("k"), "action": x.get("a"), "detail": x.get("d")} for x in inc[-40:]]
        try:
            txt = await ask_ai("Tum server moderation assistant ho. Neeche incidents (JSON) ka Roman Urdu me 3-4 line khulasa likho. "
                               "Sirf diye gaye data se, koi nayi baat mat banao.",
                               [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], 300)
            e.add_field(name="🧠 Khulasa", value=txt[:900], inline=False)
        except AIError:
            pass
    failed = await dm_many([OWNER_ID], lambda: {"embed": e})
    if not failed:
        data["owner_upto"] = int(time.time())
        save()
    return not failed


async def owner_activity(guild, forced=False):
    """Owner wapas aaye (message/presence) to naya report ek baar bhejo; baar baar nahi."""
    global owner_last_active, last_return_report
    now = time.time()
    idle = now - owner_last_active
    owner_last_active = now
    if not S("return_report") or not (forced or idle >= 900) or now - last_return_report < 1800:
        return
    since = data.get("owner_upto") or int(BOT_START)
    new = [x for x in data.get("incidents", []) if x.get("g") == guild.id and x.get("t", 0) >= since]
    if not new and not pending_removals(guild.id):
        return
    last_return_report = now
    await deliver_owner_report(guild, since)


@bot.event
async def on_presence_update(before, after):
    if after.id == OWNER_ID and before.status == discord.Status.offline and after.status != discord.Status.offline:
        spawn(owner_activity(after.guild, forced=True))


def _owner_guild(message):
    if message.guild:
        return message.guild
    return next((g for g in bot.guilds if g.get_member(OWNER_ID)), None) or (bot.guilds[0] if bot.guilds else None)


async def owner_prefix(message) -> bool:
    """Sirf OWNER_ID ke liye. True = command handle ho gayi."""
    text = (message.content or "").strip()
    if not text.startswith("!") or message.author.id != OWNER_ID:
        return False
    parts = text[1:].split()
    cmd, args = (parts[0].lower() if parts else ""), parts[1:]
    known = {"report", "warnings", "userinfo", "modlogs", "approveban", "approvekick", "resetwarnings", "status", "pending", "reject", "ohelp"}
    if cmd not in known:
        return False
    g = _owner_guild(message)
    if not g:
        await message.reply("Koi server nahi mila.", mention_author=False)
        return True
    reply = lambda t, **kw: message.reply(t[:1990], mention_author=False, allowed_mentions=NO_MENTIONS, **kw)

    def member_arg():
        return find_member(g, " ".join(args)) if args else None

    if cmd == "ohelp":
        await reply("`!report` `!warnings [user]` `!userinfo <user>` `!modlogs [user]` `!pending` `!approveban [id]` `!approvekick [id]` `!reject <id>` `!resetwarnings <user>` `!status`")
    elif cmd == "report":
        ok = await deliver_owner_report(g, data.get("owner_upto") or int(time.time()) - 86400, manual=True)
        await reply("✅ Report DM me bhej di." if ok else "❌ DM fail (apne DMs khulay rakho).")
    elif cmd == "status":
        up = int(time.time() - BOT_START)
        await reply(f"✅ Online | uptime {fmt_dur(up)} | Gemini keys: {len(GEMINI_KEYS)} | model: {last_ok_model or AI_MODELS[0]}\n"
                    f"Incidents saved: {len(data['incidents'])} | pending BAN/KICK: {len(pending_removals(g.id))} | data file: `{DATA_FILE}`\n"
                    f"Timeout rule: {S('warns_before_timeout')} warning(s) ke baad {S('timeout_minutes')} min")
    elif cmd == "warnings":
        m = member_arg()
        if args and not m:
            await reply("Member nahi mila (mention ya id do).")
        elif m:
            w = data["warnings"].get(str(m.id), [])
            await reply(f"**{m.display_name}** ki warnings: {len(w)}\n" + "\n".join(f"<t:{x.get('t', 0)}:d> {x.get('reason', '')}" for x in w[-10:]))
        else:
            top = sorted(((uid, len(w)) for uid, w in data["warnings"].items() if w), key=lambda kv: -kv[1])[:15]
            await reply("**Top warnings:**\n" + ("\n".join(f"<@{u}>: {n}" for u, n in top) or "Koi warning nahi."))
    elif cmd == "userinfo":
        m = member_arg()
        if not m:
            await reply("Use: `!userinfo @user`")
        else:
            tos = sum(1 for x in data["incidents"] if x.get("u") == m.id and x.get("a") == "timeout")
            await reply(f"**{m}** (`{m.id}`)\nJoin: <t:{int(m.joined_at.timestamp()) if m.joined_at else 0}:R> | Account: <t:{int(m.created_at.timestamp())}:R>\n"
                        f"Warnings: {len(data['warnings'].get(str(m.id), []))} | Timeouts: {tos} | Roles: {', '.join(r.name for r in m.roles[1:6]) or '-'}\nSaboot:\n{evidence_lines(g, m)}")
    elif cmd == "modlogs":
        m = member_arg()
        rows = [x for x in data["incidents"] if x.get("g") == g.id and (not m or x.get("u") == m.id)][-15:]
        await reply("**Mod logs:**\n" + ("\n".join(f"<t:{x['t']}:f> {x.get('n', '?')} — {x.get('k', '?')}/{x.get('a', '?')}: {x.get('d', '')[:60]}" for x in rows) or "Kuch nahi."))
    elif cmd == "resetwarnings":
        m = member_arg()
        if not m:
            await reply("Use: `!resetwarnings @user`")
        else:
            n = len(data["warnings"].pop(str(m.id), []))
            save()
            await reply(f"✅ {m.display_name} ki {n} warnings reset.")
    elif cmd == "pending":
        rows = pending_removals(g.id)
        await reply("**Pending BAN/KICK:**\n" + ("\n".join(f"`{e.get('plan_id')}` {e['plan'].get('summary', '')[:150]}" for e in rows) or "Koi nahi."))
    elif cmd in ("approveban", "approvekick", "reject"):
        kind = {"approveban": "ban", "approvekick": "kick"}.get(cmd)
        rows = pending_removals(g.id, kind)
        pid = args[0].upper() if args else ""
        entry = next((e for e in rows if str(e.get("plan_id", "")).upper() == pid), None) if pid else (rows[0] if len(rows) == 1 else None)
        if not entry:
            await reply("Plan nahi mila / ek se zyada hain. `!pending` se id dekho phir `!" + cmd + " <id>` likho.")
        elif cmd == "reject":
            entry["status"] = "rejected"
            entry["rejected_at"] = int(time.time())
            data["pending_approvals"].pop(str(entry["message_id"]), None)
            save()
            await finish_approval_message(entry, "✖️ Owner ne reject kar diya.")
            await reply(f"Plan `{entry.get('plan_id')}` reject. Koi action nahi hua.")
        else:
            await reply(f"Plan `{entry.get('plan_id')}` approve, execute kar raha hoon.")
            await approve_entry(g, message.channel, entry)
    return True


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    if message.id in seen_ids:           # duplicate event se bachao
        return
    seen_ids.append(message.id)
    if message.author.id == OWNER_ID:
        if await owner_prefix(message):  # !report, !warnings, ... (guild ya DM me)
            return
        if message.guild:
            spawn(owner_activity(message.guild))
    if not message.guild:
        return

    cid = message.channel.id
    data["stats"]["messages"] += 1
    bump_hourly("m")
    data["channel_activity"][str(cid)] = data["channel_activity"].get(str(cid), 0) + 1
    buf[cid].append(f"{message.author.display_name}: {(message.content or '[attachment]')[:300]}")

    if data["automod"]:
        if await automod(message):
            return
        if heated(message.content or ""):
            await check_fight(message)

    if await afk_handler(message):
        return
    await give_xp(message)

    text_lower = (message.content or "").strip().lower()
    is_owner_msg = message.author.id == OWNER_ID

    # Owner ki text approval: ambiguous bare "haan" kabhi multiple plans select nahi karta.
    if is_owner_msg:
        approval_match = re.fullmatch(r"(?:haan|han|approve|approved|execute|kar do|haan kar do)\s+([a-f0-9]{8})", text_lower, re.I)
        reject_match = re.fullmatch(r"(?:cancel|cancel karo|rehne do|nahi|reject)\s+([a-f0-9]{8})", text_lower, re.I)
        if approval_match or reject_match:
            plan_id = (approval_match or reject_match).group(1).upper()
            entry = find_pending_by_id(message.guild.id, plan_id)
            if not entry:
                await message.reply(f"Plan ID `{plan_id}` pending list mein nahi mila. `/jarvis pending` dekho.", mention_author=False)
                return
            if entry.get("status", "pending") != "pending":
                await message.reply(f"Is plan ka status `{entry.get('status')}` hai; dobara execute nahi hoga.", mention_author=False)
                return
            if reject_match:
                entry["status"] = "rejected"
                entry["rejected_at"] = int(time.time())
                save()
                data["pending_approvals"].pop(str(entry["message_id"]), None)
                save()
                await finish_approval_message(entry, "✖️ Owner ne reject kar diya.")
                await message.reply(f"Plan `{plan_id}` cancel kar diya. Koi action nahi hua.", mention_author=False)
            else:
                await message.reply(f"Plan `{plan_id}` approve. Execution shuru kar raha hoon.", mention_author=False)
                await approve_entry(message.guild, message.channel, entry)
            return
        if text_lower in APPROVE_WORDS or text_lower in REJECT_WORDS:
            choices = [e for e in pending_for_guild(message.guild.id) if e.get("status", "pending") == "pending"]
            if len(choices) == 1:
                await message.reply(f"Safety ke liye plan ID bhi likho: `haan {choices[0].get('plan_id', 'UNKNOWN')}` ya `cancel {choices[0].get('plan_id', 'UNKNOWN')}`.", mention_author=False)
            elif len(choices) > 1:
                ids = ", ".join(f"`{e.get('plan_id', 'UNKNOWN')}`" for e in choices)
                await message.reply(f"Ek se zyada plans pending hain ({ids}). Kisi ek ka ID likho: `haan PLAN-ID` ya `cancel PLAN-ID`. Koi action execute nahi hua.", mention_author=False)
            else:
                await message.reply("Koi pending plan nahi mila. `/jarvis pending` check karo.", mention_author=False)
            return
        if text_lower in UNDO_WORDS:
            await undo_last(message.channel)
            return

    mode = addressed_mode(message)
    if not mode:
        return
    if not user_ai_ok(message.author.id):
        if mode == "direct":
            await safe_react(message, "⏳")      # chup rehne ke bajaye batao ke thora ruk kar dobara bhejo
        return

    text = message.content or ""
    if bot.user:
        text = text.replace(f"<@{bot.user.id}>", "").replace(f"<@!{bot.user.id}>", "")
    text = text.strip()
    image_parts = []
    if mode in ("direct", "followup"):
        for attachment in message.attachments[:3]:
            ctype = (attachment.content_type or "").split(";")[0]
            if ctype in IMG_TYPES and attachment.size <= 4_800_000:
                try:
                    raw = await attachment.read()
                    image_parts.append({"inline_data": {"mime_type": ctype,
                                                        "data": base64.b64encode(raw).decode("ascii")}})
                except Exception as e:
                    print("Image read failed:", repr(e))
    if not text and not image_parts:
        return
    admin = is_admin_member(message.author)

    try:
        if mode == "direct":
            async with message.channel.typing():
                kind, out = await jarvis_respond(message, text or "Is image ko dekho.", mode, admin, image_parts)
        else:
            kind, out = await jarvis_respond(message, text or "Is image ko dekho.", mode, admin, image_parts)
    except AIError as e:
        if mode == "direct" and ai_notice_ok(cid):
            try:
                await message.reply(e.user_msg, mention_author=False, allowed_mentions=NO_MENTIONS)
            except discord.HTTPException:
                pass
        return
    except Exception as e:
        print("Jarvis error:", repr(e))
        return

    try:
        if kind == "chat" and out:
            if await already_replied(message):
                return
            await message.reply(out, mention_author=False, allowed_mentions=NO_MENTIONS)
            recent_talk[(cid, message.author.id)] = time.time()
        elif kind == "plan":
            if mode == "proactive":
                return
            simple = all(a["action"] in SIMPLE_ACTIONS for a in out["actions"])
            if not admin:
                await message.reply("Main plan bana sakta hoon, lekin server changes Owner/admin hi maang sakte hain, "
                                    "aur dangerous cheezon (ban/kick/delete) ki approval sirf Owner deta hai.",
                                    mention_author=False)
            elif not out["danger"] and not out["large"] and (message.author.id == OWNER_ID or simple):
                # Aam kaam (warn/timeout/messages saaf/channel-role banana...) bina approval ke seedha
                async with message.channel.typing():
                    await execute_plan(message.guild, message.channel, out)
                recent_talk[(cid, message.author.id)] = time.time()
            else:
                if await already_replied(message):
                    return
                await post_plan(message, out)
                recent_talk[(cid, message.author.id)] = time.time()
    except discord.HTTPException as e:
        print("Reply failed:", repr(e))


# ----------------------------------------------------------------- human-style lines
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
    "NSFW content": "ganda/NSFW content",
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
    data["stats"]["leaves"] = data["stats"].get("leaves", 0) + 1
    bump_hourly("l")
    data["afk"].pop(str(member.id), None)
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
    if S("levelup_msgs"):
        try:
            await ch.send(pick(LEVELUP_LINES).format(m=message.author.mention, l=u["level"]),
                          allowed_mentions=discord.AllowedMentions(users=[message.author]))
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
    if t.startswith("ticket:"):
        try:
            return int(t.split(":")[1])
        except ValueError:
            return None
    return None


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
                       file=discord.File(io.BytesIO(txt.encode("utf-8")), filename=f"{ch.name}.txt"),
                       allowed_mentions=NO_MENTIONS)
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
        await log_send(g, content=f"🎫 {i.user.mention} ne ticket kholi: {ch.mention}", allowed_mentions=NO_MENTIONS)


# ----------------------------------------------------------------- background
@tasks.loop(minutes=5)
async def autosave():
    save()
    now = time.time()
    # purani entries hatao taake memory na barhe
    for k in [k for k, v in spam_hist.items() if not v or now - v[-1] > 3600]:
        spam_hist.pop(k, None)
        dup_hist.pop(k, None)
    for k in [k for k, t in xp_last.items() if now - t > 3600]:
        xp_last.pop(k, None)
    for k in [k for k, t in recent_talk.items() if now - t > 3600]:
        recent_talk.pop(k, None)
    for k in [k for k, t in user_ai_last.items() if now - t > 3600]:
        user_ai_last.pop(k, None)
    for k in [k for k, t in afk_notice_last.items() if now - t > 3600]:
        afk_notice_last.pop(k, None)
    for pid, e in list(data["pending_approvals"].items()):
        if e.get("status", "pending") == "pending" and now - e.get("created", now) > APPROVAL_TTL:
            data["pending_approvals"].pop(pid, None)
            await finish_approval_message(e, "⌛ Ye plan expire ho gaya (24 ghante).")
            save()


@autosave.before_loop
async def _wait_ready_b():
    await bot.wait_until_ready()


# ----------------------------------------------------------------- slash commands
@bot.tree.command(name="ask", description="Lost_Gang Manager se baat karo")
async def ask(i: discord.Interaction, sawal: str):
    await i.response.defer()
    try:
        out = await converse(i.user, i.guild, sawal)
    except AIError as e:
        return await i.followup.send(e.user_msg)
    await i.followup.send(out, allowed_mentions=NO_MENTIONS)


@bot.tree.command(name="afk", description="Khud ko AFK mark karo")
async def afk_cmd(i: discord.Interaction, reason: Optional[str] = None):
    r = set_afk(i.user.id, reason or "")
    await i.response.send_message(f"Theek hai, AFK set: {r}. Wapas aake kuch likh dena.", ephemeral=True)


@bot.tree.command(name="status", description="System status")
async def status(i: discord.Interaction):
    up = str(dt.timedelta(seconds=int(time.time() - START)))
    s = data["stats"]
    e = discord.Embed(title="🤖 Lost_Gang Manager Status", color=0x2ECC71)
    e.add_field(name="Uptime", value=up)
    e.add_field(name="Ping", value=f"{round(bot.latency * 1000)} ms")
    e.add_field(name="AutoMod", value="ON ✅" if data["automod"] else "OFF ❌")
    e.add_field(name="Raid mode", value="ON 🚨" if time.time() < raid_until else "OFF")
    e.add_field(name="AI", value=f"{last_ok_model or 'abhi use nahi hua'}" + (" ⚠️" if last_ai_error else " ✅"))
    e.add_field(name="Aaj ke stats", value=f"Msgs {s['messages']} | Warns {s['warns']} | Timeouts {s['timeouts']}", inline=False)
    await i.response.send_message(embed=e)


@bot.tree.command(name="help", description="Commands list")
async def help_cmd(i: discord.Interaction):
    await i.response.send_message(
        "**🤖 Lost_Gang Manager (Jarvis) Commands**\n"
        "`/ask` - Jarvis se baat\n`/status` - System status\n`/server` - Server info\n"
        "`/rules` - Rules\n`/poll` - Poll banao\n`/afk` - AFK mark karo\n`/feedback` - Complaint/suggestion Owner tak\n"
        "`/rank` - Apna level\n`/leaderboard` - Top members\n"
        "`/clear` - Meri chat memory clear\n`/jarvis` - Manager controls (Owner)\n`/panel` - Control panel: reports, saza, recipients (Owner)\n"
        "Mujhse normal baat bhi kar sakte ho: mera naam (Jarvis) likho, mention karo ya mere message ka reply do. "
        "Owner/admin natural language me server setup bhi bol sakte hain, Owner approve karega.", ephemeral=True)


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
    prefix = f"{i.guild_id}:{i.user.id}"
    data.setdefault("ai_memory", {}).pop(prefix, None)
    user_mem.pop(i.user.id, None)
    save()
    await i.response.send_message("🧹 Teri chat memory clear ho gayi.", ephemeral=True)


@bot.tree.command(name="rules", description="Server rules")
async def rules(i: discord.Interaction):
    await i.response.send_message(f"📜 **Rules**\n{data['rules']}")


@bot.tree.command(name="feedback", description="Complaint ya suggestion Owner ko bhejo")
@app_commands.choices(kind=[app_commands.Choice(name="Complaint", value="Complaint"),
                            app_commands.Choice(name="Suggestion", value="Suggestion")])
async def feedback(i: discord.Interaction, kind: app_commands.Choice[str], message: str):
    await report_owner(i.guild, kind.value, i.user, i.channel, message, "Owner ko forward kiya", color=0x3498DB, force=True)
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
        msg = f"Ab main {channel.mention} me zaroorat par khud participate karunga (har baar nahi, cooldown ke saath)."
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


@jarvis.command(name="warn", description="Member ko warning do")
@app_commands.check(is_owner)
async def j_warn(i: discord.Interaction, member: discord.Member, reason: str):
    await i.response.send_message("Warning de raha hoon.", ephemeral=True)
    await warn_member(member, None, i.channel, clean(reason, 150) or "Owner ke kehne par")


@jarvis.command(name="clearwarns", description="Member ki warnings saaf karo")
@app_commands.check(is_owner)
async def j_clearwarns(i: discord.Interaction, member: discord.Member):
    data["warnings"].pop(str(member.id), None)
    save()
    await i.response.send_message("✅ Warnings clear.", ephemeral=True)


@jarvis.command(name="memberinfo", description="Member ka profile aur activity")
@app_commands.check(is_owner)
async def j_memberinfo(i: discord.Interaction, member: discord.Member):
    u = data["xp"].get(str(member.id), {"xp": 0, "level": 0})
    w = data["warnings"].get(str(member.id), [])
    afk = data["afk"].get(str(member.id))
    e = discord.Embed(title=str(member), color=0x3498DB)
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="Joined", value=discord.utils.format_dt(member.joined_at, "R") if member.joined_at else "?")
    e.add_field(name="Account", value=discord.utils.format_dt(member.created_at, "R"))
    e.add_field(name="Level", value=f"{u['level']} ({u['xp']} XP)")
    e.add_field(name="Warnings", value=str(len(w)))
    e.add_field(name="AFK", value=afk["reason"] if afk else "Nahi")
    e.add_field(name="Roles", value=", ".join(r.mention for r in member.roles[1:][:15]) or "-", inline=False)
    await i.response.send_message(embed=e, ephemeral=True, allowed_mentions=NO_MENTIONS)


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


@jarvis.command(name="announcechannel", description="Default announcement channel set karo")
@app_commands.check(is_owner)
async def j_announcechannel(i: discord.Interaction, channel: discord.TextChannel):
    data["announce_channel"] = channel.id
    save()
    await i.response.send_message(f"Announcement channel: {channel.mention}", ephemeral=True)


@jarvis.command(name="announce", description="Announcement bhejo ya schedule karo")
@app_commands.check(is_owner)
@app_commands.choices(ping=[app_commands.Choice(name="Koi ping nahi", value="none"),
                            app_commands.Choice(name="@everyone", value="everyone"),
                            app_commands.Choice(name="@here", value="here")])
async def j_announce(i: discord.Interaction, message: str, channel: Optional[discord.TextChannel] = None,
                     ping: Optional[app_commands.Choice[str]] = None, after_minutes: int = 0):
    ch = channel or (i.guild.get_channel(data["announce_channel"]) if data.get("announce_channel") else None)
    if not ch:
        return await i.response.send_message("Channel batao ya pehle `/jarvis announcechannel` set karo.", ephemeral=True)
    text = message.replace("\\n", "\n")[:3500]
    pv = ping.value if ping and ping.value != "none" else None
    if after_minutes > 0:
        after_minutes = min(after_minutes, 10080)
        sid = schedule_announcement(i.guild_id, ch.id, text, time.time() + after_minutes * 60, pv)
        return await i.response.send_message(f"⏰ Announcement #{sid} {after_minutes} minute baad {ch.mention} me jayegi.", ephemeral=True)
    await send_announcement(ch, text, pv)
    await i.response.send_message(f"✅ {ch.mention} me bhej di.", ephemeral=True)


@jarvis.command(name="announcements", description="Scheduled announcements dekho ya (id de kar) cancel karo")
@app_commands.check(is_owner)
async def j_announcements(i: discord.Interaction, cancel_id: Optional[int] = None):
    if cancel_id is not None:
        before = len(data["scheduled_announcements"])
        data["scheduled_announcements"] = [a for a in data["scheduled_announcements"]
                                           if not (a["id"] == cancel_id and a["guild_id"] == i.guild_id)]
        save()
        ok = len(data["scheduled_announcements"]) < before
        return await i.response.send_message("Cancel kar di." if ok else "Is id ki announcement nahi mili.", ephemeral=True)
    L = [a for a in data["scheduled_announcements"] if a["guild_id"] == i.guild_id]
    txt = "\n".join(f"`#{a['id']}` <t:{a['at']}:R> in <#{a['channel_id']}>: {a['text'][:50]}" for a in L) or "Koi scheduled announcement nahi."
    await i.response.send_message(txt, ephemeral=True)


@jarvis.command(name="pending", description="Pending approvals dekho")
@app_commands.check(is_owner)
async def j_pending(i: discord.Interaction):
    L = [e for e in data["pending_approvals"].values() if e.get("guild_id") == i.guild_id]
    L = L[:20]
    txt = "\n".join(
        f"`{e.get('plan_id', 'NO-ID')}` **{e.get('status', 'pending')}** — <#{e.get('channel_id')}> — "
        f"{e.get('plan', {}).get('summary', 'Plan')[:65]} ({len(e.get('plan', {}).get('actions', []))} actions)"
        + (f" — current action: {e.get('current_action')} ({e.get('current_action_status')})" if e.get('status') in ('executing', 'interrupted') else "")
        for e in L
    ) or "Koi pending/interrupted approval nahi."
    txt += "\n\nApprove: `haan PLAN-ID` | Reject: `cancel PLAN-ID`. Executing/interrupted plans automatic retry nahi honge."
    await i.response.send_message(txt, ephemeral=True)


@jarvis.command(name="undo", description="Pichla Jarvis action undo karo")
@app_commands.check(is_owner)
async def j_undo(i: discord.Interaction):
    await i.response.send_message("Undo chal raha hai...", ephemeral=True)
    await undo_last(i.channel)


@jarvis.command(name="aitest", description="Gemini AI keys aur models test karo")
@app_commands.check(is_owner)
@app_commands.describe(provider="Kis Gemini key ko test karna hai (khali = automatic failover)")
@app_commands.choices(provider=[app_commands.Choice(name="Automatic (key 1 -> 2 -> 3 -> 4)", value="auto"),
                                app_commands.Choice(name="Sirf Gemini key 1", value="gemini1"),
                                app_commands.Choice(name="Sirf Gemini key 2", value="gemini2"),
                                app_commands.Choice(name="Sirf Gemini key 3", value="gemini3"),
                                app_commands.Choice(name="Sirf Gemini key 4", value="gemini4")])
async def j_aitest(i: discord.Interaction, provider: Optional[app_commands.Choice[str]] = None):
    await i.response.defer(ephemeral=True)
    if not ai_available():
        return await i.followup.send("❌ Koi AI key nahi mili. FadeHost environment variables me `GEMINI_API_KEY_1` "
                                     "(aur `GEMINI_API_KEY_2/3/4`) daalo.", ephemeral=True)
    only = provider.value if provider and provider.value != "auto" else None
    info = (f"Models: `{AI_MODELS}` | limit: `{GEMINI_RPM}/min` har key\n" + "\n".join(ai_status_lines()) +
            f"\nStartup check: `{model_check_result}`")
    try:
        await ask_ai("Sirf 'ok' likho.", [{"role": "user", "content": "test"}], 20, only=only)
        await i.followup.send(f"✅ AI chal raha hai (jawab dene wala: `{last_ok_model}`).\n{info}", ephemeral=True)
    except AIError as e:
        await i.followup.send(f"❌ AI jawab nahi de raha.\nWajah: `{e.detail or last_ai_error or 'pata nahi'}`\n{info}", ephemeral=True)


bot.tree.add_command(jarvis)


# ----------------------------------------------------------------- analysis + charts + reports
KIND_LABEL = {"abuse": "Abusive language", "nsfw": "NSFW", "spam": "Spam", "link": "New-member links",
              "raid": "Raid", "fight": "Fights", "manual": "Manual actions"}
CHART = {"bg": "#1e1f22", "panel": "#2b2d31", "text": "#f2f3f5", "muted": "#9aa0a6", "grid": "#3a3c42",
         "blue": "#5865F2", "red": "#ED4245", "green": "#57F287", "yellow": "#FEE75C",
         "orange": "#F0A04B", "purple": "#B07CFF"}
KIND_COLOR = {"abuse": CHART["red"], "nsfw": CHART["purple"], "spam": CHART["orange"], "link": CHART["yellow"],
              "raid": CHART["red"], "fight": CHART["blue"], "manual": CHART["muted"]}
ACTION_COLOR = {"Warnings": CHART["yellow"], "Timeouts": CHART["orange"], "Bans": CHART["red"],
                "Kicks": CHART["purple"], "Monitored": CHART["blue"], "Other": CHART["muted"]}


def tz_label():
    return f"UTC{S('tz_offset'):+d}"


def _trend(cur, prev):
    if prev == 0:
        return "new" if cur else "0%"
    return f"{round((cur - prev) * 100 / prev):+d}%"


def collect_stats(guild, since, until, bucket_sec=3600):
    """Is period ke incidents + activity ka poora hisaab (chart aur analysis dono isi se bante hain)."""
    since, until = int(since), int(until)
    span = max(60, until - since)
    while span / bucket_sec > 48:
        bucket_sec *= 2
    tz = S("tz_offset") * 3600
    gid = guild.id
    inc = [x for x in data["incidents"] if x["g"] == gid and since <= x["t"] < until]
    prev_inc = sum(1 for x in data["incidents"] if x["g"] == gid and since - span <= x["t"] < since)
    kinds = Counter(x["k"] for x in inc)
    acts = Counter()
    for x in inc:
        a = x["a"]
        if a.startswith("timeout"):
            acts["Timeouts"] += 1
        elif a.startswith("warn"):
            acts["Warnings"] += 1
        elif a.startswith("ban"):
            acts["Bans"] += 1
        elif a.startswith("kick"):
            acts["Kicks"] += 1
        elif a == "monitor":
            acts["Monitored"] += 1
        else:
            acts["Other"] += 1
    offenders, names = Counter(), {}
    for x in inc:
        if x["u"]:
            offenders[x["u"]] += 1
            names[x["u"]] = x["n"] or str(x["u"])
    chans = Counter(x["c"] for x in inc if x["c"])
    top_ch = []
    for cid, n in chans.most_common(5):
        ch = guild.get_channel(cid)
        top_ch.append((ch.name if ch else str(cid), n))

    start = since - (since % bucket_sec)
    nb = max(1, -(-(until - start) // bucket_sec))
    incs = [0] * nb
    for x in inc:
        idx = (x["t"] - start) // bucket_sec
        if 0 <= idx < nb:
            incs[idx] += 1
    use_msgs = bucket_sec >= 3600 and bucket_sec % 3600 == 0
    msgs = [0] * nb if use_msgs else None
    tot_m = tot_j = tot_l = prev_m = 0
    if use_msgs:
        h0, h1 = since // 3600, (until - 1) // 3600
        ph0 = h0 - (h1 - h0 + 1)
        for hk, v in data["hourly"].items():
            h = int(hk)
            if h0 <= h <= h1:
                tot_m += v.get("m", 0)
                tot_j += v.get("j", 0)
                tot_l += v.get("l", 0)
                idx = (h * 3600 - start) // bucket_sec
                if 0 <= idx < nb:
                    msgs[idx] += v.get("m", 0)
            elif ph0 <= h < h0:
                prev_m += v.get("m", 0)
    fmt = "%H:%M" if span <= 26 * 3600 else "%d %H:%M"
    labels = [time.strftime(fmt, time.gmtime(start + i * bucket_sec + tz)) for i in range(nb)]
    peak = None
    if msgs and max(msgs) > 0:
        i = msgs.index(max(msgs))
        peak = (labels[i], msgs[i])
    return {
        "since": since, "until": until, "span": span, "bucket": bucket_sec,
        "msgs": tot_m if use_msgs else None, "msgs_trend": _trend(tot_m, prev_m) if use_msgs else "",
        "joins": tot_j, "leaves": tot_l,
        "incidents": len(inc), "inc_trend": _trend(len(inc), prev_inc),
        "kinds": kinds, "actions": acts,
        "offenders": [(u, names.get(u, str(u)), c) for u, c in offenders.most_common(5)],
        "channels": top_ch, "peak": peak,
        "timeline": {"labels": labels, "msgs": msgs, "inc": incs},
    }


def rule_analysis(stats):
    """AI na chale to bhi saaf Roman Urdu khulasa."""
    lines = []
    n = stats["incidents"]
    if n == 0:
        lines.append("✅ Is dauran koi moderation incident nahi hua. Server shant raha.")
    else:
        lines.append(f"⚠️ Is dauran **{n}** incidents hue (pichle period se {stats['inc_trend']}).")
        if stats["kinds"]:
            k, c = stats["kinds"].most_common(1)[0]
            lines.append(f"Sab se zyada masla: **{KIND_LABEL.get(k, k)}** ({c} dafa).")
        if stats["offenders"]:
            _, name, c = stats["offenders"][0]
            lines.append(f"Sab se zyada incidents: **{name}** ({c}).")
        if stats["channels"]:
            name, c = stats["channels"][0]
            lines.append(f"Sab se zyada incidents wala channel: **#{name}** ({c}).")
        t, w = stats["actions"].get("Timeouts", 0), stats["actions"].get("Warnings", 0)
        lines.append(f"Bot ne {w} warnings aur {t} timeouts diye.")
    if stats["peak"]:
        lines.append(f"Sab se active waqt: **{stats['peak'][0]}** ({stats['peak'][1]} messages).")
    if stats["msgs"] is not None:
        lines.append(f"Messages {stats['msgs']} ({stats['msgs_trend']}), joins {stats['joins']}, leaves {stats['leaves']}.")
    return "\n".join(lines)


async def ai_analysis_text(stats):
    """(text, used_ai). AI band ho to rule_analysis."""
    fallback = rule_analysis(stats)
    if not S("ai_analysis") or not ai_available():
        return fallback, False
    payload = {
        "period_hours": round(stats["span"] / 3600, 1), "timezone": tz_label(),
        "messages": stats["msgs"], "messages_change": stats["msgs_trend"],
        "incidents": stats["incidents"], "incidents_change": stats["inc_trend"],
        "by_type": {KIND_LABEL.get(k, k): v for k, v in stats["kinds"].items()},
        "actions": dict(stats["actions"]), "joins": stats["joins"], "leaves": stats["leaves"],
        "top_offenders": [{"name": n, "count": c} for _, n, c in stats["offenders"]],
        "top_channels": [{"name": n, "count": c} for n, c in stats["channels"]],
        "peak_activity": stats["peak"],
    }
    system = ("Tum Lost_Gang Manager ho. Neeche Discord server ki moderation stats (JSON) hain. Roman Urdu me professional "
              "analysis likho is format me: **Khulasa** (2-3 lines), **Ahem baatein** (3 bullets), **Sifarishat** (3 bullets). "
              "Sirf diye gaye data se baat karo, andaza ya jhoot mat likho. Total 1000 characters se kam.")
    try:
        out = await ask_ai(system, [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], 700)
    except AIError:
        return fallback, False
    return out[:1800], True


def _ascii(s, n=16):
    s = re.sub(r"[^\x20-\x7e]", "", str(s)).strip()
    return (s or "user")[:n]


def _render_dashboard_sync(stats, title, subtitle):
    """Professional dashboard PNG (matplotlib). Thread me chalta hai."""
    from matplotlib.figure import Figure
    from matplotlib.ticker import MaxNLocator
    C = CHART
    fig = Figure(figsize=(14, 9), dpi=100, facecolor=C["bg"])
    gs_top = fig.add_gridspec(1, 6, left=0.05, right=0.97, top=0.86, bottom=0.76, wspace=0.12)
    gs = fig.add_gridspec(2, 6, left=0.05, right=0.97, top=0.69, bottom=0.12, hspace=0.5, wspace=1.9)
    fig.text(0.05, 0.945, title, color=C["text"], fontsize=20, fontweight="bold", va="center")
    fig.text(0.05, 0.905, subtitle, color=C["muted"], fontsize=11, va="center")
    fig.text(0.05, 0.02, "Generated by Lost_Gang Manager", color=C["muted"], fontsize=9, ha="left")

    def panel(ax, name):
        ax.set_facecolor(C["panel"])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.tick_params(colors=C["muted"], labelsize=9, length=0)
        ax.set_title(name, loc="left", color=C["text"], fontsize=12, fontweight="bold", pad=10)

    def empty(ax, msg):
        ax.text(0.5, 0.5, msg, color=C["muted"], ha="center", va="center", fontsize=11, transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])

    def hbar(ax, items, color):
        items = items[::-1]
        names = [_ascii(n) for n, _ in items]
        vals = [v for _, v in items]
        ax.barh(names, vals, color=color, height=0.6)
        ax.set_ylim(-0.6, max(len(vals), 4) - 0.4)
        top = max(vals)
        for i, v in enumerate(vals):
            ax.text(v + top * 0.03, i, str(v), color=C["text"], va="center", fontsize=9)
        ax.set_xlim(0, top * 1.3)
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        ax.tick_params(axis="y", colors=C["text"], labelsize=9)

    acts = stats["actions"]
    kpis = [("MESSAGES", f"{stats['msgs']:,}" if stats["msgs"] is not None else "-", stats["msgs_trend"], C["blue"]),
            ("INCIDENTS", str(stats["incidents"]), stats["inc_trend"], C["red"]),
            ("WARNINGS", str(acts.get("Warnings", 0)), "", C["yellow"]),
            ("TIMEOUTS", str(acts.get("Timeouts", 0)), "", C["orange"]),
            ("JOINS", str(stats["joins"]), "", C["green"]),
            ("LEAVES", str(stats["leaves"]), "", C["muted"])]
    for i, (label, value, trend, color) in enumerate(kpis):
        ax = fig.add_subplot(gs_top[0, i])
        ax.set_facecolor(C["panel"])
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.text(0.5, 0.66, value, color=color, fontsize=22, fontweight="bold", ha="center", va="center",
                transform=ax.transAxes)
        ax.text(0.5, 0.2, label + (f"  {trend}" if trend else ""), color=C["muted"], fontsize=9, ha="center",
                va="center", transform=ax.transAxes)

    tl = stats["timeline"]
    labels = tl["labels"]
    x = list(range(len(labels)))
    ax = fig.add_subplot(gs[0, 0:4])
    panel(ax, "Activity and incidents over time")
    has_msgs = tl["msgs"] is not None and any(tl["msgs"])
    if has_msgs:
        ax.bar(x, tl["msgs"], color=C["blue"], alpha=0.85, width=0.72)
        ax.set_ylabel("Messages", color=C["muted"], fontsize=9)
        ax2 = ax.twinx()
        ax2.plot(x, tl["inc"], color=C["red"], marker="o", markersize=4, linewidth=2)
        ax2.fill_between(x, tl["inc"], color=C["red"], alpha=0.15)
        ax2.set_ylim(0, max(max(tl["inc"]), 1) * 1.4)
        ax2.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax2.tick_params(colors=C["red"], labelsize=9, length=0)
        ax2.set_ylabel("Incidents", color=C["red"], fontsize=9)
        for sp in ax2.spines.values():
            sp.set_visible(False)
    else:
        ax.bar(x, tl["inc"], color=C["red"], width=0.72)
        ax.set_ylim(0, max(max(tl["inc"]), 1) * 1.25)
        ax.set_ylabel("Incidents", color=C["muted"], fontsize=9)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    step = max(1, len(labels) // 8)
    ax.set_xticks(x[::step])
    ax.set_xticklabels(labels[::step], fontsize=9)
    ax.set_xlim(-0.6, len(x) - 0.4)
    ax.grid(axis="y", color=C["grid"], linewidth=0.6)
    ax.set_axisbelow(True)

    ax = fig.add_subplot(gs[0, 4:6])
    panel(ax, "Incidents by type")
    kinds = stats["kinds"].most_common(6)
    if kinds:
        hbar(ax, [(KIND_LABEL.get(k, k), v) for k, v in kinds], [KIND_COLOR.get(k, C["muted"]) for k, _ in kinds][::-1])
    else:
        empty(ax, "No incidents - all clear")

    ax = fig.add_subplot(gs[1, 0:2])
    panel(ax, "Top members by incidents")
    if stats["offenders"]:
        hbar(ax, [(n, c) for _, n, c in stats["offenders"]], C["orange"])
    else:
        empty(ax, "No data")

    ax = fig.add_subplot(gs[1, 2:4])
    panel(ax, "Top channels by incidents")
    if stats["channels"]:
        hbar(ax, [("#" + n, c) for n, c in stats["channels"]], C["blue"])
    else:
        empty(ax, "No data")

    ax = fig.add_subplot(gs[1, 4:6])
    panel(ax, "Actions taken")
    items = [(k, v) for k, v in acts.most_common() if v]
    if items:
        wedges, _ = ax.pie([v for _, v in items], colors=[ACTION_COLOR.get(k, C["muted"]) for k, _ in items],
                           startangle=90, counterclock=False, wedgeprops={"width": 0.38, "edgecolor": C["panel"]})
        ax.text(0, 0, str(sum(v for _, v in items)), color=C["text"], ha="center", va="center", fontsize=18,
                fontweight="bold")
        ax.legend(wedges, [f"{k} ({v})" for k, v in items], loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=2,
                  frameon=False, labelcolor=C["text"], fontsize=9)
        ax.set_aspect("equal")
    else:
        empty(ax, "No actions")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=C["bg"])
    return buf.getvalue()


async def render_chart(stats, title, subtitle):
    """PNG bytes ya None (matplotlib install na ho ya error aaye to bot band nahi hota, bas chart skip)."""
    loop = asyncio.get_running_loop()
    lock = render_lock
    acquired = False
    try:
        if lock:
            await lock.acquire()
            acquired = True
        return await loop.run_in_executor(None, _render_dashboard_sync, stats, title, subtitle)
    except ImportError:
        print("matplotlib install nahi hai, chart skip kar raha hoon (requirements.txt me matplotlib hai).")
    except Exception as e:
        print("Chart render fail:", repr(e))
    finally:
        if acquired:
            lock.release()
    return None


def _when(ts):
    return time.strftime("%d %b %H:%M", time.gmtime(ts + S("tz_offset") * 3600))


async def send_report(guild, since=None, until=None, manual=False):
    """Full analysis + chart sab chune hue members ko DM. (kitnon ko gaya, jinko nahi gaya) return."""
    until = int(until or time.time())
    since = int(since or until - (S("report_hours") or 10) * 3600)
    stats = collect_stats(guild, since, until, 3600)
    text, used_ai = await ai_analysis_text(stats)
    subtitle = f"{_when(since)}  ->  {_when(until)}   ({tz_label()})"
    png = await render_chart(stats, f"{guild.name} - Moderation and Activity Report", subtitle)
    e = discord.Embed(title=f"📊 {guild.name} — {round(stats['span'] / 3600)} ghante ki report",
                      description=text[:3800], color=0x1ABC9C, timestamp=dt.datetime.now(dt.timezone.utc))
    msgs = f"{stats['msgs']:,} ({stats['msgs_trend']})" if stats["msgs"] is not None else "-"
    e.add_field(name="Messages", value=msgs)
    e.add_field(name="Incidents", value=f"{stats['incidents']} ({stats['inc_trend']})")
    e.add_field(name="Joins / Leaves", value=f"{stats['joins']} / {stats['leaves']}")
    if stats["offenders"]:
        e.add_field(name="Top members", value="\n".join(f"{n} — {c}" for _, n, c in stats["offenders"][:3])[:1000])
    if png:
        e.set_image(url="attachment://report.png")
    e.set_footer(text=f"{subtitle} | analysis: {'AI' if used_ai else 'rule-based'}" + (" | manual" if manual else ""))
    ids = recipients_ids("report")

    def make():
        kw = {"embed": e}
        if png:
            kw["file"] = discord.File(io.BytesIO(png), filename="report.png")
        return kw

    failed = await dm_many(ids, make)
    if failed:
        await log_send(guild, content="⚠️ Report ye members ko DM nahi ho saki (unki DMs band hongi): " +
                       ", ".join(f"<@{u}>" for u in failed), allowed_mentions=NO_MENTIONS)
    return len(ids) - len(failed), failed


async def send_burst_report(guild):
    """Bot ne ek hi waqt me bohat actions liye: alag alag DM ke bajaye ek chart summary."""
    now = int(time.time())
    window = S("burst_window_min") * 60
    stats = collect_stats(guild, now - window, now, 60)
    png = await render_chart(stats, f"{guild.name} - Alert burst", f"Last {S('burst_window_min')} minutes  ({tz_label()})")
    top = ", ".join(f"{n} ({c})" for _, n, c in stats["offenders"][:3]) or "-"
    e = discord.Embed(
        title="📈 Bohat zyada incidents — summary chart",
        description=(f"Pichle **{S('burst_window_min')} minute** me **{stats['incidents']}** incidents hue, isliye alag alag "
                     f"alerts ke bajaye ye ek summary bheji hai. Agle {S('burst_window_min')} minute tak individual DM alerts "
                     f"nahi aayenge (log channel me aate rahenge).\nTop members: {top}"),
        color=0xE67E22, timestamp=dt.datetime.now(dt.timezone.utc))
    if png:
        e.set_image(url="attachment://burst.png")

    def make():
        kw = {"embed": e}
        if png:
            kw["file"] = discord.File(io.BytesIO(png), filename="burst.png")
        return kw

    await dm_many(recipients_ids("alert"), make)


@tasks.loop(minutes=5)
async def report_loop():
    hours = S("report_hours")
    if hours <= 0:
        return
    now = int(time.time())
    last = data.get("last_report_at") or 0
    if last == 0:
        data["last_report_at"] = now          # pehli report ek period baad
        save()
        return
    if now - last < hours * 3600:
        return
    data["last_report_at"] = now              # pehle likho taake error par bar bar report na jaye
    save()
    since = max(last, now - 72 * 3600)
    for g in bot.guilds:
        try:
            await send_report(g, since, now)
        except Exception as e:
            print("Report error:", repr(e))


@report_loop.before_loop
async def _wait_ready_r():
    await bot.wait_until_ready()


# ----------------------------------------------------------------- edited messages bhi monitor hote hain
@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if after.author.bot or not after.guild or before.content == after.content or not data["automod"]:
        return
    key = (after.id, after.edited_at.timestamp() if after.edited_at else 0)
    if key in seen_edits:
        return
    seen_edits.append(key)
    await automod(after, edited=True)


# ----------------------------------------------------------------- owner control panel
def _mentions(ids):
    return ", ".join(f"<@{u}>" for u in ids) or "-"


def panel_embed(guild):
    def mark(b):
        return "✅" if b else "❌"
    last = data.get("last_report_at") or 0
    hours = S("report_hours")
    nxt = f"<t:{last + hours * 3600}:R>" if (last and hours) else ("pehli report ek period baad" if hours else "band")
    e = discord.Embed(title="🎛️ Lost_Gang Manager — Control Panel", color=0x5865F2,
                      description="Neeche ke buttons se sab kuch custom karo. Sirf Owner ye panel dekh/badal sakta hai.")
    e.add_field(name="🛡️ Moderation", value=(
        f"AutoMod: {mark(data['automod'])}\nGaali par reaction ⚠️: {mark(S('react_abuse'))}\n"
        f"Gaali wala message delete: {mark(S('delete_abusive'))}\nNSFW filter: {mark(S('nsfw_filter'))} "
        f"(image scan {mark(S('nsfw_image_scan'))})\nNaye member links: {mark(S('link_filter'))}"), inline=True)
    e.add_field(name="⚖️ Saza", value=(
        f"**{S('warns_before_timeout')}** warning ke baad **{S('timeout_minutes')} min** timeout "
        f"(har baar barhta hai, max {S('max_timeout_minutes')} min)\nWarning expiry: {S('warn_expiry_days')} din\n"
        f"Ban ki permission: {S('ban_suggest_after')} timeouts ke baad (Owner DM me approve karta hai)"), inline=True)
    e.add_field(name="💬 Baat-cheet", value=(
        f"Mode: **{'sirf ping/naam/reply par' if S('talk_mode') == 'mention' else 'active (khud bhi bolta hai)'}**\n"
        f"Level-up messages: {mark(S('levelup_msgs'))}"), inline=False)
    e.add_field(name="📬 Reports", value=(
        f"Analysis har **{hours}** ghante (agli: {nxt})\nInstant alerts: **{S('alert_level')}**\n"
        f"Burst: {S('burst_limit')} alerts / {S('burst_window_min')} min se zyada → sirf chart\nTimezone: {tz_label()}"),
        inline=False)
    e.add_field(name="👥 Analysis reports ye members ko jati hain", value=_mentions(recipients_ids("report")), inline=False)
    e.add_field(name="🚨 Instant alerts ye members ko jate hain", value=_mentions(recipients_ids("alert")), inline=False)
    e.add_field(name="🧠 AI", value="\n".join(ai_status_lines())[:1000], inline=False)
    e.set_footer(text=f"Extra words: {len(S('custom_words'))} | Allow words: {len(S('allow_words'))}")
    return e


def _num(text, key):
    lo, hi = SETTING_LIMITS[key]
    try:
        return max(lo, min(hi, int(str(text).strip())))
    except ValueError:
        return S(key)


async def _panel_refresh(i, note="✅ Save ho gaya."):
    try:
        await i.response.edit_message(embed=panel_embed(i.guild), view=PanelView())
    except Exception as e:
        print("Panel refresh fallback:", repr(e))
        if not i.response.is_done():
            await i.response.send_message(note, ephemeral=True)


class ToggleBtn(discord.ui.Button):
    def __init__(self, label, key, row, top=False):
        on = bool(data.get(key)) if top else bool(S(key))
        super().__init__(label=f"{label}: {'ON' if on else 'OFF'}", row=row,
                         style=discord.ButtonStyle.green if on else discord.ButtonStyle.secondary)
        self.key, self.top = key, top

    async def callback(self, i: discord.Interaction):
        if self.top:
            data[self.key] = not data.get(self.key)
        else:
            set_setting(self.key, not S(self.key))
        save()
        self.view.stop()
        await _panel_refresh(i)


class CycleBtn(discord.ui.Button):
    def __init__(self, label, key, row):
        super().__init__(label=f"{label}: {S(key)}", row=row, style=discord.ButtonStyle.primary)
        self.key = key

    async def callback(self, i: discord.Interaction):
        opts = SETTING_CHOICES[self.key]
        cur = S(self.key)
        set_setting(self.key, opts[(opts.index(cur) + 1) % len(opts)])
        save()
        self.view.stop()
        await _panel_refresh(i)


def _select_defaults(ids):
    try:
        return [discord.SelectDefaultValue(id=u, type=discord.SelectDefaultValueType.user) for u in ids[:10]]
    except Exception:
        return []


class RecipientSelect(discord.ui.UserSelect):
    def __init__(self, key, placeholder, row):
        try:
            super().__init__(placeholder=placeholder, min_values=0, max_values=10, row=row,
                             default_values=_select_defaults(S(key)))
        except TypeError:
            super().__init__(placeholder=placeholder, min_values=0, max_values=10, row=row)
        self.key = key

    async def callback(self, i: discord.Interaction):
        set_setting(self.key, [u.id for u in self.values])
        save()
        self.view.stop()
        await _panel_refresh(i)


class PunishModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Saza settings", timeout=600)
        self.f1 = discord.ui.TextInput(label="Timeout se pehle kitni warnings", default=str(S("warns_before_timeout")), max_length=2)
        self.f2 = discord.ui.TextInput(label="Pehla timeout (minutes)", default=str(S("timeout_minutes")), max_length=4)
        self.f3 = discord.ui.TextInput(label="Zyada se zyada timeout (minutes)", default=str(S("max_timeout_minutes")), max_length=5)
        self.f4 = discord.ui.TextInput(label="Warning expiry (din, 0=kabhi nahi)", default=str(S("warn_expiry_days")), max_length=3)
        self.f5 = discord.ui.TextInput(label="Ban permission itne timeouts ke baad", default=str(S("ban_suggest_after")), max_length=2)
        for f in (self.f1, self.f2, self.f3, self.f4, self.f5):
            self.add_item(f)

    async def on_submit(self, i: discord.Interaction):
        set_setting("warns_before_timeout", _num(self.f1.value, "warns_before_timeout"))
        set_setting("timeout_minutes", _num(self.f2.value, "timeout_minutes"))
        set_setting("max_timeout_minutes", _num(self.f3.value, "max_timeout_minutes"))
        set_setting("warn_expiry_days", _num(self.f4.value, "warn_expiry_days"))
        set_setting("ban_suggest_after", _num(self.f5.value, "ban_suggest_after"))
        save()
        await _panel_refresh(i)


class ReportModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Report settings", timeout=600)
        self.f1 = discord.ui.TextInput(label="Report har kitne ghante (0=band)", default=str(S("report_hours")), max_length=3)
        self.f2 = discord.ui.TextInput(label="Burst: itne alerts ke baad chart", default=str(S("burst_limit")), max_length=2)
        self.f3 = discord.ui.TextInput(label="Burst window (minutes)", default=str(S("burst_window_min")), max_length=3)
        self.f4 = discord.ui.TextInput(label="Timezone UTC offset (Pakistan = 5)", default=str(S("tz_offset")), max_length=3)
        for f in (self.f1, self.f2, self.f3, self.f4):
            self.add_item(f)

    async def on_submit(self, i: discord.Interaction):
        set_setting("report_hours", _num(self.f1.value, "report_hours"))
        set_setting("burst_limit", _num(self.f2.value, "burst_limit"))
        set_setting("burst_window_min", _num(self.f3.value, "burst_window_min"))
        set_setting("tz_offset", _num(self.f4.value, "tz_offset"))
        save()
        await _panel_refresh(i)


class WordsModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="Words settings", timeout=600)
        self.f1 = discord.ui.TextInput(label="Extra gaali words (comma se alag)", style=discord.TextStyle.paragraph,
                                       default=", ".join(S("custom_words"))[:3000], required=False, max_length=3000)
        self.f2 = discord.ui.TextInput(label="Allow words (gaali na maane jayen)", style=discord.TextStyle.paragraph,
                                       default=", ".join(S("allow_words"))[:3000], required=False, max_length=3000)
        self.add_item(self.f1)
        self.add_item(self.f2)

    @staticmethod
    def _words(text):
        parts = re.split(r"[,\n]+", text or "")
        return list(dict.fromkeys(p.strip().lower() for p in parts if p.strip()))

    async def on_submit(self, i: discord.Interaction):
        set_setting("custom_words", self._words(self.f1.value))
        set_setting("allow_words", self._words(self.f2.value))
        save()
        await _panel_refresh(i)


class PanelButton(discord.ui.Button):
    def __init__(self, label, action, row, style=discord.ButtonStyle.primary):
        super().__init__(label=label, row=row, style=style)
        self.action = action

    async def callback(self, i: discord.Interaction):
        if self.action == "punish":
            return await i.response.send_modal(PunishModal())
        if self.action == "reports":
            return await i.response.send_modal(ReportModal())
        if self.action == "words":
            return await i.response.send_modal(WordsModal())
        if self.action == "refresh":
            self.view.stop()
            return await _panel_refresh(i, "🔄")
        if self.action == "now":
            await i.response.defer(ephemeral=True, thinking=True)
            ok, failed = await send_report(i.guild, manual=True)
            msg = f"✅ Report {ok} member(s) ko DM kar di."
            if failed:
                msg += " DM nahi gayi: " + ", ".join(f"<@{u}>" for u in failed) + " (shayad unki DMs band hain)."
            await i.followup.send(msg, ephemeral=True, allowed_mentions=NO_MENTIONS)


class PanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=900)
        self.add_item(ToggleBtn("Moderation", "automod", 0, top=True))
        self.add_item(ToggleBtn("Reaction", "react_abuse", 0))
        self.add_item(ToggleBtn("Member DM notice", "dm_moderation_notice", 0))
        self.add_item(ToggleBtn("Delete gaali", "delete_abusive", 0))
        self.add_item(ToggleBtn("NSFW", "nsfw_filter", 0))
        self.add_item(ToggleBtn("Image scan", "nsfw_image_scan", 0))
        self.add_item(ToggleBtn("Links", "link_filter", 1))
        self.add_item(ToggleBtn("Level-up msg", "levelup_msgs", 1))
        self.add_item(CycleBtn("Baat", "talk_mode", 1))
        self.add_item(CycleBtn("Alerts", "alert_level", 1))
        self.add_item(ToggleBtn("Owner ko bhi", "include_owner", 1))
        self.add_item(RecipientSelect("alert_recipients", "🚨 Instant alerts kis kis ko jayen", 2))
        self.add_item(RecipientSelect("report_recipients", "📊 Analysis reports kis kis ko jayen", 3))
        self.add_item(PanelButton("Saza", "punish", 4))
        self.add_item(PanelButton("Reports", "reports", 4))
        self.add_item(PanelButton("Words", "words", 4))
        self.add_item(PanelButton("Report abhi", "now", 4, discord.ButtonStyle.green))
        self.add_item(PanelButton("Refresh", "refresh", 4, discord.ButtonStyle.secondary))

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != OWNER_ID:
            await i.response.send_message("🔒 Ye panel sirf Owner ke liye hai.", ephemeral=True)
            return False
        return True


@bot.tree.command(name="panel", description="Owner control panel: settings, reports, recipients")
@app_commands.check(is_owner)
async def panel_cmd(i: discord.Interaction):
    await i.response.send_message(embed=panel_embed(i.guild), view=PanelView(), ephemeral=True)


# ----------------------------------------------------------------- daily report
def build_report(guild):
    s = data["stats"]
    top = sorted(data["channel_activity"].items(), key=lambda x: -x[1])[:5]
    lines = "\n".join(f"<#{c}> - {n} msgs" for c, n in top) or "-"
    e = discord.Embed(title="📊 Lost_Gang Manager Activity Report", color=0x1ABC9C, timestamp=dt.datetime.now(dt.timezone.utc))
    e.add_field(name="Messages", value=s["messages"])
    e.add_field(name="New joins", value=s["joins"])
    e.add_field(name="Leaves", value=s.get("leaves", 0))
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
        if S("daily_dm"):
            await dm_many(recipients_ids("report"), lambda: {"embed": e})
    data["stats"] = {k: 0 for k in data["stats"]}
    data["channel_activity"] = {}
    save()


# ----------------------------------------------------------------- start
def acquire_instance_lock():
    """Ek hi container me do bot instance na chalen."""
    try:
        import fcntl
    except ImportError:
        return None
    f = open("bot.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Doosra bot instance pehle se chal raha hai. Is wale ko band kar raha hoon.")
        sys.exit(1)
    except OSError:
        pass
    return f


if __name__ == "__main__":
    _instance_lock = acquire_instance_lock()
    bot.run(TOKEN)
