import asyncio
import json
import logging
import os
import random
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from database import Database
from audio_engine import (
    google_search_music,
    search_youtube_music,
    search_gfw_music,
    search_deezer_music,
    search_itunes_music,
    search_musicbrainz_music,
    search_parssource_music,
    search_8d_music,
    search_google_web_music,
    download_audio,
    download_8d_audio,
    download_from_google_result,
    download_via_gfw_spotify,
    apply_audio_effects,
    get_audio_duration,
)

# پیش‌کامپایل الگوهای پرتکرار برای سرعت بالاتر در پردازش پیام‌ها
RE_YT_URL = re.compile(r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/[^\s]+", re.I)
RE_SP_URL = re.compile(r"https?://open\.spotify\.com/[^\s]+", re.I)
RE_FIRST_URL = re.compile(r"https?://[^\s]+")
RE_SEARCH_8D = re.compile(r"^(?:سرچ\s+(?:d8|8d)|(?:d8|8d)\s+سرچ)\s+", re.I)
RE_SEARCH_GOOGLE = re.compile(r"^(?:سرچ\s+گوگل|گوگل\s+سرچ|جستجو\s+گوگل|جست‌وجو\s+گوگل)\s+", re.I)
RE_PLAY_GOOGLE = re.compile(r"^(?:پخش\s+از\s+گوگل|پخش\s+گوگل|گوگل)\s+", re.I)
RE_PLAY_8D = re.compile(r"^پخش\s+(?:8d|d8)\s+", re.I)
RE_TREBLE = re.compile(r"^(?:تریبل|تربل|شفافیت|treble)(?:\s|$)", re.I)
RE_DIGITS = re.compile(r"\d+")
RE_FLOAT = re.compile(r"\d+(?:\.\d+)?")

logging.basicConfig(level=logging.INFO)

db = Database()
def is_creator(user_guid):
    try:
        return db.is_creator(user_guid)
    except Exception:
        return False

def is_owner(user_guid):
    try:
        return db.is_owner(user_guid)
    except Exception:
        return False

async def get_replied_user_guid(client, chat_guid, replied_msg):
    """استخراج GUID کاربر پیام ریپلای‌شده"""
    if not replied_msg:
        return None
    rmsg = await fetch_replied_message(client, chat_guid, replied_msg)
    if not rmsg:
        return None
    return rmsg.get("author_object_guid") or rmsg.get("author_guid")

class PlayerState:
    def __init__(self):
        self.queue = []
        self.history = []
        self.current = None
        self.paused = False
        self.repeat = "off"  # off | track | list
        self.shuffle = False
        self.volume = 100
        self.speed = 1.0
        self.bass = 0
        self.treble = 0
        self.quality = 320
        self.position = 0
        self.voice_chat_id = None
        self.vc_conn = None
        self.last_search = {}  # {user_guid: [results]}
        self.game = {"active": False, "rounds": 0, "answer": None, "hint": None}

player = PlayerState()


# ذخیره وضعیت ارسال فایل آهنگ برای هر گروه (پیش‌فرض: روشن)
SEND_AUDIO_FILE = {}  # {chat_guid: True/False}
# ذخیره تسک‌های فعال برای هر گروه (پلیر + نوار پیشرفت آنلاین)
ACTIVE_TASKS = {}  # {chat_guid: {"player": ..., "progress_task": ..., "msg_id": ...}}
# قفل جلوگیری از تداخل و خش‌خش هنگام اعمال همزمان افکت‌های صوتی
FX_LOCK = asyncio.Lock()

def format_time(seconds):
    seconds = max(0, int(seconds or 0))
    m, s = divmod(seconds, 60)
    return f"{m:02d}:{s:02d}"

def _make_bar(value, max_val=100, length=8, fill_char="▰", empty_char="▱"):
    pct = max(0, min(100, int((value / max_val) * 100))) if max_val > 0 else 0
    filled = max(0, min(length, int(round((pct / 100) * length))))
    return fill_char * filled + empty_char * (length - filled), pct

def _make_timeline(elapsed, duration, length=14):
    if not duration or duration <= 0:
        return "━" * 2 + "●" + "─" * (length - 3), 0
    ratio = max(0.0, min(1.0, elapsed / duration))
    pct = int(round(ratio * 100))
    pos = min(length - 1, int(round(ratio * (length - 1))))
    bar = ("━" * pos) + "●" + ("─" * (length - 1 - pos))
    return bar, pct

def build_progress_text(title, source, elapsed, duration, status="در حال پخش ▶️", requester="کاربر"):
    prog_bar, pct = _make_timeline(elapsed, duration, length=14)
    vol_val = int(getattr(player, "volume", 100))
    vol_bar, _ = _make_bar(min(vol_val, 100), max_val=100, length=8)
    bass_bar, bass_pct = _make_bar(getattr(player, "bass", 0), max_val=100, length=8)
    treble_bar, treble_pct = _make_bar(getattr(player, "treble", 0), max_val=100, length=8)

    repeat_map = {"off": "خاموش", "track": "آهنگ", "list": "لیست"}
    repeat_fa = repeat_map.get(getattr(player, "repeat", "off"), "خاموش")
    queue_len = len(getattr(player, "queue", []))
    speed = getattr(player, "speed", 1.0)
    quality = getattr(player, "quality", 320)
    is_8d = "8d" in str(source).lower() or "(8d)" in str(title).lower()
    mode_badge = "8D Surround 🎧" if is_8d else "Hi-Fi Stereo 🎵"
    channel = os.getenv("CHANNEL_ID", "").strip()
    channel_line = f"\n┃ 📢 کانال : {channel}" if channel else ""

    dur_label = format_time(duration) if duration and duration > 0 else "LIVE"
    return (
        f"╭━━━ 🎧 𝗡𝗼𝘄 𝗣𝗹𝗮𝘆𝗶𝗻𝗴 🎧 ━━━╮\n"
        f"┃ 🎼 {title}\n"
        f"┣━━━━━━━━━━━━━━━━━━━━━━━┫\n"
        f"┃ ◉ وضعیت : {status}\n"
        f"┃ ◉ منبع : {source} • {mode_badge}\n"
        f"┃ ◉ کیفیت : {quality}kbps • 48kHz • {speed}x\n"
        f"┃ ◉ صف : {queue_len} آهنگ  |  تکرار : {repeat_fa}\n"
        f"┣━━━━ 🎚 اکولایزر صدا ━━━━┫\n"
        f"┃ 🔊 ولوم  : {vol_bar} {vol_val}%\n"
        f"┃ 🥁 بیس   : {bass_bar} {bass_pct}%\n"
        f"┃ ✨ تریبل : {treble_bar} {treble_pct}%\n"
        f"┣━━━━━━━━━━━━━━━━━━━━━━━┫\n"
        f"┃ {format_time(elapsed)} {prog_bar} {dur_label}\n"
        f"┃        ⇄  ◃◃  ||  ▹▹  ↻  ({pct}%)"
        f"{channel_line}\n"
        f"╰━━━━━━━━━━━━━━━━━━━━━━━╯"
    )

async def live_progress_updater(client, chat_guid, message_id, title, source, duration, base_offset=0):
    elapsed = float(max(0, base_offset or 0))
    last_tick = time.monotonic()
    last_rendered = ""
    try:
        while True:
            now_mono = time.monotonic()
            dt = now_mono - last_tick
            last_tick = now_mono

            if not getattr(player, "paused", False):
                elapsed += dt * float(getattr(player, "speed", 1.0) or 1.0)

            if duration and elapsed >= duration:
                final_text = build_progress_text(
                    title, source, duration, duration, status="پایان پخش ✅"
                )
                if final_text != last_rendered:
                    try:
                        await client.edit_message(chat_guid, message_id, final_text)
                    except Exception:
                        pass
                break

            status_lbl = "توقف موقت ⏸" if getattr(player, "paused", False) else "در حال پخش ▶️"
            text = build_progress_text(title, source, elapsed, duration, status=status_lbl)
            if text != last_rendered:
                try:
                    await client.edit_message(chat_guid, message_id, text)
                    last_rendered = text
                except Exception:
                    pass
            await asyncio.sleep(5)
    except asyncio.CancelledError:
        stopped_text = build_progress_text(
            title, source, elapsed, duration, status="متوقف شد ⏹"
        )
        if stopped_text != last_rendered:
            try:
                await client.edit_message(chat_guid, message_id, stopped_text)
            except Exception:
                pass
        raise

async def stop_playback(chat_guid):
    state = ACTIVE_TASKS.pop(chat_guid, None)
    if not state:
        # حتی اگر تسک فعال نبود، اتصال قدیمی vc_conn روی player بسته شود
        vc_conn = getattr(player, "vc_conn", None)
        if vc_conn:
            for method_name in ("close", "disconnect", "leave", "stop"):
                method = getattr(vc_conn, method_name, None)
                if callable(method):
                    try:
                        res = method()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception:
                        pass
            player.vc_conn = None
        player.current = None
        player.paused = False
        return False

    progress_task = state.get("progress_task")
    if progress_task and not progress_task.done():
        progress_task.cancel()
        try:
            await progress_task
        except asyncio.CancelledError:
            pass

    vc_conn = state.get("player") or getattr(player, "vc_conn", None)
    if vc_conn:
        for method_name in ("stop", "leave", "close", "disconnect"):
            method = getattr(vc_conn, method_name, None)
            if callable(method):
                try:
                    res = method()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception:
                    pass

    player.vc_conn = None
    player.current = None
    player.paused = False
    return True

async def restart_with_effects(client, chat_guid, reply):
    """اعمال واقعی ولوم، سرعت، بیس و تریبل روی آهنگ در حال پخش با قفل FX_LOCK"""
    async with FX_LOCK:
        if not player.current or not player.current.get("file"):
            return False

        orig_file = player.current["file"]
        if not os.path.exists(orig_file) or not client or not chat_guid:
            return False

        state = ACTIVE_TASKS.get(chat_guid, {})
        start_time = state.get("start_time")
        base_pos = player.position or 0
        elapsed = (time.time() - start_time) if start_time else 0
        seek_sec = max(0, int(base_pos + elapsed))

        fx_file = os.path.join("downloads", f"fx_{int(time.time() * 1000)}.mp3")
        await asyncio.to_thread(
            apply_audio_effects,
            orig_file,
            fx_file,
            volume=player.volume,
            speed=player.speed,
            bass=player.bass,
            treble=player.treble,
            seek_sec=seek_sec,
            bitrate=f"{getattr(player, 'quality', 320)}k",
        )

        if not os.path.exists(fx_file) or os.path.getsize(fx_file) <= 1024:
            await reply("❌ خطا در اعمال افکت روی فایل صوتی.")
            return False

        old_task = state.get("progress_task")
        if old_task and not old_task.done():
            old_task.cancel()
            try:
                await old_task
            except asyncio.CancelledError:
                pass

        vc_conn = state.get("player") or getattr(player, "vc_conn", None)
        if vc_conn:
            for method_name in ("stop", "leave", "close", "disconnect"):
                method = getattr(vc_conn, method_name, None)
                if callable(method):
                    try:
                        res = method()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception:
                        pass

        player.position = seek_sec
        player.vc_conn = await client.voice_chat_player(chat_guid, Path(fx_file))

        # حذف فایل‌های fx قدیمی برای جلوگیری از پر شدن حافظه
        try:
            for entry in os.scandir("downloads"):
                if entry.is_file() and entry.name.startswith("fx_") and os.path.abspath(entry.path) != os.path.abspath(fx_file):
                    try:
                        os.remove(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass

        title = player.current.get("title") or "نامشخص"
        duration = player.current.get("duration") or 0
        source = player.current.get("source") or ("YouTube" if "youtube" in (player.current.get("url") or "") else "Music")
        msg_id = state.get("msg_id")

        new_progress_task = None
        if msg_id:
            new_progress_task = asyncio.create_task(
                live_progress_updater(client, chat_guid, msg_id, title, source, duration, base_offset=seek_sec)
            )

        ACTIVE_TASKS[chat_guid] = {
            "player": player.vc_conn,
            "progress_task": new_progress_task,
            "msg_id": msg_id,
            "start_time": time.time(),
        }
        return True



def is_youtube_url(text):
    return bool(RE_YT_URL.search(text or ""))

def is_spotify_url(text):
    return bool(RE_SP_URL.search(text or ""))

def extract_first_url(text):
    match = RE_FIRST_URL.search(text or "")
    return match.group(0).strip() if match else None

def resolve_spotify_title(spotify_url):
    """استخراج نام آهنگ از لینک اسپاتیفای بدون نیاز به API Key"""
    try:
        oembed = "https://open.spotify.com/oembed?url=" + urllib.parse.quote(spotify_url, safe="")
        req = urllib.request.Request(oembed, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        title = (data.get("title") or "").strip()
        if title:
            return title
    except Exception as e:
        print("Spotify oEmbed error:", e, flush=True)

    try:
        req = urllib.request.Request(spotify_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
        if m:
            t = re.sub(r"\s*\|.*$", "", m.group(1)).strip()
            t = t.replace(" - song and lyrics by ", " ").replace(" | Spotify", "").strip()
            if t:
                return t
    except Exception as e:
        print("Spotify HTML error:", e, flush=True)
    return None


def search_spotify_track(query):
    """جست‌وجوی نام دقیق آهنگ در اسپاتیفای بدون نیاز به API Key"""
    # روش ۱: جست‌وجو از طریق صفحه نتایج عمومی open.spotify.com
    try:
        search_url = "https://open.spotify.com/search/" + urllib.parse.quote(query)
        req = urllib.request.Request(
            search_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        # پیدا کردن اولین لینک track در پاسخ
        m_track = re.search(r"https?://open\.spotify\.com/track/[A-Za-z0-9]+", html)
        if not m_track:
            m_rel = re.search(r"/track/([A-Za-z0-9]{15,30})", html)
            if m_rel:
                track_url = f"https://open.spotify.com/track/{m_rel.group(1)}"
            else:
                track_url = None
        else:
            track_url = m_track.group(0)
        if track_url:
            title = resolve_spotify_title(track_url)
            if title:
                return title, track_url
    except Exception as e:
        print("Spotify search page error:", e, flush=True)

    # روش ۲: جست‌وجو از طریق DuckDuckGo HTML برای پیدا کردن لینک open.spotify.com/track
    try:
        ddg_url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(f"site:open.spotify.com/track {query}")
        req = urllib.request.Request(ddg_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m_url = re.search(r"open\.spotify\.com%2Ftrack%2F([A-Za-z0-9]+)", html)
        if not m_url:
            m_url = re.search(r"open\.spotify\.com/track/([A-Za-z0-9]+)", html)
        if m_url:
            track_url = f"https://open.spotify.com/track/{m_url.group(1)}"
            title = resolve_spotify_title(track_url)
            if title:
                return title, track_url
    except Exception as e:
        print("Spotify DDG search error:", e, flush=True)

    return None, None

async def play_track_file(client, chat_guid, reply, file_path, title, duration=0, source="Rubika"):
    """پخش یک فایل صوتی آماده در ویس‌چت با نوار پیشرفت آنلاین و مدت‌زمان دقیق"""
    await stop_playback(chat_guid)
    if (not duration or duration <= 0) and file_path and os.path.exists(file_path):
        duration = await asyncio.to_thread(get_audio_duration, str(file_path))
    player.position = 0
    player.paused = False
    player.current = {"title": title, "url": "", "duration": duration, "file": str(file_path), "source": source}
    if client and file_path and os.path.exists(file_path):
        try:
            player.vc_conn = await client.voice_chat_player(chat_guid, Path(file_path))
        except Exception as vc_err:
            await reply(f"فایل آماده شد ولی خطا در پخش ویس‌چت: {vc_err}")

        initial_text = build_progress_text(title, source, 0, duration, status="در حال پخش ▶️")
        sent_msg = await reply(initial_text)
        msg_id = sent_msg.get("message_id") if isinstance(sent_msg, dict) else getattr(sent_msg, "message_id", None)

        if SEND_AUDIO_FILE.get(chat_guid, True) and source != "Rubika":
            try:
                await client.send_music(chat_guid, str(file_path), caption=f"🎵 {title}")
            except Exception as send_err:
                print("Send Music Error:", send_err, flush=True)

        progress_task = None
        if msg_id:
            progress_task = asyncio.create_task(
                live_progress_updater(client, chat_guid, msg_id, title, source, duration)
            )
        ACTIVE_TASKS[chat_guid] = {
            "player": player.vc_conn,
            "progress_task": progress_task,
            "msg_id": msg_id,
            "start_time": time.time(),
        }
    else:
        await reply(f"▶️ آماده پخش: {title}")

async def fetch_replied_message(client, chat_guid, replied_msg_id):
    """دریافت پیام ریپلای‌شده از روبیکا"""
    if not client or not chat_guid or not replied_msg_id:
        return None
    try:
        res = await client.get_messages_by_id(chat_guid, [str(replied_msg_id)])
        data = to_plain_dict(res) or {}
        msgs = data.get("messages") or data.get("data", {}).get("messages") or []
        if msgs and isinstance(msgs[0], dict):
            return msgs[0]
    except Exception:
        pass
    try:
        res = await client.get_messages(chat_guid, max_id=None, limit=30)
        data = to_plain_dict(res) or {}
        msgs = data.get("messages") or data.get("data", {}).get("messages") or []
        for m in msgs:
            if isinstance(m, dict) and str(m.get("message_id")) == str(replied_msg_id):
                return m
    except Exception:
        pass
    return None


HELP_TEXT = """🎵 پخش و جست‌وجو
━━━━━━━━
┊سرچ + نام آهنگ
┊سرچ گوگل + نام آهنگ
┊پخش گوگل + نام آهنگ
┊سرچ یوتیوب + نام آهنگ
┊سرچ D8 + نام آهنگ
┊پخش 8D + نام آهنگ
┊سرچ موزیک + عبارت
┊خواننده + نام خواننده
┊پخش + نام آهنگ
┊پخش (ریپلای روی فایل یا لینک)
┊پخش + لینک یوتیوب / اسپاتیفای
┊پخش از اسپاتیفای + نام آهنگ
┊موزیک رندوم
┊دانلود آهنگ
┊ارسال شماره نتیجه

⏯ کنترل آهنگ
━━━━━━━━
┊مکث | ادامه | توقف
┊بعدی | قبلی | از اول
┊جلو / عقب + ثانیه
┊پرش + زمان
┊صف پخش | تاریخچه پخش
┊حذف از صف + شماره
┊پاک کردن صف
┊پخش تصادفی
┊تکرار آهنگ | تکرار لیست
┊لغو تکرار | اتمام
┊عنوان + متن

🔊 تنظیمات صدا
━━━━━━━━
┊ولوم + عدد (۱ تا ۲۰۰)
┊سرعت + عدد (۱ تا ۵)
┊بیس / تریبل + عدد (۰ تا ۱۰۰)
┊کیفیت + 128 / 192 / 320
┊ریست صدا

📁 لیست شخصی
━━━━━━━━
┊لیست ۱ تا ۳ (ریپلای روی آهنگ)
┊نمایش لیست
┊پخش لیست + شماره
┊پاک لیست + شماره

🎤 ویس‌چت
━━━━━━━━
┊کال | جوین | جوین کال | خروج
┊قطع کال | لغو کال
┊میوت همه | آنمیوت همه
┊میوت / آنمیوت + کاربر

🏆 مسابقه حدس آهنگ
━━━━━━━━
┊شروع مسابقه + تعداد
┊راهنمایی | امتیاز مسابقه
┊پایان مسابقه

ℹ️ اطلاعات
━━━━━━━━
┊وضعیت | اشتراک | پینگ
┊مقام من | سازنده | راهنما

👑 دستورات مالک
━━━━━━━━
┊فعال | روشن | غیرفعال | خاموش
┊تغییر وضعیت
┊تنظیم تارگت | تارگت من
┊لیست ویژه | لیست ادمین"""


def gregorian_to_jalali(gy, gm, gd):
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) + gd + g_d_m[gm - 1]
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    return jy, jm, jd

def to_jalali_str(ts):
    if not ts:
        return "ثبت نشده"
    lt = time.localtime(ts)
    jy, jm, jd = gregorian_to_jalali(lt.tm_year, lt.tm_mon, lt.tm_mday)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"

def build_subscription_text(chat_guid):
    info = db.get_group_charge_info(chat_guid) if chat_guid else {"exp": 0, "remaining_sec": 0, "installed_at": None, "last_charge_at": None}
    rem_sec = info["remaining_sec"]
    rem_days = int(rem_sec // 86400)
    if rem_sec > 0 and rem_days == 0:
        rem_days_str = "کمتر از ۱ روز"
    else:
        rem_days_str = f"{rem_days} روز"

    if rem_sec <= 0:
        status_str = "🔴 منقضی شده"
    elif rem_sec <= 3 * 86400:
        status_str = "🟠 نزدیک به انقضا"
    else:
        status_str = "🟢 فعال"

    exp_str = to_jalali_str(info["exp"]) if info["exp"] else "ثبت نشده"
    inst_str = to_jalali_str(info["installed_at"])
    last_charge_str = to_jalali_str(info["last_charge_at"])

    creator_name = os.getenv("CREATOR_NAME", "مهدی").strip()
    renew_id = os.getenv("RENEW_ID", "ثبت نشده").strip()
    channel_id = os.getenv("CHANNEL_ID", "ثبت نشده").strip()

    return (
        f"💳 وضعیت اشتراک گروه\n\n"
        f"📊 وضعیت: {status_str}\n"
        f"📅 روزهای باقی‌مانده: {rem_days_str}\n"
        f"⏰ انقضا: {exp_str}\n\n"
        f"🚀 تاریخ نصب: {inst_str}\n"
        f"🔄 آخرین شارژ: {last_charge_str}\n\n"
        f"👤 سازنده: {creator_name}\n"
        f"🔗 تمدید: {renew_id}\n"
        f"📢 کانال: {channel_id}\n\n"
        f"🆔 گوید گروه:\n"
        f"{chat_guid or 'نامشخص'}"
    )

def fa_to_en_digits(text):
    trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹يك", "0123456789یک")
    return text.translate(trans)

def to_plain_dict(obj):
    """تبدیل خروجی rubpy به dict بدون خطای callable بودن to_dict"""
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict"):
        td = getattr(obj, "to_dict")
        return td() if callable(td) else td
    if hasattr(obj, "original_update") and isinstance(obj.original_update, dict):
        return obj.original_update
    return None

def find_key_recursive(data, target_keys):
    """جست‌وجوی بازگشتی برای پیدا کردن آیدی ویس‌چت در هر لایه‌ای از دیکشنری"""
    if isinstance(data, dict):
        for k in target_keys:
            val = data.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for v in data.values():
            found = find_key_recursive(v, target_keys)
            if found:
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_key_recursive(item, target_keys)
            if found:
                return found
    return None

def extract_voice_chat_id(res, is_group_info=False):
    """استخراج آیدی ویس‌چت از خروجی dict یا object در rubpy"""
    if not res:
        return None

    target_keys = ("group_voice_chat_id", "voice_chat_id")
    data = to_plain_dict(res)
    if isinstance(data, dict):
        found = find_key_recursive(data, target_keys)
        if found:
            return found

    for attr in ("group_voice_chat_id", "voice_chat_id"):
        val = getattr(res, attr, None)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None

async def handle_command(reply, text, user_guid, replied_msg=None, chat_guid=None, client=None):
    t = fa_to_en_digits(text.strip())
    start_time = time.time()

    # ---------- دستورات شارژ گروه (فقط سازنده) ----------
    if t.startswith("شارژ "):
        if not is_creator(user_guid):
            return await reply("⛔️ این دستور فقط برای سازنده ربات مجاز است.")
        parts = t.split()
        if len(parts) < 2 or not parts[1].isdigit():
            return await reply("❗️ فرمت درست: شارژ 30 (تعداد روز)")
        days = int(parts[1])
        if days <= 0:
            return await reply("❗️ تعداد روز باید بیشتر از ۰ باشد.")
        db.charge_group(chat_guid, days)
        rem_days = int(db.get_group_charge_remaining(chat_guid) // 86400)
        return await reply(f"✅ گروه به مدت {days} روز شارژ شد.\n⏳ اعتبار باقی‌مانده: حدود {rem_days} روز")

    if t == "لغو شارژ":
        if not is_creator(user_guid):
            return await reply("⛔️ این دستور فقط برای سازنده ربات مجاز است.")
        if db.remove_group_charge(chat_guid):
            return await reply("🗑 شارژ این گروه حذف شد.")
        return await reply("این گروه شارژ فعالی ندارد.")

    if t in ["وضعیت اشتراک", "اعتبار گروه", "اشتراک"]:
        return await reply(build_subscription_text(chat_guid))

    # اگر شارژ گروه فعال نباشد، ربات فقط از سازنده دستور قبول می‌کند
    if chat_guid and not db.is_group_charged(chat_guid) and not is_creator(user_guid):
        return

    # اگر ربات خاموش است فقط مالک می‌تواند آن را روشن کند
    if not db.data.get("active", True) and not (is_owner(user_guid) and t in ["فعال", "روشن", "تغییر وضعیت"]):
        return

    # ---------- اطلاعات ----------
    if t == "راهنما":
        await reply(HELP_TEXT)
    elif t == "پینگ":
        ms = int((time.time() - start_time) * 1000)
        await reply(f"🏓 پینگ: {ms} میلی‌ثانیه")
    elif t == "وضعیت":
        status = "روشن ✅" if db.data["active"] else "خاموش ❌"
        await reply(
            f"وضعیت ربات: {status}\n"
            f"آهنگ در حال پخش: {player.current['title'] if player.current else 'ندارد'}\n"
            f"تعداد در صف: {len(player.queue)}"
        )
    elif t == "مقام من":
        role = (
            "سازنده 🛠" if is_creator(user_guid)
            else "مالک 👑" if is_owner(user_guid)
            else "ادمین 🛡" if db.is_admin(user_guid)
            else "ویژه ⭐" if db.is_vip(user_guid)
            else "کاربر عادی"
        )
        await reply(f"مقام شما: {role}")
    elif t == "سازنده":
        await reply("ساخته‌شده برای مدیریت موزیک و ویس‌چت روبیکا.")


    # ---------- پخش و جست‌وجو ----------
    elif (
        t.startswith("سرچ دیزر ")
        or t.startswith("دیزر ")
        or t.startswith("سرچ آیتونز ")
        or t.startswith("آیتونز ")
        or t.startswith("سرچ موزیک برینز ")
        or t.startswith("سرچ موزیک‌برینز ")
        or t.startswith("موزیک برینز ")
        or t.startswith("موزیک‌برینز ")
    ):
        if t.startswith("سرچ دیزر ") or t.startswith("دیزر "):
            query = re.sub(r"^(سرچ دیزر|دیزر)\s+", "", t).strip()
            search_fn, src_label = search_deezer_music, "Deezer"
        elif t.startswith("سرچ آیتونز ") or t.startswith("آیتونز "):
            query = re.sub(r"^(سرچ آیتونز|آیتونز)\s+", "", t).strip()
            search_fn, src_label = search_itunes_music, "iTunes"
        else:
            query = re.sub(r"^(سرچ موزیک برینز|سرچ موزیک‌برینز|موزیک برینز|موزیک‌برینز)\s+", "", t).strip()
            search_fn, src_label = search_musicbrainz_music, "MusicBrainz"

        if not query:
            return await reply("❌ نام آهنگ را بعد از دستور بنویسید.")

        results = await asyncio.to_thread(search_fn, query)
        if not results:
            return await reply(f"❌ در {src_label} نتیجه‌ای پیدا نشد.")

        player.last_search[user_guid] = results
        msg = "\n".join([f"{r['id']}. {r['title']}\n{r['url']}" for r in results])
        first = results[0]
        await reply(
            f"🔎 نتایج جست‌وجو ({src_label}):\n{msg}\n\n"
            f"⏳ در حال دانلود و پخش نتیجه ۱: {first['title']} ...\n"
            f"(برای پخش نتیجه دیگر، شماره آن را بفرستید.)"
        )
        try:
            search_term = first.get("title") or query
            track = await asyncio.to_thread(download_audio, search_term)
            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                first.get("title") or track.get("title") or query,
                track.get("duration") or first.get("duration") or 0,
                source=src_label,
            )
        except Exception as e:
            await reply(f"❌ خطا در پخش نتیجه جست‌وجو ({src_label}): {e}")

    elif RE_SEARCH_GOOGLE.match(t):
        query = RE_SEARCH_GOOGLE.sub("", t).strip()
        if not query:
            return await reply("❌ نام آهنگ را بعد از «سرچ گوگل» بنویسید.")

        await reply(f"🌐 در حال جست‌وجو در گوگل برای «{query}»...")
        try:
            results = await asyncio.to_thread(search_google_web_music, query, 5)
            if not results:
                return await reply(f"❌ نتیجه‌ای در گوگل برای «{query}» پیدا نشد.")

            player.last_search[user_guid] = results
            lines = [f"🌐 نتایج جست‌وجوی گوگل برای «{query}»:"]
            for r in results:
                domain = urllib.parse.urlparse(r.get("url") or "").netloc.replace("www.", "")
                dom_tag = f" ({domain})" if domain else ""
                lines.append(f"{r['id']}. {r['title']}{dom_tag}\n{r['url']}")
            lines.append("\nبرای دانلود و پخش هر مورد، شماره آن را بفرستید.")
            await reply("\n\n".join(lines))
        except Exception as e:
            await reply(f"❌ خطا در سرچ گوگل: {e}")

    elif t.startswith("سرچ یوتیوب "):
        query = t[len("سرچ یوتیوب "):].strip()
        if not query:
            return await reply("❌ نام آهنگ را بعد از «سرچ یوتیوب» بنویسید.")

        await reply(f"🔎 در حال جست‌وجو در یوتیوب برای «{query}»...")
        results = await asyncio.to_thread(search_youtube_music, query, 5)
        if not results:
            return await reply(f"❌ نتیجه‌ای در یوتیوب برای «{query}» پیدا نشد.")

        player.last_search[user_guid] = results
        lines = ["🎬 نتایج جست‌وجوی یوتیوب:"]
        for r in results:
            dur = format_time(r.get("duration") or 0) if r.get("duration") else "--:--"
            lines.append(f"{r['id']}. {r['title']} ({dur})\n{r['url']}")
        lines.append("\nبرای پخش هر مورد، شماره آن را بفرستید.")
        await reply("\n\n".join(lines))

    elif RE_SEARCH_8D.match(t):
        query = RE_SEARCH_8D.sub("", t).strip()
        if not query:
            return await reply("❌ نام آهنگ را بعد از «سرچ D8» بنویسید.")

        await reply(f"🔎 در حال جست‌وجوی 8D برای «{query}»...")
        try:
            results = await asyncio.to_thread(search_8d_music, query, 5, 1)
            if not results:
                return await reply(f"❌ نتیجه‌ای برای «{query}» پیدا نشد.")

            player.last_search[user_guid] = results
            lines = [f"🎧 نتایج جست‌وجوی 8D برای «{query}»:"]
            for r in results:
                dur = format_time(r.get("duration") or 0) if r.get("duration") else "--:--"
                lines.append(f"{r['id']}. {r['title']} ({dur})")
            lines.append("\nبرای پخش نسخه هشت‌بعدی، شماره نتیجه را بفرستید یا بنویسید:\nپخش 8D " + query)
            await reply("\n".join(lines))
        except Exception as e:
            await reply(f"❌ خطا در سرچ 8D: {e}")

    elif t.startswith("سرچ موزیک ") or t.startswith("سرچ ") or t.startswith("خواننده "):
        query = re.sub(r"^(سرچ موزیک|سرچ|خواننده)\s+", "", t).strip()
        results = []
        # اولویت ۱: جست‌وجو با وب‌سرویس GFw Music Search (در صورت تنظیم GFW_MUSIC_SEARCH_API_KEY)
        try:
            results = await asyncio.to_thread(search_gfw_music, query, 1)
        except Exception as gfw_s_err:
            print(f"[GFw Music Search fallback] {gfw_s_err}", flush=True)
        # اولویت ۲: fallback به Deezer / iTunes / MusicBrainz
        if not results:
            results = await asyncio.to_thread(google_search_music, query, 1)
        if not results:
            return await reply("❌ نتیجه‌ای پیدا نشد.")
        first = results[0]
        await reply(f"⏳ پیدا شد: {first['title']}\nدر حال دانلود و پخش ...")
        try:
            search_term = first.get("title") or query
            src_name = first.get("source") or "YouTube"
            track = await asyncio.to_thread(download_audio, search_term)
            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                first.get("title") or track.get("title") or query,
                track.get("duration") or first.get("duration") or 0,
                source=src_name,
            )
        except Exception as e:
            await reply(f"❌ خطا در پخش نتیجه جست‌وجو: {e}")

    elif t.isdigit() and user_guid in player.last_search:
        idx = int(t) - 1
        results = player.last_search[user_guid]
        if 0 <= idx < len(results):
            item = results[idx]
            await reply(f"⏳ در حال دانلود و پخش: {item['title']} ...")
            try:
                src_name = item.get("source") or "YouTube"
                item_url = item.get("url") or ""
                is_8d_item = bool(item.get("is_8d") or src_name == "Parssource smusic")
                if is_8d_item:
                    if (
                        src_name == "Parssource smusic"
                        or ".mp3" in item_url.lower()
                        or "api.gfwdev.ir/music/download/" in item_url.lower()
                        or (src_name == "YouTube" and item_url)
                    ):
                        search_term = item_url or item.get("title")
                    else:
                        search_term = item.get("title") or item_url
                    track = await asyncio.to_thread(download_8d_audio, search_term)
                    display_title = item.get("title") or track.get("title") or search_term
                    if "(8d)" not in display_title.lower():
                        display_title = f"{display_title} (8D)"
                    play_source = "8D Audio"
                elif src_name == "Google":
                    search_term = item_url or item.get("title") or item.get("query") or ""
                    track = await asyncio.to_thread(
                        download_from_google_result,
                        item_url,
                        item.get("title") or "",
                        item.get("query") or "",
                    )
                    display_title = track.get("title") or item.get("title") or item.get("query") or search_term
                    play_source = track.get("source") or "Google"
                elif src_name == "YouTube" and item_url:
                    search_term = item_url
                    track = await asyncio.to_thread(download_audio, search_term, None, item.get("title"))
                    display_title = item.get("title") or track.get("title") or search_term
                    play_source = track.get("source") or src_name
                else:
                    search_term = item.get("title") or item_url
                    track = await asyncio.to_thread(download_audio, search_term)
                    display_title = item.get("title") or track.get("title") or search_term
                    play_source = src_name
                player.current = track
                await play_track_file(
                    client,
                    chat_guid,
                    reply,
                    track.get("file"),
                    display_title,
                    track.get("duration") or item.get("duration") or 0,
                    source=play_source,
                )
            except Exception as e:
                await reply(f"❌ خطا در پخش: {e}")

    elif t == "فایل آهنگ خاموش":
        SEND_AUDIO_FILE[chat_guid] = False
        await reply("🔇 ارسال فایل آهنگ در این گروه خاموش شد.")

    elif t == "فایل آهنگ روشن":
        SEND_AUDIO_FILE[chat_guid] = True
        await reply("🔊 ارسال فایل آهنگ در این گروه روشن شد.")

    elif t == "پخش" and replied_msg:
        await reply("⏳ در حال بررسی پیام ریپلای‌شده ...")
        try:
            rmsg = await fetch_replied_message(client, chat_guid, replied_msg)
            if not rmsg:
                await reply("❌ نتوانستم پیام ریپلای‌شده را دریافت کنم.")
                return

            file_inline = rmsg.get("file_inline")
            if isinstance(file_inline, dict) and file_inline.get("file_id"):
                dl_dir = Path("downloads")
                dl_dir.mkdir(exist_ok=True)
                orig_name = file_inline.get("file_name") or f"reply_{replied_msg}.mp3"
                save_path = dl_dir / orig_name
                try:
                    await client.download(file_inline, save_as=str(save_path))
                except Exception:
                    await client.download_file(file_inline, str(save_path))
                if not save_path.exists() or save_path.stat().st_size == 0:
                    await reply("❌ خطا در دانلود فایل ریپلای‌شده.")
                    return
                title = Path(orig_name).stem
                duration = int(file_inline.get("time") or 0)
                await play_track_file(client, chat_guid, reply, save_path, title, duration, source="Rubika")
                return

            rtext = (rmsg.get("text") or "").strip()
            if rtext:
                url = extract_first_url(rtext)
                if url and is_spotify_url(url):
                    await reply("⏳ در حال استخراج نام آهنگ از اسپاتیفای ...")
                    sp_title = await asyncio.to_thread(resolve_spotify_title, url)
                    if not sp_title:
                        await reply("❌ نتوانستم نام آهنگ را از لینک اسپاتیفای بخوانم.")
                        return
                    track = await asyncio.to_thread(download_audio, sp_title)
                    player.current = track
                    await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or sp_title, track.get("duration") or 0, source="Spotify")
                    return
                elif url and is_youtube_url(url):
                    await reply("⏳ در حال دانلود از لینک یوتیوب ...")
                    track = await asyncio.to_thread(download_audio, url)
                    player.current = track
                    await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or "YouTube", track.get("duration") or 0, source=track.get("source") or "YouTube")
                    return
                else:
                    await reply(f"⏳ در حال جست‌وجو و دانلود: {rtext}")
                    track = await asyncio.to_thread(download_audio, rtext)
                    player.current = track
                    source = "YouTube" if "youtube" in (track.get("url") or "") else "SoundCloud"
                    await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or rtext, track.get("duration") or 0, source=source)
                    return

            await reply("❌ پیام ریپلای‌شده فایل صوتی یا لینک/متن قابل پخش ندارد.")
        except Exception as e:
            await reply(f"❌ خطا در پخش با ریپلای: {e}")

    elif (
        t.startswith("پخش از اسپاتیفای ")
        or t.startswith("پخش از استیفایی ")
        or t.startswith("پخش استفایی ")
        or t.startswith("پخش استیفایی ")
        or t.startswith("اسپاتیفای ")
        or t.startswith("استفایی ")
    ):
        query = re.sub(
            r"^(پخش از اسپاتیفای|پخش از استیفایی|پخش استفایی|پخش استیفایی|اسپاتیفای|استفایی)\s+",
            "",
            t,
        ).strip()
        if not query:
            await reply("❌ نام آهنگ را بعد از دستور بنویسید.")
            return
        await reply(f"🔎 در حال جست‌وجو و دانلود از اسپاتیفای (GFw API): {query} ...")
        try:
            # فقط استفاده مستقیم از وب‌سرویس GFw Spotify API (بدون رفتن سراغ یوتیوب)
            track = await asyncio.to_thread(download_via_gfw_spotify, query)
            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                track.get("title") or query,
                track.get("duration") or 0,
                source="Spotify (GFw)",
            )
        except Exception as e:
            await reply(f"❌ خطا در وب‌سرویس اسپاتیفای (GFw): {e}")

    elif (
        t.startswith("پخش از یوتیوب ")
        or t.startswith("پخش یوتیوب ")
        or t.startswith("یوتیوب ")
    ):
        query = re.sub(r"^(پخش از یوتیوب|پخش یوتیوب|یوتیوب)\s+", "", t).strip()
        if not query:
            await reply("❌ نام آهنگ یا لینک یوتیوب را بعد از دستور بنویسید.")
            return
        url = extract_first_url(query)
        if url and is_youtube_url(url):
            yt_url = url
            yt_title = "YouTube"
            yt_dur = 0
            fb_query = None
            await reply("⏳ در حال دانلود از لینک یوتیوب ...")
        else:
            await reply(f"🔎 در حال جست‌وجو در یوتیوب برای «{query}» ...")
            results = await asyncio.to_thread(search_youtube_music, query, 1)
            if not results:
                await reply(f"ℹ️ نتیجه‌ای مستقیم در یوتیوب پیدا نشد؛ در حال دانلود «{query}» از منبع جایگزین ...")
                yt_url = query
                yt_title = query
                yt_dur = 0
                fb_query = query
            else:
                first = results[0]
                yt_url = first.get("url")
                yt_title = first.get("title") or query
                yt_dur = first.get("duration") or 0
                fb_query = query
                await reply(f"⏳ پیدا شد: {yt_title}\nدر حال دانلود از یوتیوب و پخش ...")
        try:
            track = await asyncio.to_thread(download_audio, yt_url, None, fb_query)
            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                track.get("title") or yt_title,
                track.get("duration") or yt_dur,
                source=track.get("source") or "YouTube",
            )
        except Exception as e:
            await reply(f"❌ خطا در دانلود از یوتیوب: {e}")

    elif RE_PLAY_GOOGLE.match(t):
        query = RE_PLAY_GOOGLE.sub("", t).strip()
        if not query:
            return await reply("❌ نام آهنگ را بعد از دستور «پخش گوگل» بنویسید.")
        url = extract_first_url(query)
        try:
            if url:
                await reply("🌐 در حال بررسی و دانلود مستقیم از لینک گوگل ...")
                track = await asyncio.to_thread(download_from_google_result, url, "", query)
                display_title = track.get("title") or query
            else:
                await reply(f"🌐 در حال جست‌وجو در گوگل برای «{query}» ...")
                results = await asyncio.to_thread(search_google_web_music, query, 3)
                if not results:
                    await reply(f"ℹ️ نتیجه‌ای در گوگل پیدا نشد؛ در حال دانلود «{query}» از منبع جایگزین ...")
                    track = await asyncio.to_thread(download_audio, query)
                    display_title = track.get("title") or query
                else:
                    player.last_search[user_guid] = results
                    first = results[0]
                    domain = urllib.parse.urlparse(first.get("url") or "").netloc.replace("www.", "")
                    dom_tag = f" ({domain})" if domain else ""
                    await reply(f"⏳ پیدا شد: {first['title']}{dom_tag}\nدر حال دانلود و پخش ...")
                    track = await asyncio.to_thread(
                        download_from_google_result,
                        first.get("url") or "",
                        first.get("title") or "",
                        query,
                    )
                    display_title = track.get("title") or first.get("title") or query

            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                display_title,
                track.get("duration") or 0,
                source=track.get("source") or "Google",
            )
        except Exception as e:
            await reply(f"❌ خطا در پخش گوگل: {e}")

    elif RE_PLAY_8D.match(t):
        query = RE_PLAY_8D.sub("", t).strip()
        if not query:
            return await reply("❌ نام آهنگ را بعد از دستور «پخش 8D» بنویسید.")
        await reply(f"🎧 در حال جست‌وجو و آماده‌سازی نسخه 8D برای «{query}»...")
        try:
            track = await asyncio.to_thread(download_8d_audio, query)
            player.current = track
            await play_track_file(
                client,
                chat_guid,
                reply,
                track.get("file"),
                track.get("title") or f"{query} (8D)",
                track.get("duration") or 0,
                source="8D Audio",
            )
        except Exception as e:
            await reply(f"❌ خطا در پخش 8D: {e}")

    elif t.startswith("پخش "):
        query = t.replace("پخش ", "", 1).strip()
        try:
            url = extract_first_url(query)
            if url and is_spotify_url(url):
                await reply("⏳ در حال استخراج نام آهنگ از لینک اسپاتیفای ...")
                sp_title = await asyncio.to_thread(resolve_spotify_title, url)
                if not sp_title:
                    await reply("❌ نتوانستم نام آهنگ را از لینک اسپاتیفای استخراج کنم.")
                    return
                await reply(f"⏳ در حال دانلود: {sp_title}")
                track = await asyncio.to_thread(download_audio, sp_title)
                player.current = track
                await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or sp_title, track.get("duration") or 0, source="Spotify")
            elif url and is_youtube_url(url):
                await reply("⏳ در حال دانلود از لینک یوتیوب ...")
                track = await asyncio.to_thread(download_audio, url)
                player.current = track
                await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or "YouTube", track.get("duration") or 0, source=track.get("source") or "YouTube")
            else:
                await reply(f"⏳ در حال جست‌وجو و دانلود: {query}")
                track = await asyncio.to_thread(download_audio, query)
                player.current = track
                source = "YouTube" if "youtube" in (track.get("url") or "") else "SoundCloud"
                await play_track_file(client, chat_guid, reply, track.get("file"), track.get("title") or query, track.get("duration") or 0, source=source)
        except Exception as e:
            await reply(f"❌ خطا در دانلود: {e}")

    elif t == "موزیک رندوم":
        sample_queries = ["آهنگ شاد ایرانی", "موزیک جدید پاپ", "آهنگ بی‌کلام"]
        q = random.choice(sample_queries)
        await reply(f"🎲 انتخاب تصادفی: {q}")

    # ---------- کنترل آهنگ ----------
    elif t == "مکث":
        player.paused = True
        await reply("⏸ پخش متوقف شد (مکث).")
    elif t == "ادامه":
        player.paused = False
        await reply("▶️ پخش ادامه یافت.")
    elif t in ["توقف", "اتمام", "استپ", "قطع", "/stop"]:
        stopped = await stop_playback(chat_guid)
        if not stopped:
            await reply("الان آهنگی در حال پخش نیست.")
    elif t == "بعدی":
        if player.queue:
            if player.current:
                player.history.append(player.current)
            player.current = player.queue.pop(0)
            await reply(f"⏭ آهنگ بعدی: {player.current['title']}")
        else:
            await reply("صف پخش خالی است.")
    elif t == "قبلی":
        if player.history:
            player.current = player.history.pop()
            await reply(f"⏮ برگشت به: {player.current['title']}")
        else:
            await reply("تاریخچه خالی است.")
    elif t == "از اول":
        player.position = 0
        await reply("🔄 آهنگ از ابتدا پخش می‌شود.")
    elif t.startswith("جلو "):
        nums = re.findall(r"\d+", t)
        sec = int(nums[0]) if nums else 10
        player.position += sec
        await reply(f"⏩ {sec} ثانیه جلو رفت.")
    elif t.startswith("عقب "):
        nums = re.findall(r"\d+", t)
        sec = int(nums[0]) if nums else 10
        player.position = max(0, player.position - sec)
        await reply(f"⏪ {sec} ثانیه عقب رفت.")
    elif t == "صف پخش":
        if not player.queue:
            return await reply("صف پخش خالی است.")
        msg = "\n".join([f"{i+1}. {x['title']}" for i, x in enumerate(player.queue)])
        await reply(f"📜 صف پخش:\n{msg}")
    elif t == "تاریخچه پخش":
        if not player.history:
            return await reply("تاریخچه خالی است.")
        msg = "\n".join([f"{i+1}. {x['title']}" for i, x in enumerate(player.history[-10:])])
        await reply(f"🕒 تاریخچه:\n{msg}")
    elif t.startswith("حذف از صف "):
        nums = re.findall(r"\d+", t)
        if nums:
            num = int(nums[0]) - 1
            if 0 <= num < len(player.queue):
                removed = player.queue.pop(num)
                await reply(f"🗑 حذف شد: {removed['title']}")
    elif t == "پاک کردن صف":
        player.queue.clear()
        await reply("🧹 صف پخش پاک شد.")
    elif t == "پخش تصادفی":
        player.shuffle = not player.shuffle
        random.shuffle(player.queue)
        await reply(f"🔀 پخش تصادفی: {'روشن' if player.shuffle else 'خاموش'}")
    elif t == "تکرار آهنگ":
        player.repeat = "track"
        await reply("🔂 تکرار تک آهنگ فعال شد.")
    elif t == "تکرار لیست":
        player.repeat = "list"
        await reply("🔁 تکرار لیست فعال شد.")
    elif t == "لغو تکرار":
        player.repeat = "off"
        await reply("تکرار لغو شد.")

    # ---------- تنظیمات صدا ----------
    elif t.startswith("ولوم "):
        nums = re.findall(r"\d+", t)
        if nums:
            player.volume = max(1, min(200, int(nums[0])))
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"🔊 در حال تنظیم ولوم روی {player.volume}% ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"🔊 ولوم روی {player.volume}% تنظیم شد.")
    elif t.startswith("سرعت "):
        nums = re.findall(r"\d+(?:\.\d+)?", t)
        if nums:
            player.speed = max(1.0, min(5.0, float(nums[0])))
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"⏩ در حال تنظیم سرعت روی {player.speed}x ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"⏩ سرعت پخش روی {player.speed}x تنظیم شد.")
    elif t.startswith("بیس "):
        nums = re.findall(r"\d+", t)
        if nums:
            player.bass = max(0, min(100, int(nums[0])))
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"🎚 در حال تنظیم بیس روی {player.bass} ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"🎚 بیس روی {player.bass} تنظیم شد.")
    elif RE_TREBLE.match(t):
        nums = re.findall(r"\d+", t)
        if nums:
            player.treble = max(0, min(100, int(nums[0])))
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"🎚 در حال تنظیم تریبل روی {player.treble}% ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"🎚 تریبل روی {player.treble}% تنظیم شد.")
        else:
            await reply(f"🎚 تریبل فعلی: {player.treble}%\nمثال تنظیم: تریبل 50 (بین 0 تا 100)")
    elif t.startswith("کیفیت "):
        nums = re.findall(r"\d+", t)
        if nums:
            q = int(nums[0])
            if q not in (128, 192, 256, 320):
                return await reply("❌ کیفیت مجاز فقط 128، 192، 256 یا 320 است.")
            player.quality = q
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"🎧 در حال تنظیم کیفیت روی {player.quality}kbps ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"🎧 کیفیت خروجی روی {player.quality}kbps تنظیم شد.")
    elif t == "ریست صدا":
        player.volume, player.speed, player.bass, player.treble, player.quality = 100, 1.0, 0, 0, 320
        if player.current and chat_guid in ACTIVE_TASKS:
            await reply("♻️ تنظیمات صدا به حالت پیش‌فرض بازگشت و اعمال شد.")
            await restart_with_effects(client, chat_guid, reply)
        else:
            await reply("♻️ تنظیمات صدا به حالت پیش‌فرض بازگشت.")

    # ---------- لیست شخصی ----------
    elif t in ["لیست 1", "لیست 2", "لیست 3"] and replied_msg:
        slot = t.split()[1]
        user_pl = db.data["playlists"].setdefault(user_guid, {"1": [], "2": [], "3": []})
        user_pl[slot].append(str(replied_msg))
        db.save()
        await reply(f"📁 به لیست {slot} اضافه شد.")
    elif t == "نمایش لیست":
        user_pl = db.data["playlists"].get(user_guid, {"1": [], "2": [], "3": []})
        msg = "\n".join([f"لیست {k}: {len(v)} آهنگ" for k, v in user_pl.items()])
        await reply(f"📂 لیست‌های شما:\n{msg}")
    elif t.startswith("پاک لیست "):
        slot = t.split()[-1]
        if slot in ["1", "2", "3"]:
            db.data["playlists"].setdefault(user_guid, {"1": [], "2": [], "3": []})[slot] = []
            db.save()
            await reply(f"🗑 لیست {slot} پاک شد.")

    # ---------- مسابقه حدس آهنگ ----------
    elif t.startswith("شروع مسابقه"):
        nums = re.findall(r"\d+", t)
        rounds = int(nums[0]) if nums else 5
        player.game = {"active": True, "rounds": rounds, "answer": "نمونه", "hint": "شروع با حرف ن"}
        await reply(f"🏆 مسابقه حدس آهنگ با {rounds} راند شروع شد!\nاولین پاسخ صحیح: ۳ امتیاز")
    elif t == "راهنمایی" and player.game["active"]:
        await reply(f"💡 راهنمایی: {player.game['hint']}")
    elif t == "امتیاز مسابقه":
        scores = sorted(db.data["game_scores"].items(), key=lambda x: x[1], reverse=True)
        msg = "\n".join([f"{k}: {v} امتیاز" for k, v in scores[:10]]) or "هنوز امتیازی ثبت نشده."
        await reply(f"🏅 جدول امتیازات:\n{msg}")
    elif t == "پایان مسابقه":
        player.game["active"] = False
        await reply("🏁 مسابقه به پایان رسید.")
    elif player.game["active"] and player.game["answer"] and player.game["answer"] in t:
        db.data["game_scores"][user_guid] = db.data["game_scores"].get(user_guid, 0) + 3
        db.save()
        player.game["active"] = False
        await reply("🎉 درست گفتی! +۳ امتیاز")

    # ---------- ویس‌چت ----------
    elif t == "کال":
        try:
            res = await client.create_group_voice_chat(chat_guid)
            vc_id = extract_voice_chat_id(res, is_group_info=False)
            player.voice_chat_id = vc_id
            print("create_group_voice_chat response:", res)
            await reply(f"🎤 ویس‌چت ایجاد شد. (ID: {vc_id})")
        except Exception as e:
            await reply(f"❌ خطا در ایجاد کال: {e}")

    elif t in ["جوین", "جوین کال"]:
        try:
            vc_id = player.voice_chat_id
            if not vc_id:
                info = await client.get_group_info(chat_guid)
                vc_id = extract_voice_chat_id(info, is_group_info=True)
                player.voice_chat_id = vc_id

            if not vc_id:
                return await reply("❌ ویس‌چت فعالی پیدا نشد. اول دستور «کال» را بزنید.")

            if player.current and player.current.get("file") and os.path.exists(player.current["file"]):
                player.vc_conn = await client.voice_chat_player(chat_guid, Path(player.current["file"]))
                await reply("✅ با پلیر وارد ویس‌چت شدم و پخش شروع شد.")
            else:
                await reply("ℹ️ آیدی ویس‌چت آماده است. برای اتصال و پخش واقعی، دستور «پخش + نام آهنگ» را بفرستید.")
        except Exception as e:
            await reply(f"❌ خطا در جوین کال: {e}")

    elif t in ["خروج", "خروج از کال", "لفت کال"]:
        try:
            await stop_playback(chat_guid)

            vc_id = player.voice_chat_id
            if not vc_id:
                info = await client.get_group_info(chat_guid)
                vc_id = extract_voice_chat_id(info, is_group_info=True)

            if vc_id:
                await client.leave_group_voice_chat(chat_guid, vc_id)
                player.voice_chat_id = None
                await reply("👋 از ویس‌چت خارج شدم.")
            else:
                await reply("⏹ پخش قطع شد و ویس‌چت فعالی برای خروج پیدا نشد.")
        except Exception as e:
            await reply(f"❌ خطا در خروج از کال: {e}")

    elif t in ["قطع کال", "لغو کال"]:
        try:
            if player.voice_chat_id:
                await client.discard_voice_chat(chat_guid, player.voice_chat_id)
                player.voice_chat_id = None
                await reply("🛑 ویس‌چت بسته شد.")
            else:
                await reply("ویس‌چت فعالی ثبت نشده.")
        except Exception as e:
            await reply(f"❌ خطا در قطع کال: {e}")

    elif t in ["میوت همه", "آنمیوت همه"]:
        await reply(f"🎤 دستور «{t}» دریافت شد.")

    # ---------- دستورات مالک، سازنده و ادمین (با ریپلای) ----------
    elif t == "تغییر وضعیت" and db.is_admin(user_guid):
        db.data["active"] = not db.data["active"]
        db.save()
        await reply(f"وضعیت ربات تغییر کرد: {'فعال ✅' if db.data['active'] else 'غیرفعال ❌'}")
    elif t in ["فعال", "روشن"] and is_owner(user_guid):
        db.data["active"] = True
        db.save()
        await reply("ربات فعال (روشن) شد ✅")
    elif t in ["غیرفعال", "خاموش"] and is_owner(user_guid):
        db.data["active"] = False
        db.save()
        await reply("ربات غیرفعال (خاموش) شد ❌")
    elif t == "تنظیم تارگت" and is_owner(user_guid):
        db.data["target_group"] = chat_guid
        db.save()
        await reply("🎯 این گروه به عنوان تارگت تنظیم شد.")
    elif t == "تارگت من" and is_owner(user_guid):
        await reply(f"تارگت فعلی: {db.data['target_group']}")
    elif t == "ادمین" and is_owner(user_guid):
        target_guid = await get_replied_user_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ روی پیام کاربر ریپلای کنید و بنویسید: ادمین")
        if any(str(a).lower() == str(target_guid).lower() for a in db.data["admins"]):
            return await reply("ℹ️ این کاربر از قبل ادمین است.")
        db.data["admins"].append(target_guid)
        db.save()
        await reply(f"🛡 کاربر به لیست ادمین‌ها اضافه شد:\n{target_guid}")
    elif t == "لغو ادمین" and is_owner(user_guid):
        target_guid = await get_replied_user_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ روی پیام کاربر ریپلای کنید و بنویسید: لغو ادمین")
        before = len(db.data["admins"])
        db.data["admins"] = [a for a in db.data["admins"] if str(a).lower() != str(target_guid).lower()]
        db.save()
        if len(db.data["admins"]) < before:
            await reply(f"✅ ادمین بودن کاربر لغو شد:\n{target_guid}")
        else:
            await reply("ℹ️ این کاربر در لیست ادمین‌ها نبود.")
    elif t == "لیست ادمین" and db.is_admin(user_guid):
        await reply("🛡 ادمین‌ها:\n" + ("\n".join(db.data["admins"]) or "خالی"))
    elif t == "ویژه" and is_owner(user_guid):
        target_guid = await get_replied_user_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ روی پیام کاربر ریپلای کنید و بنویسید: ویژه")
        if any(str(v).lower() == str(target_guid).lower() for v in db.data["vips"]):
            return await reply("ℹ️ این کاربر از قبل ویژه است.")
        db.data["vips"].append(target_guid)
        db.save()
        await reply(f"⭐ کاربر به لیست ویژه اضافه شد:\n{target_guid}")
    elif t == "حذف ویژه" and is_owner(user_guid):
        target_guid = await get_replied_user_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ روی پیام کاربر ریپلای کنید و بنویسید: حذف ویژه")
        before = len(db.data["vips"])
        db.data["vips"] = [v for v in db.data["vips"] if str(v).lower() != str(target_guid).lower()]
        db.save()
        if len(db.data["vips"]) < before:
            await reply(f"✅ کاربر از لیست ویژه حذف شد:\n{target_guid}")
        else:
            await reply("ℹ️ این کاربر در لیست ویژه نبود.")
    elif t == "لیست ویژه" and is_owner(user_guid):
        await reply("⭐ ویژه:\n" + ("\n".join(db.data["vips"]) or "خالی"))
    elif t == "انتقال مالکیت" and is_owner(user_guid):
        target_guid = await get_replied_user_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ روی پیام کاربر ریپلای کنید و بنویسید: انتقال مالکیت")
        db.data["pending_owner"] = target_guid
        db.save()
        await reply(f"👑 درخواست انتقال مالکیت ثبت شد برای:\n{target_guid}\nبرای نهایی شدن بنویسید: تایید انتقال")
    elif t == "تایید انتقال" and is_owner(user_guid):
        pending = db.data.get("pending_owner")
        if not pending:
            return await reply("ℹ️ درخواست انتقال مالکیتی ثبت نشده است.")
        db.data["owner_guid"] = pending
        db.data["pending_owner"] = None
        db.save()
        await reply(f"👑 مالکیت با موفقیت منتقل شد به:\n{pending}")
    elif t == "ویس روشن" and is_owner(user_guid):
        db.data["owner_voice"]["enabled"] = True
        db.save()
        await reply("ویس مالک روشن شد.")
    elif t == "ویس خاموش" and is_owner(user_guid):
        db.data["owner_voice"]["enabled"] = False
        db.save()
        await reply("ویس مالک خاموش شد.")

if __name__ == "__main__":
    import asyncio
    from rubpy import Client

    session_name = os.getenv("SESSION_NAME", "music_bot")
    TARGET_GROUP_GUID = os.getenv("TARGET_GROUP_GUID", "").strip()

    async def poll_loop(client):
        last_ids = {}
        print("Bot is running in HTTP Polling mode (no WebSocket)...", flush=True)
        while True:
            try:
                chats_to_check = []
                if TARGET_GROUP_GUID:
                    chats_to_check.append(TARGET_GROUP_GUID)
                elif db.data.get("target_group"):
                    chats_to_check.append(db.data["target_group"])
                else:
                    chats_res = await client.get_chats()
                    chats_data = to_plain_dict(chats_res) or {}
                    chat_list = chats_data.get("chats") or chats_data.get("data", {}).get("chats") or []
                    for ch in chat_list[:5]:
                        if isinstance(ch, dict):
                            og = ch.get("object_guid")
                            if og and str(og).startswith("g0"):
                                chats_to_check.append(og)

                for chat_guid in chats_to_check:
                    try:
                        res = await client.get_messages(chat_guid, max_id=None, limit=5)
                        data = to_plain_dict(res) or {}
                        msgs = data.get("messages") or data.get("data", {}).get("messages") or []
                        if not msgs:
                            continue

                        if chat_guid not in last_ids:
                            mids = [str(m.get("message_id")) for m in msgs if isinstance(m, dict) and m.get("message_id")]
                            if mids:
                                last_ids[chat_guid] = max(mids, key=lambda x: int(x) if x.isdigit() else 0)
                            continue

                        for msg in reversed(msgs):
                            if not isinstance(msg, dict):
                                continue
                            mid = str(msg.get("message_id", ""))
                            if not mid:
                                continue
                            prev = last_ids[chat_guid]
                            is_newer = (int(mid) > int(prev)) if (mid.isdigit() and prev.isdigit()) else (mid != prev)
                            if is_newer:
                                last_ids[chat_guid] = mid
                                text = msg.get("text")
                                author = msg.get("author_object_guid") or msg.get("author_guid")
                                print(f"MSG | chat={chat_guid} | author={author} | text={text}", flush=True)
                                if text:
                                    async def make_reply(cg, reply_to):
                                        async def _reply(content):
                                            return await client.send_message(cg, content, reply_to_message_id=reply_to)
                                        return _reply
                                    reply_fn = await make_reply(chat_guid, mid)

                                    async def _run_cmd(rf, txt, auth, rmid, cg):
                                        try:
                                            await handle_command(
                                                reply=rf,
                                                text=txt,
                                                user_guid=auth,
                                                replied_msg=rmid,
                                                chat_guid=cg,
                                                client=client,
                                            )
                                        except Exception as cmd_err:
                                            print(f"⚠️ خطا در اجرای دستور ({txt}): {cmd_err}", flush=True)

                                    asyncio.create_task(
                                        _run_cmd(
                                            reply_fn,
                                            text,
                                            author,
                                            msg.get("reply_to_message_id"),
                                            chat_guid,
                                        )
                                    )
                    except Exception as chat_err:
                        print(f"⚠️ خطا در خواندن پیام‌های {chat_guid}: {chat_err}", flush=True)

            except Exception as e:
                print(f"⚠️ خطا در polling: {e}", flush=True)

            await asyncio.sleep(1.5)

    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class KeepAliveHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, format, *args):
            pass

    def start_keep_alive_server():
        port = int(os.getenv("PORT", 10000))
        server = HTTPServer(("0.0.0.0", port), KeepAliveHandler)
        print(f"Keep-Alive server listening on port {port}...", flush=True)
        server.serve_forever()

    async def main():
        async with Client(name=session_name) as client:
            await poll_loop(client)

    threading.Thread(target=start_keep_alive_server, daemon=True).start()
    asyncio.run(main())
