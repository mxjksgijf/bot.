import os
import time
import random
import re
import logging
from pathlib import Path
from database import Database
from audio_engine import google_search_music, download_audio

logging.basicConfig(level=logging.INFO)
logging.getLogger("rubpy.network").setLevel(logging.ERROR)

db = Database()
BOT_CREATOR_GUID = os.getenv("CREATOR_GUID", os.getenv("OWNER_GUID", "U0HZiTa0fea1fad0451d56141e797be9")).strip() or "U0HZiTa0fea1fad0451d56141e797be9"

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

📁 لیست شخصی (پلی‌لیست)
━━━━━━━━
┊پخش (ریپلای روی آهنگ یا فایل)
┊افزودن به پلی لیست / پلی لیست (ریپلای)
┊لیست ۱ تا ۳ (ریپلای روی آهنگ)
┊نمایش لیست / پلی لیست من
┊پخش شماره + عدد (مثلاً: پخش شماره 1)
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

💎 دستورات سازنده
━━━━━━━━
┊افزودن مالک (ریپلای)
┊حذف مالک (ریپلای)
┊لیست مالک

👑 دستورات سازنده و مالک
━━━━━━━━
┊فعال | روشن | غیرفعال | خاموش
┊تغییر وضعیت
┊تنظیم تارگت | تارگت من
┊افزودن ویژه / اجازه پخش (ریپلای)
┊حذف ویژه / لغو اجازه (ریپلای)
┊افزودن ادمین / حذف ادمین (ریپلای)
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

def is_creator_safe(user_guid):
    """بررسی اینکه کاربر سازنده اصلی ربات است یا نه"""
    if not user_guid:
        return False
    if BOT_CREATOR_GUID and user_guid == BOT_CREATOR_GUID:
        return True
    try:
        return db.is_owner(user_guid)
    except Exception:
        return False

def is_owner_safe(user_guid):
    """سازنده و افرادی که به مقام مالک ارتقا یافته‌اند"""
    if not user_guid:
        return False
    if is_creator_safe(user_guid):
        return True
    return user_guid in db.data.get("co_owners", [])

def is_admin_safe(user_guid):
    if not user_guid:
        return False
    if is_owner_safe(user_guid):
        return True
    try:
        return db.is_admin(user_guid)
    except Exception:
        return False

def is_vip_safe(user_guid):
    if not user_guid:
        return False
    if is_admin_safe(user_guid):
        return True
    try:
        return db.is_vip(user_guid)
    except Exception:
        return False

def can_use_bot(user_guid):
    """فقط سازنده، مالک‌ها، ادمین‌ها و کاربران ویژه (مجاز) می‌توانند دستور پخش بدهند"""
    return is_creator_safe(user_guid) or is_owner_safe(user_guid) or is_admin_safe(user_guid) or is_vip_safe(user_guid)

async def get_replied_author_guid(client, chat_guid, reply_message_id):
    """استخراج آیدی نویسنده پیامی که روی آن ریپلای شده است"""
    if not (client and chat_guid and reply_message_id):
        return None
    try:
        res = await client.get_messages_by_id(chat_guid, [reply_message_id])
        data = to_plain_dict(res)
        if isinstance(data, dict):
            msgs = data.get("messages") or data.get("data", {}).get("messages") or []
            if msgs and isinstance(msgs[0], dict):
                return msgs[0].get("author_object_guid") or msgs[0].get("author_guid")
    except Exception as e:
        print("Error fetching replied message author:", e)
    return None

async def download_replied_audio(client, chat_guid, reply_message_id):
    """دریافت و دانلود فایل صوتی/موزیک از پیام ریپلای‌شده"""
    if not (client and chat_guid and reply_message_id):
        return None
    try:
        res = await client.get_messages_by_id(chat_guid, [reply_message_id])
        data = to_plain_dict(res) or {}
        msgs = data.get("messages") or data.get("data", {}).get("messages") or []
        if not msgs:
            return None
        msg_obj = msgs[0] if isinstance(msgs[0], dict) else to_plain_dict(msgs[0]) or {}
        file_inline = msg_obj.get("file_inline")
        if not isinstance(file_inline, dict):
            return None
        file_name = file_inline.get("file_name") or f"replied_{reply_message_id}.mp3"
        os.makedirs("downloads", exist_ok=True)
        out_path = os.path.join("downloads", re.sub(r'[\\/*?:"<>|]+', "_", file_name)[:80])
        # تلاش برای دانلود با متدهای رایج rubpy
        if hasattr(client, "download"):
            await client.download(msg_obj, save_as=out_path)
        elif hasattr(client, "download_media"):
            await client.download_media(msg_obj, save_as=out_path)
        else:
            raw = await client.get_file(file_inline)
            with open(out_path, "wb") as f:
                f.write(raw)
        if os.path.exists(out_path):
            return {"title": file_name, "file": out_path, "url": None, "duration": file_inline.get("time", 0)}
    except Exception as e:
        print("Error downloading replied audio:", e)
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

    # اطمینان از وجود لیست‌های مقام‌ها در دیتابیس
    db.data.setdefault("co_owners", [])
    db.data.setdefault("admins", [])
    db.data.setdefault("vips", [])

    # اگر ربات خاموش است فقط سازنده یا مالک می‌تواند آن را روشن کند
    if not db.data.get("active", True) and not (is_owner_safe(user_guid) and t in ["فعال", "روشن", "تغییر وضعیت"]):
        return

    # ---------- مدیریت مالک با ریپلای (فقط سازنده) ----------
    if t in ["افزودن مالک", "حذف مالک"]:
        if not is_creator_safe(user_guid):
            return
        if not replied_msg:
            return await reply("⚠️ لطفاً روی پیام کاربر مورد نظر ریپلای بزنید.")
        target_guid = await get_replied_author_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ نتوانستم آیدی کاربر را از پیام ریپلای‌شده پیدا کنم.")

        if t == "افزودن مالک":
            if target_guid not in db.data["co_owners"]:
                db.data["co_owners"].append(target_guid)
                db.save()
            return await reply(f"👑 کاربر به مقام مالک ارتقا یافت.\n`{target_guid}`")

        elif t == "حذف مالک":
            if target_guid in db.data["co_owners"]:
                db.data["co_owners"].remove(target_guid)
                db.save()
            return await reply("🗑 کاربر از مقام مالک حذف شد.")

    # ---------- مدیریت ویژه و ادمین با ریپلای (سازنده و مالک) ----------
    if t in ["افزودن ویژه", "اجازه پخش", "حذف ویژه", "لغو اجازه", "افزودن ادمین", "حذف ادمین"]:
        if not is_owner_safe(user_guid):
            return
        if not replied_msg:
            return await reply("⚠️ لطفاً روی پیام کاربر مورد نظر ریپلای بزنید.")
        target_guid = await get_replied_author_guid(client, chat_guid, replied_msg)
        if not target_guid:
            return await reply("❌ نتوانستم آیدی کاربر را از پیام ریپلای‌شده پیدا کنم.")

        if t in ["افزودن ویژه", "اجازه پخش"]:
            if target_guid not in db.data["vips"]:
                db.data["vips"].append(target_guid)
                db.save()
            return await reply(f"✅ کاربر به لیست مجاز پخش (ویژه) اضافه شد.\n`{target_guid}`")

        elif t in ["حذف ویژه", "لغو اجازه"]:
            if target_guid in db.data["vips"]:
                db.data["vips"].remove(target_guid)
                db.save()
            return await reply("🗑 دسترسی پخش این کاربر لغو شد.")

        elif t == "افزودن ادمین":
            if target_guid not in db.data["admins"]:
                db.data["admins"].append(target_guid)
                db.save()
            return await reply(f"🛡 کاربر به لیست ادمین‌ها اضافه شد.\n`{target_guid}`")

        elif t == "حذف ادمین":
            if target_guid in db.data["admins"]:
                db.data["admins"].remove(target_guid)
                db.save()
            return await reply("🗑 کاربر از لیست ادمین‌ها حذف شد.")

    # ---------- قفل کردن دستورات روی سازنده، مالک، ادمین و افراد مجاز ----------
    if not can_use_bot(user_guid):
        return

    # ---------- اطلاعات ----------
    if t == "راهنما":
        await reply(HELP_TEXT)
    elif t == "پینگ":
        ms = int((time.time() - start_time) * 1000)
        await reply(f"🏓 پینگ: {ms} میلی‌ثانیه")
    elif t == "وضعیت":
        status = "روشن ✅" if db.data.get("active", True) else "خاموش ❌"
        await reply(
            f"وضعیت ربات: {status}\n"
            f"آهنگ در حال پخش: {player.current['title'] if player.current else 'ندارد'}\n"
            f"تعداد در صف: {len(player.queue)}"
        )
    elif t == "مقام من":
        role = (
            "سازنده 💎" if is_creator_safe(user_guid)
            else "مالک 👑" if is_owner_safe(user_guid)
            else "ادمین 🛡" if is_admin_safe(user_guid)
            else "ویژه ⭐" if is_vip_safe(user_guid)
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

    elif t == "پخش" and replied_msg:
        await reply("⏳ در حال دریافت فایل از پیام ریپلای‌شده...")
        track = await download_replied_audio(client, chat_guid, replied_msg)
        if not track:
            return await reply("❌ فایلی در پیام ریپلای‌شده پیدا نشد یا در دانلود خطا رخ داد.")
        player.current = track
        file_path = track.get("file")
        if client and file_path and os.path.exists(file_path):
            try:
                player.vc_conn = await client.voice_chat_player(chat_guid, Path(file_path))
                await reply(f"▶️ در حال پخش در ویس‌چت: {track['title']}")
            except Exception as vc_err:
                await reply(f"دانلود شد ولی خطا در پخش ویس‌چت: {vc_err}")
        else:
            await reply(f"▶️ آماده پخش: {track['title']}")

    elif t.startswith("پخش شماره "):
        nums = re.findall(r"\d+", t)
        if not nums:
            return await reply("⚠️ شماره آهنگ را وارد کنید (مثلاً: پخش شماره 1).")
        idx = int(nums[0]) - 1
        user_pl = db.data["playlists"].setdefault(user_guid, {"1": [], "2": [], "3": [], "default": []})
        items = user_pl.get("default", [])
        if idx < 0 or idx >= len(items):
            return await reply(f"❌ شماره {idx + 1} در پلی‌لیست شما وجود ندارد.")
        item = items[idx]
        file_path = item.get("file") if isinstance(item, dict) else None
        title = item.get("title", "آهنگ") if isinstance(item, dict) else str(item)
        if not file_path or not os.path.exists(file_path):
            return await reply(f"❌ فایل آهنگ «{title}» روی سرور پیدا نشد.")
        player.current = item
        try:
            player.vc_conn = await client.voice_chat_player(chat_guid, Path(file_path))
            await reply(f"▶️ در حال پخش شماره {idx + 1}: {title}")
        except Exception as vc_err:
            await reply(f"❌ خطا در پخش ویس‌چت: {vc_err}")

    elif t.startswith("پخش "):
        query = t.replace("پخش ", "", 1).strip()
        await reply(f"⏳ در حال جست‌وجو و دانلود: {query}")
        try:
            track = download_audio(query)
            player.queue.append(track)
            player.current = player.queue.pop(0)
            file_path = track.get("file")
            if client and file_path and os.path.exists(file_path):
                try:
                    player.vc_conn = await client.voice_chat_player(chat_guid, Path(file_path))
                    await reply(f"▶️ در حال پخش در ویس‌چت: {player.current['title']}")
                except Exception as vc_err:
                    await reply(f"دانلود شد ولی خطا در پخش ویس‌چت: {vc_err}")
            else:
                await reply(f"▶️ آماده پخش: {player.current['title']}")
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
    elif t in ["توقف", "اتمام"]:
        player.current = None
        player.paused = False
        await reply("⏹ پخش متوقف شد.")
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
            await reply(f"🔊 ولوم روی {player.volume}% تنظیم شد.")
    elif t.startswith("سرعت "):
        nums = re.findall(r"\d+(?:\.\d+)?", t)
        if nums:
            player.speed = max(1.0, min(5.0, float(nums[0])))
            await reply(f"⏩ سرعت پخش روی {player.speed}x تنظیم شد.")
    elif t.startswith("بیس "):
        nums = re.findall(r"\d+", t)
        if nums:
            player.bass = max(0, min(100, int(nums[0])))
            await reply(f"🎚 بیس روی {player.bass} تنظیم شد.")
    elif t.startswith("تریبل "):
        nums = re.findall(r"\d+", t)
        if nums:
            player.treble = max(0, min(100, int(nums[0])))
            await reply(f"🎚 تریبل روی {player.treble} تنظیم شد.")
    elif t == "ریست صدا":
        player.volume, player.speed, player.bass, player.treble = 100, 1.0, 0, 0
        await reply("♻️ تنظیمات صدا به حالت پیش‌فرض بازگشت.")

    # ---------- لیست شخصی (پلی‌لیست) ----------
    elif t in ["افزودن به پلی لیست", "افزودن پلی لیست", "پلی لیست", "رسولی"] and replied_msg:
        await reply("⏳ در حال دانلود و افزودن به پلی‌لیست...")
        track = await download_replied_audio(client, chat_guid, replied_msg)
        if not track:
            return await reply("❌ فایلی در پیام ریپلای‌شده پیدا نشد یا خطا در دانلود.")
        user_pl = db.data["playlists"].setdefault(user_guid, {"1": [], "2": [], "3": [], "default": []})
        user_pl.setdefault("default", []).append(track)
        db.save()
        num = len(user_pl["default"])
        await reply(f"✅ به پلی‌لیست اضافه شد!\nشماره: {num}\nنام: {track['title']}\n\nبرای پخش بفرستید: پخش شماره {num}")
    elif t in ["لیست 1", "لیست 2", "لیست 3"] and replied_msg:
        slot = t.split()[1]
        user_pl = db.data["playlists"].setdefault(user_guid, {"1": [], "2": [], "3": [], "default": []})
        user_pl[slot].append(str(replied_msg))
        db.save()
        await reply(f"📁 به لیست {slot} اضافه شد.")
    elif t in ["نمایش لیست", "پلی لیست من"]:
        user_pl = db.data["playlists"].get(user_guid, {"1": [], "2": [], "3": [], "default": []})
        default_list = user_pl.get("default", [])
        if default_list:
            lines = [f"{i+1}. {x['title'] if isinstance(x, dict) else x}" for i, x in enumerate(default_list)]
            await reply("📂 پلی‌لیست شما:\n" + "\n".join(lines) + "\n\nبرای پخش: پخش شماره 1")
        else:
            msg = "\n".join([f"لیست {k}: {len(v)} آهنگ" for k, v in user_pl.items() if k != "default"])
            await reply(f"📂 لیست‌های شما:\n{msg}\n(پلی‌لیست پیش‌فرض خالی است)")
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

    # ---------- دستورات سازنده، مالک و ادمین ----------
    elif t == "تغییر وضعیت" and is_admin_safe(user_guid):
        db.data["active"] = not db.data.get("active", True)
        db.save()
        await reply(f"وضعیت ربات تغییر کرد: {'فعال' if db.data['active'] else 'غیرفعال'}")
    elif t in ["فعال", "روشن"] and is_owner_safe(user_guid):
        db.data["active"] = True
        db.save()
        await reply("ربات فعال (روشن) شد ✅")
    elif t in ["غیرفعال", "خاموش"] and is_owner_safe(user_guid):
        db.data["active"] = False
        db.save()
        await reply("ربات غیرفعال (خاموش) شد ❌")
    elif t == "تنظیم تارگت" and is_owner_safe(user_guid):
        db.data["target_group"] = chat_guid
        db.save()
        await reply("🎯 این گروه به عنوان تارگت تنظیم شد.")
    elif t == "تارگت من" and is_owner_safe(user_guid):
        await reply(f"تارگت فعلی: {db.data.get('target_group')}")
    elif t == "لیست مالک" and is_creator_safe(user_guid):
        await reply("👑 مالک‌ها:\n" + ("\n".join(db.data["co_owners"]) or "خالی"))
    elif t == "لیست ادمین" and is_admin_safe(user_guid):
        await reply("🛡 ادمین‌ها:\n" + ("\n".join(db.data["admins"]) or "خالی"))
    elif t == "لیست ویژه" and is_owner_safe(user_guid):
        await reply("⭐ ویژه:\n" + ("\n".join(db.data["vips"]) or "خالی"))
    elif t == "ویس روشن" and is_owner_safe(user_guid):
        db.data.setdefault("owner_voice", {})["enabled"] = True
        db.save()
        await reply("ویس مالک روشن شد.")
    elif t == "ویس خاموش" and is_owner_safe(user_guid):
        db.data.setdefault("owner_voice", {})["enabled"] = False
        db.save()
        await reply("ویس مالک خاموش شد.")

if __name__ == "__main__":
    from rubpy import Client, filters

    session_name = os.getenv("SESSION_NAME", "music_bot")
    client = Client(name=session_name)

    @client.on_message_updates(filters.text)
    async def on_message(update):
        global BOT_CREATOR_GUID
        try:
            if not BOT_CREATOR_GUID:
                try:
                    me = await client.get_me()
                    me_dict = to_plain_dict(me) or {}
                    BOT_CREATOR_GUID = (
                        me_dict.get("user", {}).get("user_guid")
                        or me_dict.get("user_guid")
                        or getattr(me, "user_guid", None)
                    )
                except Exception:
                    pass

            text = getattr(update, "raw_text", None) or getattr(update, "text", None)
            author = getattr(update, "author_guid", None) or getattr(update, "author_object_guid", None)
            print(f"MSG | author={author} | text={text}")
            if text:
                await handle_command(
                    reply=update.reply,
                    text=text,
                    user_guid=author,
                    replied_msg=getattr(update, "reply_message_id", None),
                    chat_guid=getattr(update, "object_guid", None),
                    client=client
                )
        except Exception as e:
            print("❌ خطا در پردازش پیام:", e)

    while True:
        try:
            print("Bot is running...")
            client.run()
        except KeyboardInterrupt:
            print("Bot stopped by user.")
            break
        except Exception as e:
            print(f"⚠️ ارتباط قطع شد ({e}) - تلاش مجدد تا ۵ ثانیه دیگر...")
            time.sleep(5)
