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
    }
    if player_clients:
        opts["extractor_args"] = {
            "youtube": {
                "player_client": player_clients
            }
        }
    if use_cookies:
        _ensure_cookies_file()
        if os.path.exists(COOKIES_FILE) and os.path.getsize(COOKIES_FILE) > 0:
            opts["cookiefile"] = COOKIES_FILE
    return opts


def _web_search_google(query, max_results=5):
    """جست‌وجو در کل گوگل (و در صورت محدودیت گوگل روی IP سرور، DuckDuckGo)."""
    results = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
    }

    # ۱) جست‌وجوی مستقیم در گوگل
    try:
        g_url = f"https://www.google.com/search?q={urllib.parse.quote(query)}&num={max_results}"
        req = urllib.request.Request(g_url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        for m in re.finditer(r'href="/url\?q=(https?://[^"&]+)&amp;', html):
            url = urllib.parse.unquote(m.group(1))
            if any(skip in url for skip in ("google.com", "gstatic.com", "googleusercontent.com", "schema.org")):
                continue
            if not any(r["url"] == url for r in results):
                results.append({"id": len(results) + 1, "title": query, "url": url, "duration": 0})
            if len(results) >= max_results:
                return results
    except Exception as e:
        print(f"Google Search Error: {e}", flush=True)

    # ۲) Fallback جست‌وجوی وب با DuckDuckGo HTML
    if not results:
        try:
            d_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
            req = urllib.request.Request(d_url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="ignore")

            for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
                raw_href = m.group(1)
                raw_title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
                if "uddg=" in raw_href:
                    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(raw_href).query)
                    url = parsed.get("uddg", [raw_href])[0]
                else:
                    url = raw_href
                if not url.startswith("http"):
                    continue
                if not any(r["url"] == url for r in results):
                    results.append({
                        "id": len(results) + 1,
                        "title": raw_title or query,
                        "url": url,
                        "duration": 0,
                    })
                if len(results) >= max_results:
                    return results
        except Exception as e:
            print(f"Fallback Web Search Error: {e}", flush=True)

    return results


def convert_video_to_mp3(video_path, mp3_path=None):
    """تبدیل فایل ویدیو/صدا به MP3 با ffmpeg"""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",
        "-ab", "192k",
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


def google_search_music(query, max_results=5):
    """دستور سرچ:
    1) جست‌وجو با Deezer API (بدون نیاز به API Key و بدون محدودیت دیتاسنتر)
    2) Fallback به iTunes Search API
    3) Fallback نهایی به گوگل / DuckDuckGo
    """
    results = search_deezer_music(query, max_results=max_results)
    if results:
        print(f"Search OK via Deezer: {len(results)} results", flush=True)
        return results

    results = search_itunes_music(query, max_results=max_results)
    if results:
        print(f"Search OK via iTunes: {len(results)} results", flush=True)
        return results

    print("Deezer & iTunes empty; falling back to Google web search...", flush=True)
    return _web_search_google(query, max_results=max_results)


def download_audio(query_or_url, out_path=None):
    """دستور پخش: جست‌وجو و دانلود از یوتیوب (اول با کوکی، در صورت خطا بدون کوکی)
    و تبدیل فیلم/فایل به MP3 و حذف فایل اولیه.
    """
    target = (
        query_or_url
        if query_or_url.startswith(("http://", "https://"))
        else f"ytsearch1:{query_or_url}"
    )

    # اول تلاش برای گرفتن ویدیوی mp4 (برای تبدیل به موزیک)، سپس bestaudio/best
    attempts = [
        (True, None, "best[ext=mp4]/bestaudio/best"),
        (True, ["mweb", "tv", "android"], "best[ext=mp4]/bestaudio/best"),
        (False, None, "best[ext=mp4]/bestaudio/best"),
        (False, ["android", "tv", "mweb"], "best[ext=mp4]/bestaudio/best"),
    ]

    info = None
    video_path = None
    last_error = None

    for use_cookies, clients, fmt in attempts:
        ydl_opts = _base_ydl_opts(use_cookies=use_cookies, player_clients=clients)
        ydl_opts.update({
            "format": fmt,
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
            print(f"YouTube yt-dlp OK ({label})", flush=True)
            break
        except Exception as e:
            last_error = e
            print(f"YouTube yt-dlp failed ({label}): {e}", flush=True)

    if info is None or not video_path:
        raise last_error or RuntimeError("دانلود از یوتیوب ناموفق بود.")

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


def apply_audio_effects(input_file, output_file, volume=100, speed=1.0, bass=0, treble=0, seek_sec=0):
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    cmd = ["ffmpeg", "-y"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += ["-i", input_file, "-af", af, output_file]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_file
