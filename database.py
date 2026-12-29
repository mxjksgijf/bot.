import json
import os

DB_FILE = "bot_data.json"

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
    "game_scores": {}
}


def _norm(guid):
    return str(guid).strip().lower() if guid else ""


class Database:
    def __init__(self, path=DB_FILE):
        self.path = path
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
