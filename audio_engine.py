import os
import re
import subprocess
import requests
import yt_dlp

os.makedirs("downloads", exist_ok=True)

RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
RAPIDAPI_HOST = os.getenv("RAPIDAPI_HOST", "youtube-mp36.p.rapidapi.com").strip()


def _base_ydl_opts():
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }


def _extract_video_id(url):
    """استخراج آیدی ۱۱ کاراکتری ویدیوی یوتیوب از لینک"""
    patterns = [
        r"(?:v=|\/)([0-9A-Za-z_-]{11}).*",
        r"youtu\.be\/([0-9A-Za-z_-]{11})",
        r"shorts\/([0-9A-Za-z_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def google_search_music(query, max_results=5):
    """جست‌وجوی آهنگ در یوتیوب با yt-dlp (بدون دانلود و بدون نیاز به کوکی)"""
    results = []
    search_query = f"ytsearch{max_results}:{query}"
    ydl_opts = _base_ydl_opts()
    ydl_opts.update({
        "extract_flat": True,
        "skip_download": True,
    })
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_query, download=False)
            entries = info.get("entries") or [] if isinstance(info, dict) else []
            for i, entry in enumerate(entries, start=1):
                if not isinstance(entry, dict):
                    continue
                vid_id = entry.get("id")
                url = entry.get("url") or entry.get("webpage_url")
                if url and not url.startswith("http"):
                    url = f"https://www.youtube.com/watch?v={url}"
                elif not url and vid_id:
                    url = f"https://www.youtube.com/watch?v={vid_id}"
                title = entry.get("title") or query
                if url:
                    results.append({
                        "id": i,
                        "title": title,
                        "url": url,
                        "video_id": vid_id or _extract_video_id(url),
                        "duration": entry.get("duration") or 0,
                    })
    except Exception as e:
        print("YouTube Search Error:", e, flush=True)
    return results


def _download_via_rapidapi(video_id, title, out_path=None):
    """دریافت لینک مستقیم MP3 از RapidAPI و دانلود فایل"""
    if not RAPIDAPI_KEY:
        raise RuntimeError("متغیر RAPIDAPI_KEY در Railway تنظیم نشده است.")

    api_url = f"https://{RAPIDAPI_HOST}/dl"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": RAPIDAPI_HOST,
    }
    resp = requests.get(api_url, headers=headers, params={"id": video_id}, timeout=25)
    resp.raise_for_status()
    data = resp.json()

    mp3_link = data.get("link")
    api_title = data.get("title") or title
    if not mp3_link:
        msg = data.get("msg") or data.get("status") or "لینک MP3 از RapidAPI دریافت نشد."
        raise RuntimeError(f"RapidAPI Error: {msg}")

    dest = out_path or os.path.join("downloads", f"{video_id}.mp3")
    with requests.get(mp3_link, stream=True, timeout=45) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

    if not os.path.exists(dest) or os.path.getsize(dest) < 10_000:
        raise RuntimeError("فایل صوتی دانلودشده از RapidAPI معتبر نیست.")

    return {
        "title": api_title,
        "file": dest,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "duration": data.get("duration") or 0,
    }


def _download_soundcloud_fallback(query_or_url, out_path=None):
    """پشتیبان: دانلود از ساندکلاد در صورت خطا در RapidAPI"""
    target = (
        query_or_url
        if query_or_url.startswith(("http://", "https://"))
        else f"scsearch1:{query_or_url}"
    )
    outtmpl = out_path if out_path else os.path.join("downloads", "%(id)s.%(ext)s")
    ydl_opts = _base_ydl_opts()
    ydl_opts.update({
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    })
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(target, download=True)
        if isinstance(info, dict) and "entries" in info:
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise RuntimeError("نتیجه‌ای پیدا نشد.")
            info = entries[0]
        vid_id = info.get("id", "music")
        title = info.get("title") or query_or_url
        url = info.get("webpage_url") or query_or_url
        duration = info.get("duration") or 0
        mp3_path = os.path.join("downloads", f"{vid_id}.mp3")
        file_path = out_path if (out_path and os.path.exists(out_path)) else mp3_path
        return {"title": title, "file": file_path, "url": url, "duration": duration}


def download_audio(query_or_url, out_path=None):
    """ابتدا سرچ در یوتیوب و دانلود از RapidAPI؛ در صورت خطا، ساندکلاد به عنوان پشتیبان"""
    video_id = None
    title = query_or_url

    if query_or_url.startswith(("http://", "https://")):
        video_id = _extract_video_id(query_or_url)
    else:
        results = google_search_music(query_or_url, max_results=1)
        if results:
            video_id = results[0].get("video_id") or _extract_video_id(results[0]["url"])
            title = results[0].get("title") or query_or_url

    if video_id and RAPIDAPI_KEY:
        try:
            return _download_via_rapidapi(video_id, title, out_path)
        except Exception as e:
            print("RapidAPI Download Error (falling back to SoundCloud):", e, flush=True)

    return _download_soundcloud_fallback(query_or_url, out_path)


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
