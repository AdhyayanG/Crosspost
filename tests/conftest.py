import json
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crosspost.config import Settings  # noqa: E402
from crosspost.history import History  # noqa: E402
from crosspost.media import MediaStore  # noqa: E402
from crosspost.vault import InMemoryBackend, Vault  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")


class FakeResp:
    def __init__(self, payload=None, status=200, text=None):
        self.status_code = status
        self._payload = payload
        self.text = text if text is not None else json.dumps(payload)

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """requests.Session stand-in. Routes are matched in order by method + URL substring
    (the query string is appended so tests can tell calls apart by `fields=`)."""

    def __init__(self):
        self.routes = []
        self.calls = []

    def add(self, method, contains, *responses):
        self.routes.append({"method": method, "contains": contains, "queue": list(responses)})

    def request(self, method, url, params=None, data=None, headers=None, timeout=None, **kw):
        full = url + ("?" + urllib.parse.urlencode(params) if params else "")
        sent = None
        if hasattr(data, "read"):  # exercise the streaming body like a real socket would
            sent = 0
            while True:
                chunk = data.read(65536)
                if not chunk:
                    break
                sent += len(chunk)
        call = {"method": method, "url": url, "full": full, "params": params or {}, "data": data if sent is None else None,
                "headers": headers or {}, "sent": sent, "length": len(data) if hasattr(data, "__len__") and sent is not None else None}
        self.calls.append(call)
        for route in self.routes:
            if route["method"] == method and route["contains"] in full:
                q = route["queue"]
                item = q.pop(0) if len(q) > 1 else q[0]
                if isinstance(item, Exception):
                    raise item
                return item
        raise AssertionError(f"Unmocked request: {method} {full}")

    def route(self, method, contains):
        return next(r for r in self.routes if r["method"] == method and r["contains"] == contains)

    def find(self, method, contains):
        return [c for c in self.calls if c["method"] == method and contains in c["full"]]


@pytest.fixture
def session():
    return FakeSession()


@pytest.fixture
def vault():
    return Vault(InMemoryBackend())


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "settings.json")


@pytest.fixture
def history(tmp_path):
    h = History(tmp_path / "history.db", tmp_path / "thumbs")
    yield h
    h.close()


@pytest.fixture
def store(tmp_path):
    return MediaStore(tmp_path / "media", retention_days=7)


@pytest.fixture
def video_file(tmp_path):
    """A 1 MB-ish dummy file for the mocked upload tests (no real video needed)."""
    p = tmp_path / "clip.mp4"
    p.write_bytes(bytes(range(256)) * 4096)
    return p


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory):
    """A tiny real video: 360x640, 4 s, 25 fps, H.264 + AAC 44.1 kHz."""
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg not installed")
    out = tmp_path_factory.mktemp("sample") / "sample.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=360x640:rate=25:duration=4",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(out)],
        check=True, capture_output=True,
    )
    return out
