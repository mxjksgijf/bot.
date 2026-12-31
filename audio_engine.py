from concurrent.futures import ThreadPoolExecutor
import gzip
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import yt_dlp

os.makedirs("downloads", exist_ok=True)
print("[AudioEngine] Loaded v_clean_pro (compact, no YT/Spotify web services)", flush=True)

DEFAULT_AUDIO_BITRATE = os.getenv("AUDIO_BITRATE", "320k").strip() or "320k"
COOKIES_FILE = "cookies.txt"

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/133.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/133.0.0.0 Mobile Safari/537.36"
)

_RE_YT_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})")
_RE_YT_INITIAL_DATA = re.compile(r"var ytInitialData = (\{.*?\});</script>", re.S)
_RE_YT_VID_FALLBACK = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
_RE_HTML_TAGS = re.compile(r"<[^>]+>")
_RE_MULTI_SPACE = re.compile(r"\s+")

_YT_SEARCH_CACHE = {}
_GOOGLE_SEARCH_CACHE = {}
_YTDLP_STRATEGY_COOLDOWN = {}
_YT_LAYER_COOLDOWN = {}
_LAST_WORKING_YTDLP_STRATEGY = None
_LAST_WORKING_YT_LAYER = None
_POT_CHECK_CACHE = {"url": "", "ok": False, "exp": 0.0}


# ==================== ابزارهای پایه و FFmpeg ====================
def get_audio_duration(file_path):
    """استخراج دقیق مدت‌زمان فایل صوتی با ffprobe."""
    if not file_path or not os.path.exists(file_path):
        return 0
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ]
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=8)
        val = out.decode("utf-8", errors="ignore").strip()
        return max(0, int(round(float(val)))) if val else 0
    except Exception:
        return 0


def cleanup_downloads(folder="downloads", max_files=8, max_age_seconds=3600, keep_paths=None):
    """پاک‌سازی سریع فایل‌های قدیمی پوشه downloads با os.scandir."""
    if not os.path.isdir(folder):
        return 0
    keep = {os.path.abspath(p) for p in (keep_paths or []) if p}
    now = time.time()
    files, removed = [], 0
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
    return removed


def _safe_remove(path, keep_path=None):
    if not path or not os.path.exists(path):
        return
    if keep_path and os.path.abspath(path) == os.path.abspath(keep_path):
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _read_http_text(resp):
    """خواندن پاسخ HTTP با پشتیبانی از فشرده‌سازی gzip."""
    raw = resp.read()
    enc = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in enc or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    return raw.decode("utf-8", errors="ignore")


def _mask_secret_url(url):
    return re.sub(r"((?:api_key|apikey|key)=)[^&\s]+", r"\1***", str(url), flags=re.I)


def _http_get_json(url, headers=None, timeout=10, retries=1):
    req_headers = {
        "User-Agent": UA_DESKTOP,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "Connection": "close",
    }
    if headers:
        req_headers.update(headers)
    safe_url = _mask_secret_url(url)
    last_err = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = _read_http_text(resp)
                if not raw.strip():
                    raise RuntimeError(f"پاسخ خالی از {safe_url}")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="ignore")[:180]
            except Exception:
                pass
            raise RuntimeError(f"HTTP {e.code}: {body or e.reason}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            if attempt < retries:
                time.sleep(0.8)
    raise last_err or RuntimeError(f"خطا در اتصال به {safe_url}")


def _download_binary(url, dest_path, headers=None, timeout=15, retries=1, max_total_seconds=30):
    req_headers = {"User-Agent": UA_DESKTOP, "Connection": "close"}
    if headers:
        req_headers.update(headers)
    last_err = None
    for attempt in range(1, max(1, retries) + 1):
        req = urllib.request.Request(url, headers=req_headers)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as out_f:
                while True:
                    if max_total_seconds and (time.monotonic() - started) > max_total_seconds:
                        raise TimeoutError(f"مهلت دانلود ({max_total_seconds}s) تمام شد.")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
            if os.path.exists(dest_path) and os.path.getsize(dest_path) > 1024:
                return True
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            if attempt < retries:
                time.sleep(0.8)
    if last_err:
        raise last_err
    return False


def _extract_media_url(obj):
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


def _run_with_hard_timeout(fn, timeout_sec):
    """اجرای تابع با مهلت زمانی قطعی بدون بلوکه شدن روی shutdown."""
    pool = ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(fn)
    try:
        return fut.result(timeout=timeout_sec)
    except Exception:
        fut.cancel()
        raise
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _ensure_cookies_file():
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
    """دریافت پروکسی خارجی و نادیده‌گرفتن پروکسی لوکال خراب wireproxy."""
    proxy = (os.getenv("YT_PROXY") or os.getenv("WARP_PROXY") or "").strip()
    if not proxy:
        return ""
    allow_local = os.getenv("ALLOW_LOCAL_WARP", "").strip().lower() in ("1", "true", "yes")
    if not allow_local and any(h in proxy for h in ("127.0.0.1:40000", "127.0.0.1:40001", "localhost:40000", "localhost:40001")):
        return ""
    return proxy


def _get_healthy_pot_url():
    pot_url = os.getenv("POT_SERVER_URL", "").strip()
    if not pot_url:
        return ""
    now = time.time()
    if _POT_CHECK_CACHE["url"] == pot_url and _POT_CHECK_CACHE["exp"] > now:
        return pot_url if _POT_CHECK_CACHE["ok"] else ""
    ok = False
    try:
        with urllib.request.urlopen(urllib.request.Request(pot_url, headers={"User-Agent": UA_DESKTOP}), timeout=2):
            ok = True
    except urllib.error.HTTPError:
        ok = True
    except Exception:
        ok = False
    _POT_CHECK_CACHE.update({"url": pot_url, "ok": ok, "exp": now + 300})
    return pot_url if ok else ""


def _extract_yt_id(url):
    m = _RE_YT_ID.search(str(url or ""))
    return m.group(1) if m else None


def _canonical_youtube_url(url):
    vid_id = _extract_yt_id(url)
    return (f"https://www.youtube.com/watch?v={vid_id}", vid_id) if vid_id else ((url or "").strip(), None)


def _clean_music_query(title):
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
    return _RE_MULTI_SPACE.sub(" ", t).strip(" -–—|:") or (title or "").strip()


def _is_proxy_or_ssl_error(err_text):
    low = str(err_text or "").lower()
    return any(
        k in low
        for k in (
            "unexpected_eof_while_reading", "sslerror", "proxyerror",
            "unable to connect to proxy", "socks", "connection refused",
            "connection reset", "timed out",
        )
    )


def convert_video_to_mp3(video_path, mp3_path=None, bitrate=None):
    """تبدیل سریع و باکیفیت استودیویی برای ویس‌چت (320kbps / 48kHz استریو بدون پرش فریم)."""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)
    cmd = [
        "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0",
        "-i", video_path, "-vn",
        "-af", "aresample=48000:async=1:first_pts=0,highpass=f=25,alimiter=limit=0.95:attack=5:release=50",
        "-codec:a", "libmp3lame", "-b:a", br, "-compression_level", "7",
        "-ar", "48000", "-ac", "2", "-write_xing", "0", "-id3v2_version", "0",
        mp3_path,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=35)
    return mp3_path


def build_ffmpeg_filter(volume=100, speed=1.0, bass=0, treble=0):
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
    filters.extend(["aresample=48000:async=1:first_pts=0", "alimiter=limit=0.95:attack=5:release=50"])
    return ",".join(filters)


def apply_audio_effects(input_file, output_file, volume=100, speed=1.0, bass=0, treble=0, seek_sec=0, bitrate=None):
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)
    cmd = ["ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += [
        "-i", input_file, "-vn", "-af", af,
        "-codec:a", "libmp3lame", "-b:a", br, "-compression_level", "7",
        "-ar", "48000", "-ac", "2", "-write_xing", "0", "-id3v2_version", "0",
        output_file,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=35)
    return output_file


def apply_8d_ffmpeg(input_file, output_file=None, bitrate=None):
    """ساخت افکت 8D استودیویی با چرخش سینوسی استریو، بازکردن فضا و ریورب ملایم."""
    if not output_file:
        base, _ = os.path.splitext(input_file)
        output_file = f"{base}_8d.mp3"
    br = str(bitrate or DEFAULT_AUDIO_BITRATE)
    cmd = [
        "ffmpeg", "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "0",
        "-i", input_file, "-vn",
        "-af", (
            "highpass=f=25,apulsator=mode=sine:hz=0.125:amount=0.85,"
            "extrastereo=m=1.35,aecho=0.8:0.88:35:0.22,"
            "aresample=48000:async=1:first_pts=0,alimiter=limit=0.95:attack=5:release=50"
        ),
        "-codec:a", "libmp3lame", "-b:a", br, "-compression_level", "7",
        "-ar", "48000", "-ac", "2", "-write_xing", "0", "-id3v2_version", "0",
        output_file,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=40)
    return output_file


# ==================== کاتالوگ سبک (Deezer / iTunes / GFw Music) ====================
GFW_MUSIC_SEARCH_BASE = os.getenv("GFW_MUSIC_SEARCH_BASE", "https://api.gfwdev.ir/music/search").strip().rstrip("/")


def _get_gfw_music_search_key():
    return (os.getenv("GFW_MUSIC_SEARCH_API_KEY") or os.getenv("GFW_API_KEY") or "").strip()


def search_deezer_music(query, max_results=5):
    results = []
    try:
        url = f"https://api.deezer.com/search?q={urllib.parse.quote(query)}&limit={max_results}"
        data = _http_get_json(url, timeout=8, retries=1)
        for item in (data.get("data") or [])[:max_results]:
            title = (item.get("title") or "").strip()
            artist = ((item.get("artist") or {}).get("name") or "").strip()
            full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
            link = item.get("link") or item.get("preview") or ""
            if link:
                results.append({
                    "id": len(results) + 1, "title": full_title, "url": link,
                    "duration": int(item.get("duration") or 0), "source": "Deezer",
                })
    except Exception as e:
        print(f"[Deezer] {e}", flush=True)
    return results


def search_itunes_music(query, max_results=5):
    results = []
    try:
        url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit={max_results}"
        data = _http_get_json(url, timeout=8, retries=1)
        for item in (data.get("results") or [])[:max_results]:
            title = (item.get("trackName") or "").strip()
            artist = (item.get("artistName") or "").strip()
            full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
            link = item.get("trackViewUrl") or item.get("previewUrl") or ""
            if link:
                results.append({
                    "id": len(results) + 1, "title": full_title, "url": link,
                    "duration": int((item.get("trackTimeMillis") or 0) / 1000), "source": "iTunes",
                })
    except Exception as e:
        print(f"[iTunes] {e}", flush=True)
    return results


def search_gfw_music(query, max_results=5):
    api_key = _get_gfw_music_search_key()
    if not api_key:
        return []
    q_enc = urllib.parse.quote(query, safe="")
    k_enc = urllib.parse.quote(api_key, safe="")
    ep = f"{GFW_MUSIC_SEARCH_BASE}?q={q_enc}&apikey={k_enc}"
    data = _http_get_json(ep, headers={"Authorization": f"Bearer {api_key}", "X-API-Key": api_key}, timeout=7, retries=1)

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
                if isinstance(v, dict):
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
        artist = item.get("artist") or item.get("singer") or ""
        if isinstance(artist, dict):
            artist = artist.get("name") or ""
        artist = str(artist).strip()
        full_title = f"{artist} - {title}".strip(" -") if artist else (title or query)
        link = (
            item.get("url") or item.get("download_url") or item.get("audio_url")
            or item.get("mp3_url") or item.get("link") or ""
        )
        if full_title and link:
            results.append({
                "id": len(results) + 1, "title": full_title, "url": link,
                "duration": int(item.get("duration") or 0), "source": "GFw Music",
            })
    return results


def download_via_gfw_music(query_or_url, out_path=None):
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک خالی است.")
    title, duration = target, 0
    if target.startswith(("http://", "https://")) and "api.gfwdev.ir/music/download/" in target.lower():
        dl_url = target
    else:
        results = search_gfw_music(target, max_results=1)
        if not results:
            raise RuntimeError(f"نتیجه‌ای برای «{target}» پیدا نشد.")
        first = results[0]
        dl_url = first.get("url") or ""
        title = first.get("title") or target
        duration = int(first.get("duration") or 0)

    safe_id = abs(hash(dl_url)) % 10000000
    raw_file = os.path.join("downloads", f"gfw_m_{safe_id}.mp3")
    dest_mp3 = out_path or os.path.join("downloads", f"gfw_m_{safe_id}_ready.mp3")
    if _download_binary(dl_url, raw_file, timeout=10, retries=1, max_total_seconds=22):
        mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
        _safe_remove(raw_file, mp3_path)
        cleanup_downloads(keep_paths=[mp3_path])
        return {
            "title": str(title), "file": mp3_path, "url": dl_url,
            "duration": duration or get_audio_duration(mp3_path), "source": "GFw Music",
        }
    raise RuntimeError("دانلود فایل صوتی ناموفق بود.")


# ==================== جست‌وجو و دانلود مستقیم یوتیوب (بدون وب‌سرویس) ====================
def _search_youtube_html(query, max_results=5):
    """جست‌وجوی مستقیم و فوق‌سریع روی خود یوتیوب با gzip و فیلتر ویدیو."""
    headers = {
        "User-Agent": UA_DESKTOP,
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
        "Accept-Encoding": "gzip",
        "Cookie": "CONSENT=YES+cb.20240101-01-p0.en+FX+111; SOCS=CAI",
    }
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}&sp=EgIQAQ%3D%3D"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=6) as resp:
        page_html = _read_http_text(resp)

    results, seen = [], set()
    m = _RE_YT_INITIAL_DATA.search(page_html)
    if m:
        try:
            data = json.loads(m.group(1))
            sections = (
                data.get("contents", {})
                .get("twoColumnSearchResultsRenderer", {})
                .get("primaryContents", {})
                .get("sectionListRenderer", {})
                .get("contents", [])
            )
            for section in sections:
                for item in section.get("itemSectionRenderer", {}).get("contents", []):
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
                    for p in (int(x) for x in dur_text.split(":") if x.isdigit()):
                        duration = duration * 60 + p
                    results.append({
                        "id": len(results) + 1, "title": title,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "duration": duration, "source": "YouTube",
                    })
                    if len(results) >= max_results:
                        return results
        except Exception as e:
            print(f"[YT HTML Parse] {e}", flush=True)

    for vid in _RE_YT_VID_FALLBACK.findall(page_html):
        if vid in seen:
            continue
        seen.add(vid)
        results.append({
            "id": len(results) + 1, "title": query,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration": 0, "source": "YouTube",
        })
        if len(results) >= max_results:
            break
    return results


def _search_youtube_ytdlp_flat(query, max_results=5):
    opts = {
        "quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
        "skip_download": True, "socket_timeout": 7, "retries": 1,
        "extractor_args": {"youtube": {"player_client": ["android_vr", "ios"]}},
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{int(max_results)}:{query}", download=False)
    results = []
    for entry in (info or {}).get("entries") or []:
        if not isinstance(entry, dict):
            continue
        vid = entry.get("id") or _extract_yt_id(entry.get("url") or "")
        if not vid or len(str(vid)) != 11:
            continue
        results.append({
            "id": len(results) + 1,
            "title": (entry.get("title") or query).strip(),
            "url": f"https://www.youtube.com/watch?v={vid}",
            "duration": int(entry.get("duration") or 0),
            "source": "YouTube",
        })
        if len(results) >= max_results:
            break
    return results


def search_youtube_music(query, max_results=5):
    """جست‌وجوی مستقیم در یوتیوب با کش ۱۰ دقیقه‌ای (فقط HTML مستقیم + yt-dlp، بدون وب‌سرویس واسط)."""
    target = (query or "").strip()
    if not target:
        return []
    key = (target.lower(), int(max_results))
    now = time.time()
    cached = _YT_SEARCH_CACHE.get(key)
    if cached and cached[0] > now:
        return [dict(x) for x in cached[1]]

    for label, fn in (("HTML", _search_youtube_html), ("yt-dlp", _search_youtube_ytdlp_flat)):
        try:
            res = fn(target, max_results=max_results)
            if res:
                if len(_YT_SEARCH_CACHE) >= 128:
                    _YT_SEARCH_CACHE.clear()
                _YT_SEARCH_CACHE[key] = (now + 600, [dict(x) for x in res])
                print(f"[YouTube Search OK via {label}] {len(res)} results", flush=True)
                return res
        except Exception as e:
            print(f"[YouTube Search] {label} failed: {e}", flush=True)
    return []


def google_search_music(query, max_results=5):
    """جست‌وجوی عمومی (یوتیوب مستقیم -> GFw Music -> Deezer -> iTunes)."""
    for fn in (search_youtube_music, search_gfw_music, search_deezer_music, search_itunes_music):
        try:
            res = fn(query, max_results=max_results)
            if res:
                return res
        except Exception:
            pass
    return []


def _get_youtube_title_oembed(youtube_url):
    try:
        clean_url, _ = _canonical_youtube_url(youtube_url)
        ep = "https://www.youtube.com/oembed?url=" + urllib.parse.quote(clean_url, safe="") + "&format=json"
        data = _http_get_json(ep, timeout=4, retries=1)
        return (data.get("title") or "").strip() or None
    except Exception:
        return None


def _run_ytdlp_cli(target, out_prefix, use_cookies=False, clients=None, proxy_url="", timeout_sec=16):
    """اجرای yt-dlp در پراسس جداگانه با Kill قطعی در صورت رد شدن از timeout_sec."""
    os.makedirs("downloads", exist_ok=True)
    out_tmpl = os.path.join("downloads", f"{out_prefix}.%(ext)s")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--no-playlist", "--no-warnings", "--no-progress", "--force-ipv4", "--geo-bypass",
        "--socket-timeout", "6", "--retries", "1", "--fragment-retries", "1",
        "--concurrent-fragments", "4", "--http-chunk-size", "10M",
        "--no-simulate", "--print", "%(title)s|||%(duration)s",
        "-f", "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/18",
        "-o", out_tmpl,
    ]
    if clients:
        cmd += ["--extractor-args", f"youtube:player_client={','.join(clients)};skip=translated_subs"]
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
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        try:
            for entry in os.scandir("downloads"):
                if entry.is_file() and entry.name.startswith(out_prefix + "."):
                    _safe_remove(entry.path)
        except OSError:
            pass
        raise TimeoutError(f"مهلت دانلود yt-dlp ({timeout_sec}s) تمام شد.")

    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or proc.stdout or "").splitlines() if ln.strip()]
        raise RuntimeError(lines[-1][:220] if lines else f"yt-dlp error ({proc.returncode})")

    raw_file = None
    try:
        for entry in os.scandir("downloads"):
            if (
                entry.is_file()
                and entry.name.startswith(out_prefix + ".")
                and not entry.name.endswith((".part", ".ytdl", ".temp", ".json"))
                and entry.stat().st_size > 1024
            ):
                raw_file = entry.path
                break
    except OSError:
        pass
    if not raw_file:
        raise RuntimeError("فایل صوتی دانلودشده توسط yt-dlp یافت نشد.")

    title, duration = "", 0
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
    """دانلود مستقیم از یوتیوب با پراسس Killشونده yt-dlp و کش دیسک."""
    global _LAST_WORKING_YTDLP_STRATEGY
    target, vid_id = _canonical_youtube_url(youtube_url)
    if not target:
        raise RuntimeError("لینک یوتیوب خالی است.")
    vid_id = vid_id or f"yt_{abs(hash(target)) % 1000000}"
    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

    if os.path.exists(dest_mp3) and os.path.getsize(dest_mp3) > 10240:
        dur = get_audio_duration(dest_mp3)
        if dur > 0:
            return {
                "title": _get_youtube_title_oembed(target) or vid_id,
                "file": dest_mp3, "url": target, "duration": dur, "source": "YouTube (Cache)",
            }

    _ensure_cookies_file()
    has_cookies = os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0
    configured_proxy = _get_configured_proxy()

    all_strategies = []
    if has_cookies:
        all_strategies.append(("cookies+mweb/web", True, ["mweb", "web"]))
    all_strategies.extend([("android_vr", False, ["android_vr"]), ("ios", False, ["ios"])])

    now = time.time()
    strategies = [s for s in all_strategies if _YTDLP_STRATEGY_COOLDOWN.get(s[0], 0) <= now] or all_strategies
    if _LAST_WORKING_YTDLP_STRATEGY:
        strategies.sort(key=lambda s: 0 if s[0] == _LAST_WORKING_YTDLP_STRATEGY else 1)

    use_proxy = bool(configured_proxy)
    last_err = None
    started = time.monotonic()

    for label, use_cookies, clients in strategies[:2]:
        elapsed = time.monotonic() - started
        if elapsed >= max_seconds:
            break
        per_timeout = max(7, min(14, int(max_seconds - elapsed)))
        for attempt_proxy in ([True, False] if use_proxy else [False]):
            proxy_url = configured_proxy if attempt_proxy else ""
            out_prefix = f"{vid_id}_cli_{int(time.time() * 1000) % 100000}"
            try:
                raw_file, title, duration = _run_ytdlp_cli(
                    target, out_prefix, use_cookies=use_cookies,
                    clients=clients, proxy_url=proxy_url, timeout_sec=per_timeout,
                )
                mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
                _safe_remove(raw_file, mp3_path)
                cleanup_downloads(keep_paths=[mp3_path])
                _LAST_WORKING_YTDLP_STRATEGY = label
                _YTDLP_STRATEGY_COOLDOWN.pop(label, None)
                return {
                    "title": str(title or vid_id), "file": mp3_path, "url": target,
                    "duration": duration or get_audio_duration(mp3_path), "source": "YouTube",
                }
            except Exception as e:
                last_err = e
                if attempt_proxy and _is_proxy_or_ssl_error(e):
                    use_proxy = False
                    continue
                if any(k in str(e).lower() for k in ("sign in", "bot", "403", "forbidden", "timed out")):
                    _YTDLP_STRATEGY_COOLDOWN[label] = time.time() + 180
                break
    raise last_err or RuntimeError("دانلود مستقیم از یوتیوب ناموفق بود.")


def download_via_pytubefix(query_or_url, out_path=None):
    from pytubefix import YouTube
    target, vid_id = _canonical_youtube_url(query_or_url)
    if not target.startswith(("http://", "https://")):
        raise RuntimeError("لینک یوتیوب معتبر نیست.")
    last_err = None
    for client_name in ("ANDROID_VR", "IOS"):
        try:
            yt = YouTube(target, client=client_name)
            stream = yt.streams.filter(only_audio=True).order_by("abr").desc().first()
            if not stream:
                continue
            vid = getattr(yt, "video_id", None) or vid_id or f"ptf_{abs(hash(target)) % 1000000}"
            raw_file = os.path.join("downloads", f"ptf_{vid}.m4a")
            dest_mp3 = out_path or os.path.join("downloads", f"{vid}.mp3")
            stream_url = getattr(stream, "url", "") or ""
            if stream_url:
                _download_binary(stream_url, raw_file, timeout=8, retries=1, max_total_seconds=16)
            else:
                raw_file = stream.download(output_path="downloads", filename_prefix="ptf_")
            mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
            _safe_remove(raw_file, mp3_path)
            cleanup_downloads(keep_paths=[mp3_path])
            return {
                "title": yt.title or vid, "file": mp3_path, "url": target,
                "duration": int(yt.length or 0) or get_audio_duration(mp3_path), "source": "YouTube",
            }
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("دانلود با pytubefix ناموفق بود.")


def download_via_soundcloud_ytdlp(query, out_path=None):
    """دانلود سریع مستقیم از SoundCloud با yt-dlp (بدون خطای ربات)."""
    clean_q = _clean_music_query(query)
    if not clean_q:
        raise RuntimeError("نام آهنگ خالی است.")
    safe_id = abs(hash(clean_q)) % 10000000
    dest_mp3 = out_path or os.path.join("downloads", f"sc_{safe_id}_ready.mp3")
    if os.path.exists(dest_mp3) and os.path.getsize(dest_mp3) > 10240:
        dur = get_audio_duration(dest_mp3)
        if dur > 0:
            return {"title": clean_q, "file": dest_mp3, "url": "", "duration": dur, "source": "SoundCloud"}

    out_prefix = f"sc_{safe_id}_{int(time.time() * 1000) % 100000}"
    raw_file, title, duration = _run_ytdlp_cli(f"scsearch1:{clean_q}", out_prefix, timeout_sec=16)
    mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
    _safe_remove(raw_file, mp3_path)
    cleanup_downloads(keep_paths=[mp3_path])
    return {
        "title": str(title or clean_q), "file": mp3_path, "url": "",
        "duration": duration or get_audio_duration(mp3_path), "source": "SoundCloud",
    }


def download_audio(query_or_url, out_path=None, fallback_query=None):
    """دانلود سریع و هوشمند (سقف قطعی زیر ۴۵ ثانیه، بدون وب‌سرویس‌های خراب یوتیوب)."""
    global _LAST_WORKING_YT_LAYER
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک خالی است.")

    low = target.lower()
    if "youtube.com/" in low or "youtu.be/" in low:
        t_start = time.monotonic()
        clean_yt, vid_id = _canonical_youtube_url(target)
        cached_mp3 = out_path or (os.path.join("downloads", f"{vid_id}.mp3") if vid_id else None)
        if cached_mp3 and os.path.exists(cached_mp3) and os.path.getsize(cached_mp3) > 10240:
            dur = get_audio_duration(cached_mp3)
            if dur > 0:
                return {
                    "title": fallback_query or _get_youtube_title_oembed(clean_yt) or vid_id,
                    "file": cached_mp3, "url": clean_yt, "duration": dur, "source": "YouTube (Cache)",
                }

        layers = [
            ("yt-dlp", lambda: download_via_ytdlp(clean_yt, out_path=out_path, max_seconds=16)),
            ("pytubefix", lambda: _run_with_hard_timeout(lambda: download_via_pytubefix(clean_yt, out_path=out_path), 12)),
        ]
        now = time.time()
        active_layers = [l for l in layers if _YT_LAYER_COOLDOWN.get(l[0], 0) <= now] or layers
        if _LAST_WORKING_YT_LAYER:
            active_layers.sort(key=lambda x: 0 if x[0] == _LAST_WORKING_YT_LAYER else 1)

        errors = []
        for name, fn in active_layers:
            if (time.monotonic() - t_start) > 22:
                break
            try:
                res = fn()
                _LAST_WORKING_YT_LAYER = name
                _YT_LAYER_COOLDOWN.pop(name, None)
                return res
            except Exception as e:
                errors.append(f"{name}: {e}")
                _YT_LAYER_COOLDOWN[name] = time.time() + 240

        raw_title = _get_youtube_title_oembed(clean_yt) or ""
        candidates = []
        for q in (fallback_query, _clean_music_query(raw_title), raw_title):
            q = (q or "").strip()
            if q and q not in candidates:
                candidates.append(q)

        for cand in candidates[:2]:
            if (time.monotonic() - t_start) > 42:
                break
            if _get_gfw_music_search_key():
                try:
                    res = _run_with_hard_timeout(lambda: download_via_gfw_music(cand, out_path=out_path), 14)
                    res["source"] = "GFw Music"
                    return res
                except Exception:
                    pass
            try:
                res = download_via_soundcloud_ytdlp(cand, out_path=out_path)
                res["source"] = "SoundCloud"
                return res
            except Exception:
                pass
        raise RuntimeError("دانلود از یوتیوب در مهلت مجاز انجام نشد: " + " | ".join(errors[:2]))

    if _get_gfw_music_search_key():
        try:
            return _run_with_hard_timeout(lambda: download_via_gfw_music(target, out_path=out_path), 18)
        except Exception:
            pass
    return download_via_soundcloud_ytdlp(target, out_path=out_path)


# ==================== جست‌وجو و دانلود مستقیم گوگل (بدون وب‌سرویس) ====================
_GOOGLE_SKIP_DOMAINS = (
    "google.com", "googleusercontent.com", "gstatic.com", "googleapis.com",
    "accounts.google", "support.google", "policies.google", "maps.google",
    "webcache.googleusercontent", "translate.google", "w3.org", "schema.org",
)


def _is_valid_web_url(url):
    if not url or not str(url).startswith(("http://", "https://")):
        return False
    low = str(url).lower()
    if any(d in low for d in _GOOGLE_SKIP_DOMAINS):
        return False
    return not any(ext in low for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".ico"))


def _build_google_query(query):
    q = (query or "").strip()
    if not q:
        return ""
    if any(k in q.lower() for k in ("دانلود", "آهنگ", "موزیک", "mp3", "download", "music", "song")):
        return q
    return f"دانلود آهنگ {q}" if re.search(r"[\u0600-\u06FF]", q) else f"{q} mp3 download"


def _strip_tags(text):
    return _RE_MULTI_SPACE.sub(" ", html.unescape(_RE_HTML_TAGS.sub(" ", str(text or "")))).strip()


def _parse_google_html(page_html, orig_query, max_results=5):
    results, seen = [], set()
    patterns = (
        r'href="/url\?(?:[^"&]*&(?:amp;)?)?q=(https?://[^"&]+)(?:&amp;|&|")[^"]*"[^>]*>(.*?)</a>',
        r'<a[^>]+href="(https?://[^"]+)"[^>]*>.*?<h3[^>]*>(.*?)</h3>',
    )
    for idx_pat, pat in enumerate(patterns):
        for m in re.finditer(pat, page_html, re.I | re.S):
            raw_url = urllib.parse.unquote(html.unescape(m.group(1))) if idx_pat == 0 else html.unescape(m.group(1))
            title = _strip_tags(m.group(2))
            if not _is_valid_web_url(raw_url) or raw_url in seen:
                continue
            if len(title) < 3 or title.lower() in ("cached", "similar", "translate this page"):
                title = urllib.parse.urlparse(raw_url).netloc or orig_query
            seen.add(raw_url)
            results.append({
                "id": len(results) + 1, "title": title[:120], "url": raw_url,
                "duration": 0, "source": "Google", "query": orig_query,
            })
            if len(results) >= max_results:
                return results
    return results


def search_google_web_music(query, max_results=5):
    """جست‌وجوی مستقیم و انحصاری در خود گوگل (google.com/search) بدون هیچ وب‌سرویسی."""
    orig = (query or "").strip()
    if not orig:
        return []
    key = (orig.lower(), int(max_results))
    now = time.time()
    cached = _GOOGLE_SEARCH_CACHE.get(key)
    if cached and cached[0] > now:
        return [dict(x) for x in cached[1]]

    q_enc = urllib.parse.quote(_build_google_query(orig), safe="")
    num = max(10, int(max_results) * 2)
    base_cookie = "CONSENT=YES+cb.20240101-01-p0.fa+FX+111; SOCS=CAI"
    attempts = [
        (f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&gbv=1&num={num}", UA_DESKTOP),
        (f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&udm=14&num={num}", UA_DESKTOP),
        (f"https://www.google.com/search?q={q_enc}&hl=fa&gl=ir&gbv=1&num={num}", UA_MOBILE),
    ]

    captcha_hit, last_err = False, None
    for url, ua in attempts:
        headers = {
            "User-Agent": ua, "Accept-Encoding": "gzip",
            "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8", "Cookie": base_cookie,
        }
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=8) as resp:
                page_html = _read_http_text(resp)
            low = page_html.lower()
            if any(k in low for k in ("unusual traffic", "sorry/index", "g-recaptcha")):
                captcha_hit = True
                continue
            res = _parse_google_html(page_html, orig, max_results=max_results)
            if res:
                if len(_GOOGLE_SEARCH_CACHE) >= 128:
                    _GOOGLE_SEARCH_CACHE.clear()
                _GOOGLE_SEARCH_CACHE[key] = (now + 300, [dict(x) for x in res])
                return res
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429:
                captcha_hit = True
        except Exception as e:
            last_err = e

    if captcha_hit:
        raise RuntimeError("گوگل به‌صورت موقت روی آیپی سرور محدودیت امنیتی (کپچا) گذاشته است؛ لطفاً چند دقیقه بعد امتحان کنید.")
    if last_err:
        raise RuntimeError(f"اتصال مستقیم به گوگل ناموفق بود: {last_err}")
    return []


def _extract_mp3_from_webpage(page_url, timeout=10):
    headers = {"User-Agent": UA_DESKTOP, "Accept-Encoding": "gzip", "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"}
    with urllib.request.urlopen(urllib.request.Request(page_url, headers=headers), timeout=timeout) as resp:
        page_html = _read_http_text(resp).replace("\\/", "/")

    raw_matches = re.findall(r"""(?:https?:)?//[^\s"'<>\\]+\.(?:mp3|m4a|ogg)(?:\?[^\s"'<>\\]*)?""", page_html, re.I)
    for rel in re.findall(r"""(?:href|src)\s*=\s*["']([^"'#]+\.(?:mp3|m4a|ogg)(?:\?[^"']*)?)["']""", page_html, re.I):
        raw_matches.append(urllib.parse.urljoin(page_url, html.unescape(rel.strip())))

    candidates, seen = [], set()
    for raw in raw_matches:
        link = html.unescape(raw).strip()
        if link.startswith("//"):
            link = "https:" + link
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        seen.add(link)
        low = link.lower()
        score = (50 if ".mp3" in low else 35)
        score += 100 if "320" in low else 70 if "256" in low else 50 if "192" in low else 30 if "128" in low else 0
        if any(b in low for b in ("demo", "teaser", "preview", "sample", "ringtone", "intro", "promo")):
            score -= 120
        candidates.append((score, link))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def download_from_google_result(url, title="", query="", out_path=None):
    target_url = (url or "").strip()
    fallback_q = (query or _clean_music_query(title) or title or "").strip()
    low = target_url.lower()

    if "youtube.com/" in low or "youtu.be/" in low:
        try:
            return download_via_ytdlp(target_url, out_path=out_path)
        except Exception:
            return download_via_pytubefix(target_url, out_path=out_path)
    if "open.spotify.com/" in low or "spotify.link/" in low:
        return download_spotify_audio(target_url, out_path=out_path)

    direct_url = target_url if re.search(r"\.(?:mp3|m4a|ogg)(?:\?|$)", low) else _extract_mp3_from_webpage(target_url)
    if not direct_url:
        raise RuntimeError("لینک مستقیم فایل صوتی در این صفحه پیدا نشد.")

    safe_id = abs(hash(direct_url)) % 10000000
    raw_file = os.path.join("downloads", f"gweb_{safe_id}.mp3")
    dest_mp3 = out_path or os.path.join("downloads", f"gweb_{safe_id}_ready.mp3")
    if _download_binary(direct_url, raw_file, headers={"Referer": target_url}, timeout=15, retries=1, max_total_seconds=30):
        mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
        _safe_remove(raw_file, mp3_path)
        cleanup_downloads(keep_paths=[mp3_path])
        return {
            "title": (title or fallback_q).strip(), "file": mp3_path, "url": direct_url,
            "duration": get_audio_duration(mp3_path), "source": "Google",
        }
    raise RuntimeError("دانلود فایل صوتی از سایت یافت‌شده ناموفق بود.")


def download_first_from_google_results(results, query="", out_path=None):
    last_err = None
    for item in (results or [])[:5]:
        url = (item.get("url") or "").strip() if isinstance(item, dict) else ""
        if not url:
            continue
        try:
            return download_from_google_result(url, title=item.get("title") or query, query=query, out_path=out_path)
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("لینک مستقیم MP3 در نتایج گوگل پیدا نشد.")


# ==================== اسپاتیفای مستقیم (بدون وب‌سرویس) ====================
def resolve_spotify_metadata(spotify_url):
    """استخراج مستقیم عنوان و خواننده از لینک اسپاتیفای (oEmbed رسمی + متاتگ صفحه)."""
    url = (spotify_url or "").strip()
    if not url:
        return {"title": "", "artist": "", "full_title": "", "url": ""}
    headers = {"User-Agent": UA_DESKTOP, "Accept-Encoding": "gzip", "Accept-Language": "en-US,en;q=0.9"}
    if "spotify.link/" in url.lower():
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=8) as resp:
                url = resp.geturl() or url
        except Exception:
            pass

    m_tid = re.search(r"open\.spotify\.com/(?:intl-[a-z-]+/)?track/([A-Za-z0-9]+)", url, re.I)
    canonical = f"https://open.spotify.com/track/{m_tid.group(1)}" if m_tid else url
    title, artist = "", ""

    try:
        data = _http_get_json("https://open.spotify.com/oembed?url=" + urllib.parse.quote(canonical, safe=""), timeout=8, retries=1)
        title = (data.get("title") or "").strip()
        artist = (data.get("author_name") or "").strip()
    except Exception:
        pass

    if not title or not artist:
        pages = [canonical] + ([f"https://open.spotify.com/embed/track/{m_tid.group(1)}"] if m_tid else [])
        for page in pages:
            try:
                with urllib.request.urlopen(urllib.request.Request(page, headers=headers), timeout=8) as resp:
                    phtml = _read_http_text(resp)
                if not title:
                    m_og = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', phtml, re.I)
                    if m_og:
                        title = html.unescape(m_og.group(1)).strip()
                if not artist:
                    m_t = re.search(r"<title>(.*?)</title>", phtml, re.I | re.S)
                    if m_t:
                        m_by = re.search(r"^(.*?)\s*-\s*(?:song(?:\s+and\s+lyrics)?\s+by|Single\s+by)\s+(.*?)\s*\|\s*Spotify", html.unescape(m_t.group(1)).strip(), re.I)
                        if m_by:
                            title = title or m_by.group(1).strip()
                            artist = m_by.group(2).strip()
                if not artist:
                    m_d = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', phtml, re.I)
                    if m_d and "·" in m_d.group(1):
                        cand = html.unescape(m_d.group(1)).split("·", 1)[0].strip()
                        if cand and "listen to" not in cand.lower():
                            artist = cand
                if title and artist:
                    break
            except Exception:
                pass

    full_title = f"{artist} - {title}".strip(" -") if (artist and title and artist.lower() not in title.lower()) else (title or artist)
    return {"title": title, "artist": artist, "full_title": full_title, "url": canonical}


def download_spotify_audio(query_or_url, out_path=None):
    """پخش و دانلود مستقیم اسپاتیفای بدون هیچ وب‌سرویس خارجی."""
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک اسپاتیفای خالی است.")

    spotify_url, expected_dur = "", 0
    if "open.spotify.com/" in target.lower() or "spotify.link/" in target.lower():
        meta = resolve_spotify_metadata(target)
        spotify_url = meta.get("url") or target
        display_title = meta.get("full_title") or ""
        if not display_title:
            raise RuntimeError("نام آهنگ از لینک اسپاتیفای قابل خواندن نبود.")
        yt_queries = [f"{display_title} audio", display_title]
    else:
        display_title = target
        for fn in (search_deezer_music, search_itunes_music):
            items = fn(target, max_results=1)
            if items and items[0].get("title"):
                display_title = items[0]["title"].strip()
                expected_dur = int(items[0].get("duration") or 0)
                break
        yt_queries = list(dict.fromkeys([f"{display_title} audio", display_title, target]))

    errors = []
    # ۱) دانلود مستقیم از یوتیوب (بدون وب‌سرویس)
    yt_url = None
    for q in yt_queries[:2]:
        yt_res = search_youtube_music(q, max_results=1)
        if yt_res and yt_res[0].get("url"):
            yt_url = yt_res[0]["url"]
            break
    if yt_url:
        for name, fn in (
            ("yt-dlp", lambda: download_via_ytdlp(yt_url, out_path=out_path, max_seconds=16)),
            ("pytubefix", lambda: _run_with_hard_timeout(lambda: download_via_pytubefix(yt_url, out_path=out_path), 12)),
        ):
            try:
                res = fn()
                res.update({
                    "title": display_title or res.get("title") or target,
                    "url": spotify_url or yt_url,
                    "duration": int(res.get("duration") or expected_dur or 0) or get_audio_duration(res.get("file")),
                    "source": "Spotify",
                })
                return res
            except Exception as e:
                errors.append(f"{name}: {e}")

    # ۲) دانلود مستقیم از SoundCloud
    for sc_q in (display_title, target):
        try:
            res = download_via_soundcloud_ytdlp(sc_q, out_path=out_path)
            res.update({
                "title": display_title or res.get("title") or target,
                "url": spotify_url or "",
                "duration": int(res.get("duration") or expected_dur or 0) or get_audio_duration(res.get("file")),
                "source": "Spotify",
            })
            return res
        except Exception as e:
            errors.append(f"SoundCloud: {e}")

    # ۳) استخراج مستقیم MP3 از گوگل (مناسب آهنگ‌های فارسی)
    try:
        g_res = search_google_web_music(display_title, max_results=4)
        if g_res:
            res = download_first_from_google_results(g_res, query=display_title, out_path=out_path)
            res.update({"title": display_title or res.get("title") or target, "url": spotify_url, "source": "Spotify"})
            return res
    except Exception as e:
        errors.append(f"Google: {e}")

    raise RuntimeError(f"دانلود «{display_title}» از اسپاتیفای ناموفق بود: " + " | ".join(errors[:2]))


# ==================== بخش 8D (Parssource + FFmpeg Fallback) ====================
PARSSOURCE_SMUSIC_API = os.getenv("PARSSOURCE_SMUSIC_API", "https://apis.parssource.ir/smusic/").strip()
PARSSOURCE_8D_API = os.getenv("PARSSOURCE_8D_API", "https://apis.parssource.ir/audio-8D/").strip()
PARSSOURCE_TIMEOUT = float(os.getenv("PARSSOURCE_TIMEOUT", "7") or 7)
_PARSSOURCE_DOWN_UNTIL = 0.0


def _parssource_ok():
    return time.time() >= _PARSSOURCE_DOWN_UNTIL


def _mark_parssource_down():
    global _PARSSOURCE_DOWN_UNTIL
    _PARSSOURCE_DOWN_UNTIL = time.time() + 300


def _extract_parssource_link(item):
    if not isinstance(item, dict):
        return ""
    for k in ("dl_320", "link_320", "download_320", "mp3_320", "quality_320"):
        v = item.get(k)
        if isinstance(v, str) and v.startswith(("http://", "https://")):
            return v
    for k in ("links", "qualities", "downloads", "files", "download_url", "download", "mp3", "url"):
        v = item.get(k)
        if isinstance(v, str) and v.startswith(("http://", "https://")) and any(x in v.lower() for x in (".mp3", ".m4a", "download")):
            return v
        if isinstance(v, dict):
            for qk in ("320", "320kbps", "128", "128kbps", "high", "url", "link"):
                qv = v.get(qk)
                if isinstance(qv, str) and qv.startswith(("http://", "https://")):
                    return qv
        elif isinstance(v, list):
            for q in v:
                if isinstance(q, dict) and "320" in str(q.get("quality") or q.get("label") or ""):
                    u = q.get("url") or q.get("link") or q.get("download") or ""
                    if isinstance(u, str) and u.startswith(("http://", "https://")):
                        return u
            for q in v:
                if isinstance(q, dict):
                    u = q.get("url") or q.get("link") or q.get("download") or ""
                    if isinstance(u, str) and u.startswith(("http://", "https://")):
                        return u
    return _extract_media_url(item) or ""


def search_parssource_music(query, limit=5, page=1):
    if not _parssource_ok():
        return []
    q_enc = urllib.parse.quote((query or "").strip(), safe="")
    if not q_enc:
        return []
    try:
        data = _http_get_json(f"{PARSSOURCE_SMUSIC_API}?q={q_enc}&limit={int(limit)}&page={int(page)}", timeout=PARSSOURCE_TIMEOUT, retries=1)
    except Exception:
        _mark_parssource_down()
        return []

    items = data if isinstance(data, list) else []
    if isinstance(data, dict):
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
        artist = item.get("artist") or item.get("singer") or ""
        if isinstance(artist, dict):
            artist = artist.get("name") or ""
        full_title = f"{str(artist).strip()} - {title}".strip(" -") if str(artist).strip() else (title or query)
        dl_url = _extract_parssource_link(item)
        if dl_url:
            results.append({
                "id": len(results) + 1, "title": full_title, "url": dl_url,
                "duration": int(item.get("duration") or 0), "source": "Parssource smusic", "is_8d": True,
            })
    return results


def search_8d_music(query, limit=5, page=1):
    target = (query or "").strip()
    if not target:
        return []
    res = search_parssource_music(target, limit=limit, page=page)
    if res:
        return res
    for fn in (search_gfw_music, search_deezer_music, search_itunes_music, search_youtube_music):
        try:
            items = fn(target, max_results=limit)
            if items:
                for it in items:
                    it["is_8d"] = True
                return items
        except Exception:
            pass
    return []


def download_8d_audio(query_or_url, out_path=None):
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ یا لینک برای پخش 8D خالی است.")

    src_url, title, duration = "", target, 0
    if target.startswith(("http://", "https://")):
        src_url = target
    elif _parssource_ok():
        sm = search_parssource_music(target, limit=2, page=1)
        if sm:
            src_url, title, duration = sm[0]["url"], sm[0]["title"], int(sm[0].get("duration") or 0)

    # اولویت ۱: تبدیل با API 8D (اگر لینک مستقیم MP3 داریم و parssource سالم است)
    if _parssource_ok() and src_url.startswith(("http://", "https://")) and (".mp3" in src_url.lower() or "parssource" in src_url.lower()):
        try:
            ep = f"{PARSSOURCE_8D_API}?url={urllib.parse.quote(src_url, safe='')}"
            data = _http_get_json(ep, timeout=14, retries=1)
            dl_url = _extract_media_url(data)
            if dl_url:
                sid = abs(hash(dl_url)) % 10000000
                raw_file = os.path.join("downloads", f"8d_raw_{sid}.mp3")
                out_mp3 = out_path or os.path.join("downloads", f"8d_{sid}.mp3")
                if _download_binary(dl_url, raw_file, timeout=12, retries=1, max_total_seconds=25):
                    mp3_8d = convert_video_to_mp3(raw_file, out_mp3)
                    _safe_remove(raw_file, mp3_8d)
                    cleanup_downloads(keep_paths=[mp3_8d])
                    return {
                        "title": f"{title} (8D)", "file": mp3_8d, "url": src_url,
                        "duration": duration or get_audio_duration(mp3_8d), "source": "8D Audio",
                    }
        except Exception:
            _mark_parssource_down()

    # اولویت ۲: دانلود مستقیم لینک MP3 یا موتور دانلود و ساخت افکت 8D با FFmpeg
    src_file = ""
    if src_url.startswith(("http://", "https://")) and (".mp3" in src_url.lower() or "api.gfwdev.ir/music/download/" in src_url.lower()):
        sid = abs(hash(src_url)) % 10000000
        raw_file = os.path.join("downloads", f"sm_raw_{sid}.mp3")
        try:
            if _download_binary(src_url, raw_file, timeout=12, retries=1, max_total_seconds=24):
                src_file = raw_file
        except Exception:
            src_file = ""

    if not src_file:
        track = download_audio(target, out_path=out_path)
        src_file = track.get("file") or ""
        src_url = track.get("url") or src_url
        title = track.get("title") or title
        duration = int(track.get("duration") or duration)

    if not src_file or not os.path.exists(src_file):
        raise RuntimeError("فایل صوتی برای تبدیل به 8D آماده نشد.")

    base, _ = os.path.splitext(src_file)
    dest_8d = out_path or f"{base}_8d.mp3"
    if os.path.abspath(dest_8d) == os.path.abspath(src_file):
        dest_8d = f"{base}_8d.mp3"
    mp3_8d = apply_8d_ffmpeg(src_file, output_file=dest_8d)
    if os.path.basename(src_file).startswith("sm_raw_"):
        _safe_remove(src_file, mp3_8d)
    cleanup_downloads(keep_paths=[mp3_8d])
    return {
        "title": f"{title} (8D)", "file": mp3_8d, "url": src_url,
        "duration": duration or get_audio_duration(mp3_8d), "source": "8D Audio",
    }
