import logging
import os
import time

import pytest

from crosspost import media
from crosspost.config import RedactFilter, Settings
from crosspost.errors import from_google, from_graph
from crosspost.validation import count_hashtags, count_mentions, validate
from crosspost.vault import CHUNK_CHARS, InMemoryBackend, Vault

from conftest import needs_ffmpeg


# ------------------------------------------------------------------ vault ---
def test_vault_roundtrip_and_chunking():
    backend = InMemoryBackend()
    v = Vault(backend)
    v.set("a", "short")
    assert v.get("a") == "short"
    big = "x" * (CHUNK_CHARS * 3 + 17)
    v.set("big", big)
    assert v.get("big") == big
    assert all(len(val) <= CHUNK_CHARS for val in backend.store.values())  # stays under Windows' per-entry limit
    v.set("big", "now small")
    assert v.get("big") == "now small" and not [k for k in backend.store if k[1].startswith("big#")]
    v.delete("big")
    assert v.get("big") is None and not v.has("big")


def test_vault_without_keyring_raises_friendly_error():
    class Broken:
        def get_password(self, *a):
            raise RuntimeError("no backend")

    from crosspost.vault import VaultError

    with pytest.raises(VaultError, match="Credential Manager"):
        Vault(Broken()).get("x")
    assert Vault(Broken()).has("x") is False


# --------------------------------------------------------------- settings ---
def test_settings_persist_and_ignore_unknown(tmp_path):
    s = Settings(tmp_path / "s.json")
    assert s.get("port") == 8765 and s.get("graph_version") == "v26.0" and s.get("retention_days") == 7
    s.set(graph_version="v27.0", bogus=1)
    again = Settings(tmp_path / "s.json")
    assert again.get("graph_version") == "v27.0" and "bogus" not in again.as_dict()


def test_logs_are_scrubbed(caplog):
    f = RedactFilter()
    rec = logging.LogRecord("x", logging.INFO, "", 0, "GET /me?access_token=EAAB123&x=1 Authorization: OAuth SECRETTOKEN", (), None)
    f.filter(rec)
    assert "EAAB123" not in rec.msg and "SECRETTOKEN" not in rec.msg and "[redacted]" in rec.msg


# ------------------------------------------------------------- validation ---
def test_instagram_limits():
    ok = "hi " + " ".join(f"#t{i}" for i in range(30))
    assert validate("instagram", {"caption": ok}) == []
    assert any("30 hashtags" in e for e in validate("instagram", {"caption": ok + " #one"}))
    assert any("20 @mentions" in e for e in validate("instagram", {"caption": " ".join(f"@u{i}" for i in range(21))}))
    assert any("2200" in e for e in validate("instagram", {"caption": "a" * 2201}))
    assert any("cover" in e for e in validate("instagram", {"caption": "", "cover_offset": "abc"}))
    assert count_hashtags("a#b #c &#39; #d") == 2 and count_mentions("me@mail.com @real") == 1


def test_youtube_limits():
    assert validate("youtube", {"title": "ok"}) == []
    assert any("needs a title" in e for e in validate("youtube", {"title": "  "}))
    assert any("100" in e for e in validate("youtube", {"title": "a" * 101}))
    assert any("5000" in e for e in validate("youtube", {"title": "t", "description": "a" * 5001}))
    assert any("privacy" in e for e in validate("youtube", {"title": "t", "privacy": "friends"}))
    assert any("tags" in e for e in validate("youtube", {"title": "t", "tags": ["a" * 300, "b" * 300]}))


# -------------------------------------------------------- error mapping ---
def test_graph_error_mapping():
    e = from_graph({"error": {"message": "Invalid OAuth access token", "code": 190, "error_subcode": 463}}, 401)
    assert e.reconnect and "Reconnect" in e.hint
    e = from_graph({"error": {"message": "Needs Page Publishing Authorization", "code": 200}}, 403)
    assert "Page Publishing Authorization" in e.hint and not e.reconnect
    e = from_graph({"error": {"message": "x", "code": 100, "error_user_msg": "Your video is too long", "error_user_title": "Too long"}}, 400)
    assert e.message == "Too long: Your video is too long"
    assert "Meta's upload server" in from_graph({"debug_info": {"message": "bad bitrate", "retriable": False}}, 400).message


def test_google_error_mapping_for_unknown_reason():
    from googleapiclient.errors import HttpError
    import httplib2

    exc = HttpError(httplib2.Response({"status": "400"}), b'{"error": {"message": "Bad thing", "errors": [{"reason": "weird"}]}}')
    assert from_google(exc).message == "Bad thing"


# ------------------------------------------------------------------ media ---
FFPROBE = {
    "format": {"duration": "30.0"},
    "streams": [
        {"codec_type": "video", "codec_name": "h264", "profile": "High", "width": 1920, "height": 1080, "pix_fmt": "yuv420p",
         "avg_frame_rate": "30000/1001", "side_data_list": [{"rotation": -90}]},
        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2},
    ],
}


def test_parse_probe_handles_rotation_and_fps():
    info = media.parse_probe(FFPROBE, 5_000_000, ".MP4")
    assert (info["width"], info["height"]) == (1080, 1920) and info["aspect"] == "9:16"
    assert info["fps"] == 29.97 and info["vcodec"] == "h264" and info["sample_rate"] == 48000 and info["ext"] == "mp4"


def good(**over):
    base = media.parse_probe(FFPROBE, 5_000_000, "mp4")
    base.update(over)
    return base


def test_evaluate_green_for_a_perfect_reel():
    out = media.evaluate(good())
    assert {k: v["status"] for k, v in out.items()} == {"youtube": "ok", "instagram": "ok", "facebook": "ok"}
    assert any("Short" in n["text"] for n in out["youtube"]["notes"])


def test_evaluate_red_and_amber():
    out = media.evaluate(good(duration=2.0))
    assert out["instagram"]["status"] == "bad" and out["facebook"]["status"] == "bad" and out["youtube"]["status"] == "ok"
    out = media.evaluate(good(duration=120.0))
    assert out["facebook"]["status"] == "warn" and "normal Page video" in out["facebook"]["notes"][0]["text"]
    assert out["instagram"]["status"] == "ok"
    out = media.evaluate(good(size=301 * 1024 * 1024, vcodec="vp9", width=2160, fps=20, sample_rate=96000, ext="webm"))
    texts = " ".join(n["text"] for n in out["instagram"]["notes"])
    for needle in ("300 MB", "vp9", "2160", "20 fps", "96 kHz", ".webm"):
        assert needle in texts
    assert out["instagram"]["status"] == "bad"
    out = media.evaluate(good(width=1920, height=1080, aspect="16:9"))
    assert out["instagram"]["status"] == "warn" and out["facebook"]["status"] == "warn"
    assert media.evaluate(good(width=400, height=720))["facebook"]["status"] == "bad"


def test_evaluate_without_ffmpeg_is_unknown():
    out = media.evaluate(None)
    assert all(v["status"] == "unknown" for v in out.values())


@needs_ffmpeg
def test_probe_real_file(sample_video):
    info = media.probe(sample_video)
    assert (info["width"], info["height"]) == (360, 640) and info["aspect"] == "9:16"
    assert info["vcodec"] == "h264" and info["acodec"] == "aac" and info["sample_rate"] == 44100
    assert info["fps"] == 25 and 3.5 < info["duration"] < 4.5 and info["ext"] == "mp4"
    out = media.evaluate(info)
    assert out["instagram"]["status"] == "ok" and out["facebook"]["status"] == "bad"  # below 540x960


@needs_ffmpeg
def test_probe_rejects_non_video(tmp_path):
    p = tmp_path / "x.mp4"
    p.write_bytes(b"not a video at all")
    with pytest.raises(ValueError):
        media.probe(p)


@needs_ffmpeg
def test_convert_makes_it_fit_everywhere(store, sample_video):
    with open(sample_video, "rb") as f:
        rec = store.save_upload("../../evil name?.mp4", f)
    assert rec["name"] == "evil name_.mp4" and rec["thumb"] and os.path.exists(rec["thumb"])
    store.converter.start(rec["id"])
    for _ in range(300):
        if store.converter.status(rec["id"])["status"] != "running":
            break
        time.sleep(0.1)
    assert store.converter.status(rec["id"])["status"] == "done"
    info = store.get(rec["id"])["info"]
    assert (info["width"], info["height"], info["fps"]) == (1080, 1920, 30)
    assert info["vcodec"] == "h264" and info["vprofile"] == "High" and info["pix_fmt"] == "yuv420p"
    assert info["acodec"] == "aac" and info["sample_rate"] == 48000
    checks = store.get(rec["id"])["checks"]
    assert all(v["status"] == "ok" for v in checks.values())


def test_convert_command_matches_spec():
    cmd = media.build_convert_cmd("ffmpeg", "in.mp4", "out.mp4")
    joined = " ".join(map(str, cmd))
    for needle in ("pad=1080:1920", "force_original_aspect_ratio=decrease", "-profile:v high", "-pix_fmt yuv420p", "-r 30",
                   "-ar 48000", "-b:a 128k", "+faststart", "-progress pipe:1"):
        assert needle in joined


def test_media_cleanup_after_retention(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "ffprobe_path", lambda: None)
    monkeypatch.setattr(media, "ffmpeg_path", lambda: None)
    import io

    store = media.MediaStore(tmp_path / "m", retention_days=7)
    old = store.save_upload("old.mp4", io.BytesIO(b"1"))
    new = store.save_upload("new.mp4", io.BytesIO(b"2"))
    assert old["notice"] and "FFmpeg" in old["notice"]  # visible notice instead of failing
    past = time.time() - 8 * 86400
    os.utime(store.root / old["id"], (past, past))
    assert store.cleanup() == 1
    with pytest.raises(KeyError):
        store.get(old["id"])
    assert store.get(new["id"])["name"] == "new.mp4"


def test_media_ids_cannot_escape_the_folder(store):
    with pytest.raises(KeyError):
        store.get("../../etc/passwd")


# ---------------------------------------------------------------- history ---
def test_history_roundtrip(history, tmp_path):
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"jpg")
    history.upsert("j1", "clip.mp4", {"youtube": {"status": "failed", "url": None, "error": {"message": "x"}}}, False, thumb, 100.0)
    history.upsert("j1", "clip.mp4", {"youtube": {"status": "done", "url": "https://y/1", "error": None}}, False, None, 200.0)
    history.upsert("j2", "b.mp4", {}, True, None, 300.0)
    items = history.list()
    assert [i["id"] for i in items] == ["j2", "j1"]
    j1 = history.get("j1")
    assert j1["created_at"] == 100.0 and j1["results"]["youtube"]["url"] == "https://y/1" and j1["has_thumb"]
    assert history.thumb_path("j1").read_bytes() == b"jpg"
    history.delete("j1")
    assert history.get("j1") is None and history.thumb_path("j1") is None
