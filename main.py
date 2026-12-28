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

HELP_TEXT = """🎵 پخش و جست‌وجو
━━━━━━━━
┊سرچ + نام آهنگ
┊سرچ موزیک + عبارت
┊خواننده + نام خواننده
┊پخش + نام آهنگ
┊پخش (ریپلای روی فایل)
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
        user_pl[slot].append(str(replie
