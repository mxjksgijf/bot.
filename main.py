import os
import time
import random
import re
import logging
from pathlib import Path
from database import Database
from audio_engine import google_search_music, download_audio, apply_audio_effects

logging.basicConfig(level=logging.INFO)

db = Database()
BOT_OWNER_GUID = os.getenv("CREATOR_GUID", os.getenv("OWNER_GUID", "U0HZiTa0fea1fad0451d56141e797be9")).strip() or "U0HZiTa0fea1fad0451d56141e797be9"

def is_owner(user_guid):
    if not user_guid:
        return False
    if BOT_OWNER_GUID and user_guid == BOT_OWNER_GUID:
        return True
    try:
        return db.is_owner(user_guid)
    except Exception:
        return False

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
        self.position = 0
        self.voice_chat_id = None
        self.vc_conn = None
        self.last_search = {}  # {user_guid: [results]}
        self.game = {"active": False, "rounds": 0, "answer": None, "hint": None}

player = PlayerState()

import asyncio

# ذخیره وضعیت ارسال فایل آهنگ برای هر گروه (پیش‌فرض: روشن)
SEND_AUDIO_FILE = {}  # {chat_guid: True/False}
# ذخیره تسک‌های فعال برای هر گروه (پلیر + نوار پیشرفت آنلاین)
ACTIVE_TASKS = {}  # {chat_guid: {"player": ..., "progress_task": ..., "msg_id": ...}}

def format_time(seconds):
    seconds = max(0, int(seconds or 0))
    m, s = divmod(seconds, 60)
    return f"{m:02d}:{s:02d}"

def build_progress_text(title, source, elapsed, duration, status="در حال پخش ▶️"):
    if duration and duration > 0:
        pct = min(100, int((elapsed / duration) * 100))
        filled = min(12, int((elapsed / duration) * 12))
    else:
        pct = 0
        filled = 0
    bar = "▓" * filled + "░" * (12 - filled)
    return (
        f"{status}\n"
        f"[{bar}] {pct}%\n"
        f"⏱ {format_time(elapsed)} / {format_time(duration)}\n"
        f"🎵 {title}\n"
        f"🎤 منبع: {source}"
    )

async def live_progress_updater(client, chat_guid, message_id, title, source, duration):
    start_time = time.time()
    try:
        while True:
            elapsed = time.time() - start_time
            if duration and elapsed >= duration:
                final_text = build_progress_text(
                    title, source, duration, duration, status="پایان پخش ✅"
                )
                try:
                    await client.edit_message(chat_guid, message_id, final_text)
                except Exception:
                    pass
                break

            text = build_progress_text(
                title, source, elapsed, duration, status="در حال پخش ▶️"
            )
            try:
                await client.edit_message(chat_guid, message_id, text)
            except Exception:
                pass
            await asyncio.sleep(5)
    except asyncio.CancelledError:
        elapsed = time.time() - start_time
        stopped_text = build_progress_text(
            title, source, elapsed, duration, status="متوقف شد ⏹"
        )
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
    radio_proc = state.get("radio_proc")
    if radio_proc and getattr(radio_proc, "returncode", None) is None:
        try:
            radio_proc.terminate()
        except Exception:
            pass

    player.vc_conn = None
    player.current = None
    player.paused = False
    return True

async def restart_with_effects(client, chat_guid, reply):
    """اعمال واقعی ولوم، سرعت، بیس و تریبل روی آهنگ در حال پخش"""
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

    fx_file = os.path.join("downloads", "fx_current.mp3")
    await asyncio.to_thread(
        apply_audio_effects,
        orig_file,
        fx_file,
        volume=player.volume,
        speed=player.speed,
        bass=player.bass,
        treble=player.treble,
        seek_sec=seek_sec,
    )

    if not os.path.exists(fx_file):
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

    title = player.current.get("title") or "نامشخص"
    duration = player.current.get("duration") or 0
    source = "YouTube" if "youtube" in (player.current.get("url") or "") else "SoundCloud"
    msg_id = state.get("msg_id")

    new_progress_task = None
    if msg_id:
        new_progress_task = asyncio.create_task(
            live_progress_updater(client, chat_guid, msg_id, title, source, duration)
        )

    ACTIVE_TASKS[chat_guid] = {
        "player": player.vc_conn,
        "progress_task": new_progress_task,
        "msg_id": msg_id,
        "start_time": time.time(),
    }
    return True

# لیست کامل ۱۴ ایستگاه رادیو (لینک‌های استریم زنده)
RADIO_STATIONS = {
    "رادیو ایران": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-iran/playlist.m3u8",
    "رادیو پیام": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-payam/playlist.m3u8",
    "رادیو فرهنگ": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-farhang/playlist.m3u8",
    "رادیو آوا": "http://s2.cdn1.iranseda.ir:1935/liveedge/radio-avaa/chunklist_w903692364.m3u8",
    "رادیو جوان": "https://radio.sr-api.ir/hls/stream.m3u8",
    "رادیو ورزش": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-varzesh/playlist.m3u8",
    "رادیو اقتصاد": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-eghtesad/playlist.m3u8",
    "رادیو معارف": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-maaref/playlist.m3u8",
    "رادیو قرآن": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-quran/playlist.m3u8",
    "رادیو سلامت": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-salamat/playlist.m3u8",
    "رادیو نمایش": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-namayesh/playlist.m3u8",
    "رادیو تهران": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-tehran/playlist.m3u8",
    "رادیو صبا": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-saba/playlist.m3u8",
    "رادیو زیارت": "http://s1.cdn1.iranseda.ir:1935/liveedge/radio-ziarat/playlist.m3u8",
}


import json
import urllib.request
import urllib.parse

def search_radio_browser(query, limit=5):
    """جست‌وجوی رایگان و بدون کلید ایستگاه رادیویی در Radio Browser API"""
    try:
        params = urllib.parse.urlencode({
            "name": query,
            "limit": limit,
            "order": "votes",
            "reverse": "true",
            "hidebroken": "true",
        })
        url = f"https://de1.api.radio-browser.info/json/stations/search?{params}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "RubikaMusicBot/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        results = []
        for st in data:
            stream_url = (st.get("url_resolved") or st.get("url") or "").strip()
            name = (st.get("name") or query).strip()
            country = (st.get("country") or "").strip()
            if stream_url:
                results.append({"name": name, "url": stream_url, "country": country})
        return results
    except Exception as e:
        print("Radio Browser Search Error:", e, flush=True)
        return []


import yt_dlp

SAVED_RADIOS_FILE = "saved_radios.json"

def load_saved_radios():
    if os.path.exists(SAVED_RADIOS_FILE):
        try:
            with open(SAVED_RADIOS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    RADIO_STATIONS.update(data)
        except Exception:
            pass

def save_radio_station(name, stream_url):
    RADIO_STATIONS[name] = stream_url
    try:
        with open(SAVED_RADIOS_FILE, "w", encoding="utf-8") as f:
            json.dump(RADIO_STATIONS, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("Save radio error:", e, flush=True)

def extract_stream_url_from_page(page_url):
    """تلاش برای استخراج لینک مستقیم استریم (.m3u8 / .mp3) با yt-dlp و regex"""
    try:
        ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(page_url, download=False)
            if isinstance(info, dict):
                if info.get("url"):
                    return info["url"]
                formats = info.get("formats") or []
                for fmt in reversed(formats):
                    if fmt.get("url") and ("m3u8" in fmt["url"] or fmt.get("acodec") != "none"):
                        return fmt["url"]
    except Exception as e:
        print("yt-dlp extract error:", e, flush=True)

    try:
        req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        pattern = r'https?://[^\s"\'<>]+?\.(?:m3u8|mp3)(?:\?[^\s"\'<>]*)?'
        matches = re.findall(pattern, html)
        if matches:
            return matches[0]
    except Exception as e:
        print("HTML scan error:", e, flush=True)

    return None

load_saved_radios()

async def start_live_radio(client, chat_guid, reply, station_name, stream_url):
    """پخش زنده رادیو در ویس‌چت از طریق لینک استریم یا بافر ffmpeg"""
    await stop_playback(chat_guid)

    vc_conn = None
    radio_proc = None
    try:
        vc_conn = await client.voice_chat_player(chat_guid, stream_url)
    except Exception:
        radio_file = Path("downloads/live_radio.mp3")
        radio_file.parent.mkdir(exist_ok=True)
        radio_proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y",
            "-user_agent", "Mozilla/5.0",
            "-reconnect", "1",
            "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
            "-i", stream_url,
            "-vn", "-acodec", "libmp3lame", "-b:a", "128k",
            str(radio_file),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.sleep(6)
        if not radio_file.exists() or radio_file.stat().st_size == 0:
            try:
                radio_proc.terminate()
            except Exception:
                pass
            await reply("❌ لینک استریم رادیو باز نشد یا نامعتبر است.")
            return False
        vc_conn = await client.voice_chat_player(chat_guid, radio_file)

    player.vc_conn = vc_conn
    player.current = {"title": station_name, "url": stream_url, "duration": 0, "file": None}
    ACTIVE_TASKS[chat_guid] = {
        "player": vc_conn,
        "progress_task": None,
        "msg_id": None,
        "start_time": time.time(),
        "radio_proc": radio_proc,
    }
    await reply(f"📻 در حال پخش زنده: {station_name}\nبرای قطع کردن، دستور «توقف» را بفرستید.")
    return True




HELP_TEXT = """🎵 پخش و جست‌وجو
━━━━━━━━
┊سرچ + نام آهنگ
┊سرچ موزیک + عبارت
┊خواننده + نام خواننده
┊پخش + نام آهنگ
┊پخش (ریپلای روی فایل)
┊موزیک رندوم
┊لیست رادیو | رادیو + نام یا لینک
┊سرچ رادیو | ذخیره رادیو + اسم + لینک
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

def fa_to_en_digits(text):
    return text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))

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
            "مالک 👑" if is_owner(user_guid)
            else "ادمین 🛡" if db.is_admin(user_guid)
            else "ویژه ⭐" if db.is_vip(user_guid)
            else "کاربر عادی"
        )
        await reply(f"مقام شما: {role}")
    elif t == "سازنده":
        await reply("ساخته‌شده برای مدیریت موزیک و ویس‌چت روبیکا.")
    elif t == "اشتراک":
        await reply("وضعیت اشتراک: فعال")

    # ---------- پخش و جست‌وجو ----------
    elif t.startswith("سرچ موزیک ") or t.startswith("سرچ ") or t.startswith("خواننده "):
        query = re.sub(r"^(سرچ موزیک|سرچ|خواننده)\s+", "", t)
        results = google_search_music(query)
        if not results:
            return await reply("❌ نتیجه‌ای پیدا نشد.")
        player.last_search[user_guid] = results
        msg = "\n".join([f"{r['id']}. {r['title']}\n{r['url']}" for r in results])
        await reply(f"🔎 نتایج جست‌وجو:\n{msg}\n\nبرای پخش، شماره نتیجه را بفرستید.")

    elif t.isdigit() and user_guid in player.last_search:
        idx = int(t) - 1
        results = player.last_search[user_guid]
        if 0 <= idx < len(results):
            item = results[idx]
            player.queue.append(item)
            await reply(f"✅ به صف اضافه شد:\n{item['title']}")

    elif t == "لیست رادیو":
        if not RADIO_STATIONS:
            await reply("هنوز ایستگاهی ثبت نشده. می‌توانید مستقیم بزنید:\nرادیو + لینک استریم")
        else:
            names = "\n".join([f"• {name}" for name in RADIO_STATIONS.keys()])
            await reply(f"📻 لیست ایستگاه‌های رادیو:\n{names}\n\nمثال: رادیو پیام")

    elif t.startswith("ذخیره رادیو "):
        parts = t.replace("ذخیره رادیو ", "", 1).strip().split(maxsplit=1)
        if len(parts) < 2:
            await reply("فرمت درست:\nذخیره رادیو <اسم> <لینک>\nمثال: ذخیره رادیو rj https://play.radiojavan.com/tv")
            return
        station_name, raw_url = parts[0].strip(), parts[1].strip()
        if not raw_url.startswith(("http://", "https://")):
            await reply("❌ لینک باید با http یا https شروع شود.")
            return

        await reply(f"⏳ در حال استخراج و ذخیره استریم برای «{station_name}» ...")
        if raw_url.endswith((".m3u8", ".mp3")) or ".m3u8?" in raw_url or ".mp3?" in raw_url:
            stream_url = raw_url
        else:
            stream_url = await asyncio.to_thread(extract_stream_url_from_page, raw_url)

        if not stream_url:
            await reply("❌ نتوانستم لینک استریم مستقیم را از این صفحه استخراج کنم (احتمالاً با جاوااسکریپت محافظت شده).")
            return

        save_radio_station(station_name, stream_url)
        await reply(f"✅ رادیو «{station_name}» ذخیره شد!\nدر حال شروع پخش...")
        if client and chat_guid:
            await start_live_radio(client, chat_guid, reply, station_name, stream_url)

    elif t.startswith("سرچ رادیو "):
        q = t.replace("سرچ رادیو ", "", 1).strip()
        await reply(f"🔎 در حال جست‌وجوی رادیو برای: {q} ...")
        found = await asyncio.to_thread(search_radio_browser, q, 5)
        if not found:
            await reply("❌ ایستگاهی با این نام در Radio Browser پیدا نشد.")
            return
        lines = []
        for i, st in enumerate(found, 1):
            c = f" ({st['country']})" if st.get("country") else ""
            lines.append(f"{i}. {st['name']}{c}\n{st['url']}")
        await reply("📻 نتایج رادیو (برای پخش یکی از لینک‌ها را جلوی دستور «رادیو» بگذارید):\n\n" + "\n\n".join(lines))

    elif t.startswith("رادیو "):
        target = t.replace("رادیو ", "", 1).strip()
        if target.startswith(("http://", "https://")):
            station_name = "رادیو آنلاین"
            stream_url = target
        else:
            matched = next(
                ((k, v) for k, v in RADIO_STATIONS.items() if target in k),
                None,
            )
            if matched:
                station_name, stream_url = matched
            else:
                await reply(f"🔎 در حال جست‌وجوی ایستگاه «{target}» در سرورهای جهانی ...")
                found = await asyncio.to_thread(search_radio_browser, target, 1)
                if not found:
                    await reply("❌ این ایستگاه پیدا نشد. می‌توانید نام انگلیسی (مثل pop یا persian) یا لینک مستقیم بفرستید:\nرادیو https://...")
                    return
                station_name = found[0]["name"]
                stream_url = found[0]["url"]

        if not client or not chat_guid:
            await reply("❌ اتصال ویس‌چت در دسترس نیست.")
            return
        await reply(f"⏳ در حال اتصال به {station_name} ...")
        try:
            await start_live_radio(client, chat_guid, reply, station_name, stream_url)
        except Exception as e:
            await reply(f"❌ خطا در پخش رادیو: {e}")

    elif t == "فایل آهنگ خاموش":
        SEND_AUDIO_FILE[chat_guid] = False
        await reply("🔇 ارسال فایل آهنگ در این گروه خاموش شد.")

    elif t == "فایل آهنگ روشن":
        SEND_AUDIO_FILE[chat_guid] = True
        await reply("🔊 ارسال فایل آهنگ در این گروه روشن شد.")

    elif t.startswith("پخش "):
        query = t.replace("پخش ", "", 1).strip()
        await reply(f"⏳ در حال جست‌وجو و دانلود: {query}")
        try:
            await stop_playback(chat_guid)
            track = download_audio(query)
            player.queue.append(track)
            player.current = player.queue.pop(0)
            file_path = track.get("file")
            title = player.current.get("title") or query
            duration = player.current.get("duration") or 0
            source = "YouTube" if "youtube" in (player.current.get("url") or "") else "SoundCloud"

            if client and file_path and os.path.exists(file_path):
                try:
                    player.vc_conn = await client.voice_chat_player(chat_guid, Path(file_path))
                except Exception as vc_err:
                    await reply(f"دانلود شد ولی خطا در پخش ویس‌چت: {vc_err}")

                # ارسال پیام نوار پیشرفت آنلاین
                initial_text = build_progress_text(title, source, 0, duration, status="در حال پخش ▶️")
                sent_msg = await reply(initial_text)
                msg_id = sent_msg.get("message_id") if isinstance(sent_msg, dict) else getattr(sent_msg, "message_id", None)

                # ارسال فایل آهنگ اگر گزینه روشن باشد (پیش‌فرض: روشن)
                if SEND_AUDIO_FILE.get(chat_guid, True):
                    try:
                        await client.send_music(chat_guid, Path(file_path), caption=f"🎵 {title}")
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
    elif t.startswith("تریبل "):
        nums = re.findall(r"\d+", t)
        if nums:
            player.treble = max(0, min(100, int(nums[0])))
            if player.current and chat_guid in ACTIVE_TASKS:
                await reply(f"🎚 در حال تنظیم تریبل روی {player.treble} ...")
                await restart_with_effects(client, chat_guid, reply)
            else:
                await reply(f"🎚 تریبل روی {player.treble} تنظیم شد.")
    elif t == "ریست صدا":
        player.volume, player.speed, player.bass, player.treble = 100, 1.0, 0, 0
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

    elif t == "خروج":
        try:
            if player.voice_chat_id:
                await client.leave_group_voice_chat(chat_guid, player.voice_chat_id)
                await reply("👋 از ویس‌چت خارج شدم.")
            else:
                await reply("در حال حاضر در ویس‌چت نیستم.")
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

    # ---------- دستورات مالک و ادمین ----------
    elif t == "تغییر وضعیت" and is_owner(user_guid):
        db.data["active"] = not db.data["active"]
        db.save()
        await reply(f"وضعیت ربات تغییر کرد: {'فعال' if db.data['active'] else 'غیرفعال'}")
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
    elif t == "لیست ادمین" and db.is_admin(user_guid):
        await reply("🛡 ادمین‌ها:\n" + ("\n".join(db.data["admins"]) or "خالی"))
    elif t == "لیست ویژه" and is_owner(user_guid):
        await reply("⭐ ویژه:\n" + ("\n".join(db.data["vips"]) or "خالی"))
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
                                    await handle_command(
                                        reply=reply_fn,
                                        text=text,
                                        user_guid=author,
                                        replied_msg=msg.get("reply_to_message_id"),
                                        chat_guid=chat_guid,
                                        client=client
                                    )
                    except Exception as chat_err:
                        print(f"⚠️ خطا در خواندن پیام‌های {chat_guid}: {chat_err}", flush=True)

            except Exception as e:
                print(f"⚠️ خطا در polling: {e}", flush=True)

            await asyncio.sleep(2)

    async def main():
        async with Client(name=session_name) as client:
            await poll_loop(client)

    asyncio.run(main())
