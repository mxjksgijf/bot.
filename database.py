import json
import os
import time

# اگر DB_PATH ست شده باشد همان را می‌گیرد؛ وگرنه در صورت وجود Volume روی /data ذخیره می‌کند
DB_FILE = os.getenv(
    "DB_PATH",
    "/data/bot_data.json" if os.path.isdir("/data") else "bot_data.json"
).strip()

# سازنده ربات (ثابت)
CREATOR_GUID = os.getenv("CREATOR_GUID", "U0HZiTa0fea1fad0451d56141e797be9").strip()

DEFAULT_DATA = {
    "owner_guid": None,
    "pending_owner": None,
    "admins": [],
    "vips": [],
    "target_group": None,
    "active": True,
    "owner_gif": {"file_id": None, "caption": ""},
    "owner_voice": {"file_id": None, "enabled": False},
    "playlists": {},
    "game_scores": {},
    "group_charges": {},
    "group_meta": {}
}


def _norm(guid):
    return str(guid).strip().lower() if guid else ""


class Database:
    def __init__(self, path=None):
        self.path = path or DB_FILE
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.data = self._load()
        # در دیتای قدیمی، سازنده به عنوان مالک ذخیره شده بود
        if _norm(self.data.get("owner_guid")) == _norm(CREATOR_GUID):
            self.data["owner_guid"] = None

    def _load(self):
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
                for k, v in DEFAULT_DATA.items():
                    data.setdefault(k, v)
                return data
        return DEFAULT_DATA.copy()

    def save(self):
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def is_creator(self, guid):
        return bool(guid) and _norm(guid) == _norm(CREATOR_GUID)

    def is_owner(self, guid):
        # سازنده همه دسترسی‌های مالک را هم دارد
        if not guid:
            return False
        return self.is_creator(guid) or _norm(guid) == _norm(self.data.get("owner_guid"))

    def is_admin(self, guid):
        if not guid:
            return False
        g = _norm(guid)
        return self.is_owner(guid) or any(_norm(a) == g for a in self.data.get("admins", []))

    def is_vip(self, guid):
        if not guid:
            return False
        g = _norm(guid)
        return self.is_admin(guid) or any(_norm(v) == g for v in self.data.get("vips", []))

    # --- شارژ / اعتبار گروه ---
    def charge_group(self, group_guid, days):
        """شارژ یا تمدید گروه به تعداد روز مشخص"""
        g = _norm(group_guid)
        if not g:
            return None
        charges = self.data.setdefault("group_charges", {})
        meta = self.data.setdefault("group_meta", {})
        now = time.time()
        current_exp = float(charges.get(g, 0) or 0)
        base_time = current_exp if current_exp > now else now
        new_exp = base_time + (int(days) * 86400)
        charges[g] = new_exp

        g_meta = meta.setdefault(g, {})
        if not g_meta.get("installed_at"):
            g_meta["installed_at"] = now
        g_meta["last_charge_at"] = now
        self.save()
        return new_exp

    def get_group_charge_info(self, group_guid):
        """برگرداندن اطلاعات کامل اشتراک گروه (انقضا، تاریخ نصب، آخرین شارژ)"""
        g = _norm(group_guid)
        charges = self.data.get("group_charges", {})
        meta = self.data.get("group_meta", {}).get(g, {})
        exp = float(charges.get(g, 0) or 0)
        rem = max(0, exp - time.time())
        return {
            "exp": exp,
            "remaining_sec": rem,
            "installed_at": meta.get("installed_at") or None,
            "last_charge_at": meta.get("last_charge_at") or None,
        }

    def remove_group_charge(self, group_guid):
        """حذف شارژ گروه"""
        g = _norm(group_guid)
        charges = self.data.setdefault("group_charges", {})
        if g in charges:
            del charges[g]
            self.save()
            return True
        return False

    def get_group_charge_remaining(self, group_guid):
        """برگرداندن زمان باقی‌مانده شارژ گروه بر حسب ثانیه (۰ اگر منقضی یا شارژ نشده)"""
        g = _norm(group_guid)
        charges = self.data.get("group_charges", {})
        exp = float(charges.get(g, 0) or 0)
        rem = exp - time.time()
        return max(0, rem)

    def is_group_charged(self, group_guid):
        """بررسی فعال بودن شارژ گروه"""
        return self.get_group_charge_remaining(group_guid) > 0
