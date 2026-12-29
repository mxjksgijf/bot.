import json
import os
import re
import subprocess
import urllib.parse
import urllib.error
import urllib.request
import yt_dlp

os.makedirs("downloads", exist_ok=True)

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


def _base_ydl_opts(use_cookies=True, player_clients=None):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "source_address": "0.0.0.0",
        "geo_bypass": True,
        "retries": 2,
        "fragment_retries": 2,
        "file_access_retries": 1,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    extractor_args = {}
    if player_clients:
        extractor_args["youtube"] = {
            "player_client": player_clients
        }

    pot_url = os.getenv("POT_SERVER_URL", "").strip()
    if pot_url:
        print(f"[DEBUG POT] POT_SERVER_URL loaded: {pot_url}", flush=True)
        extractor_args["youtubepot-bgutilhttp"] = {
            "base_url": [pot_url]
        }
    else:
        print("[DEBUG POT] POT_SERVER_URL is EMPTY or NOT SET!", flush=True)

    if extractor_args:
        opts["extractor_args"] = extractor_args
        print(f"[DEBUG POT] extractor_args = {extractor_args}", flush=True)

    if use_cookies:
        _ensure_cookies_file()
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            opts["cookiefile"] = COOKIES_FILE
    return opts


def convert_video_to_mp3(video_path, mp3_path=None, bitrate="128k"):
    """تبدیل سبک و استاندارد فایل صوتی برای ویس‌چت (رفع خش و قطع و وصلی)"""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",
        "-af", "alimiter=limit=0.95",
        "-ab", str(bitrate),
        "-ar", "48000",
        "-ac", "2",
        mp3_path,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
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


def search_parssource_music(query, max_results=5):
    """جست‌وجوی آهنگ با وب‌سرویس رایگان apis.parssource.ir/smusic/ (بدون نیاز به API Key)."""
    q = (query or "").strip()
    if not q:
        return []
    results = []
    try:
        base = PARSSOURCE_MUSIC_BASE
        sep = "&" if "?" in base else "?"
        api_url = f"{base}{sep}q={urllib.parse.quote(q)}"
        data = _http_get_json(api_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}, timeout=15)

        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            for k in ("results", "data", "items", "songs", "tracks", "result", "music", "musics"):
                v = data.get(k)
                if isinstance(v, list) and v:
                    items = v
                    break
                elif isinstance(v, dict):
                    for kk in ("results", "items", "songs", "tracks", "musics"):
                        if isinstance(v.get(kk), list) and v.get(kk):
                            items = v[kk]
                            break
                    if not items:
                        items = [v]
                    break
            if not items:
                items = [data]

        for item in items[:max_results]:
            if not isinstance(item, dict):
                continue
            dl_url, title, duration = _extract_parssource_track(item, fallback_title=q)
            if dl_url:
                results.append({
                    "id": len(results) + 1,
                    "title": str(title or q),
                    "url": dl_url,
                    "duration": int(duration or 0),
                    "source": "ParsSource",
                    "preview": dl_url if str(dl_url).lower().endswith(".mp3") else "",
                })
    except Exception as e:
        print(f"ParsSource Search Error: {e}", flush=True)
    return results


def google_search_music(query, max_results=5):
    """دستور سرچ:
    1) جست‌وجو با ParsSource API (apis.parssource.ir/smusic/)
    2) Fallback به Deezer API
    3) Fallback به iTunes Search API
    4) Fallback به MusicBrainz API
    """
    results = search_parssource_music(query, max_results=max_results)
    if results:
        print(f"Search OK via ParsSource: {len(results)} results", flush=True)
        return results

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


def _http_get_json(url, headers=None, timeout=25):
    req_headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    safe_url = _mask_secret_url(url)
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


def _download_binary(url, dest_path, headers=None, timeout=90):
    req_headers = {"User-Agent": "Mozilla/5.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest_path, "wb") as out_f:
        out_f.write(resp.read())
    return os.path.exists(dest_path) and os.path.getsize(dest_path) > 1024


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
        f"{GFW_MUSIC_SEARCH_BASE}?q={q_enc}&key={k_enc}",
        f"{GFW_MUSIC_SEARCH_BASE}?query={q_enc}&key={k_enc}",
        f"{GFW_MUSIC_SEARCH_BASE}?q={q_enc}&apikey={k_enc}",
        f"{GFW_MUSIC_SEARCH_BASE}?q={q_enc}",
    ]

    last_err = None
    for ep in endpoints:
        try:
            print(f"[GFw Music Search] Trying {ep}...", flush=True)
            data = _http_get_json(ep, headers=headers, timeout=20)
            items = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                for k in ("results", "data", "items", "tracks", "songs", "result"):
                    v = data.get(k)
                    if isinstance(v, list):
                        items = v
                        break
                    elif isinstance(v, dict):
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
            print(f"[GFw Music Search] Failed on {ep}: {e}", flush=True)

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
    ep = f"{base_https}/youtube?url={u_enc}&api_key={k_enc}"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }

    print(f"[GFw YouTube] Calling {base_https}/youtube?url={youtube_url}&api_key=***", flush=True)
    data = _http_get_json(ep, headers=headers, timeout=35)
    dl_url, api_title, api_dur = _extract_gfw_yt_audio(data)
    if not dl_url:
        raise RuntimeError(f"GFw YouTube پاسخ بدون لینک صوتی داد: {str(data)[:220]}")

    vid_id_match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", youtube_url)
    vid_id = vid_id_match.group(1) if vid_id_match else f"gfw_yt_{abs(hash(youtube_url)) % 1000000}"
    title = api_title or vid_id
    duration = api_dur or 0

    raw_audio = os.path.join("downloads", f"{vid_id}_gfw.m4a")
    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")

    if _download_binary(dl_url, raw_audio, headers={"User-Agent": "Mozilla/5.0"}, timeout=90):
        mp3_path = convert_video_to_mp3(raw_audio, dest_mp3)
        if os.path.exists(raw_audio) and os.path.abspath(raw_audio) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_audio)
            except OSError:
                pass
        print(f"[GFw YouTube OK] {title} -> {mp3_path}", flush=True)
        return {
            "title": str(title),
            "file": mp3_path,
            "url": youtube_url,
            "duration": duration,
        }

    raise RuntimeError("دانلود فایل صوتی از لینک دریافتی GFw YouTube ناموفق بود.")

def download_via_cobalt(youtube_url, out_path=None):
    """Fallback دانلود صوتی از یوتیوب با Cobalt API."""
    env_url = os.getenv("COBALT_API_URL", "").strip().rstrip("/")
    instances = []
    if env_url:
        instances.append(env_url)
    for pub in ("https://api.cobalt.tools",):
        if pub not in instances:
            instances.append(pub)

    payload = json.dumps({
        "url": youtube_url,
        "downloadMode": "audio",
        "audioFormat": "mp3",
        "audioBitrate": "128",
    }).encode("utf-8")

    last_err = None
    for base in instances:
        api_url = base if base.endswith("/") else f"{base}/"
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

                dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(dl_req, timeout=60) as dl_resp, open(dest_mp3, "wb") as out_f:
                    out_f.write(dl_resp.read())

                if os.path.exists(dest_mp3) and os.path.getsize(dest_mp3) > 1024:
                    title = data.get("filename") or vid_id
                    print(f"[Cobalt] Download OK: {dest_mp3} ({os.path.getsize(dest_mp3)} bytes)", flush=True)
                    return {
                        "title": title,
                        "file": dest_mp3,
                        "url": youtube_url,
                        "duration": 0,
                    }
            else:
                last_err = RuntimeError(f"Cobalt status={status}: {data}")
                print(f"[Cobalt] Unexpected response from {base}: {last_err}", flush=True)
        except Exception as e:
            last_err = e
            print(f"[Cobalt] Failed on {base}: {e}", flush=True)

    raise last_err or RuntimeError("دانلود از طریق Cobalt API ناموفق بود.")


def download_via_pytubefix(query_or_url, out_path=None):
    """دانلود صوتی از یوتیوب با کتابخانه pytubefix (جایگزین yt-dlp)."""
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
    for client_name in ("WEB", "ANDROID", "IOS"):
        try:
            yt = YouTube(watch_url, client=client_name)
            stream = yt.streams.filter(only_audio=True).order_by("abr").desc().first()
            if not stream:
                last_err = RuntimeError(f"استریم صوتی در pytubefix ({client_name}) پیدا نشد.")
                continue

            os.makedirs("downloads", exist_ok=True)
            raw_file = stream.download(output_path="downloads", filename_prefix="ptf_")
            dest_mp3 = out_path or os.path.join("downloads", f"{yt.video_id}.mp3")
            mp3_path = convert_video_to_mp3(raw_file, dest_mp3)

            if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
                try:
                    os.remove(raw_file)
                except OSError:
                    pass

            print(f"[pytubefix OK] ({client_name}) {yt.title} -> {mp3_path}", flush=True)
            return {
                "title": yt.title or target,
                "file": mp3_path,
                "url": yt.watch_url,
                "duration": int(yt.length or 0),
            }
        except Exception as e:
            last_err = e
            print(f"[pytubefix] ({client_name}) failed: {e}", flush=True)

    raise last_err or RuntimeError("دانلود از طریق pytubefix ناموفق بود.")


PARSSOURCE_MUSIC_BASE = os.getenv("PARSSOURCE_MUSIC_BASE", "https://apis.parssource.ir/smusic/").strip()


def _extract_parssource_track(data, fallback_title=""):
    """استخراج بهترین لینک دانلود MP3 (اولویت با ۱۲۸، سپس ۳۲۰) از ساختارهای مختلف JSON در apis.parssource.ir."""
    def _pick_url_from_dict(d):
        if not isinstance(d, dict):
            return None
        # اولویت با کلیدهای کیفیت 128
        for k in ("128", "mp3_128", "link_128", "url_128", "dl_128", "quality_128", "audio_128"):
            v = d.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                return v
        # اولویت بعدی: کیفیت 320
        for k in ("320", "mp3_320", "link_320", "url_320", "dl_320", "quality_320", "audio_320"):
            v = d.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                return v
        # کلیدهای مستقیم دانلود
        for k in ("download_url", "mp3_url", "audio_url", "dl", "download", "mp3", "url", "link", "file", "src"):
            v = d.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                low = v.lower()
                if any(ext in low for ext in (".mp3", ".m4a", ".ogg", ".wav", "download", "audio")) or k in ("download_url", "mp3_url", "audio_url", "dl", "mp3"):
                    return v
        # جست‌وجو داخل دیکشنری‌های تو در تو (مثل links, downloads, qualities)
        for k in ("links", "downloads", "qualities", "download_links", "files", "audio"):
            v = d.get(k)
            if isinstance(v, dict):
                found = _pick_url_from_dict(v)
                if found:
                    return found
            elif isinstance(v, list):
                # سعی برای پیدا کردن 128 سپس 320 سپس اولین لینک
                for pref in ("128", "320", ""):
                    for item in v:
                        if isinstance(item, dict):
                            q = str(item.get("quality") or item.get("bitrate") or item.get("label") or "")
                            u = item.get("url") or item.get("link") or item.get("download_url")
                            if isinstance(u, str) and u.startswith(("http://", "https://")):
                                if not pref or pref in q or pref in u:
                                    return u
                        elif isinstance(item, str) and item.startswith(("http://", "https://")) and (not pref or pref in item):
                            return item
        return None

    def _get_title(d):
        if not isinstance(d, dict):
            return fallback_title
        t = (d.get("title") or d.get("name") or d.get("song") or d.get("track") or "").strip()
        a = d.get("artist") or d.get("singer") or ""
        if isinstance(a, dict):
            a = (a.get("name") or "").strip()
        else:
            a = str(a).strip()
        if a and t and a.lower() not in t.lower():
            return f"{a} - {t}"
        return t or fallback_title

    candidates = []
    if isinstance(data, list):
        candidates = data
    elif isinstance(data, dict):
        for k in ("results", "data", "items", "songs", "tracks", "result", "music", "musics"):
            v = data.get(k)
            if isinstance(v, list) and v:
                candidates = v
                break
            elif isinstance(v, dict):
                candidates.append(v)
                for kk in ("results", "items", "songs", "tracks", "musics"):
                    if isinstance(v.get(kk), list) and v.get(kk):
                        candidates = v[kk]
                        break
        if not candidates:
            candidates = [data]

    for item in candidates:
        dl_url = _pick_url_from_dict(item)
        if dl_url:
            dur = 0
            if isinstance(item, dict):
                try:
                    dur = int(item.get("duration") or 0)
                except (ValueError, TypeError):
                    dur = 0
            return dl_url, _get_title(item), dur

    # آخرین تلاش: جست‌وجوی بازگشتی برای اولین لینک mp3
    def _find_any_mp3(obj):
        if isinstance(obj, str) and obj.startswith(("http://", "https://")) and ".mp3" in obj.lower():
            return obj
        if isinstance(obj, dict):
            for v in obj.values():
                f = _find_any_mp3(v)
                if f:
                    return f
        if isinstance(obj, list):
            for v in obj:
                f = _find_any_mp3(v)
                if f:
                    return f
        return None

    return _find_any_mp3(data), fallback_title, 0


def download_via_parssource(query, out_path=None):
    """دانلود مستقیم MP3 از وب‌سرویس رایگان apis.parssource.ir/smusic/ (بدون محدودیت ربات یوتیوب)."""
    q = (query or "").strip()
    if not q:
        raise RuntimeError("نام آهنگ برای جست‌وجو در ParsSource خالی است.")

    base = PARSSOURCE_MUSIC_BASE
    sep = "&" if "?" in base else "?"
    api_url = f"{base}{sep}q={urllib.parse.quote(q)}"

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }

    print(f"[ParsSource] Calling {api_url}", flush=True)
    data = _http_get_json(api_url, headers=headers, timeout=25)
    dl_url, title, duration = _extract_parssource_track(data, fallback_title=q)
    if not dl_url:
        raise RuntimeError(f"ParsSource پاسخ بدون لینک دانلود MP3 داد: {str(data)[:220]}")

    safe_id = abs(hash(dl_url)) % 10000000
    raw_file = os.path.join("downloads", f"ps_{safe_id}.mp3")
    dest_mp3 = out_path or os.path.join("downloads", f"ps_{safe_id}_ready.mp3")

    if _download_binary(dl_url, raw_file, headers={"User-Agent": "Mozilla/5.0"}, timeout=90):
        mp3_path = convert_video_to_mp3(raw_file, dest_mp3)
        if os.path.exists(raw_file) and os.path.abspath(raw_file) != os.path.abspath(mp3_path):
            try:
                os.remove(raw_file)
            except OSError:
                pass
        print(f"[ParsSource OK] {title} -> {mp3_path}", flush=True)
        return {
            "title": str(title),
            "file": mp3_path,
            "url": dl_url,
            "duration": duration,
        }

    raise RuntimeError("دانلود فایل صوتی از لینک دریافتی ParsSource ناموفق بود.")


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


def download_audio(query_or_url, out_path=None):
    """دانلود و پخش فقط از وب‌سرویس ParsSource (اولین نتیجه)."""
    target = (query_or_url or "").strip()
    if not target:
        raise RuntimeError("نام آهنگ خالی است.")

    print(f"[ParsSource ONLY] Searching and downloading first result for: {target}", flush=True)
    return download_via_parssource(target, out_path=out_path)

def build_ffmpeg_filter(volume=100, speed=1.0, bass=0, treble=0):
    vol = max(1, min(200, volume)) / 100.0
    spd = max(0.5, min(5.0, speed))
    bass_db = (max(0, min(100, bass)) / 100.0) * 15
    treble_db = (max(0, min(100, treble)) / 100.0) * 15

    filters = [f"volume={vol}"]
    if spd != 1.0:
        rem = spd
        while rem > 2.0:
            filters.append("atempo=2.0")
            rem /= 2.0
        filters.append(f"atempo={rem:.2f}")
    if bass_db > 0:
        filters.append(f"bass=g={bass_db:.1f}")
    if treble_db > 0:
        filters.append(f"treble=g={treble_db:.1f}")
    filters.append("alimiter=limit=0.95")
    return ",".join(filters)


def apply_audio_effects(input_file, output_file, volume=100, speed=1.0, bass=0, treble=0, seek_sec=0, bitrate="128k"):
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    cmd = ["ffmpeg", "-y"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += ["-i", input_file, "-af", af, "-ab", str(bitrate), "-ar", "48000", "-ac", "2", output_file]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_file
