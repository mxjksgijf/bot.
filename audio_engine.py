import os
import re
import subprocess
import urllib.parse
import requests
import yt_dlp

os.makedirs("downloads", exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7"
}

def _safe_filename(name):
    return re.sub(r'[\\/*?:"<>|]+', "_", name).strip()[:60] or "music"

def is_spotify_url(text):
    """بررسی اینکه متن ورودی یک لینک اسپاتیفای است یا نه"""
    return bool(re.match(r'^https?://(open\.)?spotify\.com/(intl-[a-z-]+/)?track/', text.strip(), re.IGNORECASE))

def resolve_spotify_query(spotify_url):
    """استخراج نام آهنگ و خواننده از لینک اسپاتیفای بدون نیاز به API Key"""
    clean_url = spotify_url.strip().split("?")[0]
    title = None
    artist = None

    # روش ۱: استفاده از oEmbed عمومی اسپاتیفای
    try:
        oembed_url = f"https://open.spotify.com/oembed?url={urllib.parse.quote(clean_url, safe='')}"
        resp = requests.get(oembed_url, headers=HEADERS, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            title = data.get("title")
    except Exception as e:
        print("Spotify oEmbed error:", e)

    # روش ۲: استخراج عنوان و خواننده از متاتگ‌های صفحه HTML (برای دقت بیشتر روی اسم خواننده)
    try:
        resp = requests.get(clean_url, headers=HEADERS, timeout=10)
        if resp.status_code == 200:
            html = resp.text
            if not title:
                og_title = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE)
                if og_title:
                    title = og_title.group(1).strip()
            og_desc = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', html, re.IGNORECASE)
            if og_desc:
                desc = og_desc.group(1).strip()
                if "·" in desc:
                    artist = desc.split("·")[0].strip()
    except Exception as e:
        print("Spotify HTML parse error:", e)

    if title and artist and artist.lower() not in title.lower():
        return f"{title} {artist}"
    if title:
        return title
    raise RuntimeError("نتوانستم نام آهنگ را از لینک اسپاتیفای استخراج کنم.")

def search_yt_dlp(query, max_results=5, source="ytsearch"):
    """جست‌وجو در یوتیوب (ytsearch) یا ساندکلاد (scsearch) با yt-dlp"""
    results = []
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"{source}{max_results}:{query}", download=False)
            entries = info.get("entries") or [] if isinstance(info, dict) else []
            for i, entry in enumerate(entries, start=1):
                if not entry:
                    continue
                url = entry.get("url") or entry.get("webpage_url")
                if url and not url.startswith("http") and entry.get("id"):
                    url = f"https://www.youtube.com/watch?v={entry['id']}"
                title = entry.get("title") or query
                if url:
                    results.append({"id": i, "title": title, "url": url})
    except Exception as e:
        print(f"yt-dlp search error ({source}):", e)
    return results

def google_search_music(query, max_results=5):
    """اول جست‌وجو در یوتیوب، در صورت نبود نتیجه در ساندکلاد (مناسب برای Railway)"""
    results = search_yt_dlp(query, max_results=max_results, source="ytsearch")
    if results:
        return results
    return search_yt_dlp(query, max_results=max_results, source="scsearch")

def download_audio(query_or_url, out_path=None):
    """جست‌وجو و دانلود صدا با yt-dlp (با پشتیبانی از لینک اسپاتیفای، یوتیوب و ساندکلاد)"""
    target = query_or_url.strip()

    # اگر لینک اسپاتیفای باشد، ابتدا نام آهنگ و خواننده را استخراج کرده و به جست‌وجو تبدیل می‌کنیم
    if is_spotify_url(target):
        target = resolve_spotify_query(target)

    if not target.startswith(("http://", "https://")):
        results = google_search_music(target, max_results=1)
        if not results:
            raise RuntimeError("نتیجه‌ای در یوتیوب یا ساندکلاد پیدا نشد.")
        target = results[0]["url"]
        fallback_title = results[0]["title"]
    else:
        fallback_title = "music"

    safe_title = _safe_filename(fallback_title)
    out_tmpl = out_path if out_path else os.path.join("downloads", f"{safe_title}.%(ext)s")

    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_tmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }
        ],
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target, download=True)
            title = info.get("title") or fallback_title
            duration = info.get("duration") or 0
            downloaded_path = ydl.prepare_filename(info)
            mp3_path = os.path.splitext(downloaded_path)[0] + ".mp3"
            final_file = mp3_path if os.path.exists(mp3_path) else downloaded_path
            return {
                "title": title,
                "file": final_file,
                "url": info.get("webpage_url") or target,
                "duration": duration,
            }
    except Exception:
        # تلاش دوم بدون تبدیل FFmpeg (اگر ffmpeg روی سرور نصب نباشد)
        ydl_opts_nofm = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": out_tmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts_nofm) as ydl:
            info = ydl.extract_info(target, download=True)
            title = info.get("title") or fallback_title
            duration = info.get("duration") or 0
            final_file = ydl.prepare_filename(info)
            return {
                "title": title,
                "file": final_file,
                "url": info.get("webpage_url") or target,
                "duration": duration,
            }

def build_ffmpeg_filter(volume=100, speed=1.0, bass=0, treble=0):
    """ساخت فیلتر FFmpeg برای کنترل ولوم، سرعت، بیس و تریبل"""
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
    """خروجی گرفتن از فایل صوتی با افکت‌های انتخاب‌شده"""
    af = build_ffmpeg_filter(volume, speed, bass, treble)
    cmd = ["ffmpeg", "-y"]
    if seek_sec > 0:
        cmd += ["-ss", str(seek_sec)]
    cmd += ["-i", input_file, "-af", af, output_file]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_file
