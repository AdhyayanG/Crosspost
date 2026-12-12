import time

import pytest
from fastapi.testclient import TestClient

from crosspost.demo import DemoPublisher
from crosspost.server import Services, create_app
from crosspost.vault import InMemoryBackend, Vault

from conftest import HAVE_FFMPEG, needs_ffmpeg

TOKEN = "test-token-123"
H = {"X-CrossPost-Token": TOKEN}


@pytest.fixture
def svc(settings, history, store):
    return Services(
        settings=settings, vault=Vault(InMemoryBackend()), history=history, store=store, sleep=lambda s: None,
        demo_factory=lambda name: DemoPublisher(name, sleep=lambda s: None, fail_rate=0.0),
    )


@pytest.fixture
def client(svc):
    app = create_app(svc, session_token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


@pytest.fixture
def upload(client, sample_video):
    def go():
        with open(sample_video, "rb") as f:
            r = client.post("/api/media", headers=H, files={"file": ("my clip.mp4", f, "video/mp4")})
        assert r.status_code == 200, r.text
        return r.json()
    return go


# -------------------------------------------------------------- security ---
def test_session_token_required(client):
    assert client.get("/api/state").status_code == 401
    assert client.get("/api/state", headers={"X-CrossPost-Token": "wrong"}).status_code == 401
    assert client.get("/api/state", headers=H).status_code == 200
    assert client.post("/api/demo", json={"enabled": True}).status_code == 401
    assert client.get("/api/history").status_code == 401


def test_host_header_must_be_local(client):
    for host in ("evil.example.com", "127.0.0.1.evil.com", "attacker.test:8765"):
        r = client.get("/api/state", headers={**H, "Host": host})
        assert r.status_code == 403, host
        assert client.get("/", headers={"Host": host}).status_code == 403
    assert client.get("/api/state", headers={**H, "Host": "localhost:8765"}).status_code == 200
    assert client.get("/api/state", headers={**H, "Host": "127.0.0.1"}).status_code == 200


def test_index_gets_the_token_and_strict_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and TOKEN in r.text and "__SESSION_TOKEN__" not in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_no_cors_headers(client):
    r = client.get("/api/state", headers={**H, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
    pre = client.options("/api/state", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET",
                                                "Access-Control-Request-Headers": "x-crosspost-token"})
    assert "access-control-allow-origin" not in pre.headers and pre.status_code in (401, 405)


def test_static_files_are_served(client):
    assert client.get("/static/css/app.css").status_code == 200
    assert client.get("/static/js/main.js").status_code == 200


def test_meta_callback_rejects_bad_state_without_token(client):
    r = client.get("/api/meta/callback?code=x&state=forged")
    assert r.status_code == 200 and "Could not connect" in r.text and "not valid" in r.text


# ----------------------------------------------------------------- media ---
@needs_ffmpeg
def test_media_upload_probe_and_checks(client, upload):
    rec = upload()
    assert rec["name"] == "my clip.mp4" and rec["has_thumb"]
    info = rec["info"]
    assert (info["width"], info["height"], info["aspect"], info["vcodec"]) == (360, 640, "9:16", "h264")
    assert rec["checks"]["instagram"]["status"] == "ok" and rec["checks"]["facebook"]["status"] == "bad"
    assert client.get(f"/api/media/{rec['id']}/thumb", headers=H).headers["content-type"] == "image/jpeg"
    assert client.get("/api/media/zzzzzzzzzzzz", headers=H).status_code == 404
    assert client.delete(f"/api/media/{rec['id']}", headers=H).status_code == 200
    assert client.get(f"/api/media/{rec['id']}", headers=H).status_code == 404


@needs_ffmpeg
def test_non_video_upload_is_rejected(client):
    r = client.post("/api/media", headers=H, files={"file": ("a.mp4", b"not video", "video/mp4")})
    assert r.status_code == 422 and "could not be read" in r.json()["error"]


@needs_ffmpeg
def test_convert_endpoint(client, upload):
    rec = upload()
    assert client.post(f"/api/media/{rec['id']}/convert", headers=H).status_code == 200
    for _ in range(300):
        st = client.get(f"/api/media/{rec['id']}/convert", headers=H).json()
        if st["status"] != "running":
            break
        time.sleep(0.1)
    assert st["status"] == "done" and st["media"]["info"]["width"] == 1080
    assert st["media"]["checks"]["facebook"]["status"] == "ok" and st["media"]["converted"]


# ------------------------------------------------------------------ jobs ---
def full_details():
    return {
        "youtube": {"title": "Clutch of the week", "description": "d", "tags": "pvp,minecraft", "privacy": "public",
                    "category": "20", "made_for_kids": False, "notify_subscribers": True},
        "instagram": {"caption": "gg #pvp", "share_to_feed": True, "cover_offset": 0},
        "facebook": {"description": "gg"},
    }


def wait_done(client, job_id):
    for _ in range(300):
        job = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if job["finished"]:
            return job
        time.sleep(0.02)
    raise AssertionError("job never finished")


def test_full_publish_job_in_demo_mode(client, upload):
    assert client.post("/api/demo", headers=H, json={"enabled": True}).json()["demo"] is True
    assert client.get("/api/state", headers=H).json()["demo"] is True
    rec = upload()
    r = client.post("/api/jobs", headers=H, json={"media_id": rec["id"], "platforms": full_details()})
    assert r.status_code == 200
    job = wait_done(client, r.json()["id"])
    assert job["ok"] and job["demo"]
    urls = {p: s["url"] for p, s in job["platforms"].items()}
    assert urls["youtube"].startswith("https://youtube.com/shorts/")  # 360x640, 4 s
    assert urls["instagram"].startswith("https://www.instagram.com/reel/")
    assert urls["facebook"].startswith("https://www.facebook.com/reel/")
    assert all(s["progress"] == 100.0 for s in job["platforms"].values())

    items = client.get("/api/history", headers=H).json()["items"]
    assert len(items) == 1 and items[0]["file_name"] == "my clip.mp4" and items[0]["demo"]
    assert items[0]["results"]["youtube"]["url"] == urls["youtube"]
    assert items[0]["has_thumb"]
    assert client.get(f"/api/history/{items[0]['id']}/thumb", headers=H).status_code == 200
    assert client.delete(f"/api/history/{items[0]['id']}", headers=H).status_code == 200
    assert client.get("/api/history", headers=H).json()["items"] == []


def test_failed_platform_can_be_retried_alone(client, upload):
    client.post("/api/demo", headers=H, json={"enabled": True})
    rec = upload()
    details = full_details()
    details["instagram"]["caption"] = "demo-fail please"
    job = wait_done(client, client.post("/api/jobs", headers=H, json={"media_id": rec["id"], "platforms": details}).json()["id"])
    assert not job["ok"] and job["platforms"]["instagram"]["status"] == "failed"
    err = job["platforms"]["instagram"]["error"]
    assert err["message"] and err["hint"] and err["reconnect"] is False
    assert job["platforms"]["youtube"]["status"] == job["platforms"]["facebook"]["status"] == "done"
    yt_url = job["platforms"]["youtube"]["url"]

    assert client.post(f"/api/jobs/{job['id']}/retry/youtube", headers=H).status_code == 409  # only failed ones
    assert client.post(f"/api/jobs/{job['id']}/retry/instagram", headers=H).status_code == 200
    job = wait_done(client, job["id"])
    assert job["ok"] and job["platforms"]["youtube"]["url"] == yt_url  # untouched
    assert client.get("/api/history", headers=H).json()["items"][0]["results"]["instagram"]["status"] == "done"


def test_only_selected_platforms_run(client, upload):
    client.post("/api/demo", headers=H, json={"enabled": True})
    rec = upload()
    job = wait_done(client, client.post("/api/jobs", headers=H, json={
        "media_id": rec["id"], "platforms": {"facebook": {"description": "x"}}}).json()["id"])
    assert list(job["platforms"]) == ["facebook"]


def test_validation_errors_block_publishing(client, upload):
    client.post("/api/demo", headers=H, json={"enabled": True})
    rec = upload()
    bad = full_details()
    bad["youtube"]["title"] = ""
    bad["instagram"]["caption"] = " ".join(f"#t{i}" for i in range(31))
    r = client.post("/api/jobs", headers=H, json={"media_id": rec["id"], "platforms": bad})
    assert r.status_code == 422
    fields = r.json()["fields"]
    assert "title" in fields["youtube"][0] and "30 hashtags" in fields["instagram"][0]
    assert client.post("/api/jobs", headers=H, json={"media_id": rec["id"], "platforms": {}}).status_code == 422
    assert client.post("/api/jobs", headers=H, json={"media_id": "nope", "platforms": full_details()}).status_code == 404


def test_real_mode_refuses_unconnected_accounts(client, upload):
    rec = upload()
    r = client.post("/api/jobs", headers=H, json={"media_id": rec["id"], "platforms": full_details()})
    assert r.status_code == 409 and set(r.json()["missing"]) == {"youtube", "instagram", "facebook"}


# -------------------------------------------------------------- accounts ---
def test_accounts_in_real_and_demo_mode(client):
    acc = client.get("/api/accounts", headers=H).json()
    assert not acc["youtube"]["connected"] and not acc["instagram"]["connected"] and not acc["meta"]["configured"]
    client.post("/api/demo", headers=H, json={"enabled": True})
    acc = client.get("/api/accounts", headers=H).json()
    assert all(acc[p]["connected"] for p in ("youtube", "instagram", "facebook"))
    assert acc["youtube"]["name"].endswith("(demo)")


def test_meta_and_youtube_setup_endpoints(client):
    r = client.post("/api/accounts/youtube/client-secret", headers=H, json={"text": "{not json"})
    assert r.status_code == 422 and r.json()["hint"]
    assert client.post("/api/accounts/youtube/connect", headers=H).status_code == 409
    ok = '{"installed": {"client_id": "a", "client_secret": "b"}}'
    assert client.post("/api/accounts/youtube/client-secret", headers=H, json={"text": ok}).json()["youtube"]["configured"]

    assert client.post("/api/accounts/meta/start", headers=H).status_code == 409
    r = client.post("/api/accounts/meta/config", headers=H, json={"app_id": "123", "app_secret": "s", "config_id": ""})
    meta = r.json()["meta"]
    assert meta["configured"] and meta["redirect_uri"] == "http://localhost:8765/api/meta/callback"
    assert "app_secret" not in str(r.json()) and '"s"' not in r.text  # secrets are never echoed back


def test_settings_endpoint(client, svc):
    assert client.post("/api/settings", headers=H, json={"graph_version": "latest"}).status_code == 400
    assert client.post("/api/settings", headers=H, json={"graph_version": "v27.0", "retention_days": 3}).status_code == 200
    assert svc.settings.get("graph_version") == "v27.0" and svc.store.retention_days == 3
    assert client.post("/api/settings", headers=H, json={"retention_days": 0}).status_code == 400


def test_checks_are_skipped_with_a_notice_without_ffmpeg(client, monkeypatch):
    from crosspost import media

    monkeypatch.setattr(media, "ffprobe_path", lambda: None)
    monkeypatch.setattr(media, "ffmpeg_path", lambda: None)
    r = client.post("/api/media", headers=H, files={"file": ("a.mp4", b"abc", "video/mp4")})
    assert r.status_code == 200
    body = r.json()
    assert body["info"] is None and "FFmpeg" in body["notice"] and body["checks"]["youtube"]["status"] == "unknown"
    assert client.get("/api/state", headers=H).json()["ffmpeg"] is False


def test_double_submit_creates_one_post(client, upload):
    media = upload()
    body = {"media_id": media["id"], "platforms": {"facebook": {"description": "x"}}, "request_id": "abc"}
    client.post("/api/demo", headers=H, json={"enabled": True})
    a, b = (client.post("/api/jobs", headers=H, json=body).json()["id"] for _ in range(2))
    assert a == b
    items = client.get("/api/history", headers=H).json()["items"]
    assert [i["id"] for i in items] == [a] and "active" in items[0]
