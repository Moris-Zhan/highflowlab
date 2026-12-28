"""A YouTube video's audio, for the page's beat: the m4a track YouTube already serves (no ffmpeg),
one video only (a playlist link takes just the video it points at), at most MAX_SECONDS long.

    audio(url) → (file name, bytes)      raises ValueError with a message for the writer
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import songs
import yt_import

MAX_SECONDS = 15 * 60
HOSTS = ("youtube.com", "youtu.be")


def check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url if "://" in url else "https://" + url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not any(host == h or host.endswith("." + h) for h in HOSTS):
        raise ValueError("這不是 YouTube 的連結")
    return parts.geturl()


def run(args: list, timeout: int) -> str:
    try:
        program = yt_import.ytdlp()
    except yt_import.Stop:
        raise ValueError("沒有裝 yt-dlp（專案 .venv 裡）") from None
    try:
        done = subprocess.run([program, "--quiet", "--no-warnings", "--no-playlist", *args],
                              capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("YouTube 太久沒回應") from None
    if done.returncode != 0:
        raise ValueError("yt-dlp 失敗：" + (done.stderr.strip().splitlines() or ["?"])[-1])
    return done.stdout


def audio(url: str):
    url = check_url(url)
    info = json.loads(run(["-J", "--", url], 60).strip().splitlines()[-1])
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise ValueError("直播抓不了")
    if (info.get("duration") or 0) > MAX_SECONDS:
        raise ValueError(f"影片超過 {MAX_SECONDS // 60} 分鐘")
    with tempfile.TemporaryDirectory(prefix="yt-beat-") as tmp:
        out = Path(tmp) / "audio.m4a"
        try:
            run(["-f", "bestaudio[ext=m4a]", "-o", str(out), "--", url], 600)
        except ValueError as error:
            if "format is not available" in str(error):
                raise ValueError("這支影片沒有 m4a 音軌") from None
            raise
        if not out.is_file():
            raise ValueError("沒下載到音檔")
        data = out.read_bytes()
    title = re.sub(r"\s+", " ", songs.BAD.sub("_", yt_import.clean_title(info.get("title")))).strip(" .")[:80]
    return (title or info.get("id") or "youtube") + ".m4a", data
