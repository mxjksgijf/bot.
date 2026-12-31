from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
import yt_dlp

os.makedirs("downloads", exist_ok=True)
print("[AudioEngine] Loaded v_fast_45s (hard-timeout mode)", flush=True)

DEFAULT_AUDIO_BITRATE = os.getenv("AUDIO_BITRATE", "320k").strip() or "320k"


def get_audio_duration(file_path):
    """استخراج دقیق مدت‌زمان فایل صوتی با ffprobe برای نمایش دقیق نوار پیشرفت و فریم پلیر."""
    if not file_path or not os.path.exists(file_path):
        return 0
    try:
        cmd = [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=10)
        val = out.decode("utf-8", errors="ignore").strip()
        return max(0, int(round(float(val)))) if val else 0
    except Exception:
        return 0

def cleanup_downloads(folder="downloads", max_files=5, max_age_seconds=3600, keep_paths=None):
    """پاک‌سازی سریع و سبک فایل‌های قدیمی پوشه downloads با os.scandir."""
    if not os.path.isdir(folder):
        return 0
    keep = {os.path.abspath(p) for p in (keep_paths or []) if p}
    now = time.time()
    files = []
    removed = 0

    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not entry.is_file():
                    continue
                abs_path = os.path.abspath(entry.path)
                if abs_path in keep:
                    continue
                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    continue
                if max_age_seconds and (now - mtime) > max_age_seconds:
                    try:
                        os.remove(abs_path)
                        removed += 1
                    except OSError:
                        pass
                else:
                    files.append((mtime, abs_path))
    except OSError:
        return removed

    if max_files is not None and len(files) > max_files:
        files.sort(key=lambda x: x[0])
        for _, path in files[: len(files) - max_files]:
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass

    if removed:
        print(f"[Cleanup] Removed {removed} old file(s) from {folder}/", flush=True)
    return removed

COOKIES_FILE = "cookies.txt"


def _ensure_cookies_file():
    """ساخت فایل cookies.txt از روی متغیر محیطی Railway (COOKIES_TXT)"""
    env_cookies = (
        os.getenv("COOKIES_TXT")
        or os.getenv("YOUTUBE_COOKIES")
        or os.getenv("COOKIES")
        or ""
    ).strip()
    if env_cookies and not (os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0):
        with open(COOKIES_FILE, "w", encoding="utf-8") as f:
            f.write(env_cookies + "\n")


def _get_configured_proxy():
    """دریافت آدرس پروکسی خارجی از YT_PROXY یا WARP_PROXY (نادیده‌گرفتن خودکار wireproxy خراب لوکال ریلوِی)."""
    proxy = (os.getenv("YT_PROXY") or os.getenv("WARP_PROXY") or "").strip()
    if not proxy:
        return ""
    allow_local = os.getenv("ALLOW_LOCAL_WARP", "").strip().lower() in ("1", "true", "yes")
    if not allow_local and any(h in proxy for h in ("127.0.0.1:40000", "127.0.0.1:40001", "localhost:40000", "localhost:40001")):
        return ""
    return proxy


def _base_ydl_opts(use_cookies=True, player_clients=None, use_proxy=True):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "source_address": "0.0.0.0",
        "geo_bypass": True,
        "retries": 1,
        "fragment_retries": 1,
        "file_access_retries": 1,
        "socket_timeout": 8,
        "concurrent_fragment_downloads": 4,
        "http_chunk_size": 10485760,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/133.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    extractor_args = {}
    if player_clients:
        extractor_args["youtube"] = {
            "player_client": player_clients,
            "skip": ["translated_subs"],
        }

    pot_url = os.getenv("POT_SERVER_URL", "").strip()
    if pot_url:
        extractor_args["youtubepot-bgutilhttp"] = {
            "base_url": [pot_url]
        }

    if extractor_args:
        opts["extractor_args"] = extractor_args

    if use_proxy:
        proxy_url = _get_configured_proxy()
        if proxy_url:
            opts["proxy"] = proxy_url

    if use_cookies:
        _ensure_cookies_file()
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            opts["cookiefile"] = COOKIES_FILE
    return opts

def convert_video_to_mp3(video_path, mp3_path=None, bitrate=None):
    """تبدیل فوق‌سریع و باکیفیت برای ویس‌چت (۳۲۰kbps، ۴۸ کیلوهرتز استریو، ۵ تا ۷ برابر سریع‌تر روی Railway)"""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)

    cmd = [
        "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0",
        "-i", video_path,
        "-vn",
        "-af", "aresample=48000:async=1:first_pts=0,highpass=f=25,alimiter=limit=0.95:attack=5:release=50",
        "-codec:a", "libmp3lame",
        "-b:a", br,
        "-compression_level", "7",
        "-ar", "48000",
        "-ac", "2",
        "-write_xing", "0",
        "-id3v2_version", "0",
        mp3_path,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=35)
    return mp3_path



def search_deezer_music(query, max_results=5):
    """جست‌وجوی آهنگ با Deezer API (رایگان و بدون نیاز به API Key)."""
    results = []
    try:
        url = (
            f"https://api.deezer.com/search?"
            f"q={urllib.parse.quote(query)}&limit={max_results}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))

        items = data.get("data") or []
        for item in items[:max_results]:
            title = (item.get("title") or "").strip()
            artist = ((item.get("artist") or {}).get("name") or "").strip()
            full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
            link = item.get("link") or item.get("preview") or ""
            duration = int(item.get("duration") or 0)
            if link:
                results.append({
                    "id": len(results) + 1,
                    "title": full_title,
                    "url": link,
                    "duration": duration,
                    "source": "Deezer",
                    "preview": item.get("preview") or "",
                })
    except Exception as e:
        print(f"Deezer Search Error: {e}", flush=True)
    return results


def search_itunes_music(query, max_results=5):
    """جست‌وجوی آهنگ با iTunes Search API (رایگان و بدون نیاز به API Key)."""
    results = []
    try:
        url = (
            f"https://itunes.apple.com/search?"
            f"term={urllib.parse.quote(query)}&entity=song&limit={max_results}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))

        items = data.get("results") or []
        for item in items[:max_results]:
            title = (item.get("trackName") or "").strip()
            artist = (item.get("artistName") or "").strip()
            full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
            link = item.get("trackViewUrl") or item.get("previewUrl") or ""
            duration = int((item.get("trackTimeMillis") or 0) / 1000)
            if link:
                results.append({
                    "id": len(results) + 1,
                    "title": full_title,
                    "url": link,
                    "duration": duration,
                    "source": "iTunes",
                    "preview": item.get("previewUrl") or "",
                })
    except Exception as e:
        print(f"iTunes Search Error: {e}", flush=True)
    return results



def search_musicbrainz_music(query, max_results=5):
    """جست‌وجوی آهنگ با MusicBrainz API (رایگان، متن‌باز و بدون نیاز به API Key)."""
    results = []
    try:
        url = (
            f"https://musicbrainz.org/ws/2/recording/?"
            f"query={urllib.parse.quote(query)}&limit={max_results}&fmt=json"
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "RubikaMusicBot/1.0 (https://github.com/example/musicbot)"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))

        items = data.get("recordings") or []
        for item in items[:max_results]:
            title = (item.get("title") or "").strip()
            artist_credits = item.get("artist-credit") or []
            artist = ""
            if artist_credits and isinstance(artist_credits[0], dict):
                artist = (artist_credits[0].get("name") or "").strip()
            full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
            mbid = item.get("id") or ""
            link = f"https://musicbrainz.org/recording/{mbid}" if mbid else ""
            duration = int((item.get("length") or 0) / 1000)
            if full_title:
                results.append({
                    "id": len(results) + 1,
                    "title": full_title,
                    "url": link,
                    "duration": duration,
                    "source": "MusicBrainz",
                    "preview": "",
                })
    except Exception as e:
        print(f"MusicBrainz Search Error: {e}", flush=True)
    return results


PIPED_INSTANCES = [
    "https://api.piped.private.coffee",
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
]

INVIDIOUS_INSTANCES = [
    "https://inv.nadeko.net",
    "https://yewtu.be",
    "https://invidious.nerdvpn.de",
]


def _extract_yt_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", str(url or ""))
    return m.group(1) if m else None


_YT_SEARCH_CACHE = {}  # {(norm_query, max_results): (expires_at, results)}
_YT_SEARCH_CACHE_TTL = 600
_RE_YT_INITIAL_DATA = re.compile(r"var ytInitialData = (\{.*?\});</script>", re.S)
_RE_YT_VID_FALLBACK = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')


def _read_http_text(resp):
    """خواندن سریع پاسخ HTTP با پشتیبانی از فشرده‌سازی gzip (کاهش ~۸۰٪ حجم صفحه یوتیوب)."""
    raw = resp.read()
    enc = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in enc or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    return raw.decode("utf-8", errors="ignore")


def _search_youtube_html(query, max_results=5):
    """جست‌وجوی فوق‌سریع HTML مستقیم یوتیوب با gzip + فیلتر ویدیو + کوکی CONSENT (اولویت ۱)."""
    results = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/133.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
        "Accept-Encoding": "gzip",
        "Cookie": "CONSENT=YES+cb.20240101-01-p0.en+FX+111; SOCS=CAI",
    }
    # sp=EgIQAQ%3D%3D => فیلتر فقط ویدیو در یوتیوب برای پاسخ سریع‌تر و حذف کانال/پلی‌لیست اضافی
    url = (
        "https://www.youtube.com/results?search_query="
        + urllib.parse.quote(query)
        + "&sp=EgIQAQ%3D%3D"
    )
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=6) as resp:
        page_html = _read_http_text(resp)

    m = _RE_YT_INITIAL_DATA.search(page_html)
    if m:
        try:
            data = json.loads(m.group(1))
            contents = (
                data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [])
            )
            seen = set()
            for section in contents:
                items = section.get("itemSectionRenderer", {}).get("contents", [])
                for item in items:
                    vr = item.get("videoRenderer")
                    if not vr:
                        continue
                    vid = vr.get("videoId")
                    if not vid or vid in seen:
                        continue
                    seen.add(vid)
                    runs = (vr.get("title") or {}).get("runs") or []
                    title = "".join(r.get("text", "") for r in runs).strip() or query
                    dur_text = ((vr.get("lengthText") or {}).get("simpleText") or "").strip()
                    duration = 0
                    if dur_text:
                        parts = [int(p) for p in dur_text.split(":") if p.isdigit()]
                        for p in parts:
                            duration = duration * 60 + p
                    results.append({
                        "id": len(results) + 1,
                        "title": title,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "duration": duration,
                        "source": "YouTube",
                        "preview": "",
                    })
                    if len(results) >= max_results:
                        return results
        except Exception as parse_err:
            print(f"[YT HTML Search] JSON parse fallback: {parse_err}", flush=True)

    seen = set()
    for vid in _RE_YT_VID_FALLBACK.findall(page_html):
        if vid in seen:
            continue
        seen.add(vid)
        results.append({
            "id": len(results) + 1,
            "title": query,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration": 0,
            "source": "YouTube",
            "preview": "",
        })
        if len(results) >= max_results:
            break
    return results


def _search_youtube_ytdlp_flat(query, max_results=5):
    """جست‌وجوی سریع و سبک در یوتیوب با yt-dlp (بدون دانلود و بدون نیاز به کوکی)."""
    opts = _base_ydl_opts(use_cookies=False, player_clients=["android_vr", "ios", "web"], use_proxy=False)
    opts.update({
        "extract_flat": "in_playlist",
        "skip_download": True,
        "socket_timeout": 8,
        "retries": 1,
    })
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{int(max_results)}:{query}", download=False)
    entries = (info or {}).get("entries") or []
    results = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        vid = entry.get("id") or _extract_yt_id(entry.get("url") or "")
        if not vid or len(str(vid)) != 11:
            continue
        title = (entry.get("title") or query).strip()
        duration = int(entry.get("duration") or 0)
        results.append({
            "id": len(results) + 1,
            "title": title,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration": duration,
            "source": "YouTube",
            "preview": "",
        })
        if len(results) >= max_results:
            break
    return results


def _search_youtube_piped_invidious(query, max_results=5):
    """جست‌وجوی یوتیوب از طریق سرورهای واسط Piped/Invidious برای دور زدن محدودیت IP ریلوِی."""
    q_enc = urllib.parse.quote(query, safe="")
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Accept-Encoding": "gzip"}

    for base in PIPED_INSTANCES:
        try:
            url = f"{base}/search?q={q_enc}&filter=all"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(_read_http_text(resp))
            items = data.get("items") if isinstance(data, dict) else []
            results = []
            for item in items or []:
                if not isinstance(item, dict) or item.get("type") not in (None, "stream"):
                    continue
                vid = _extract_yt_id(item.get("url") or "")
                if not vid:
                    continue
                results.append({
                    "id": len(results) + 1,
                    "title": (item.get("title") or query).strip(),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": max(0, int(item.get("duration") or 0)),
                    "source": "YouTube",
                    "preview": "",
                })
                if len(results) >= max_results:
                    return results
            if results:
                return results
        except Exception as e:
            print(f"[YT Piped Search] {base} failed: {e}", flush=True)

    for base in INVIDIOUS_INSTANCES:
        try:
            url = f"{base}/api/v1/search?q={q_enc}&type=video"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                items = json.loads(_read_http_text(resp))
            if not isinstance(items, list):
                continue
            results = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                vid = item.get("videoId")
                if not vid or len(str(vid)) != 11:
                    continue
                results.append({
                    "id": len(results) + 1,
                    "title": (item.get("title") or query).strip(),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "duration": max(0, int(item.get("lengthSeconds") or 0)),
                    "source": "YouTube",
                    "preview": "",
                })
                if len(results) >= max_results:
                    return results
            if results:
                return results
        except Exception as e:
            print(f"[YT Invidious Search] {base} failed: {e}", flush=True)

    return []


def search_youtube_music(query, max_results=5):
    """جست‌وجوی بهینه‌شده یوتیوب با کش ۱۰ دقیقه‌ای و اولویت ۱ روی HTML فشرده (gzip)."""
    target = (query or "").strip()
    if not target:
        return []

    cache_key = (target.lower(), int(max_results))
    now = time.time()
    cached = _YT_SEARCH_CACHE.get(cache_key)
    if cached and cached[0] > now:
        print(f"[YouTube Search CACHE HIT] {len(cached[1])} results for '{target}'", flush=True)
        return [dict(item) for item in cached[1]]

    t0 = time.monotonic()
    for label, fn in (
        ("HTML", _search_youtube_html),
        ("yt-dlp flat", _search_youtube_ytdlp_flat),
        ("Piped/Invidious", _search_youtube_piped_invidious),
    ):
        try:
            res = fn(target, max_results=max_results)
            if res:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                print(f"[YouTube Search OK via {label}] {len(res)} results ({elapsed_ms}ms)", flush=True)
                if len(_YT_SEARCH_CACHE) >= 128:
                    _YT_SEARCH_CACHE.clear()
                _YT_SEARCH_CACHE[cache_key] = (now + _YT_SEARCH_CACHE_TTL, [dict(x) for x in res])
                return res
        except Exception as e:
            print(f"[YouTube Search] {label} failed: {e}", flush=True)

    try:
        from pytubefix import Search
        s = Search(target)
        results = []
        for v in (s.results or [])[:max_results]:
            watch_url = getattr(v, "watch_url", "") or ""
            if not watch_url:
                continue
            results.append({
                "id": len(results) + 1,
                "title": (getattr(v, "title", None) or target).strip(),
                "url": watch_url,
                "duration": int(getattr(v, "length", 0) or 0),
                "source": "YouTube",
                "preview": "",
            })
        if results:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            print(f"[YouTube Search OK via pytubefix] {len(results)} results ({elapsed_ms}ms)", flush=True)
            _YT_SEARCH_CACHE[cache_key] = (now + _YT_SEARCH_CACHE_TTL, [dict(x) for x in results])
            return results
    except Exception as e:
        print(f"[YouTube Search] pytubefix failed: {e}", flush=True)

    return []

def google_search_music(query, max_results=5):
    """دستور سرچ:
    1) جست‌وجو در یوتیوب (منبع اصلی سرچ)
    2) Fallback به GFw Music Search API
    3) Fallback به Deezer API
    4) Fallback به iTunes Search API
    5) Fallback به MusicBrainz API
    """
    yt_results = search_youtube_music(query, max_results=max_results)
    if yt_results:
        print(f"Search OK via YouTube: {len(yt_results)} results", flush=True)
        return yt_results

    if _get_gfw_music_search_key():
        try:
            results = search_gfw_music(query, max_results=max_results)
            if results:
                print(f"Search OK via GFw Music Search: {len(results)} results", flush=True)
                return results
        except Exception as e:
            print(f"GFw Music Search Error: {e}", flush=True)

    results = search_deezer_music(query, max_results=max_results)
    if results:
        print(f"Search OK via Deezer: {len(results)} results", flush=True)
        return results

    results = search_itunes_music(query, max_results=max_results)
    if results:
        print(f"Search OK via iTunes: {len(results)} results", flush=True)
        return results

    results = search_musicbrainz_music(query, max_results=max_results)
    if results:
        print(f"Search OK via MusicBrainz: {len(results)} results", flush=True)
        return results

    print("Deezer, iTunes & MusicBrainz returned no results.", flush=True)
    return []




# ---------------- GFw API (Spotify & YouTube) ----------------
GFW_SPOTIFY_BASE = os.getenv("GFW_SPOTIFY_BASE", "https://api.gfwdev.ir/v1/spotify").strip().rstrip("/")
GFW_YT_BASE = os.getenv("GFW_YT_BASE", "https://api.gfwdev.ir").strip().rstrip("/")


def _get_gfw_spotify_key():
    return (
        os.getenv("GFW_SPOTIFY_API_KEY")
        or os.getenv("GFW_API_KEY")
        or ""
    ).strip()


def _get_gfw_yt_key():
    return (
        os.getenv("GFW_YT_API_KEY")
        or os.getenv("GFW_API_KEY")
        or ""
    ).strip()


def _mask_secret_url(url):
    """مخفی‌کردن کلید API داخل آدرس قبل از چاپ در لاگ."""
    return re.sub(r"((?:api_key|apikey|key)=)[^&\s]+", r"\1***", str(url), flags=re.I)


def _http_get_json(url, headers=None, timeout=15, retries=3):
    req_headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
        "Connection": "close",
    }
    if headers:
        req_headers.update(headers)
    safe_url = _mask_secret_url(url)
    last_err = None
    for attempt in range(1, max(1, retries) + 1):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", resp.getcode())
                raw = resp.read().decode("utf-8", errors="ignore")
                print(f"[HTTP {status}] {safe_url}\n[RAW RESPONSE] {raw[:500]}", flush=True)
                if not raw.strip():
                    raise RuntimeError(f"Empty response body (HTTP {status}) from {safe_url}")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            print(f"[HTTP ERROR {e.code}] {safe_url}\n[RAW ERROR] {err_body[:500]}", flush=True)
            raise RuntimeError(f"HTTP {e.code}: {err_body[:200] or e.reason}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            print(f"[HTTP RETRY {attempt}/{retries}] {safe_url}: {e}", flush=True)
            if attempt < retries:
                time.sleep(1.5)
    raise last_err or RuntimeError(f"Request failed for {safe_url}")


def _download_binary(url, dest_path, headers=None, timeout=20, retries=2, max_total_seconds=45):
    req_headers = {
        "User-Agent": "Mozilla/5.0",
        "Connection": "close",
    }
    if headers:
        req_headers.update(headers)
    safe_url = _mask_secret_url(url)
    last_err = None
    for attempt in range(1, max(1, retries) + 1):
        req = urllib.request.Request(url, headers=req_headers)
        started_at = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as out_f:
                while True:
                    if max_total_seconds and (time.monotonic() - started_at) > max_total_seconds:
                        raise TimeoutError(f"Download exceeded {max_total_seconds}s deadline")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
            if os.path.exists(dest_path) and os.path.getsize(dest_path) > 1024:
                return True
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            print(f"[DOWNLOAD RETRY {attempt}/{retries}] {safe_url}: {e}", flush=True)
            if attempt < retries:
                time.sleep(1.0)
    if last_err:
        raise last_err
    return False


def _extract_media_url(obj):
    """استخراج خودکار لینک دانلود صوتی از ساختارهای رایج JSON."""
    if isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return obj
    if isinstance(obj, dict):
        for k in ("download_url", "audio_url", "mp3_url", "stream_url", "url", "link", "file", "download"):
            val = obj.get(k)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
        for k in ("data", "result", "track", "audio", "item"):
            val = obj.get(k)
            if isinstance(val, (dict, list)):
                found = _extract_media_url(val)
                if found:
                    return found
    if isinstance(obj, list):
        for item in obj:
            found = _extract_media_url(item)
            if found:
                return found
    return None



GFW_MUSIC_SEARCH_BASE = os.getenv("GFW_MUSIC_SEARCH_BASE", "https://api.gfwdev.ir/music/search").strip().rstrip("/")


def _get_gfw_music_search_key():
    return (
        os.getenv("GFW_MUSIC_SEARCH_API_KEY")
        or os.getenv("GFW_API_KEY")
        or ""
    ).strip()


def search_gfw_music(query, max_results=5):
    """جست‌وجوی آهنگ با وب‌سرویس GFw Music Search API."""
    api_key = _get_gfw_music_search_key()
    if not api_key:
        raise RuntimeError("متغیر محیطی GFW_MUSIC_SEARCH_API_KEY در Railway تنظیم نشده است.")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-API-Key": api_key,
    }
    q_enc = urllib.parse.quote(query, safe="")
    k_enc = urllib.parse.quote(api_key, safe="")
    endpoints = [
        f"{GFW_MUSIC_SEARCH_BASE}?q={q_enc}&apikey={k_enc}",
    ]

    last_err = None
    for ep in endpoints:
        try:
            print(f"[GFw Music Search] Trying {_mask_secret_url(ep)}...", flush=True)
            data = _http_get_json(ep, headers=headers, timeout=7, retries=1)
            items = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                if isinstance(data.get("track"), dict):
                    items = [data["track"]]
                else:
                    for k in ("results", "data", "items", "tracks", "songs", "result"):
                        v = data.get(k)
                        if isinstance(v, list):
                            items = v
                            break
                        elif isinstance(v, dict):
                            if isinstance(v.get("track"), dict):
                                items = [v["track"]]
                                break
                            for kk in ("results", "items", "tracks", "songs"):
                                if isinstance(v.get(kk), list):
                                    items = v[kk]
                                    break
                            if items:
                                break

            results = []
            for item in items[:max_results]:
                if not isinstance(item, dict):
                    continue
                title = (item.get("title") or item.get("name") or item.get("track") or "").strip()
                artist = (item.get("artist") or item.get("singer") or "").strip()
                if isinstance(artist, dict):
                    artist = (artist.get("name") or "").strip()
                full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
                link = (
                    item.get("url")
                    or item.get("download_url")
                    or item.get("audio_url")
                    or item.get("mp3_url")
                    or item.get("link")
                    or ""
                )
                duration = int(item.get("duration") or 0)
                if full_title and link:
                    results.append({
                        "id": len(results) + 1,
                        "title": full_title,
                        "url": link,
                        "duration": duration,
                        "source": "GFw Search",
                        "preview": link if str(link).lower().endswith(".mp3") else "",
                    })
            if results:
                print(f"[GFw Music Search] OK: {len(results)} results", flush=True)
                return results
        except Exception as e:
            last_err = e
            print(f"[GFw Music Search] Failed on {_mask_secret_url(ep)}: {e}", flush=True)

    if last_err:
        raise last_err
    return []


def _extract_spotify_track_url(text):
    """استخراج اولین لینک استاندارد open.spotify.com/track/... از متن یا HTML."""
    if not text:
        return None
    m = re.search(r"https?://open\.spotify\.com/track/([A-Za-z0-9]{15,30})", text)
    if m:
        return f"https://open.spotify.com/track/{m.group(1)}"
    m_enc = re.search(r"open\.spotify\.com%2Ftrack%2F([A-Za-z0-9]{15,30})", text, re.I)
    if m_enc:
        return f"https://open.spotify.com/track/{m_enc.group(1)}"
    m_rel = re.search(r"""/track/([A-Za-z0-9]{20,24})(?:[?&#"'\s/]|$)""", text)
    if m_rel:
        return f"https://open.spotify.com/track/{m_rel.group(1)}"
    return None


def _find_spotify_track_url(query):
    """یافتن لینک open.spotify.com/track از روی اسم آهنگ بدون Odesli و Yahoo."""
    query = (query or "").strip()
    if not query:
        return None

    search_queries = [query]
    for search_fn, label in ((search_deezer_music, "Deezer"), (search_itunes_music, "iTunes")):
        try:
            items = search_fn(query, max_results=2)
            for item in items:
                item_title = (item.get("title") or "").strip()
                if item_title and item_title not in search_queries:
                    search_queries.append(item_title)
        except Exception as e:
            print(f"[GFw Spotify] {label} title lookup error: {e}", flush=True)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
    }
    for q in search_queries[:3]:
        q_enc = urllib.parse.quote(f"site:open.spotify.com/track {q}")
        search_engines = [
            ("Bing", f"https://www.bing.com/search?q={q_enc}"),
            ("DDG Lite", f"https://lite.duckduckgo.com/lite/?q={q_enc}"),
            ("DDG HTML", f"https://html.duckduckgo.com/html/?q={q_enc}"),
        ]
        for eng_name, url in search_engines:
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=12) as resp:
                    html = resp.read().decode("utf-8", errors="ignore")
                found = _extract_spotify_track_url(html)
                if found:
                    print(f"[GFw Spotify] Found via {eng_name} ({q}): {found}", flush=True)
                    return found
            except Exception as e:
                print(f"[GFw Spotify] {eng_name} search error: {e}", flush=True)

    if _get_gfw_music_search_key():
        try:
            gfw_items = search_gfw_music(query, max_results=5)
            for item in gfw_items:
                found = _extract_spotify_track_url(item.get("url") or "")
                if found:
                    print(f"[GFw Spotify] Found via GFw Music Search: {found}", flush=True)
                    return found
        except Exception as e:
            print(f"[GFw Spotify] GFw Music Search lookup error: {e}", flush=True)

    for q in search_queries[:2]:
        try:
            search_url = "https://open.spotify.com/search/" + urllib.parse.quote(q)
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            found = _extract_spotify_track_url(html)
            if found:
                print(f"[GFw Spotify] Found via open.spotify.com ({q}): {found}", flush=True)
                return found
        except Exception as e:
            print(f"[GFw Spotify] open.spotify.com search error: {e}", flush=True)

    return None


def download_via_gfw_spotify(query_or_url, out_path=None):
    """دانلود MP3 از وب‌سرویس رسمی GFw Spotify API با پارامتر api_key و آدرس /v1/spotify/download."""
    api_key = _get_gfw_spotify_key()
    if not api_key:
        raise RuntimeError("متغیر محیطی GFW_SPOTIFY_API_KEY در Railway تنظیم نشده است.")

    is_url = query_or_url.startswith(("http://", "https://"))
    spotify_url = query_or_url if is_url else _find_spotify_track_url(query_or_url)
    if not spotify_url:
        raise RuntimeError(f"لینک اسپاتیفای برای «{query_or_url}» پیدا نشد.")

    u_enc = urllib.parse.quote(spotify_url, safe="")
    k_enc = urllib.parse.quote(api_key, safe="")
    dl_endpoint = f"{GFW_SPOTIFY_BASE}/download?url={u_enc}&api_key={k_enc}"
    info_endpoint = f"{GFW_SPOTIFY_BASE}/info?url={u_enc}&api_key={k_enc}"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }

    print(f"[GFw Spotify] Calling {dl_endpoint}", flush=True)
    data = _http_get_json(dl_endpoint, headers=headers, timeout=45)
    dl_url = _extract_media_url(data)
    if not dl_url:
        raise RuntimeError(f"GFw Spotify پاسخ بدون لینک دانلود داد: {str(data)[:220]}")

    title = query_or_url
    duration = 0
    if isinstance(data, dict):
        d_obj = data.get("data") if isinstance(data.get("data"), dict) else data
        title = d_obj.get("title") or d_obj.get("name") or title
        duration = int(d_obj.get("duration") or 0)

    if title == query_or_url:
        try:
            info_data = _http_get_json(info_endpoint, headers=headers, timeout=15)
            if isinstance(info_data, dict):
                i_obj = info_data.get("data") if isinstance(info_data.get("data"), dict) else info_data
                title = i_obj.get("title") or i_obj.get("name") or title
                duration = duration or int(i_obj.get("duration") or 0)
        except Exception as info_err:
            print(f"[GFw Spotify] Info endpoint optional error: {info_err}", flush=True)

    dest_mp3 = out_path or os.path.join("downloads", f"gfw_sp_{abs(hash(spotify_url)) % 1000000}.mp3")
    if _download_binary(dl_url, dest_mp3, headers=headers, timeout=90):
        print(f"[GFw Spotify] Download OK: {dest_mp3}", flush=True)
        return {
            "title": str(title),
            "file": dest_mp3,
            "url": spotify_url,
            "duration": duration,
        }

    raise RuntimeError("دانلود فایل MP3 از لینک دریافتی GFw Spotify ناموفق بود.")


def _extract_gfw_yt_audio(data):
    """استخراج بهترین لینک صوتی از ساختار واقعی GFw YouTube API (data -> downloads -> audio)."""
    if not isinstance(data, dict):
        return None, None, 0

    d_obj = data.get("data") if isinstance(data.get("data"), dict) else data
    downloads = d_obj.get("downloads") or {}
    audio_list = downloads.get("audio") or []

    def _bitrate_num(item):
        q = str(item.get("quality") or "")
        m = re.search(r"(\d+)", q)
        return int(m.group(1)) if m else 0

    # اولویت ۱: m4a با بالاترین کیفیت (مثل 129kbps)
    m4a_items = [x for x in audio_list if isinstance(x, dict) and x.get("format") == "m4a" and x.get("url")]
    if m4a_items:
        best = max(m4a_items, key=_bitrate_num)
        return best["url"], d_obj.get("title"), int(d_obj.get("duration") or 0)

    # اولویت ۲: هر فرمت صوتی دیگری با بالاترین کیفیت
    valid_items = [x for x in audio_list if isinstance(x, dict) and x.get("url")]
    if valid_items:
        best = max(valid_items, key=_bitrate_num)
        return best["url"], d_obj.get("title"), int(d_obj.get("duration") or 0)

    # اولویت ۳: اگر audio خالی بود، از لینک video (کم‌حجم‌ترین ویدیو) استفاده کن
    video_list = downloads.get("video") or []
    valid_videos = [x for x in video_list if isinstance(x, dict) and x.get("url")]
    if valid_videos:
        best_vid = min(valid_videos, key=lambda x: int(x.get("size") or 999999999))
        return best_vid["url"], d_obj.get("title"), int(d_obj.get("duration") or 0)

    return _extract_media_url(data), d_obj.get("title"), int(d_obj.get("duration") or 0)


def download_via_gfw_youtube(youtube_url, out_path=None):
    """دانلود صوتی از یوتیوب با آدرس رسمی GFw YouTube API: GET /youtube?url={YT_URL}&api_key={KEY}"""
    api_key = _get_gfw_yt_key()
    if not api_key:
        raise RuntimeError("متغیر محیطی GFW_YT_API_KEY در Railway تنظیم نشده است.")

    u_enc = urllib.parse.quote(youtube_url, safe="")
    k_enc = urllib.parse.quote(api_key, safe="")
    base_https = GFW_YT_BASE.replace("http://", "https://", 1) if GFW_YT_BASE.startswith("http://") else GFW_YT_BASE
    ep = f"{base_https}/youtube?url={u_enc}&api_key={k_enc}&quality=audio"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
        "X-API-Key": api_key,
    }

    print(f"[GFw YouTube] Calling {base_https}/youtube?url={youtube_url}&api_key=***", flush=True)
    data = _http_get_json(ep, headers=headers, timeout=10, retries=1)
    dl_url, api_title, api_dur = _extract_gfw_yt_audio(data)
    if not dl_url:
        raise RuntimeError(f"GFw YouTube پاسخ بدون لینک صوتی داد: {str(data)[:220]}")

    vid_id_match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", youtube_url)
    vid_id = vid_id_match.group(1) if vid_id_match else f"gfw_yt_{abs(hash(youtube_url)) % 1000000}"
    title = api_title or vid_id
    duration = api_dur or 0

    raw_audio = os.path.join("downloads", f"{vid_id}_gfw.m4a")
    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

    dl_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.youtube.com/",
        "Origin": "https://www.youtube.com",
    }
    if "api.gfwdev.ir" in dl_url.lower():
        dl_headers["X-API-Key"] = api_key

    # لینک‌های googlevideo برگشتی از GFw معمولاً به IP سرور GFw قفل هستند و روی ریلوِی تایم‌اوت می‌دهند؛
    # با تایم‌اوت سریع (۱۰ ثانیه و ۱ تلاش) از گیرکردن ۵ دقیقه‌ای جلوگیری می‌کنیم.
    is_gv = "googlevideo.com" in dl_url.lower()
    if is_gv and "&ip=" in dl_url.lower():
        raise RuntimeError("لینک googlevideo برگشتی GFw به IP سرور GFw قفل است و روی Railway دانلود نمی‌شود.")
    dl_timeout = 6 if is_gv else 12
    dl_retries = 1
    dl_max_sec = 12 if is_gv else 20
    if _download_binary(dl_url, raw_audio, headers=dl_headers, timeout=dl_timeout, retries=dl_retries, max_total_seconds=dl_max_sec):
        mp3_path = convert_video_to_mp3(raw_audio, dest_mp3)
        if os.path.exists(raw_audio) and os.path.abspath(raw_audio) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_audio)
            except OSError:
                pass
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
        print(f"[GFw YouTube OK] {title} -> {mp3_path}", flush=True)
        return {
            "title": str(title),
            "file": mp3_path,
            "url": youtube_url,
            "duration": duration,
        }

    raise RuntimeError("دانلود فایل صوتی از لینک دریافتی GFw YouTube ناموفق بود.")

def download_via_cobalt(youtube_url, out_path=None):
    """دانلود صوتی از یوتیوب فقط از طریق سرور اختصاصی Cobalt روی Railway."""
    base = os.getenv("COBALT_API_URL", "").strip().rstrip("/")
    if not base:
        raise RuntimeError("متغیر محیطی COBALT_API_URL در Railway تنظیم نشده است.")

    api_url = base if base.endswith("/") else f"{base}/"
    payload = json.dumps({
        "url": youtube_url,
        "downloadMode": "audio",
        "audioFormat": "best",
        "audioBitrate": "128",
    }).encode("utf-8")

    try:
        print(f"[Cobalt] Trying {api_url} for {youtube_url}...", flush=True)
        req = urllib.request.Request(
            api_url,
            data=payload,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))

        status = data.get("status")
        dl_url = data.get("url")
        if status in ("tunnel", "redirect") and dl_url:
            vid_id_match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", youtube_url)
            vid_id = vid_id_match.group(1) if vid_id_match else "cobalt_music"
            dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

            dl_req = urllib.request.Request(
                dl_url,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Accept": "*/*",
                },
            )
            with urllib.request.urlopen(dl_req, timeout=60) as dl_resp:
                content_type = dl_resp.headers.get("Content-Type", "")
                raw_bytes = dl_resp.read()

            with open(dest_mp3, "wb") as out_f:
                out_f.write(raw_bytes)

            size = len(raw_bytes)
            print(f"[Cobalt] Tunnel fetched: {size} bytes | Content-Type: {content_type}", flush=True)
            if size > 1024:
                title = data.get("filename") or vid_id
                print(f"[Cobalt] Download OK: {dest_mp3} ({size} bytes)", flush=True)
                return {
                    "title": title,
                    "file": dest_mp3,
                    "url": youtube_url,
                    "duration": 0,
                }
            raise RuntimeError(
                f"Cobalt فایل خیلی کوچک/خالی داد ({size} bytes, type={content_type}): {raw_bytes[:200]!r}"
            )
        raise RuntimeError(f"Cobalt status={status}: {data}")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="ignore")
        except Exception:
            pass
        print(f"[Cobalt] HTTP ERROR {e.code} on {base} | BODY: {err_body}", flush=True)
        raise RuntimeError(f"Cobalt HTTP {e.code}: {err_body}")
    except Exception as e:
        print(f"[Cobalt] Failed on {base}: {e}", flush=True)
        raise

def download_via_pytubefix(query_or_url, out_path=None):
    """دانلود سریع صوتی از یوتیوب با pytubefix + تایم‌اوت قطعی روی دانلود (حداکثر ۱۸ ثانیه)."""
    from pytubefix import YouTube, Search

    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک یوتیوب خالی است.")

    if target.startswith(("http://", "https://")):
        watch_url = target
    else:
        s = Search(target)
        if not s.results:
            raise RuntimeError(f"نتیجه‌ای در pytubefix برای «{target}» پیدا نشد.")
        watch_url = s.results[0].watch_url

    last_err = None
    for client_name in ("ANDROID_VR", "IOS"):
        try:
            yt = YouTube(watch_url, client=client_name)
            stream = yt.streams.filter(only_audio=True).order_by("abr").desc().first()
            if not stream:
                last_err = RuntimeError(f"استریم صوتی در pytubefix ({client_name}) پیدا نشد.")
                continue

            os.makedirs("downloads", exist_ok=True)
            vid_id = getattr(yt, "video_id", None) or _extract_yt_id(watch_url) or f"ptf_{abs(hash(watch_url)) % 1000000}"
            raw_file = os.path.join("downloads", f"ptf_{vid_id}.m4a")
            dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

            stream_url = getattr(stream, "url", "") or ""
            if stream_url:
                _download_binary(
                    stream_url,
                    raw_file,
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=8,
                    retries=1,
                    max_total_seconds=18,
                )
            else:
                raw_file = stream.download(output_path="downloads", filename_prefix="ptf_")

            mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
            if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
                try:
                    os.remove(raw_file)
                except OSError:
                    pass

            cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
            print(f"[pytubefix OK] ({client_name}) {yt.title} -> {mp3_path}", flush=True)
            return {
                "title": yt.title or target,
                "file": mp3_path,
                "url": yt.watch_url,
                "duration": int(yt.length or 0) or get_audio_duration(mp3_path),
            }
        except Exception as e:
            last_err = e
            print(f"[pytubefix] ({client_name}) failed: {e}", flush=True)

    raise last_err or RuntimeError("دانلود از طریق pytubefix ناموفق بود.")

def _quick_find_youtube_url(query):
    """پیدا کردن سریع اولین لینک یوتیوب از روی نام آهنگ بدون yt-dlp."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
    }
    try:
        search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
        req = urllib.request.Request(search_url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}"
    except Exception as e:
        print(f"[Quick YT Search] error: {e}", flush=True)
    return None


def download_via_gfw_music(query_or_url, out_path=None):
    """دانلود مستقیم MP3 از وب‌سرویس GFw Music Search API (یا لینک مستقیم download_url آن)."""
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک خالی است.")

    title = target
    duration = 0
    if target.startswith(("http://", "https://")) and "api.gfwdev.ir/music/download/" in target.lower():
        dl_url = target
    else:
        results = search_gfw_music(target, max_results=1)
        if not results:
            raise RuntimeError(f"نتیجه‌ای در GFw Music Search برای «{target}» پیدا نشد.")
        first = results[0]
        dl_url = first.get("url") or ""
        title = first.get("title") or target
        duration = int(first.get("duration") or 0)
        if not dl_url:
            raise RuntimeError("لینک دانلود در پاسخ GFw Music Search یافت نشد.")

    safe_id = abs(hash(dl_url)) % 10000000
    raw_file = os.path.join("downloads", f"gfw_m_{safe_id}.mp3")
    dest_mp3 = out_path or os.path.join("downloads", f"gfw_m_{safe_id}_ready.mp3")

    print(f"[GFw Music] Downloading: {_mask_secret_url(dl_url)}", flush=True)
    if _download_binary(dl_url, raw_file, headers={"User-Agent": "Mozilla/5.0"}, timeout=10, retries=1, max_total_seconds=22):
        mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
        if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_file)
            except OSError:
                pass
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
        print(f"[GFw Music OK] {title} -> {mp3_path}", flush=True)
        return {
            "title": str(title),
            "file": mp3_path,
            "url": dl_url,
            "duration": duration or get_audio_duration(mp3_path),
        }

    raise RuntimeError("دانلود فایل MP3 از لینک GFw Music ناموفق بود.")



# ---------------- One-API YouTube v2 ----------------
ONE_API_YT_BASE = os.getenv("ONE_API_YT_BASE", "https://api-2.one-api.ir/youtube/v2").strip().rstrip("/")


def _get_one_api_token():
    return (
        os.getenv("ONE_API_TOKEN")
        or os.getenv("ONEAPI_TOKEN")
        or ""
    ).strip()


def _extract_one_api_audio_format(obj):
    """جست‌وجوی هوشمند شناسه فرمت صوتی یا لینک دانلود مستقیم در پاسخ JSON وان سرویس."""
    # ۱) اگر لینک صوتی مستقیم در پاسخ هست، اول همان را بردار
    direct = _extract_media_url(obj)
    if direct and any(ext in direct.lower() for ext in (".mp3", ".m4a", ".opus", ".webm", "audio")):
        return None, direct

    # ۲) جست‌وجوی بازگشتی لیست فرمت‌ها برای پیدا کردن بهترین فرمت audio/mp3/m4a
    candidates = []

    def _walk(node):
        if isinstance(node, dict):
            fmt_id = node.get("id") or node.get("format_id") or node.get("file_id")
            mime = str(node.get("mimeType") or node.get("mime") or node.get("type") or "").lower()
            ext = str(node.get("ext") or node.get("format") or node.get("extension") or "").lower()
            quality = str(node.get("quality") or node.get("bitrate") or node.get("abr") or "").lower()
            if fmt_id and (
                "audio" in mime
                or ext in ("m4a", "mp3", "opus", "ogg", "wav", "webm")
                or "kbps" in quality
            ):
                is_audio_only = ("audio" in mime) or ("video" not in mime and ext in ("mp3", "m4a", "opus", "ogg"))
                m_num = re.search(r"(\d+)", quality)
                abr = int(m_num.group(1)) if m_num else 0
                score = (1000 if is_audio_only else 0) + (100 if ext in ("m4a", "mp3") else 0) + abr
                candidates.append((score, str(fmt_id), node.get("url") or node.get("download_url") or ""))
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(obj)
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        _, best_id, best_url = candidates[0]
        return best_id, best_url
    return None, direct


def download_via_one_api(youtube_url, out_path=None):
    """دانلود صوتی از یوتیوب با وب‌سرویس One-API v2."""
    token = _get_one_api_token()
    if not token:
        raise RuntimeError("متغیر محیطی ONE_API_TOKEN در Railway تنظیم نشده است.")

    vid_match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", youtube_url)
    if not vid_match:
        raise RuntimeError(f"شناسه ویدیوی یوتیوب از لینک استخراج نشد: {youtube_url}")
    vid_id = vid_match.group(1)

    headers = {
        "one-api-token": token,
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
    }

    full_ep = f"{ONE_API_YT_BASE}/video/{vid_id}/full"
    print(f"[One-API] Calling {full_ep}", flush=True)
    data = _http_get_json(full_ep, headers=headers, timeout=8, retries=1)

    title = vid_id
    duration = 0
    res_obj = data.get("result") if isinstance(data, dict) and isinstance(data.get("result"), dict) else data
    if isinstance(res_obj, dict):
        title = res_obj.get("title") or res_obj.get("name") or title
        try:
            duration = int(res_obj.get("duration") or res_obj.get("lengthSeconds") or 0)
        except Exception:
            duration = 0

    fmt_id, dl_url = _extract_one_api_audio_format(data)

    # مرحله ۲: اگر لینک مستقیم نبود و شناسه فایل/فرمت داشتیم، /files/download/{id} را صدا بزن
    if not dl_url and fmt_id:
        dl_ep = f"{ONE_API_YT_BASE}/files/download/{urllib.parse.quote(str(fmt_id), safe='')}"
        print(f"[One-API] Requesting file download: {dl_ep}", flush=True)
        dl_data = _http_get_json(dl_ep, headers=headers, timeout=10, retries=1)
        dl_url = _extract_media_url(dl_data)

    if not dl_url:
        raise RuntimeError(f"One-API لینک صوتی برنگرداند: {str(data)[:220]}")

    raw_audio = os.path.join("downloads", f"{vid_id}_oneapi.m4a")
    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

    dl_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
    }
    if "one-api.ir" in dl_url.lower():
        dl_headers["one-api-token"] = token

    if _download_binary(dl_url, raw_audio, headers=dl_headers, timeout=8, retries=1, max_total_seconds=16):
        mp3_path = convert_video_to_mp3(raw_audio, dest_mp3)
        if os.path.exists(raw_audio) and os.path.abspath(raw_audio) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_audio)
            except OSError:
                pass
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
        print(f"[One-API OK] {title} -> {mp3_path}", flush=True)
        return {
            "title": str(title),
            "file": mp3_path,
            "url": youtube_url,
            "duration": duration,
        }

    raise RuntimeError("دانلود فایل صوتی از لینک One-API ناموفق بود.")


def _clean_music_query(title):
    """تمیز کردن عنوان ویدیوی یوتیوب از کلمات اضافی برای جست‌وجوی دقیق‌تر در منابع جایگزین."""
    t = (title or "").strip()
    if not t:
        return ""
    t = re.sub(
        r"[\[\(][^\]\)]*(?:official|video|audio|lyric|lyrics|mv|hd|4k|8k|visualizer|clip|live|full|version|remaster|موزیک\s*ویدیو|آهنگ\s*جدید|کیفیت)[^\]\)]*[\]\)]",
        " ",
        t,
        flags=re.I,
    )
    if "|" in t:
        first_part = t.split("|", 1)[0].strip()
        if len(first_part) >= 4:
            t = first_part
    t = re.sub(
        r"\b(?:official\s+music\s+video|official\s+video|official\s+audio|music\s+video|lyrics|lyric\s+video|hd|4k|full\s+hd)\b",
        " ",
        t,
        flags=re.I,
    )
    t = re.sub(r"\s+", " ", t).strip(" -–—|:")
    return t or (title or "").strip()


def _is_proxy_or_ssl_error(err_text):
    low = str(err_text or "").lower()
    return any(
        k in low
        for k in (
            "unexpected_eof_while_reading",
            "sslerror",
            "proxyerror",
            "unable to connect to proxy",
            "socks",
            "connection refused",
            "connection reset",
            "timed out",
        )
    )


_LAST_WORKING_YTDLP_STRATEGY = None
_YTDLP_STRATEGY_COOLDOWN = {}  # {label: unblock_timestamp}
_YT_LAYER_COOLDOWN = {}  # {layer_name: unblock_timestamp}
_LAST_WORKING_YT_LAYER = None
_POT_CHECK_CACHE = {"url": "", "ok": False, "exp": 0.0}


def _canonical_youtube_url(url):
    """پاک‌سازی لینک یوتیوب از پارامترهای اضافی (مثل si یا list) برای جلوگیری از هنگ روی پلی‌لیست."""
    vid_id = _extract_yt_id(url)
    if vid_id:
        return f"https://www.youtube.com/watch?v={vid_id}", vid_id
    return (url or "").strip(), None


def _get_healthy_pot_url():
    """بررسی سریع سلامت POT_SERVER_URL در ۲ ثانیه تا سرور خاموش/کند باعث قفل‌شدن yt-dlp نشود."""
    pot_url = os.getenv("POT_SERVER_URL", "").strip()
    if not pot_url:
        return ""
    now = time.time()
    if _POT_CHECK_CACHE["url"] == pot_url and _POT_CHECK_CACHE["exp"] > now:
        return pot_url if _POT_CHECK_CACHE["ok"] else ""
    ok = False
    try:
        req = urllib.request.Request(pot_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=2):
            ok = True
    except urllib.error.HTTPError:
        # پاسخ 404/405 یعنی سرور روشن و در دسترس است
        ok = True
    except Exception as e:
        print(f"[POT Check] POT_SERVER_URL unreachable ({e}); skipping POT for 5m", flush=True)
    _POT_CHECK_CACHE.update({"url": pot_url, "ok": ok, "exp": now + 300})
    return pot_url if ok else ""


def _run_with_hard_timeout(fn, timeout_sec):
    """اجرای یک تابع در ترد جداگانه با مهلت قطعی بدون بلوکه‌شدن روی shutdown."""
    pool = ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(fn)
    try:
        return fut.result(timeout=timeout_sec)
    except Exception:
        fut.cancel()
        raise
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _make_deadline_hook(max_seconds=16):
    started = time.monotonic()

    def _hook(d):
        if (time.monotonic() - started) > max_seconds:
            raise TimeoutError(f"Download exceeded {max_seconds}s deadline")

    return _hook


def _run_ytdlp_cli(target, out_prefix, use_cookies=False, clients=None, proxy_url="", timeout_sec=16):
    """اجرای yt-dlp در پراسس جداگانه با Kill قطعی در صورت رد شدن از timeout_sec (هرگز هنگ نمی‌کند)."""
    os.makedirs("downloads", exist_ok=True)
    out_tmpl = os.path.join("downloads", f"{out_prefix}.%(ext)s")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--no-playlist",
        "--no-warnings",
        "--no-progress",
        "--force-ipv4",
        "--geo-bypass",
        "--socket-timeout", "6",
        "--retries", "1",
        "--fragment-retries", "1",
        "--concurrent-fragments", "4",
        "--http-chunk-size", "10M",
        "--no-simulate",
        "--print", "%(title)s|||%(duration)s",
        "-f", "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/18",
        "-o", out_tmpl,
    ]

    if clients:
        c_str = ",".join(clients)
        cmd += ["--extractor-args", f"youtube:player_client={c_str};skip=translated_subs"]

    pot_url = _get_healthy_pot_url()
    if pot_url:
        cmd += ["--extractor-args", f"youtubepot-bgutilhttp:base_url={pot_url}"]

    if proxy_url:
        cmd += ["--proxy", proxy_url]

    if use_cookies:
        _ensure_cookies_file()
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            cmd += ["--cookies", COOKIES_FILE]

    cmd.append(target)

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        # پاک‌سازی فایل‌های نیمه‌کاره
        try:
            for entry in os.scandir("downloads"):
                if entry.is_file() and entry.name.startswith(out_prefix + "."):
                    try:
                        os.remove(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass
        raise TimeoutError(f"yt-dlp CLI timed out after {timeout_sec}s")

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        # خلاصه‌سازی پیام خطا به آخرین خط مهم
        lines = [ln.strip() for ln in err_msg.splitlines() if ln.strip()]
        raise RuntimeError(lines[-1][:260] if lines else f"yt-dlp error ({proc.returncode})")

    # پیدا کردن فایل دانلودشده
    raw_file = None
    try:
        for entry in os.scandir("downloads"):
            if (
                entry.is_file()
                and entry.name.startswith(out_prefix + ".")
                and not entry.name.endswith((".part", ".ytdl", ".temp", ".json"))
            ):
                if entry.stat().st_size > 1024:
                    raw_file = entry.path
                    break
    except OSError:
        pass

    if not raw_file:
        raise RuntimeError("فایل دانلودشده توسط yt-dlp پیدا نشد یا خالی است.")

    title = ""
    duration = 0
    for line in (proc.stdout or "").splitlines():
        if "|||" in line:
            t_part, d_part = line.rsplit("|||", 1)
            title = t_part.strip()
            try:
                duration = int(float(d_part.strip()))
            except Exception:
                duration = 0
            break

    return raw_file, title, duration


def download_via_ytdlp(youtube_url, out_path=None, max_seconds=18):
    """دانلود فوق‌سریع صوتی از یوتیوب با پراسس Killشونده yt-dlp (سقف زمانی قطعی زیر ۱۸ ثانیه)."""
    global _LAST_WORKING_YTDLP_STRATEGY
    target, vid_id = _canonical_youtube_url(youtube_url)
    if not target:
        raise RuntimeError("لینک یوتیوب خالی است.")

    vid_id = vid_id or f"yt_{abs(hash(target)) % 1000000}"
    os.makedirs("downloads", exist_ok=True)
    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

    if os.path.exists(dest_mp3) and os.path.getsize(dest_mp3) > 10240:
        dur = get_audio_duration(dest_mp3)
        if dur > 0:
            title = _get_youtube_title_fallback(target) or vid_id
            print(f"[YT Disk Cache HIT] {title} -> {dest_mp3}", flush=True)
            return {
                "title": str(title),
                "file": dest_mp3,
                "url": target,
                "duration": dur,
                "source": "YouTube (Cache)",
            }

    _ensure_cookies_file()
    has_cookies = os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0
    configured_proxy = _get_configured_proxy()

    all_strategies = []
    if has_cookies:
        all_strategies.append(("cookies+mweb/web", True, ["mweb", "web"]))
    all_strategies.extend([
        ("android_vr", False, ["android_vr"]),
        ("ios", False, ["ios"]),
    ])

    now = time.time()
    strategies = [s for s in all_strategies if _YTDLP_STRATEGY_COOLDOWN.get(s[0], 0) <= now]
    if not strategies:
        strategies = all_strategies

    if _LAST_WORKING_YTDLP_STRATEGY:
        strategies.sort(key=lambda s: 0 if s[0] == _LAST_WORKING_YTDLP_STRATEGY else 1)

    use_proxy = bool(configured_proxy)
    last_err = None
    overall_start = time.monotonic()

    # حداکثر ۲ استراتژی در هر بار درخواست برای جلوگیری از معطلی طولانی
    for label, use_cookies, clients in strategies[:2]:
        elapsed = time.monotonic() - overall_start
        if elapsed >= max_seconds:
            break
        per_try_timeout = max(7, min(14, int(max_seconds - elapsed)))
        for attempt_proxy in ([True, False] if use_proxy else [False]):
            proxy_url = configured_proxy if attempt_proxy else ""
            proxy_tag = proxy_url or "direct"
            out_prefix = f"{vid_id}_cli_{int(time.time() * 1000) % 100000}"
            t0 = time.monotonic()
            print(f"[yt-dlp CLI] Trying {label} (proxy={proxy_tag}, timeout={per_try_timeout}s) for {target}...", flush=True)
            try:
                raw_file, title, duration = _run_ytdlp_cli(
                    target,
                    out_prefix=out_prefix,
                    use_cookies=use_cookies,
                    clients=clients,
                    proxy_url=proxy_url,
                    timeout_sec=per_try_timeout,
                )
                mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
                if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
                    try:
                        os.remove(raw_file)
                    except OSError:
                        pass

                cleanup_downloads(max_files=8, max_age_seconds=3600, keep_paths=[mp3_path])
                _LAST_WORKING_YTDLP_STRATEGY = label
                _YTDLP_STRATEGY_COOLDOWN.pop(label, None)
                elapsed_s = round(time.monotonic() - t0, 1)
                print(f"[yt-dlp OK via {label}] {title or vid_id} -> {mp3_path} ({elapsed_s}s)", flush=True)
                return {
                    "title": str(title or vid_id),
                    "file": mp3_path,
                    "url": target,
                    "duration": duration or get_audio_duration(mp3_path),
                    "source": "YouTube",
                }
            except Exception as e:
                last_err = e
                err_low = str(e).lower()
                print(f"[yt-dlp CLI] {label} (proxy={proxy_tag}) failed ({round(time.monotonic() - t0, 1)}s): {e}", flush=True)
                if attempt_proxy and _is_proxy_or_ssl_error(e):
                    use_proxy = False
                    continue
                if any(k in err_low for k in ("sign in", "bot", "403", "forbidden", "timed out", "deadline")):
                    _YTDLP_STRATEGY_COOLDOWN[label] = time.time() + 180
                break

    raise last_err or RuntimeError("دانلود از یوتیوب با yt-dlp ناموفق بود.")


def _fetch_piped_stream_info(base, vid_id):
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Accept-Encoding": "gzip"}
    ep = f"{base}/streams/{vid_id}"
    req = urllib.request.Request(ep, headers=headers)
    with urllib.request.urlopen(req, timeout=3.5) as resp:
        data = json.loads(_read_http_text(resp))
    streams = [s for s in (data.get("audioStreams") or []) if isinstance(s, dict) and s.get("url")]
    if not streams:
        return None
    streams.sort(
        key=lambda s: (1 if "mp4" in str(s.get("mimeType") or "").lower() else 0, int(s.get("bitrate") or 0)),
        reverse=True,
    )
    return {
        "url": streams[0]["url"],
        "title": (data.get("title") or vid_id).strip(),
        "duration": int(data.get("duration") or 0),
        "source": "YouTube (Piped)",
    }


def _fetch_invidious_stream_info(base, vid_id):
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Accept-Encoding": "gzip"}
    ep = f"{base}/api/v1/videos/{vid_id}"
    req = urllib.request.Request(ep, headers=headers)
    with urllib.request.urlopen(req, timeout=3.5) as resp:
        data = json.loads(_read_http_text(resp))
    formats = [
        f for f in (data.get("adaptiveFormats") or [])
        if isinstance(f, dict) and "audio/" in str(f.get("type") or "").lower() and f.get("url")
    ]
    if not formats:
        return None
    formats.sort(key=lambda f: int(f.get("bitrate") or 0), reverse=True)
    return {
        "url": formats[0]["url"],
        "title": (data.get("title") or vid_id).strip(),
        "duration": int(data.get("lengthSeconds") or 0),
        "source": "YouTube (Invidious)",
    }


def download_via_piped_invidious(youtube_url, out_path=None):
    """استعلام موازی غیربلوکه (wait=False) از همه‌ی سرورهای Piped/Invidious در حداکثر ۴ ثانیه."""
    vid_id = _extract_yt_id(youtube_url)
    if not vid_id:
        raise RuntimeError("شناسه ویدیوی یوتیوب معتبر نیست.")

    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")
    candidates = []

    # نکته حیاتی: بدون with، تا shutdown(wait=False) اجرا شود و روی تردهای کند گیر نکند!
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        futs = []
        for base in PIPED_INSTANCES:
            futs.append(pool.submit(_fetch_piped_stream_info, base, vid_id))
        for base in INVIDIOUS_INSTANCES:
            futs.append(pool.submit(_fetch_invidious_stream_info, base, vid_id))
        try:
            for fut in as_completed(futs, timeout=4.5):
                try:
                    info = fut.result()
                    if info and info.get("url"):
                        candidates.append(info)
                        if len(candidates) >= 2:
                            break
                except Exception:
                    pass
        except Exception:
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if not candidates:
        raise RuntimeError("سرورهای واسط Piped/Invidious در مهلت ۴.۵ ثانیه پاسخ ندادند.")

    last_err = None
    for info in candidates[:2]:
        try:
            raw_audio = os.path.join("downloads", f"{vid_id}_proxy_stream.m4a")
            if _download_binary(info["url"], raw_audio, timeout=6, retries=1, max_total_seconds=12):
                mp3_path = convert_video_to_mp3(raw_audio, dest_mp3)
                if os.path.exists(raw_audio) and os.path.abspath(raw_audio) != os.path.abspath(mp3_path):
                    try:
                        os.remove(raw_audio)
                    except OSError:
                        pass
                cleanup_downloads(max_files=8, max_age_seconds=3600, keep_paths=[mp3_path])
                dur = int(info.get("duration") or 0) or get_audio_duration(mp3_path)
                print(f"[{info['source']} OK] {info['title']} -> {mp3_path}", flush=True)
                return {
                    "title": info["title"],
                    "file": mp3_path,
                    "url": youtube_url,
                    "duration": dur,
                    "source": info["source"],
                }
        except Exception as e:
            last_err = e
            print(f"[{info['source']}] stream download failed: {e}", flush=True)

    raise last_err or RuntimeError("دانلود استریم از Piped/Invidious ناموفق بود.")


def download_via_soundcloud_ytdlp(query, out_path=None):
    """دانلود سریع آهنگ از SoundCloud در پراسس Killشونده yt-dlp (سقف قطعی ۱۵ ثانیه)."""
    clean_q = _clean_music_query(query)
    if not clean_q:
        raise RuntimeError("نام آهنگ برای جست‌وجو در SoundCloud خالی است.")

    os.makedirs("downloads", exist_ok=True)
    safe_id = abs(hash(clean_q)) % 10000000
    dest_mp3 = out_path or os.path.join("downloads", f"sc_{safe_id}_ready.mp3")

    if os.path.exists(dest_mp3) and os.path.getsize(dest_mp3) > 10240:
        dur = get_audio_duration(dest_mp3)
        if dur > 0:
            return {
                "title": clean_q,
                "file": dest_mp3,
                "url": "",
                "duration": dur,
                "source": "SoundCloud (Cache)",
            }

    print(f"[SoundCloud CLI] Searching & downloading: {clean_q}", flush=True)
    out_prefix = f"sc_{safe_id}_{int(time.time() * 1000) % 100000}"
    raw_file, title, duration = _run_ytdlp_cli(
        f"scsearch1:{clean_q}",
        out_prefix=out_prefix,
        use_cookies=False,
        clients=None,
        proxy_url="",
        timeout_sec=16,
    )

    mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
    if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
        try:
            os.remove(raw_file)
        except OSError:
            pass

    cleanup_downloads(max_files=8, max_age_seconds=3600, keep_paths=[mp3_path])
    print(f"[SoundCloud OK] {title or clean_q} -> {mp3_path}", flush=True)
    return {
        "title": str(title or clean_q),
        "file": mp3_path,
        "url": "",
        "duration": duration or get_audio_duration(mp3_path),
        "source": "SoundCloud",
    }


def _get_youtube_title_fallback(youtube_url):
    """گرفتن عنوان ویدیو از oEmbed یوتیوب (بدون نیاز به کوکی و بدون مسدودسازی)."""
    try:
        clean_url, _ = _canonical_youtube_url(youtube_url)
        oembed_url = (
            "https://www.youtube.com/oembed?url="
            + urllib.parse.quote(clean_url, safe="")
            + "&format=json"
        )
        req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        title = (data.get("title") or "").strip()
        if title:
            return title
    except Exception as e:
        print(f"[Fallback Title] oEmbed error: {e}", flush=True)
    return None


def download_audio(query_or_url, out_path=None, fallback_query=None):
    """دانلود فوق‌سریع با سقف قطعی زیر ۴۵ ثانیه (Kill خودکار پراسس‌های کند + Cooldown هوشمند)."""
    global _LAST_WORKING_YT_LAYER
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک خالی است.")

    low = target.lower()
    if "youtube.com/" in low or "youtu.be/" in low:
        t_start = time.monotonic()
        clean_yt_url, vid_id = _canonical_youtube_url(target)
        max_yt_budget = float(os.getenv("YT_DIRECT_BUDGET_SECONDS", "22") or 22)
        max_total_budget = float(os.getenv("YT_TOTAL_BUDGET_SECONDS", "42") or 42)

        # چک سریع کش دیسک قبل از هر تماس شبکه‌ای
        cached_mp3 = out_path or (os.path.join("downloads", f"{vid_id}.mp3") if vid_id else None)
        if cached_mp3 and os.path.exists(cached_mp3) and os.path.getsize(cached_mp3) > 10240:
            dur = get_audio_duration(cached_mp3)
            if dur > 0:
                title = fallback_query or _get_youtube_title_fallback(clean_yt_url) or vid_id
                print(f"[YT Instant Cache HIT] {title} -> {cached_mp3}", flush=True)
                return {
                    "title": str(title),
                    "file": cached_mp3,
                    "url": clean_yt_url,
                    "duration": dur,
                    "source": "YouTube (Cache)",
                }

        errors = []
        layers = []
        if _get_one_api_token():
            layers.append(("One-API", lambda: _run_with_hard_timeout(lambda: download_via_one_api(clean_yt_url, out_path=out_path), 14), "YouTube (One-API)"))
        layers.append(("yt-dlp", lambda: download_via_ytdlp(clean_yt_url, out_path=out_path, max_seconds=16), "YouTube"))
        layers.append(("pytubefix", lambda: _run_with_hard_timeout(lambda: download_via_pytubefix(clean_yt_url, out_path=out_path), 12), "YouTube"))
        layers.append(("Piped/Invidious", lambda: download_via_piped_invidious(clean_yt_url, out_path=out_path), "YouTube (Piped)"))

        now = time.time()
        active_layers = [l for l in layers if _YT_LAYER_COOLDOWN.get(l[0], 0) <= now]
        if not active_layers:
            active_layers = layers

        if _LAST_WORKING_YT_LAYER:
            active_layers.sort(key=lambda item: 0 if item[0] == _LAST_WORKING_YT_LAYER else 1)

        for name, fn, default_src in active_layers:
            if (time.monotonic() - t_start) > max_yt_budget:
                print(f"[YT Budget] Reached {max_yt_budget:.0f}s direct budget; switching fast to fallback...", flush=True)
                break
            try:
                res = fn()
                res.setdefault("source", default_src)
                _LAST_WORKING_YT_LAYER = name
                _YT_LAYER_COOLDOWN.pop(name, None)
                total_s = round(time.monotonic() - t_start, 1)
                print(f"[YT Total Download OK via {name}] {total_s}s", flush=True)
                return res
            except Exception as e:
                errors.append(f"{name}: {e}")
                _YT_LAYER_COOLDOWN[name] = time.time() + 240
                print(f"[YT Layer {name}] failed ({round(time.monotonic() - t_start, 1)}s): {e}", flush=True)

        # Fallback سریع با عنوان تمیزشده (GFw Music -> SoundCloud) در سقف باقی‌مانده
        raw_title = _get_youtube_title_fallback(clean_yt_url) or ""
        candidate_queries = []
        for q in (fallback_query, _clean_music_query(raw_title), raw_title):
            q = (q or "").strip()
            if q and q not in candidate_queries:
                candidate_queries.append(q)

        for cand in candidate_queries[:2]:
            if (time.monotonic() - t_start) > max_total_budget:
                break
            if _get_gfw_music_search_key():
                try:
                    print(f"[YT Fallback -> GFw Music] Searching: {cand}", flush=True)
                    res = _run_with_hard_timeout(lambda: download_via_gfw_music(cand, out_path=out_path), 14)
                    res["source"] = "GFw Music (YT Fallback)"
                    print(f"[YT Fallback OK] {round(time.monotonic() - t_start, 1)}s", flush=True)
                    return res
                except Exception as e:
                    print(f"[YT Fallback] GFw Music failed for '{cand}': {e}", flush=True)

            if (time.monotonic() - t_start) > max_total_budget:
                break
            try:
                print(f"[YT Fallback -> SoundCloud] Searching: {cand}", flush=True)
                res = download_via_soundcloud_ytdlp(cand, out_path=out_path)
                res["source"] = "SoundCloud (YT Fallback)"
                print(f"[YT Fallback OK] {round(time.monotonic() - t_start, 1)}s", flush=True)
                return res
            except Exception as e:
                print(f"[YT Fallback] SoundCloud failed for '{cand}': {e}", flush=True)

        raise RuntimeError("دانلود از یوتیوب در مهلت مجاز انجام نشد: " + " | ".join(errors[:2]))

    # سایر سرچ‌ها (غیر یوتیوب): اول GFw Music و در صورت خطا SoundCloud
    if _get_gfw_music_search_key():
        try:
            print(f"[GFw Music] Downloading for: {target}", flush=True)
            res = _run_with_hard_timeout(lambda: download_via_gfw_music(target, out_path=out_path), 18)
            res.setdefault("source", "GFw Music")
            return res
        except Exception as e:
            print(f"[GFw Music Fallback -> SoundCloud] Failed ({e})", flush=True)

    return download_via_soundcloud_ytdlp(target, out_path=out_path)

def build_ffmpeg_filter(volume=100, speed=1.0, bass=0, treble=0):
    """ساخت زنجیره فیلتر استودیویی FFmpeg با تراز فریم دقیق و بدون کلیپینگ"""
    vol = max(1, min(200, volume)) / 100.0
    spd = max(0.5, min(5.0, speed))
    bass_db = (max(0, min(100, bass)) / 100.0) * 15
    treble_db = (max(0, min(100, treble)) / 100.0) * 15

    filters = ["highpass=f=25", f"volume={vol:.3f}"]
    if spd != 1.0:
        rem = spd
        while rem > 2.0:
            filters.append("atempo=2.0")
            rem /= 2.0
        while rem < 0.5:
            filters.append("atempo=0.5")
            rem /= 0.5
        filters.append(f"atempo={rem:.3f}")
    if bass_db > 0:
        filters.append(f"bass=g={bass_db:.1f}:f=95:w=0.6")
    if treble_db > 0:
        filters.append(f"treble=g={treble_db:.1f}:f=3200:w=0.6")
    filters.append("aresample=48000:async=1:first_pts=0")
    filters.append("alimiter=limit=0.95:attack=5:release=50")
    return ",".join(filters)


def apply_audio_effects(input_file, output_file, volume=100, speed=1.0, bass=0, treble=0, seek_sec=0, bitrate=None):
    """اعمال افکت صوتی با کیفیت ۳۲۰kbps، نرخ نمونه‌برداری ۴۸ کیلوهرتز استریو و فریم بدون پرش"""
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)
    cmd = ["ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += [
        "-i", input_file,
        "-vn",
        "-af", af,
        "-codec:a", "libmp3lame",
        "-b:a", br,
        "-compression_level", "7",
        "-ar", "48000",
        "-ac", "2",
        "-write_xing", "0",
        "-id3v2_version", "0",
        output_file,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return output_file

# ---------------- 8D Audio API (Parssource smusic + audio-8D) & Fast FFmpeg Fallback ----------------
PARSSOURCE_SMUSIC_API = os.getenv("PARSSOURCE_SMUSIC_API", "https://apis.parssource.ir/smusic/").strip()
PARSSOURCE_8D_API = os.getenv("PARSSOURCE_8D_API", "https://apis.parssource.ir/audio-8D/").strip()
PARSSOURCE_TIMEOUT = float(os.getenv("PARSSOURCE_TIMEOUT", "8") or 8)
_PARSSOURCE_COOLDOWN_SEC = 300
_PARSSOURCE_DOWN_UNTIL = 0.0


def _parssource_available():
    return time.time() >= _PARSSOURCE_DOWN_UNTIL


def _mark_parssource_down(reason=""):
    global _PARSSOURCE_DOWN_UNTIL
    _PARSSOURCE_DOWN_UNTIL = time.time() + _PARSSOURCE_COOLDOWN_SEC
    print(f"[Parssource] Marked unavailable for {_PARSSOURCE_COOLDOWN_SEC}s ({reason})", flush=True)


def _extract_parssource_track_link(item):
    """استخراج بهترین لینک دانلود صوتی (ترجیحاً 320 یا 128) از یک آیتم خروجی smusic."""
    if not isinstance(item, dict):
        return ""
    for k in ("dl_320", "link_320", "download_320", "mp3_320", "quality_320"):
        v = item.get(k)
        if isinstance(v, str) and v.startswith(("http://", "https://")):
            return v
    for k in ("download_url", "download", "dl", "mp3", "audio_url", "url", "link"):
        v = item.get(k)
        if isinstance(v, str) and v.startswith(("http://", "https://")) and any(
            ext in v.lower() for ext in (".mp3", ".m4a", "download", "dl")
        ):
            return v
        if isinstance(v, dict):
            for qk in ("320", "320kbps", "128", "128kbps", "high", "url", "link"):
                qv = v.get(qk)
                if isinstance(qv, str) and qv.startswith(("http://", "https://")):
                    return qv
    for k in ("links", "qualities", "downloads", "files"):
        v = item.get(k)
        if isinstance(v, dict):
            for qk in ("320", "320kbps", "128", "128kbps", "high", "low", "url", "link"):
                qv = v.get(qk)
                if isinstance(qv, str) and qv.startswith(("http://", "https://")):
                    return qv
        elif isinstance(v, list):
            for q_item in v:
                if isinstance(q_item, dict):
                    q_txt = str(q_item.get("quality") or q_item.get("label") or "")
                    q_url = q_item.get("url") or q_item.get("link") or q_item.get("download") or ""
                    if "320" in q_txt and isinstance(q_url, str) and q_url.startswith(("http://", "https://")):
                        return q_url
            for q_item in v:
                if isinstance(q_item, dict):
                    q_url = q_item.get("url") or q_item.get("link") or q_item.get("download") or ""
                    if isinstance(q_url, str) and q_url.startswith(("http://", "https://")):
                        return q_url
    return _extract_media_url(item) or ""


def search_parssource_music(query, limit=5, page=1):
    """جست‌وجوی آهنگ با وب‌سرویس apis.parssource.ir/smusic/ با تایم‌اوت سریع."""
    if not _parssource_available():
        raise RuntimeError("Parssource temporarily skipped (cooldown after timeout)")
    q_enc = urllib.parse.quote((query or "").strip(), safe="")
    if not q_enc:
        return []
    ep = f"{PARSSOURCE_SMUSIC_API}?q={q_enc}&limit={int(limit)}&page={int(page)}"
    print(f"[Parssource smusic] Calling {ep}", flush=True)
    try:
        data = _http_get_json(ep, timeout=PARSSOURCE_TIMEOUT, retries=1)
    except Exception as e:
        _mark_parssource_down(str(e))
        raise

    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for k in ("results", "data", "items", "songs", "tracks", "result"):
            v = data.get(k)
            if isinstance(v, list):
                items = v
                break
            if isinstance(v, dict):
                for kk in ("results", "items", "songs", "tracks"):
                    if isinstance(v.get(kk), list):
                        items = v[kk]
                        break
                if items:
                    break

    results = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or item.get("name") or item.get("song") or "").strip()
        artist = (item.get("artist") or item.get("singer") or "").strip()
        if isinstance(artist, dict):
            artist = (artist.get("name") or "").strip()
        full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
        dl_url = _extract_parssource_track_link(item)
        if dl_url:
            results.append({
                "id": len(results) + 1,
                "title": full_title,
                "url": dl_url,
                "duration": int(item.get("duration") or 0),
                "source": "Parssource smusic",
                "is_8d": True,
                "preview": dl_url if ".mp3" in dl_url.lower() else "",
            })
    print(f"[Parssource smusic] Found {len(results)} result(s)", flush=True)
    return results


def search_8d_music(query, limit=5, page=1):
    """جست‌وجوی مخصوص 8D: اول Parssource smusic و در صورت تایم‌اوت Fallback خودکار به GFw / Deezer / iTunes / YouTube."""
    target = (query or "").strip()
    if not target:
        return []

    # اولویت ۱: وب‌سرویس Parssource smusic
    try:
        results = search_parssource_music(target, limit=limit, page=page)
        if results:
            return results
    except Exception as e:
        print(f"[8D Search] Parssource failed ({e}). Switching to fallback search...", flush=True)

    # اولویت ۲: GFw Music Search
    if _get_gfw_music_search_key():
        try:
            gfw_res = search_gfw_music(target, max_results=limit)
            if gfw_res:
                for item in gfw_res:
                    item["is_8d"] = True
                return gfw_res
        except Exception as e:
            print(f"[8D Search] GFw Search fallback error: {e}", flush=True)

    # اولویت ۳: Deezer -> iTunes -> YouTube
    for fn in (search_deezer_music, search_itunes_music, search_youtube_music):
        try:
            res = fn(target, max_results=limit)
            if res:
                for item in res:
                    item["is_8d"] = True
                return res
        except Exception as e:
            print(f"[8D Search] Fallback {fn.__name__} error: {e}", flush=True)

    return []


def convert_url_to_8d_api(audio_url, dest_mp3=None):
    """تبدیل لینک مستقیم فایل صوتی به 8D از طریق وب‌سرویس apis.parssource.ir/audio-8D/."""
    if not _parssource_available():
        raise RuntimeError("Parssource temporarily skipped (cooldown after timeout)")
    if not audio_url or not str(audio_url).startswith(("http://", "https://")):
        raise RuntimeError("لینک مستقیم فایل صوتی برای تبدیل به 8D معتبر نیست.")

    ep = f"{PARSSOURCE_8D_API}?url={urllib.parse.quote(str(audio_url), safe='')}"
    print(f"[8D API] Calling {ep}", flush=True)
    try:
        data = _http_get_json(ep, timeout=max(15, int(PARSSOURCE_TIMEOUT * 2)), retries=1)
    except Exception as e:
        _mark_parssource_down(str(e))
        raise
    dl_url = _extract_media_url(data)
    if not dl_url:
        raise RuntimeError(f"وب‌سرویس 8D لینک دانلود برنگرداند: {str(data)[:220]}")

    safe_id = abs(hash(dl_url)) % 10000000
    raw_file = os.path.join("downloads", f"8d_raw_{safe_id}.mp3")
    out_mp3 = dest_mp3 or os.path.join("downloads", f"8d_{safe_id}.mp3")

    if _download_binary(dl_url, raw_file, timeout=60, retries=2):
        mp3_path = convert_video_to_mp3(raw_file, out_mp3)
        if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_file)
            except OSError:
                pass
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
        return mp3_path

    raise RuntimeError("دانلود فایل صوتی 8D از لینک خروجی ناموفق بود.")


def apply_8d_ffmpeg(input_file, output_file=None, bitrate=None):
    """ساخت افکت 8D استودیویی با چرخش سینوسی استریو، بازکردن فضا و ریورب ملایم (۳۲۰kbps / 48kHz)."""
    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_8d.mp3"
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)

    cmd = [
        "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0",
        "-i", input_file,
        "-vn",
        "-af", (
            "highpass=f=25,"
            "apulsator=mode=sine:hz=0.125:amount=0.85,"
            "extrastereo=m=1.35,"
            "aecho=0.8:0.88:35:0.22,"
            "aresample=48000:async=1:first_pts=0,"
            "alimiter=limit=0.95:attack=5:release=50"
        ),
        "-codec:a", "libmp3lame",
        "-b:a", br,
        "-compression_level", "7",
        "-ar", "48000",
        "-ac", "2",
        "-write_xing", "0",
        "-id3v2_version", "0",
        output_file,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return output_file


def download_8d_audio(query_or_url, out_path=None):
    """جست‌وجو با Parssource smusic و تبدیل به 8D (با Fallback سریع به GFw Music و FFmpeg 8D)."""
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک برای پخش 8D خالی است.")

    src_url = ""
    src_file = ""
    title = target
    duration = 0

    # اولویت ۱: سرچ در وب‌سرویس apis.parssource.ir/smusic/ (اگر در دسترس باشد و لینک مستقیم نیست)
    if not target.startswith(("http://", "https://")):
        if _parssource_available():
            try:
                sm_results = search_parssource_music(target, limit=3, page=1)
                if sm_results:
                    first = sm_results[0]
                    src_url = first.get("url") or ""
                    title = first.get("title") or target
                    duration = int(first.get("duration") or 0)
            except Exception as e:
                print(f"[Parssource smusic Fallback] Search failed ({e}). Falling back to download_audio...", flush=True)
    else:
        src_url = target

    # تبدیل مستقیم با وب‌سرویس audio-8D روی لینک به‌دست‌آمده (اگر parssource در دسترس است)
    if _parssource_available() and src_url.startswith(("http://", "https://")) and (
        ".mp3" in src_url.lower()
        or "parssource" in src_url.lower()
        or "api.gfwdev.ir/music/download/" in src_url.lower()
    ):
        try:
            dest_8d = out_path or os.path.join("downloads", f"8d_{abs(hash(src_url)) % 10000000}.mp3")
            mp3_8d = convert_url_to_8d_api(src_url, dest_mp3=dest_8d)
            print(f"[8D API OK] {title} -> {mp3_8d}", flush=True)
            return {
                "title": f"{title} (8D)",
                "file": mp3_8d,
                "url": src_url,
                "duration": duration or get_audio_duration(mp3_8d),
            }
        except Exception as e:
            print(f"[8D API Fallback] Failed ({e}). Trying local download + FFmpeg 8D...", flush=True)

    # اگر تبدیل مستقیم API جواب نداد، اول خود لینک مستقیم MP3 را دانلود کن و با FFmpeg به 8D تبدیل کن
    if src_url.startswith(("http://", "https://")) and (
        ".mp3" in src_url.lower() or "api.gfwdev.ir/music/download/" in src_url.lower()
    ):
        try:
            safe_id = abs(hash(src_url)) % 10000000
            raw_file = os.path.join("downloads", f"sm_raw_{safe_id}.mp3")
            if _download_binary(src_url, raw_file, timeout=90, retries=2):
                dest_8d = out_path or os.path.join("downloads", f"sm_{safe_id}_8d.mp3")
                mp3_8d = apply_8d_ffmpeg(raw_file, output_file=dest_8d)
                if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_8d):
                    try:
                        os.remove(raw_file)
                    except OSError:
                        pass
                cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_8d])
                print(f"[8D FFmpeg (direct) OK] {title} -> {mp3_8d}", flush=True)
                return {
                    "title": f"{title} (8D)",
                    "file": mp3_8d,
                    "url": src_url,
                    "duration": duration or get_audio_duration(mp3_8d),
                }
        except Exception as e:
            print(f"[Direct Download Fallback] Failed ({e}). Using download_audio...", flush=True)

    # اولویت ۲ (Fallback کامل): دانلود با download_audio و تبدیل به 8D با FFmpeg
    track = download_audio(target, out_path=out_path)
    src_file = track.get("file") or ""
    src_url = track.get("url") or src_url
    title = track.get("title") or title
    duration = int(track.get("duration") or duration)

    if src_file and os.path.exists(src_file):
        base, _ = os.path.splitext(src_file)
        dest_8d = out_path or f"{base}_8d.mp3"
        if os.path.abspath(dest_8d) == os.path.abspath(src_file):
            dest_8d = f"{base}_8d.mp3"
        mp3_8d = apply_8d_ffmpeg(src_file, output_file=dest_8d)
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_8d])
        print(f"[8D FFmpeg OK] {title} -> {mp3_8d}", flush=True)
        return {
            "title": f"{title} (8D)",
            "file": mp3_8d,
            "url": src_url,
            "duration": duration or get_audio_duration(mp3_8d),
        }

    raise RuntimeError("فایل صوتی برای تبدیل به 8D در دسترس نیست.")

# ---------------- Direct Google Search ONLY (No External Web Services) ----------------
_GOOGLE_SKIP_DOMAINS = (
    "google.com",
    "googleusercontent.com",
    "gstatic.com",
    "googleapis.com",
    "accounts.google",
    "support.google",
    "policies.google",
    "maps.google",
    "webcache.googleusercontent",
    "translate.google",
    "w3.org",
    "schema.org",
)
_GOOGLE_SEARCH_CACHE = {}  # {(norm_query, max_results): (expires_at, results)}
_GOOGLE_SEARCH_CACHE_TTL = 300


def _is_valid_web_result_url(url):
    if not url or not str(url).startswith(("http://", "https://")):
        return False
    low = str(url).lower()
    if any(dom in low for dom in _GOOGLE_SKIP_DOMAINS):
        return False
    if any(ext in low for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".ico")):
        return False
    return True


def _build_google_music_query(query):
    """ساخت عبارت جست‌وجوی بهینه برای پیدا کردن صفحات دانلود آهنگ در خود گوگل."""
    q = (query or "").strip()
    if not q:
        return ""
    low = q.lower()
    if any(k in low for k in ("دانلود", "آهنگ", "موزیک", "mp3", "download", "music", "song")):
        return q
    if re.search(r"[\u0600-\u06FF]", q):
        return f"دانلود آهنگ {q}"
    return f"{q} mp3 download"


def _strip_html_tags(text):
    cleaned = re.sub(r"<[^>]+>", " ", str(text or ""))
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _parse_google_html_results(page_html, orig_query, max_results=5):
    """استخراج لینک‌ها و عنوان‌های نتایج جست‌وجو از HTML مستقیم خود گوگل."""
    results = []
    seen = set()

    # الگوی ۱: لینک‌های استاندارد /url?q=https://... (در حالت gbv=1 و موبایل گوگل)
    for m in re.finditer(
        r'href="/url\?(?:[^"&]*&(?:amp;)?)?q=(https?://[^"&]+)(?:&amp;|&|")[^"]*"[^>]*>(.*?)</a>',
        page_html,
        re.I | re.S,
    ):
        raw_url = urllib.parse.unquote(html.unescape(m.group(1)))
        title = _strip_html_tags(m.group(2))
        if not _is_valid_web_result_url(raw_url) or raw_url in seen:
            continue
        if len(title) < 3 or title.lower() in ("cached", "similar", "translate this page"):
            title = urllib.parse.urlparse(raw_url).netloc or orig_query
        seen.add(raw_url)
        results.append({
            "id": len(results) + 1,
            "title": title[:120],
            "url": raw_url,
            "duration": 0,
            "source": "Google",
            "engine": "Google",
            "query": orig_query,
            "preview": "",
        })
        if len(results) >= max_results:
            return results

    # الگوی ۲: لینک‌های مستقیم دارای تگ h3 (حالت دسکتاپ/udm=14 گوگل)
    for m in re.finditer(
        r'<a[^>]+href="(https?://[^"]+)"[^>]*>.*?<h3[^>]*>(.*?)</h3>',
        page_html,
        re.I | re.S,
    ):
        raw_url = html.unescape(m.group(1))
        title = _strip_html_tags(m.group(2))
        if not _is_valid_web_result_url(raw_url) or raw_url in seen:
            continue
        seen.add(raw_url)
        results.append({
            "id": len(results) + 1,
            "title": (title or orig_query)[:120],
            "url": raw_url,
            "duration": 0,
            "source": "Google",
            "engine": "Google",
            "query": orig_query,
            "preview": "",
        })
        if len(results) >= max_results:
            return results

    return results


def search_google_web_music(query, max_results=5):
    """جست‌وجوی مستقیم و انحصاری در خود گوگل (google.com/search) بدون هیچ وب‌سرویس یا موتور واسط."""
    orig_query = (query or "").strip()
    if not orig_query:
        return []

    cache_key = (orig_query.lower(), int(max_results))
    now = time.time()
    cached = _GOOGLE_SEARCH_CACHE.get(cache_key)
    if cached and cached[0] > now:
        print(f"[Google Direct CACHE HIT] {len(cached[1])} results for '{orig_query}'", flush=True)
        return [dict(item) for item in cached[1]]

    search_q = _build_google_music_query(orig_query)
    q_enc = urllib.parse.quote(search_q, safe="")
    num_req = max(10, int(max_results) * 2)

    google_attempts = [
        (
            "Google Basic HTML",
            f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&gbv=1&num={num_req}",
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/133.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept-Encoding": "gzip",
                "Cookie": "CONSENT=YES+cb.20240101-01-p0.fa+FX+111; SOCS=CAI",
            },
        ),
        (
            "Google Web udm=14",
            f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&udm=14&num={num_req}",
            {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/133.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8",
                "Accept-Encoding": "gzip",
                "Cookie": "CONSENT=YES+cb.20240101-01-p0.fa+FX+111; SOCS=CAI",
            },
        ),
        (
            "Google Mobile HTML",
            f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&gbv=1&num={num_req}",
            {
                "User-Agent": (
                    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/133.0.0.0 Mobile Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip",
                "Cookie": "CONSENT=YES+cb.20240101-01-p0.fa+FX+111; SOCS=CAI",
            },
        ),
    ]

    captcha_hit = False
    last_err = None
    t0 = time.monotonic()

    for label, url, headers in google_attempts:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=9) as resp:
                page_html = _read_http_text(resp)

            low_html = page_html.lower()
            if (
                "unusual traffic" in low_html
                or "sorry/index" in low_html
                or "g-recaptcha" in low_html
                or "detected unusual traffic" in low_html
            ):
                captcha_hit = True
                print(f"[Google Direct] {label}: CAPTCHA/rate-limit on server IP", flush=True)
                continue

            results = _parse_google_html_results(page_html, orig_query, max_results=max_results)
            if results:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                print(f"[Google Direct OK via {label}] {len(results)} results ({elapsed_ms}ms)", flush=True)
                if len(_GOOGLE_SEARCH_CACHE) >= 128:
                    _GOOGLE_SEARCH_CACHE.clear()
                _GOOGLE_SEARCH_CACHE[cache_key] = (now + _GOOGLE_SEARCH_CACHE_TTL, [dict(x) for x in results])
                return results
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429:
                captcha_hit = True
            print(f"[Google Direct] {label} HTTP {e.code}: {e}", flush=True)
        except Exception as e:
            last_err = e
            print(f"[Google Direct] {label} failed: {e}", flush=True)

    if captcha_hit:
        raise RuntimeError(
            "گوگل به‌صورت موقت روی آیپی سرور محدودیت امنیتی (کپچا / 429) گذاشته است؛ "
            "چند دقیقه دیگر دوباره امتحان کنید یا از «پخش یوتیوب» / «پخش اسپاتیفای» استفاده کنید."
        )
    if last_err:
        raise RuntimeError(f"اتصال مستقیم به گوگل ناموفق بود: {last_err}")
    return []


def _extract_mp3_from_webpage(page_url, timeout=12):
    """استخراج بهترین لینک مستقیم MP3/M4A (با اولویت کیفیت ۳۲۰) از صفحه وب سایت موزیک."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/133.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8",
        "Accept-Encoding": "gzip",
    }
    req = urllib.request.Request(page_url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        page_html = _read_http_text(resp)

    # باز کردن اسلش‌های escape‌شده در JSON/JS داخل صفحات (https:\/\/...)
    normalized_html = page_html.replace("\\/", "/")

    candidates = []
    seen = set()
    raw_matches = re.findall(
        r"""(?:https?:)?//[^\s"'<>\\]+\.(?:mp3|m4a|ogg)(?:\?[^\s"'<>\\]*)?""",
        normalized_html,
        flags=re.I,
    )
    # همچنین لینک‌های نسبی داخل تگ <audio> یا <a href="...mp3">
    rel_matches = re.findall(
        r"""(?:href|src)\s*=\s*["']([^"'#]+\.(?:mp3|m4a|ogg)(?:\?[^"']*)?)["']""",
        normalized_html,
        flags=re.I,
    )
    for rel in rel_matches:
        raw_matches.append(urllib.parse.urljoin(page_url, html.unescape(rel.strip())))

    for raw in raw_matches:
        link = html.unescape(raw).strip()
        if link.startswith("//"):
            link = "https:" + link
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        seen.add(link)
        low = link.lower()
        score = 0
        if ".mp3" in low:
            score += 50
        elif ".m4a" in low:
            score += 35
        if "320" in low:
            score += 100
        elif "256" in low:
            score += 70
        elif "192" in low:
            score += 50
        elif "128" in low:
            score += 30
        if any(bad in low for bad in ("demo", "teaser", "preview", "sample", "ringtone", "intro", "promo")):
            score -= 120
        candidates.append((score, link))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def download_from_google_result(url, title="", query="", out_path=None):
    """دانلود مستقیم فایل صوتی از صفحه‌ی نتیجه‌ی گوگل (بدون هیچ وب‌سرویس خارجی)."""
    target_url = (url or "").strip()
    fallback_q = (query or _clean_music_query(title or "") or title or "").strip()

    low_url = target_url.lower()
    if "youtube.com/" in low_url or "youtu.be/" in low_url:
        # دانلود مستقیم بدون GFw
        try:
            return download_via_ytdlp(target_url, out_path=out_path)
        except Exception:
            try:
                return download_via_pytubefix(target_url, out_path=out_path)
            except Exception:
                return download_via_piped_invidious(target_url, out_path=out_path)

    if "open.spotify.com/" in low_url or "spotify.link/" in low_url:
        return download_spotify_audio(target_url, out_path=out_path)

    direct_audio_url = None
    if re.search(r"\.(?:mp3|m4a|ogg)(?:\?|$)", low_url):
        direct_audio_url = target_url
    elif target_url.startswith(("http://", "https://")):
        print(f"[Google Direct Page] Scanning for MP3 on: {target_url}", flush=True)
        direct_audio_url = _extract_mp3_from_webpage(target_url, timeout=12)
        if direct_audio_url:
            print(f"[Google Direct Page] Found audio link: {direct_audio_url}", flush=True)

    if not direct_audio_url:
        raise RuntimeError("لینک مستقیم فایل MP3 در این صفحه از گوگل پیدا نشد.")

    safe_id = abs(hash(direct_audio_url)) % 10000000
    raw_file = os.path.join("downloads", f"gweb_{safe_id}.mp3")
    dest_mp3 = out_path or os.path.join("downloads", f"gweb_{safe_id}_ready.mp3")
    dl_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/133.0.0.0 Safari/537.36"
        ),
        "Referer": target_url,
    }
    if _download_binary(direct_audio_url, raw_file, headers=dl_headers, timeout=25, retries=2, max_total_seconds=50):
        mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
        if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_file)
            except OSError:
                pass
        cleanup_downloads(max_files=5, max_age_seconds=3600, keep_paths=[mp3_path])
        dur = get_audio_duration(mp3_path)
        print(f"[Google Direct OK] {title or fallback_q} -> {mp3_path}", flush=True)
        return {
            "title": (title or fallback_q).strip(),
            "file": mp3_path,
            "url": direct_audio_url,
            "duration": dur,
            "source": "Google",
        }

    raise RuntimeError("دانلود فایل MP3 از لینک سایت یافت‌شده در گوگل ناموفق بود.")


def download_first_from_google_results(results, query="", out_path=None):
    """بررسی خودکار نتایج گوگل به ترتیب (تا ۵ نتیجه) برای دانلود مستقیم اولین MP3 سالم بدون وب‌سرویس."""
    last_err = None
    for item in (results or [])[:5]:
        if not isinstance(item, dict):
            continue
        url = (item.get("url") or "").strip()
        title = (item.get("title") or query or "").strip()
        if not url:
            continue
        try:
            return download_from_google_result(url, title=title, query=query, out_path=out_path)
        except Exception as e:
            last_err = e
            print(f"[Google Direct] Skipping {url}: {e}", flush=True)
    raise last_err or RuntimeError("در هیچ‌کدام از نتایج گوگل لینک مستقیم MP3 قابل دانلود پیدا نشد.")


# ---------------- Direct Spotify Resolver & Downloader (No Broken GFw Web Service) ----------------
def resolve_spotify_metadata(spotify_url):
    """استخراج دقیق عنوان و نام خواننده از لینک اسپاتیفای (بدون نیاز به API Key یا وب‌سرویس واسط)."""
    url = (spotify_url or "").strip()
    if not url:
        return {"title": "", "artist": "", "full_title": "", "url": ""}

    # اگر لینک کوتاه spotify.link بود، ریدایرکت را دنبال کن
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/133.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip",
    }
    if "spotify.link/" in url.lower():
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                url = resp.geturl() or url
        except Exception as e:
            print(f"[Spotify Redirect] error: {e}", flush=True)

    # نرمال‌سازی لینک‌های intl-fa/track/... به open.spotify.com/track/...
    m_tid = re.search(r"open\.spotify\.com/(?:intl-[a-z-]+/)?track/([A-Za-z0-9]+)", url, re.I)
    canonical_url = f"https://open.spotify.com/track/{m_tid.group(1)}" if m_tid else url

    title = ""
    artist = ""

    # ۱) Spotify oEmbed رسمی (سریع و بدون کلید)
    try:
        oembed_url = "https://open.spotify.com/oembed?url=" + urllib.parse.quote(canonical_url, safe="")
        req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        title = (data.get("title") or "").strip()
        artist = (data.get("author_name") or "").strip()
    except Exception as e:
        print(f"[Spotify oEmbed] error: {e}", flush=True)

    # ۲) خواندن متا تگ‌های صفحه Spotify (برای گرفتن نام خواننده وقتی oEmbed فقط نام آهنگ را می‌دهد)
    if not title or not artist:
        for page_url in ([canonical_url] + ([f"https://open.spotify.com/embed/track/{m_tid.group(1)}"] if m_tid else [])):
            try:
                req = urllib.request.Request(page_url, headers=headers)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    page_html = _read_http_text(resp)

                if not title:
                    m_og = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
                    if m_og:
                        title = html.unescape(m_og.group(1)).strip()

                if not artist:
                    # در صفحه اسپاتیفای: <title>Song Name - song and lyrics by Artist Name | Spotify</title>
                    m_t = re.search(r"<title>(.*?)</title>", page_html, re.I | re.S)
                    if m_t:
                        raw_t = html.unescape(m_t.group(1)).strip()
                        m_by = re.search(r"^(.*?)\s*-\s*(?:song(?:\s+and\s+lyrics)?\s+by|Single\s+by)\s+(.*?)\s*\|\s*Spotify", raw_t, re.I)
                        if m_by:
                            title = title or m_by.group(1).strip()
                            artist = m_by.group(2).strip()

                if not artist:
                    # در og:description معمولاً به فرمت: "Artist · Song · 2023" است
                    m_desc = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
                    if m_desc:
                        desc_txt = html.unescape(m_desc.group(1)).strip()
                        if "·" in desc_txt:
                            cand_artist = desc_txt.split("·", 1)[0].strip()
                            if cand_artist and "listen to" not in cand_artist.lower():
                                artist = cand_artist

                if title and artist:
                    break
            except Exception as e:
                print(f"[Spotify Meta] {page_url} error: {e}", flush=True)

    full_title = f"{artist} - {title}".strip(" -") if (artist and title and artist.lower() not in title.lower()) else (title or artist)
    return {
        "title": title,
        "artist": artist,
        "full_title": full_title,
        "url": canonical_url,
    }


def _resolve_spotify_query_metadata(query):
    """پیدا کردن نام رسمی آهنگ و خواننده از روی متن جست‌وجو (Deezer / iTunes رایگان و سریع)."""
    q = (query or "").strip()
    if not q:
        return q, 0
    for fn in (search_deezer_music, search_itunes_music):
        try:
            items = fn(q, max_results=1)
            if items and items[0].get("title"):
                return items[0]["title"].strip(), int(items[0].get("duration") or 0)
        except Exception:
            pass
    return q, 0


def download_spotify_audio(query_or_url, out_path=None):
    """دانلود و آماده‌سازی کامل آهنگ اسپاتیفای بدون وابستگی به وب‌سرویس خراب GFw Spotify:
    ۱) استخراج دقیق خواننده و عنوان از لینک اسپاتیفای (oEmbed + متاتگ) یا کاتالوگ Deezer/iTunes
    ۲) دانلود مستقیم با کیفیت استودیویی ۳۲۰kbps از یوتیوب (yt-dlp/pytubefix/Piped) -> SoundCloud -> جست‌وجوی مستقیم گوگل
    """
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک اسپاتیفای خالی است.")

    spotify_url = ""
    expected_dur = 0
    low = target.lower()

    if "open.spotify.com/" in low or "spotify.link/" in low:
        meta = resolve_spotify_metadata(target)
        spotify_url = meta.get("url") or target
        display_title = meta.get("full_title") or ""
        if not display_title:
            raise RuntimeError("نتوانستم نام آهنگ را از لینک اسپاتیفای استخراج کنم.")
        search_candidates = [f"{display_title} audio", display_title]
    else:
        matched_title, expected_dur = _resolve_spotify_query_metadata(target)
        display_title = matched_title or target
        search_candidates = []
        for cand in (f"{display_title} audio", display_title, target):
            c = cand.strip()
            if c and c not in search_candidates:
                search_candidates.append(c)

    print(f"[Spotify Direct] Target resolved: '{display_title}'", flush=True)
    errors = []

    # لایه ۱: پیدا کردن آهنگ در یوتیوب و دانلود مستقیم (بدون GFw)
    yt_url = None
    for q in search_candidates[:2]:
        try:
            yt_res = search_youtube_music(q, max_results=1)
            if yt_res and yt_res[0].get("url"):
                yt_url = yt_res[0]["url"]
                break
        except Exception as e:
            print(f"[Spotify -> YT Search] error: {e}", flush=True)

    if yt_url:
        for name, fn in (
            ("yt-dlp", lambda: download_via_ytdlp(yt_url, out_path=out_path)),
            ("pytubefix", lambda: download_via_pytubefix(yt_url, out_path=out_path)),
            ("Piped/Invidious", lambda: download_via_piped_invidious(yt_url, out_path=out_path)),
        ):
            try:
                res = fn()
                res["title"] = display_title or res.get("title") or target
                res["url"] = spotify_url or res.get("url") or yt_url
                res["duration"] = int(res.get("duration") or expected_dur or 0) or get_audio_duration(res.get("file"))
                res["source"] = "Spotify"
                print(f"[Spotify Direct OK via {name}] {res['title']} -> {res['file']}", flush=True)
                return res
            except Exception as e:
                errors.append(f"YT/{name}: {e}")
                print(f"[Spotify -> {name}] failed: {e}", flush=True)

    # لایه ۲: دانلود مستقیم از SoundCloud با yt-dlp (بدون محدودیت آیپی و بدون نیاز به وب‌سرویس)
    for sc_q in (display_title, target):
        try:
            res = download_via_soundcloud_ytdlp(sc_q, out_path=out_path)
            res["title"] = display_title or res.get("title") or target
            res["url"] = spotify_url or res.get("url") or ""
            res["duration"] = int(res.get("duration") or expected_dur or 0) or get_audio_duration(res.get("file"))
            res["source"] = "Spotify"
            print(f"[Spotify Direct OK via SoundCloud] {res['title']} -> {res['file']}", flush=True)
            return res
        except Exception as e:
            errors.append(f"SoundCloud: {e}")
            print(f"[Spotify -> SoundCloud] failed for '{sc_q}': {e}", flush=True)

    # لایه ۳: جست‌وجوی مستقیم در گوگل و استخراج MP3 از سایت‌های موزیک (عالی برای آهنگ‌های فارسی)
    try:
        g_results = search_google_web_music(display_title, max_results=4)
        if g_results:
            res = download_first_from_google_results(g_results, query=display_title, out_path=out_path)
            res["title"] = display_title or res.get("title") or target
            res["url"] = spotify_url or res.get("url") or ""
            res["source"] = "Spotify"
            print(f"[Spotify Direct OK via Google MP3] {res['title']} -> {res['file']}", flush=True)
            return res
    except Exception as e:
        errors.append(f"Google: {e}")
        print(f"[Spotify -> Google] failed: {e}", flush=True)

    raise RuntimeError(f"دانلود آهنگ «{display_title}» از اسپاتیفای ناموفق بود: " + " | ".join(errors[:2]))
