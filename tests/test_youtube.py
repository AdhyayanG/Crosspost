import json
import socket
import threading
import time
import urllib.parse

import httplib2
import pytest
from googleapiclient.errors import HttpError

from crosspost.errors import PlatformError
from crosspost.platforms import youtube as yt_mod
from crosspost.platforms.youtube import YouTube, resumable_upload, youtube_url


class Status:
    def __init__(self, p):
        self.p = p

    def progress(self):
        return self.p


def http_error(status, reason="", message="x"):
    body = json.dumps({"error": {"code": status, "message": message, "errors": [{"reason": reason}] if reason else []}}).encode()
    return HttpError(httplib2.Response({"status": str(status)}), body)


class FakeRequest:
    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    def next_chunk(self):
        self.calls += 1
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_upload_loop_reports_progress():
    seen = []
    req = FakeRequest([(Status(0.25), None), (Status(0.8), None), (None, {"id": "VID"})])
    out = resumable_upload(req, lambda s, p=None: seen.append((s, p)), sleep=lambda s: None)
    assert out == {"id": "VID"}
    assert seen == [("uploading", 25.0), ("uploading", 80.0)]


def test_upload_loop_retries_5xx_and_network_errors():
    sleeps = []
    req = FakeRequest([http_error(503), ConnectionResetError("reset"), TimeoutError("slow"),
                       (Status(0.5), None), (None, {"id": "VID"})])
    assert resumable_upload(req, lambda *a, **k: None, sleep=sleeps.append)["id"] == "VID"
    assert req.calls == 5 and sleeps == [2, 4, 8]  # exponential backoff


def test_retry_counter_resets_after_progress():
    req = FakeRequest([http_error(500), (Status(0.1), None), http_error(500), (None, {"id": "A"})])
    assert resumable_upload(req, lambda *a, **k: None, sleep=lambda s: None, max_retries=1)["id"] == "A"


def test_upload_loop_gives_up():
    req = FakeRequest([http_error(500)] * 4)
    with pytest.raises(PlatformError):
        resumable_upload(req, lambda *a, **k: None, sleep=lambda s: None, max_retries=2)
    req = FakeRequest([ConnectionError()] * 4)
    with pytest.raises(PlatformError, match="kept dropping"):
        resumable_upload(req, lambda *a, **k: None, sleep=lambda s: None, max_retries=2)


def test_quota_exceeded_message():
    req = FakeRequest([http_error(403, "quotaExceeded", "The request cannot be completed because you have exceeded your quota.")])
    with pytest.raises(PlatformError) as e:
        resumable_upload(req, lambda *a, **k: None, sleep=lambda s: None)
    assert "quota" in e.value.message.lower() and "Pacific" in e.value.hint and req.calls == 1


def test_upload_limit_and_auth_errors():
    with pytest.raises(PlatformError, match="upload limit"):
        resumable_upload(FakeRequest([http_error(400, "uploadLimitExceeded")]), lambda *a, **k: None)
    with pytest.raises(PlatformError) as e:
        resumable_upload(FakeRequest([http_error(401, "authError")]), lambda *a, **k: None)
    assert e.value.reconnect


def test_link_building():
    short = {"width": 1080, "height": 1920, "duration": 59}
    assert youtube_url("A", short) == "https://youtube.com/shorts/A"
    assert youtube_url("A", {"width": 1080, "height": 1080, "duration": 180}) == "https://youtube.com/shorts/A"
    assert youtube_url("A", {"width": 1080, "height": 1920, "duration": 181}) == "https://www.youtube.com/watch?v=A"
    assert youtube_url("A", {"width": 1920, "height": 1080, "duration": 30}) == "https://www.youtube.com/watch?v=A"
    assert youtube_url("A", None) == "https://www.youtube.com/watch?v=A"


class FakeService:
    def __init__(self, request):
        self.request, self.insert_kwargs = request, None

    def videos(self):
        return self

    def insert(self, **kw):
        self.insert_kwargs = kw
        return self.request


def make(vault, settings, request):
    service = FakeService(request)
    yt = YouTube(vault, settings, sleep=lambda s: None, service_factory=lambda creds: service,
                 media_upload_factory=lambda path, chunk: ("MEDIA", path, chunk))
    yt.get_credentials = lambda: object()
    return yt, service


def test_publish_builds_request_and_returns_short_link(vault, settings, video_file):
    yt, service = make(vault, settings, FakeRequest([(Status(0.5), None), (None, {"id": "SHORT1"})]))
    events = []
    out = yt.publish(video_file, {
        "title": "Clutch", "description": "d", "tags": "pvp, minecraft", "privacy": "unlisted", "category": "20",
        "made_for_kids": False, "notify_subscribers": False,
        "_media": {"width": 1080, "height": 1920, "duration": 30},
    }, lambda s, p=None: events.append(s))
    assert out == {"url": "https://youtube.com/shorts/SHORT1", "id": "SHORT1"}
    kw = service.insert_kwargs
    assert kw["part"] == "snippet,status" and kw["notifySubscribers"] is False
    assert kw["body"]["snippet"] == {"title": "Clutch", "description": "d", "tags": ["pvp", "minecraft"], "categoryId": "20"}
    assert kw["body"]["status"] == {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False}
    assert kw["media_body"] == ("MEDIA", str(video_file), 8 * 1024 * 1024)
    assert events[0] == "uploading" and events[-1] == "processing"


def test_publish_long_landscape_gets_watch_link(vault, settings, video_file):
    yt, _ = make(vault, settings, FakeRequest([(None, {"id": "LONG1"})]))
    out = yt.publish(video_file, {"title": "t", "_media": {"width": 1920, "height": 1080, "duration": 600}}, lambda *a, **k: None)
    assert out["url"] == "https://www.youtube.com/watch?v=LONG1"


CLIENT = {"installed": {"client_id": "cid", "client_secret": "sec", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token"}}


def test_client_secret_validation(vault, settings):
    yt = YouTube(vault, settings)
    with pytest.raises(PlatformError, match="not valid JSON"):
        yt.save_client_secret("nope")
    with pytest.raises(PlatformError, match="Desktop app"):
        yt.save_client_secret(json.dumps({"web": {"client_id": "x"}}))
    yt.save_client_secret(json.dumps(CLIENT))
    assert yt.status()["configured"] and not yt.status()["connected"]


def test_connect_stores_token_and_channel_name(vault, settings):
    class Creds:
        def to_json(self):
            return json.dumps({"token": "t", "refresh_token": "r"})

    class Flow:
        def run_local_server(self, **kw):
            assert kw["port"] == 0 and kw["open_browser"] is True
            return Creds()

    class Svc:
        def channels(self):
            return self

        def list(self, **kw):
            assert kw == {"part": "snippet", "mine": True}
            return self

        def execute(self):
            return {"items": [{"snippet": {"title": "Crimsyn PvP"}}]}

    yt = YouTube(vault, settings, flow_factory=lambda cfg, scopes: (scopes, Flow())[1], service_factory=lambda c: Svc())
    yt.save_client_secret(json.dumps(CLIENT))
    st = yt.connect()
    assert st["connected"] and st["name"] == "Crimsyn PvP"
    assert vault.get("youtube_token") and set(yt_mod.SCOPES) == {
        "https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"}
    yt.disconnect()
    assert not yt.status()["connected"] and vault.has("youtube_client_secret")


def test_refresh_failure_marks_reconnect_and_explains_testing_mode(vault, settings, monkeypatch):
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

    vault.set("youtube_token", json.dumps({
        "token": "old", "refresh_token": "r", "client_id": "c", "client_secret": "s",
        "token_uri": "https://oauth2.googleapis.com/token", "scopes": yt_mod.SCOPES, "expiry": "2020-01-01T00:00:00",
    }))
    monkeypatch.setattr(Credentials, "refresh", lambda self, request: (_ for _ in ()).throw(RefreshError("invalid_grant")))
    yt = YouTube(vault, settings)
    with pytest.raises(PlatformError) as e:
        yt.get_credentials()
    assert e.value.reconnect and "7 days" in e.value.hint and "Testing" in e.value.hint
    st = yt.status()
    assert st["needs_reconnect"] and not st["connected"] and "7 days" in st["message"]


# ------------------------------------------------- abandoned sign-in page ---
LOGIN_CLIENT = json.dumps({"installed": {
    "client_id": "id", "client_secret": "s", "redirect_uris": ["http://localhost"],
    "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token"}})


def wait_for(check, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def listening(url):
    """Is the sign-in page's way back into CrossPost still open?"""
    port = urllib.parse.urlparse(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["redirect_uri"][0]).port
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


@pytest.fixture
def login(vault, settings, monkeypatch):
    """A YouTube with the real Google login flow, where the opened sign-in pages are never finished."""
    opened = []

    class Browser:
        def open(self, url, **kw):
            opened.append(url)

    monkeypatch.setattr("webbrowser.get", lambda *a: Browser())
    yt = YouTube(vault, settings)
    yt.save_client_secret(LOGIN_CLIENT)
    yield yt, opened
    yt.cancel_connect()


def test_connect_again_after_closing_the_sign_in_page(login):
    yt, opened = login
    yt.start_connect()
    assert wait_for(lambda: len(opened) == 1) and yt.status()["connecting"]
    yt.start_connect()
    assert wait_for(lambda: len(opened) == 2) and yt.status()["connecting"]
    assert wait_for(lambda: not listening(opened[0])) and listening(opened[1])
    assert yt.status()["error"] == ""


def test_cancel_sign_in(login):
    yt, opened = login
    yt.start_connect()
    assert wait_for(lambda: len(opened) == 1)
    yt.cancel_connect()
    s = yt.status()
    assert not s["connecting"] and s["error"] == "" and not s["connected"]
    assert wait_for(lambda: not listening(opened[0]))
    assert yt.status()["error"] == ""


def test_sign_in_gives_up_after_a_while(login, monkeypatch):
    yt, _ = login
    monkeypatch.setattr(yt_mod, "LOGIN_TIMEOUT", 0.2)
    yt.start_connect()
    assert wait_for(lambda: not yt.connecting)
    assert "not finished in time" in yt.status()["error"]


def test_replaced_sign_in_cannot_connect(vault, settings):
    gate = threading.Event()

    class Creds:
        def to_json(self):
            return "{}"

    class Flow:
        def run_local_server(self, **kw):
            gate.wait(5)
            return Creds()

    yt = YouTube(vault, settings, flow_factory=lambda cfg, scopes: Flow())
    yt.save_client_secret(LOGIN_CLIENT)
    yt.start_connect()
    yt.cancel_connect()
    gate.set()
    time.sleep(0.2)
    assert not vault.has("youtube_token") and not yt.status()["connected"]
