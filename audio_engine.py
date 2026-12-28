import os
import subprocess
import yt_dlp

os.makedirs("downloads", exist_ok=True)


def _base_ydl_opts():
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
    }


def convert_video_to_mp3(video_path, mp3_path=None):
    """تبدیل فایل ویدیو به MP3 با ffmpeg"""
    if not mp3_path:
        base, _ = os.path.splitext(video_path)
        mp3_path = f"{base}.mp3"

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn",           # حذف تصویر ویدیو
        "-ab", "192k",   # کیفیت صدا
        "-ar", "44100",
        mp3_path,
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return mp3_path


def google_search_music(query, max_results=5):
    """جست‌وجوی آهنگ در یوتیوب با yt-dlp"""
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
                        "duration": entry.get("duration") or 0,
                    })
    except Exception as e:
        print("YouTube Search Error:", e, flush=True)
    return results


def download_video_and_convert(query_or_url, out_path=None):
    """دانلود فیلم از یوتیوب و تبدیل آن به MP3 بدون وب‌سرویس"""
    target = (
        query_or_url
        if query_or_url.startswith(("http://", "https://"))
        else f"ytsearch1:{query_or_url}"
    )

    ydl_opts = _base_ydl_opts()
    ydl_opts.update({
        # اولویت با ویدیوی کامل mp4 یا بهترین فرمت موجود
        "format": "best[ext=mp4]/best/bestaudio",
        "outtmpl": os.path.join("downloads", "%(id)s.%(ext)s"),
    })

    # اگر در Railway کوکی گذاشته‌اید، خودکار استفاده می‌شود
    cookies_file = "cookies.txt"
    if os.path.exists(cookies_file) and os.path.getsize(cookies_file) > 0:
        ydl_opts["cookiefile"] = cookies_file

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(target, download=True)
        if isinstance(info, dict) and "entries" in info:
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise RuntimeError("ویدیویی در یوتیوب پیدا نشد.")
            info = entries[0]

        video_path = ydl.prepare_filename(info)
        vid_id = info.get("id", "music")
        title = info.get("title") or query_or_url
        url = info.get("webpage_url") or query_or_url
        duration = info.get("duration") or 0

    dest_mp3 = out_path or os.path.join("downloads", f"{vid_id}.mp3")
    mp3_path = convert_video_to_mp3(video_path, dest_mp3)

    # حذف فایل ویدیوی موقت پس از تبدیل
    if os.path.exists(video_path) and os.path.abspath(video_path) != os.path.abspath(mp3_path):
        try:
            os.remove(video_path)
        except OSError:
            pass

    return {
        "title": title,
        "file": mp3_path,
        "url": url,
        "duration": duration,
    }


def _download_soundcloud_fallback(query_or_url, out_path=None):
    """پشتیبان خودکار: دانلود از ساندکلاد در صورت مسدود بودن یوتیوب روی سرور"""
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
                raise RuntimeError("نتیجه‌ای در ساندکلاد پیدا نشد.")
            info = entries[0]
        vid_id = info.get("id", "music")
        title = info.get("title") or query_or_url
        url = info.get("webpage_url") or query_or_url
        duration = info.get("duration") or 0
        mp3_path = os.path.join("downloads", f"{vid_id}.mp3")
        file_path = out_path if (out_path and os.path.exists(out_path)) else mp3_path
        return {"title": title, "file": file_path, "url": url, "duration": duration}


def download_audio(query_or_url, out_path=None):
    """ابتدا دانلود ویدیو از یوتیوب و تبدیل به MP3؛ در صورت خطا سوییچ خودکار به ساندکلاد"""
    try:
        return download_video_and_convert(query_or_url, out_path)
    except Exception as e:
        print("YouTube Video Download Error (falling back to SoundCloud):", e, flush=True)
        return _download_soundcloud_fallback(query_or_url, out_path)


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
    
