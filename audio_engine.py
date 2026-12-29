import json
import os
import re
import subprocess
import urllib.parse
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
        "retries": 5,
        "fragment_retries": 5,
        "file_access_retries": 3,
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


def convert_video_to_mp3(video_path, mp3_path=None, bitrate="192k"):
    """تبدیل فایل ویدیو/صدا به MP3 با ffmpeg"""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",
        "-ab", str(bitrate),
        "-ar", "44100",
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


def google_search_music(query, max_results=5):
    """دستور سرچ:
    1) جست‌وجو با Deezer API (بدون نیاز به API Key و بدون محدودیت دیتاسنتر)
    2) Fallback به iTunes Search API
    3) Fallback به MusicBrainz API
    """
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



def download_via_cobalt(youtube_url, out_path=None):
    """Fallback دانلود صوتی از یوتیوب با Cobalt API (بدون نیاز به کوکی یا اکانت تلگرام).
    از متغیر محیطی COBALT_API_URL (در صورت تنظیم) استفاده می‌کند؛ در غیر این صورت
    چند سرور عمومی شناخته‌شده Cobalt را به ترتیب امتحان می‌کند.
    """
    env_url = os.getenv("COBALT_API_URL", "").strip().rstrip("/")
    instances = []
    if env_url:
        instances.append(env_url)
    # سرورهای عمومی Cobalt (در صورت محدودیت یکی، بعدی تست می‌شود)
    for pub in ("https://api.cobalt.tools",):
        if pub not in instances:
            instances.append(pub)

    payload = json.dumps({
        "url": youtube_url,
        "downloadMode": "audio",
        "audioFormat": "mp3",
        "audioBitrate": "192",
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


def download_audio(query_or_url, out_path=None):
    """دستور پخش: جست‌وجو و دانلود فقط از یوتیوب (تا ۵ نتیجه اول).
    اگر یک نتیجه DRM داشته باشد یا خطا بدهد، خودکار سراغ نتیجه بعدی می‌رود.
    """
    is_url = query_or_url.startswith(("http://", "https://"))
    search_target = query_or_url if is_url else f"ytsearch5:{query_or_url}"

    fmt_audio = "bestaudio/best/best*"
    fmt_any = "bestaudio/best/bv*+ba/b/best*/worst"
    attempts = [
        (True, ["tv"], fmt_any),
        (True, ["ios", "android"], fmt_any),
        (True, ["android", "tv"], fmt_any),
        (True, ["mweb", "tv"], fmt_any),
        (True, ["tv", "web_safari", "web", "mweb", "android"], fmt_any),
        (True, ["web", "web_safari"], fmt_audio),
        (False, ["ios", "android", "tv"], fmt_any),
        (True, None, fmt_any),
        (False, None, fmt_any),
    ]

    info = None
    video_path = None
    last_error = None

    # ابتدا لیست لینک‌های نتایج (حداکثر ۵ مورد) را می‌گیریم
    candidate_urls = []
    if is_url:
        candidate_urls = [query_or_url]
    else:
        for use_cookies in (True, False):
            search_opts = _base_ydl_opts(use_cookies=use_cookies)
            search_opts.update({"extract_flat": "in_playlist"})
            try:
                print(f"Searching YouTube (ytsearch5, cookies={use_cookies}) for: {query_or_url}", flush=True)
                with yt_dlp.YoutubeDL(search_opts) as ydl:
                    res = ydl.extract_info(search_target, download=False)
                    entries = [e for e in (res.get("entries") or []) if e]
                    for e in entries:
                        vid_url = e.get("url") or e.get("webpage_url")
                        if vid_url:
                            if not vid_url.startswith("http"):
                                vid_url = f"https://www.youtube.com/watch?v={vid_url}"
                            candidate_urls.append(vid_url)
                if candidate_urls:
                    print(f"Found {len(candidate_urls)} YouTube candidates.", flush=True)
                    break
            except Exception as e:
                last_error = e
                print(f"YouTube search failed (cookies={use_cookies}): {e}", flush=True)

        if not candidate_urls:
            candidate_urls = [search_target]

    # روی هر نتیجه به ترتیب تلاش می‌کنیم؛ در صورت DRM یا خطا، سراغ بعدی می‌رویم
    for idx, target in enumerate(candidate_urls, start=1):
        print(f"--- Candidate {idx}/{len(candidate_urls)}: {target} ---", flush=True)
        drm_blocked = False
        for use_cookies, clients, attempt_fmt in attempts:
            ydl_opts = _base_ydl_opts(use_cookies=use_cookies, player_clients=clients)
            ydl_opts.update({
                "format": attempt_fmt,
                "outtmpl": os.path.join("downloads", "%(id)s.%(ext)s"),
            })
            label = f"cookies={use_cookies}, clients={clients or 'default'}"
            try:
                print(f"Trying YouTube yt-dlp ({label}) on {target}...", flush=True)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    extracted = ydl.extract_info(target, download=True)
                    if isinstance(extracted, dict) and "entries" in extracted:
                        entries = [e for e in (extracted.get("entries") or []) if e]
                        if not entries:
                            raise RuntimeError("ویدیویی در یوتیوب پیدا نشد.")
                        extracted = entries[0]
                    video_path = ydl.prepare_filename(extracted)
                    info = extracted
                print(f"YouTube yt-dlp OK ({label}) [candidate {idx}]", flush=True)
                break
            except Exception as e:
                last_error = e
                err_str = str(e)
                print(f"YouTube yt-dlp failed ({label}): {err_str}", flush=True)
                if "DRM protected" in err_str:
                    drm_blocked = True
                    print(f"DRM error on ({label}) for candidate {idx}; trying next client...", flush=True)

        if info is not None and video_path:
            break
        if idx < len(candidate_urls):
            print(f"Candidate {idx} failed on all clients; trying next candidate...", flush=True)

    if info is None or not video_path:
        ytdlp_error = last_error
        # Fallback به Cobalt API در صورت شکست yt-dlp (مثلاً خطای DRM یا not a bot)
        cobalt_candidates = [u for u in candidate_urls if u.startswith(("http://", "https://"))]
        if cobalt_candidates:
            print(f"All yt-dlp attempts failed; trying Cobalt API fallback on {len(cobalt_candidates)} candidate(s)...", flush=True)
            for c_url in cobalt_candidates:
                try:
                    return download_via_cobalt(c_url, out_path=out_path)
                except Exception as c_err:
                    print(f"[Cobalt] Candidate failed ({c_url}): {c_err}", flush=True)
        raise ytdlp_error or RuntimeError("دانلود از یوتیوب ناموفق بود.")

    vid_id = info.get("id", "music")
    title = info.get("title") or query_or_url
    url = info.get("webpage_url") or query_or_url
    duration = info.get("duration") or 0

    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")
    mp3_path = convert_video_to_mp3(video_path, dest_mp3)

    if os.path.exists(video_path) and os.path.abspath(video_path) != os.path.abspath(mp3_path):
        try:
            os.remove(video_path)
        except OSError:
            pass

    print(f"YT Video -> MP3 OK: {title} ({mp3_path})", flush=True)
    return {
        "title": title,
        "file": mp3_path,
        "url": url,
        "duration": duration,
    }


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
    return ",".join(filters)


def apply_audio_effects(input_file, output_file, volume=100, speed=1.0, bass=0, treble=0, seek_sec=0, bitrate="192k"):
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    cmd = ["ffmpeg", "-y"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += ["-i", input_file, "-af", af, "-ab", str(bitrate), "-ar", "44100", output_file]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_file
