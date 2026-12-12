"""Media storage, ffprobe checks, platform fit evaluation and ffmpeg conversion."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .config import localdata_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def ffprobe_path() -> str | None:
    return shutil.which("ffprobe")


def tools_available() -> bool:
    return bool(ffmpeg_path() and ffprobe_path())


# ------------------------------------------------------------------ probe ---

def _fps(rate: str | None) -> float | None:
    if not rate or "/" not in rate:
        return None
    num, den = rate.split("/", 1)
    try:
        return round(float(num) / float(den), 2) if float(den) else None
    except ValueError:
        return None


def aspect_label(w: int, h: int) -> str:
    if not w or not h:
        return "unknown"
    r = w / h
    known = {"9:16": 9 / 16, "16:9": 16 / 9, "1:1": 1.0, "4:5": 0.8, "5:4": 1.25, "4:3": 4 / 3, "3:4": 0.75, "21:9": 21 / 9}
    for label, value in known.items():
        if abs(r - value) < 0.012:
            return label
    return f"{r:.2f}:1"


def parse_probe(data: dict, size: int, ext: str) -> dict:
    """Turn ffprobe -show_format -show_streams JSON into the fields CrossPost needs."""
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    info = {
        "size": size,
        "ext": ext.lower().lstrip("."),
        "duration": None,
        "width": None, "height": None, "fps": None,
        "vcodec": None, "vprofile": None, "pix_fmt": None,
        "acodec": None, "sample_rate": None, "channels": None,
        "has_video": video is not None, "has_audio": audio is not None,
        "aspect": "unknown",
    }
    try:
        info["duration"] = float(fmt.get("duration") or (video or {}).get("duration"))
    except (TypeError, ValueError):
        pass
    if video:
        w, h = int(video.get("width", 0)), int(video.get("height", 0))
        rotation = 0
        for sd in video.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(float(sd["rotation"]))
        rotation = rotation or int(float((video.get("tags") or {}).get("rotate", 0) or 0))
        if abs(rotation) % 180 == 90:
            w, h = h, w
        info.update(
            width=w, height=h, fps=_fps(video.get("avg_frame_rate")) or _fps(video.get("r_frame_rate")),
            vcodec=video.get("codec_name"), vprofile=video.get("profile"), pix_fmt=video.get("pix_fmt"),
            aspect=aspect_label(w, h),
        )
    if audio:
        info["acodec"] = audio.get("codec_name")
        try:
            info["sample_rate"] = int(audio.get("sample_rate"))
        except (TypeError, ValueError):
            pass
        info["channels"] = audio.get("channels")
    return info


def probe(path: Path | str) -> dict | None:
    """Returns None when ffprobe is missing (checks are then skipped with a notice)."""
    exe = ffprobe_path()
    if not exe:
        return None
    path = Path(path)
    proc = subprocess.run(
        [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
    )
    if proc.returncode != 0:
        raise ValueError("This file could not be read as a video.")
    return parse_probe(json.loads(proc.stdout or "{}"), path.stat().st_size, path.suffix)


# ----------------------------------------------------------------- checks ---

MB = 1024 * 1024


def _fmt_dur(s: float) -> str:
    return f"{int(s // 60)}:{int(s % 60):02d}"


def evaluate(info: dict | None) -> dict:
    """Per platform fit: status ok / warn / bad / unknown with human readable notes."""
    if not info:
        return {p: {"status": "unknown", "notes": [{"level": "info", "text": "Checks skipped: FFmpeg is not installed."}]}
                for p in ("youtube", "instagram", "facebook")}
    out = {}
    for name, fn in (("youtube", _check_youtube), ("instagram", _check_instagram), ("facebook", _check_facebook)):
        notes: list[dict] = []
        if not info["has_video"]:
            notes.append({"level": "bad", "text": "No video stream found in this file."})
        else:
            fn(info, notes)
        level = "bad" if any(n["level"] == "bad" for n in notes) else "warn" if any(n["level"] == "warn" for n in notes) else "ok"
        out[name] = {"status": level, "notes": notes}
    return out


def _check_youtube(i: dict, notes: list) -> None:
    d = i["duration"] or 0
    if i["size"] > 256 * 1024 * MB:  # 256 GB
        notes.append({"level": "bad", "text": "Over YouTube's 256 GB file limit."})
    short = i["height"] >= i["width"] and d <= 180
    if short:
        notes.append({"level": "info", "text": "Square or vertical and 3 minutes or less: YouTube will treat it as a Short."})
    elif i["height"] >= i["width"]:
        notes.append({"level": "info", "text": "Vertical but over 3 minutes: posts as a normal video, not a Short."})


def _check_instagram(i: dict, notes: list) -> None:
    d = i["duration"] or 0
    if d < 3:
        notes.append({"level": "bad", "text": f"Too short ({d:.1f} s). Reels need at least 3 seconds."})
    if d > 900:
        notes.append({"level": "bad", "text": f"Too long ({_fmt_dur(d)}). Reels allow up to 15 minutes."})
    if i["size"] > 300 * MB:
        notes.append({"level": "bad", "text": f"File is {i['size'] / MB:.0f} MB. The limit is 300 MB."})
    if i["ext"] not in ("mp4", "mov"):
        notes.append({"level": "bad", "text": f".{i['ext']} files are not accepted. Use MP4 or MOV."})
    if i["vcodec"] not in ("h264", "hevc"):
        notes.append({"level": "bad", "text": f"Video codec {i['vcodec']} is not accepted. Use H.264 or HEVC."})
    if i["width"] > 1920:
        notes.append({"level": "bad", "text": f"{i['width']} px wide. The maximum is 1920."})
    if i["fps"] and not (23 <= i["fps"] <= 60):
        notes.append({"level": "bad", "text": f"{i['fps']:g} fps is outside the 23 to 60 range."})
    if i["sample_rate"] and i["sample_rate"] > 48000:
        notes.append({"level": "bad", "text": f"Audio is {i['sample_rate'] // 1000} kHz. The maximum is 48 kHz."})
    if i["has_audio"] and i["acodec"] != "aac":
        notes.append({"level": "warn", "text": f"Audio is {i['acodec']}. AAC is recommended."})
    if i["aspect"] != "9:16":
        notes.append({"level": "warn", "text": f"Aspect ratio is {i['aspect']}. 9:16 is recommended and may be cropped."})


def _check_facebook(i: dict, notes: list) -> None:
    d = i["duration"] or 0
    if d < 3:
        notes.append({"level": "bad", "text": f"Too short ({d:.1f} s). Reels need at least 3 seconds."})
    elif d > 90:
        notes.append({"level": "warn", "text": f"{_fmt_dur(d)} is over 90 s, so it will post as a normal Page video instead of a Reel."})
    else:
        if i["aspect"] != "9:16":
            notes.append({"level": "warn", "text": f"Aspect ratio is {i['aspect']}. Reels expect 9:16."})
        if min(i["width"], i["height"]) < 540 or max(i["width"], i["height"]) < 960:
            notes.append({"level": "bad", "text": f"{i['width']}x{i['height']} is below the 540x960 minimum for Reels."})
        elif (i["width"], i["height"]) != (1080, 1920) and i["aspect"] == "9:16":
            notes.append({"level": "info", "text": "1080x1920 is recommended."})
        if i["fps"] and not (24 <= i["fps"] <= 60):
            notes.append({"level": "warn", "text": f"{i['fps']:g} fps is outside the 24 to 60 range."})
    if i["has_audio"] and (i["acodec"] != "aac" or (i["sample_rate"] and i["sample_rate"] != 48000)):
        notes.append({"level": "warn", "text": "AAC at 48 kHz is recommended for audio."})


# ---------------------------------------------------------------- storage ---

_SAFE = re.compile(r"[^\w.\- ]+", re.UNICODE)


def safe_name(name: str) -> str:
    name = Path(name or "video").name
    name = _SAFE.sub("_", name).strip(" .") or "video"
    return name[:120]


class MediaStore:
    """Uploaded videos live in %LOCALAPPDATA%\\CrossPost\\media\\{id}\\ and expire after N days."""

    def __init__(self, root: Path | str | None = None, retention_days: int = 7):
        self.root = Path(root) if root else localdata_dir() / "media"
        self.root.mkdir(parents=True, exist_ok=True)
        self.retention_days = retention_days
        self.converter = Converter(self)

    def _dir(self, media_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", media_id):
            raise KeyError(media_id)
        return self.root / media_id

    def save_upload(self, filename: str, stream, chunk: int = 1024 * 1024) -> dict:
        media_id = uuid.uuid4().hex[:12]
        folder = self._dir(media_id)
        folder.mkdir(parents=True)
        name = safe_name(filename)
        dest = folder / name
        with open(dest, "wb") as out:
            shutil.copyfileobj(stream, out, chunk)
        record = {"id": media_id, "name": name, "path": str(dest), "info": None, "checks": None,
                  "thumb": None, "notice": None, "converted": False, "created": time.time()}
        try:
            record["info"] = probe(dest)
            record["checks"] = evaluate(record["info"])
        except (ValueError, subprocess.SubprocessError) as exc:
            shutil.rmtree(folder, ignore_errors=True)
            raise ValueError(str(exc))
        if record["info"] is None:
            record["notice"] = "FFmpeg was not found, so video checks are skipped. Install it with: winget install Gyan.FFmpeg"
        else:
            record["thumb"] = self._make_thumb(dest, folder, record["info"].get("duration"))
        self._write(record)
        return record

    def _make_thumb(self, src: Path, folder: Path, duration: float | None) -> str | None:
        exe = ffmpeg_path()
        if not exe:
            return None
        out = folder / "thumb.jpg"
        seek = min(1.0, (duration or 1) / 2)
        subprocess.run(
            [exe, "-y", "-ss", f"{seek:.2f}", "-i", str(src), "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", str(out)],
            capture_output=True, timeout=60, creationflags=NO_WINDOW,
        )
        return str(out) if out.exists() else None

    def _write(self, record: dict) -> None:
        (self._dir(record["id"]) / "record.json").write_text(json.dumps(record), encoding="utf-8")

    def get(self, media_id: str) -> dict:
        try:
            return json.loads((self._dir(media_id) / "record.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise KeyError(media_id)

    def public(self, record: dict) -> dict:
        return {k: record[k] for k in ("id", "name", "info", "checks", "notice", "converted")} | {"has_thumb": bool(record.get("thumb"))}

    def update(self, media_id: str, **fields) -> dict:
        rec = self.get(media_id)
        rec.update(fields)
        self._write(rec)
        return rec

    def delete(self, media_id: str) -> None:
        shutil.rmtree(self._dir(media_id), ignore_errors=True)

    def cleanup(self) -> int:
        cutoff = time.time() - self.retention_days * 86400
        removed = 0
        for folder in self.root.iterdir():
            try:
                if folder.is_dir() and folder.stat().st_mtime < cutoff:
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
            except OSError:
                pass
        return removed


# ------------------------------------------------------------- conversion ---

def build_convert_cmd(ffmpeg: str, src: Path, dest: Path) -> list[str]:
    vf = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
    return [
        ffmpeg, "-y", "-i", str(src), "-vf", vf, "-r", "30",
        "-c:v", "libx264", "-profile:v", "high", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-ac", "2",
        "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(dest),
    ]


class Converter:
    """Runs 'Make it fit everywhere' and exposes progress from ffmpeg's -progress output."""

    def __init__(self, store: MediaStore):
        self.store = store
        self.state: dict[str, dict] = {}

    def start(self, media_id: str) -> dict:
        rec = self.store.get(media_id)
        if not ffmpeg_path():
            raise ValueError("FFmpeg is not installed. Install it with: winget install Gyan.FFmpeg")
        if self.state.get(media_id, {}).get("status") == "running":
            return self.state[media_id]
        self.state[media_id] = {"status": "running", "progress": 0.0, "error": None}
        threading.Thread(target=self._run, args=(media_id, rec), daemon=True).start()
        return self.state[media_id]

    def status(self, media_id: str) -> dict:
        return self.state.get(media_id, {"status": "idle", "progress": 0.0, "error": None})

    def _run(self, media_id: str, rec: dict) -> None:
        st = self.state[media_id]
        src = Path(rec["path"])
        dest = src.parent / f"{src.stem}.crosspost.mp4"
        duration = (rec.get("info") or {}).get("duration") or 0
        try:
            proc = subprocess.Popen(
                build_convert_cmd(ffmpeg_path(), src, dest),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW,
            )
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if key in ("out_time_us", "out_time_ms") and value.lstrip("-").isdigit() and duration:
                    st["progress"] = max(0.0, min(0.99, int(value) / 1_000_000 / duration))
            if proc.wait() != 0 or not dest.exists():
                raise RuntimeError("FFmpeg could not convert this file.")
            info = probe(dest)
            self.store.update(
                media_id, path=str(dest), name=dest.name, info=info, checks=evaluate(info), converted=True,
            )
            st.update(status="done", progress=1.0)
        except Exception as exc:
            st.update(status="failed", error=str(exc) or "Conversion failed.")
