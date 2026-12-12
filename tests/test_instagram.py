import requests

from crosspost.errors import PlatformError
from crosspost.platforms.instagram import Instagram
from crosspost.platforms.meta import MetaAuth

from conftest import FakeResp

import pytest

IG = "IG1"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/v26.0/C1"


def make(session, vault, settings, sleeps, user_token=True):
    settings.set(meta_ig_id=IG, meta_page_id="P1", meta_page_name="Page", meta_ig_username="crimsyn")
    vault.set("meta_page_token", "PAGE")
    if user_token:
        vault.set("meta_user_token", "USER")
    meta = MetaAuth(vault, settings, session=session, sleep=sleeps.append)
    return Instagram(meta, session=session, sleep=sleeps.append)


def happy_routes(session, statuses=("IN_PROGRESS", "IN_PROGRESS", "FINISHED")):
    session.add("GET", "content_publishing_limit", FakeResp({"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]}))
    session.add("POST", f"/{IG}/media_publish", FakeResp({"id": "M1"}))
    session.add("POST", f"/{IG}/media", FakeResp({"id": "C1", "uri": RUPLOAD}))
    session.add("POST", RUPLOAD, FakeResp({"success": True}))
    session.add("GET", "fields=status_code", *[FakeResp({"status_code": s, "status": f"{s} text"}) for s in statuses])
    session.add("GET", "/M1?fields=permalink", FakeResp({"permalink": "https://www.instagram.com/reel/abc/"}))


def test_happy_path(session, vault, settings, video_file):
    sleeps, events = [], []
    ig = make(session, vault, settings, sleeps)
    happy_routes(session)
    out = ig.publish(video_file, {"caption": "hello #gg", "share_to_feed": False, "cover_offset": 1.5},
                     lambda stage, pct=None: events.append((stage, pct)))
    assert out == {"url": "https://www.instagram.com/reel/abc/", "id": "M1"}

    create = session.find("POST", f"/{IG}/media")[0]
    form = session.calls[session.calls.index(create)]["data"]
    assert form["media_type"] == "REELS" and form["upload_type"] == "resumable"
    assert form["share_to_feed"] == "false" and form["thumb_offset"] == "1500" and form["access_token"] == "PAGE"

    up = session.find("POST", RUPLOAD)[0]
    size = video_file.stat().st_size
    assert up["headers"]["Authorization"] == "OAuth PAGE"
    assert up["headers"]["offset"] == "0" and up["headers"]["file_size"] == str(size)
    assert up["headers"]["Content-Length"] == str(size) and up["sent"] == size

    assert sleeps == [5, 5]  # polled three times, every 5 s
    stages = [s for s, _ in events]
    assert stages[0] == "uploading" and "processing" in stages and stages[-1] == "publishing"
    assert max(p for s, p in events if s == "uploading" and p is not None) == 100.0


def test_resume_after_broken_upload(session, vault, settings, video_file):
    sleeps = []
    ig = make(session, vault, settings, sleeps)
    happy_routes(session)
    session.route("POST", RUPLOAD)["queue"] = [requests.ConnectionError("reset"), FakeResp({"success": True})]
    session.add("GET", "fields=video_status", FakeResp({"video_status": {"uploading_phase": {"bytes_transferred": 500000}}}))
    ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    first, second = session.find("POST", RUPLOAD)
    assert first["headers"]["offset"] == "0"
    assert second["headers"]["offset"] == "500000"
    assert second["headers"]["Content-Length"] == str(video_file.stat().st_size - 500000)
    assert second["sent"] == video_file.stat().st_size - 500000


def test_upload_gives_up_after_three_tries(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    session.route("POST", RUPLOAD)["queue"] = [requests.ConnectionError("down")]
    session.add("GET", "fields=video_status", FakeResp({"video_status": {"uploading_phase": {"bytes_transferred": 10}}}))
    with pytest.raises(PlatformError, match="kept breaking"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert len(session.find("POST", RUPLOAD)) == 3


def test_processing_error(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session, statuses=("IN_PROGRESS", "ERROR"))
    with pytest.raises(PlatformError, match=r"ERROR.*ERROR text"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert not session.find("POST", "media_publish")


def test_processing_timeout_after_ten_minutes(session, vault, settings, video_file):
    sleeps = []
    ig = make(session, vault, settings, sleeps)
    happy_routes(session, statuses=("IN_PROGRESS",))
    with pytest.raises(PlatformError, match="10 minutes"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert sum(sleeps) == 600


def test_token_fallback_to_user_token(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    denied = {"error": {"message": "(#10) Application does not have permission for this action", "code": 10, "type": "OAuthException"}}
    session.route("POST", f"/{IG}/media")["queue"] = [FakeResp(denied, 403), FakeResp({"id": "C1", "uri": RUPLOAD})]
    ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    tokens = [c["data"]["access_token"] for c in session.find("POST", f"/{IG}/media") if c["data"] and "media_type" in c["data"]]
    assert tokens == ["PAGE", "USER"]
    assert session.find("POST", RUPLOAD)[0]["headers"]["Authorization"] == "OAuth USER"


def test_no_fallback_when_error_is_not_auth_related(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    session.route("POST", f"/{IG}/media")["queue"] = [FakeResp({"error": {"message": "Invalid parameter", "code": 100}}, 400)]
    with pytest.raises(PlatformError, match="Invalid parameter"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert len(session.find("POST", f"/{IG}/media")) == 1


def test_rate_limit_error_is_friendly(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    session.route("POST", f"/{IG}/media")["queue"] = [FakeResp({"error": {"message": "Application request limit reached", "code": 4}}, 400)]
    with pytest.raises(PlatformError) as e:
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert "limit" in e.value.hint.lower() and not e.value.reconnect


def test_daily_quota_checked_before_uploading(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    session.add("GET", "content_publishing_limit", FakeResp({"data": [{"quota_usage": 100, "config": {"quota_total": 100}}]}))
    with pytest.raises(PlatformError, match="100 API posts"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert not session.find("POST", f"/{IG}/media")


def test_expired_token_asks_to_reconnect(session, vault, settings, video_file):
    ig = make(session, vault, settings, [], user_token=False)
    session.add("GET", "content_publishing_limit", FakeResp({"data": []}))
    session.add("POST", f"/{IG}/media", FakeResp({"error": {"message": "Session has expired", "code": 190, "error_subcode": 463}}, 401))
    with pytest.raises(PlatformError) as e:
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert e.value.reconnect


def test_missing_instagram_account(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    settings.set(meta_ig_id="")
    with pytest.raises(PlatformError, match="No Instagram account"):
        ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)


def test_link_comes_from_permalink(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    assert ig.publish(video_file, {"caption": ""}, lambda *a, **k: None)["url"].startswith("https://www.instagram.com/reel/")
    assert session.find("GET", "/M1?fields=permalink")


# ------------------------------------------------- Retry never posts twice ---
def test_missing_link_after_publishing_is_still_a_success(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session)
    session.route("GET", "/M1?fields=permalink")["queue"] = [FakeResp({"error": {"message": "temporary", "code": 2}}, 500)]
    out = ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert out["id"] == "M1" and out["url"] == "https://www.instagram.com/crimsyn/" and "live" in out["note"]


def test_lost_publish_answer_is_checked_not_resent(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session, statuses=("FINISHED", "PUBLISHED"))
    session.route("POST", f"/{IG}/media_publish")["queue"] = [requests.ReadTimeout("no answer")]
    out = ig.publish(video_file, {"caption": "x"}, lambda *a, **k: None)
    assert out["url"] == "https://www.instagram.com/crimsyn/"
    assert len(session.find("POST", "media_publish")) == 1


def test_retry_after_lost_answer_does_not_post_again(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    # The publish answer is lost and so is the check after it (three tries); by the Retry the Reel is out.
    happy_routes(session)
    down = requests.ConnectionError("down")
    session.route("GET", "fields=status_code")["queue"] = [
        FakeResp({"status_code": "FINISHED"}), down, down, down, FakeResp({"status_code": "PUBLISHED"})]
    session.route("POST", f"/{IG}/media_publish")["queue"] = [down]
    details = {"caption": "x", "_resume": {}}
    with pytest.raises(PlatformError):
        ig.publish(video_file, details, lambda *a, **k: None)
    ig.publish(video_file, details, lambda *a, **k: None)
    assert len(session.find("POST", "media_publish")) == 1
    assert len(session.find("POST", RUPLOAD)) == 1


def test_retry_uploads_again_when_the_first_copy_was_rejected(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session, statuses=("ERROR", "ERROR", "FINISHED"))
    details = {"caption": "x", "_resume": {}}
    with pytest.raises(PlatformError):
        ig.publish(video_file, details, lambda *a, **k: None)
    assert ig.publish(video_file, details, lambda *a, **k: None)["id"] == "M1"
    assert len(session.find("POST", RUPLOAD)) == 2 and len(session.find("POST", "media_publish")) == 1


def test_retry_starts_over_for_a_different_account(session, vault, settings, video_file):
    ig = make(session, vault, settings, [])
    happy_routes(session, statuses=("FINISHED",))
    details = {"caption": "x", "_resume": {"ig_id": "OTHER", "container_id": "OLD"}}
    ig.publish(video_file, details, lambda *a, **k: None)
    assert not session.find("GET", "/OLD") and details["_resume"]["container_id"] == "C1"
