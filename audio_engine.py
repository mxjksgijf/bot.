import os
import re
import subprocess
import yt_dlp

os.makedirs("downloads", exist_ok=True)

def _get_cookies_path():
    # اگر متغیر محیطی COOKIES_TXT در Railway تنظیم شده باشد، آن را در فایل cookies.txt ذخیره می‌کند
    cookies_env = os.getenv("COOKIES_TXT", "").strip()
    if cookies_env:
        try:
            with open("cookies.txt", "w", encoding="utf-8", newline="\n") as f:
                f.write(cookies_env)
            return "cookies.txt"
        except Exception as e:
            print("Failed to write cookies.txt from COOKIES_TXT:", e, flush=True)

    if os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0:
        return "cookies.txt"
    return None

def _base_ydl_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
    }
    cookie_file = _get_cookies_path()
    if cookie_file:
        opts["cookiefile"] = cookie_file
    return opts

def google_search_music(query, max_results=5):
    """جست‌وجوی آهنگ در یوتیوب با yt-dlp و پشتیبانی از cookies.txt / COOKIES_TXT"""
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
                url = entry.get("url") or entry.get("webpage_url")
                if url and not url.startswith("http"):
                    url = f"https://www.youtube.com/watch?v={url}"
                title = entry.get("title") or query
                if url:
                    results.append({
                        "id": i,
                        "title": title,
                        "url": url,
                        "duration": entry.get("duration") or 0,
                    })
    except Exception as e:
        print("YouTube Search Error:", e, flush=True)
    return results

def download_audio(query_or_url, out_path=None):
    """دانلود صوت از یوتیوب با yt-dlp و پشتیبانی از cookies.txt / COOKIES_TXT"""
    target = query_or_url if query_or_url.startswith(("http://", "https://")) else f"ytsearch1:{query_or_url}"
    outtmpl = out_path if out_path else os.path.join("downloads", "%(id)s.%(ext)s")

    ydl_opts = _base_ydl_opts()
    ydl_opts.update({
        "format": "bestaudio[ext=m4a]/bestaudio/best",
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
                raise RuntimeError("نتیجه‌ای در یوتیوب پیدا نشد.")
            info = entries[0]

        vid_id = info.get("id", "music")
        title = info.get("title") or query_or_url
        url = info.get("webpage_url") or query_or_url
        duration = info.get("duration") or 0

        mp3_path = os.path.join("downloads", f"{vid_id}.mp3")
        if out_path and os.path.exists(out_path):
            file_path = out_path
        elif os.path.exists(mp3_path):
            file_path = mp3_path
        else:
            prepared = ydl.prepare_filename(info)
            base, _ = os.path.splitext(prepared)
            file_path = base + ".mp3" if os.path.exists(base + ".mp3") else prepared

        return {
            "title": title,
            "file": file_path,
            "url": url,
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
