"""A YouTube video's audio, for the page's beat: the m4a track YouTube already serves (no ffmpeg),
one video only (a playlist link takes just the video it points at), at most MAX_SECONDS long.
When the video has subtitles they come too, laid on the beat grid as yt_import.py lays them.

    fetch(url) → {"name", "audio" (base64), "lyrics"?: {bpm, offset, startBar, beats, how}, "note"?}
                                         raises ValueError with a message for the writer

The grid needs the tempo and a downbeat from the audio (librosa, numpy and ffmpeg), so that part
runs in the project's .venv:

    .venv/Scripts/python tools/youtube.py <info.json> <audio file>   → the lyrics as JSON
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accounts  # noqa: E402
import songs  # noqa: E402
import yt_import  # noqa: E402

MAX_SECONDS = 15 * 60
HOSTS = ("youtube.com", "youtu.be")
UTF8 = {**os.environ, "PYTHONIOENCODING": "utf-8"}   # yt-dlp and the .venv step print UTF-8, not the Windows code page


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
                              capture_output=True, text=True, encoding="utf-8", env=UTF8, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("YouTube 太久沒回應") from None
    if done.returncode != 0:
        raise ValueError("yt-dlp 失敗：" + (done.stderr.strip().splitlines() or ["?"])[-1])
    return done.stdout


def fetch(url: str) -> dict:
    url = check_url(url)
    info = json.loads(run(["-J", "--", url], 60).strip().splitlines()[-1])
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise ValueError("直播抓不了")
    if (info.get("duration") or 0) > MAX_SECONDS:
        raise ValueError(f"影片超過 {MAX_SECONDS // 60} 分鐘")
    title = re.sub(r"\s+", " ", songs.BAD.sub("_", yt_import.clean_title(info.get("title")))).strip(" .")[:80]
    out = {"name": (title or info.get("id") or "youtube") + ".m4a"}
    with tempfile.TemporaryDirectory(prefix="yt-beat-") as tmp:
        audio = Path(tmp) / "audio.m4a"
        try:
            run(["-f", "bestaudio[ext=m4a]", "-o", str(audio), "--", url], 600)
        except ValueError as error:
            if "format is not available" in str(error):
                raise ValueError("這支影片沒有 m4a 音軌") from None
            raise
        if not audio.is_file():
            raise ValueError("沒下載到音檔")
        out["audio"] = base64.b64encode(audio.read_bytes()).decode("ascii")
        if yt_import.pick_subtitles(info):
            (Path(tmp) / "info.json").write_text(json.dumps(info), encoding="utf-8")
            out.update(lyrics_in_venv(Path(tmp) / "info.json", audio))
    return out


def lyrics_in_venv(info: Path, audio: Path) -> dict:
    """{"lyrics"} or {"note"} saying why the subtitles were left out."""
    python = accounts.venv_program(yt_import.ROOT, "python")
    if not python.exists():
        return {"note": "影片有字幕，但沒有裝對拍子用的套件（.venv 裡的 librosa），沒放歌詞"}
    try:
        done = subprocess.run([str(python), __file__, str(info), str(audio)],
                              capture_output=True, text=True, encoding="utf-8", env=UTF8, timeout=300)
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, IndexError, AttributeError, json.JSONDecodeError):
        return {"note": "影片有字幕，但排到拍子上時失敗了，沒放歌詞"}


def lyrics(info: dict, audio: Path) -> dict:
    """The subtitles on the grid: {"lyrics": {bpm, offset, startBar, beats, how}} or {"note"}."""
    kind, lang, url = yt_import.pick_subtitles(info)
    lines, wordwise = yt_import.parse_json3(yt_import.download_json(url))
    if not any(lines):
        return {"note": "影片的字幕裡沒有字，沒放歌詞"}
    env = None
    bpm = yt_import.bpm_from_text(info.get("title"), info.get("description"))
    if not bpm:
        env, sr, hop = yt_import.onset_envelope(audio)
        try:
            bpm, _ = yt_import.detect_bpm(env, sr, hop)
        except yt_import.Stop:
            return {"note": "影片有字幕，但測不出穩定的 BPM，沒放歌詞"}
    if env is None:
        env, sr, hop = yt_import.onset_envelope(audio)
    offset, _, _ = yt_import.best_phase(env, hop / sr, bpm)
    song, _, _, _ = yt_import.build_song("", bpm, offset, "", lines)
    how = ("人工字幕" if kind == "manual" else "自動字幕") + f" {lang}" + ("，逐字對時" if wordwise else "")
    return {"lyrics": {"bpm": song["bpm"], "offset": song["offset"], "startBar": song["startBar"],
                       "beats": song["beats"], "how": how}}


if __name__ == "__main__":
    try:
        print(json.dumps(lyrics(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), Path(sys.argv[2])),
                         ensure_ascii=False))
    except Exception as error:  # a subtitle track that will not load or parse
        print(json.dumps({"note": f"影片有字幕，但讀不了（{error}）"}, ensure_ascii=False))
