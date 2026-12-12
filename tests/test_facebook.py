import requests

from crosspost.errors import PlatformError
from crosspost.platforms.facebook import Facebook, absolute_link
from crosspost.platforms.meta import MetaAuth

from conftest import FakeResp

import pytest

PAGE = "P1"
UPLOAD = "https://rupload.facebook.com/video-upload/v26.0/V1"


def make(session, vault, settings, sleeps):
    settings.set(meta_page_id=PAGE, meta_page_name="Page")
    vault.set("meta_page_token", "PTOKEN")
    meta = MetaAuth(vault, settings, session=session, sleep=sleeps.append)
    return Facebook(meta, session=session, sleep=sleeps.append)


def status(video="processing", publishing="not_started", errors=None, publish_status=None):
    phase = {"status": publishing}
    if errors:
        phase["errors"] = errors
    if publish_status:
        phase["publish_status"] = publish_status
    return FakeResp({"status": {"video_status": video, "publishing_phase": phase}})


def reel_routes(session, polls=None, permalink=None):
    session.add("POST", f"/{PAGE}/video_reels", FakeResp({"video_id": "V1", "upload_url": UPLOAD}), FakeResp({"success": True}))
    session.add("POST", UPLOAD, FakeResp({"success": True}))
    session.add("GET", "/V1?fields=status", *(polls or [status("processing"), status("ready", "complete")]))
    session.add("GET", "/V1?fields=permalink_url", FakeResp(permalink if permalink is not None else {"permalink_url": "/reel/V1"}))


def test_reel_happy_path_and_link(session, vault, settings, video_file):
    sleeps, events = [], []
    fb = make(session, vault, settings, sleeps)
    reel_routes(session)
    out = fb.publish(video_file, {"description": "gg", "_media": {"duration": 30}}, lambda s, p=None: events.append(s))
    assert out == {"url": "https://www.facebook.com/reel/V1", "id": "V1"}

    start, finish = session.find("POST", f"/{PAGE}/video_reels")
    assert start["data"]["upload_phase"] == "start"
    assert finish["data"] == {"upload_phase": "finish", "video_id": "V1", "video_state": "PUBLISHED",
                              "description": "gg", "access_token": "PTOKEN"}
    up = session.find("POST", UPLOAD)[0]
    assert up["headers"]["Authorization"] == "OAuth PTOKEN" and up["headers"]["offset"] == "0"
    assert up["headers"]["file_size"] == str(video_file.stat().st_size)
    assert sleeps == [5]
    assert events[0] == "uploading" and "publishing" in events


def test_link_building():
    assert absolute_link("/reel/9", "9") == "https://www.facebook.com/reel/9"
    assert absolute_link("reel/9", "9") == "https://www.facebook.com/reel/9"
    assert absolute_link("https://www.facebook.com/x/videos/9", "9") == "https://www.facebook.com/x/videos/9"
    assert absolute_link(None, "9") == "https://www.facebook.com/reel/9"
    assert absolute_link(None, "9", reel=False) == "https://www.facebook.com/watch/?v=9"


def test_link_falls_back_when_permalink_missing(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    reel_routes(session)
    session.routes = [r for r in session.routes if "permalink_url" not in r["contains"]]
    session.add("GET", "/V1?fields=permalink_url", FakeResp({"error": {"message": "nope", "code": 100}}, 400))
    assert fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)["url"] == "https://www.facebook.com/reel/V1"


def test_resume_after_broken_upload(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    reel_routes(session)
    session.route("POST", UPLOAD)["queue"] = [requests.ConnectionError("reset"), FakeResp({"success": True})]
    # first status call is the offset lookup after the break, then the publish poll
    session.route("GET", "/V1?fields=status")["queue"] = [
        FakeResp({"status": {"uploading_phase": {"bytes_transferred": 250000}}}), status("ready", "complete")]
    fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    first, second = session.find("POST", UPLOAD)
    assert (first["headers"]["offset"], second["headers"]["offset"]) == ("0", "250000")
    assert second["sent"] == video_file.stat().st_size - 250000


def test_publishing_error_reports_meta_message(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    reel_routes(session, polls=[status("error", "error", errors=[{"message": "Video is too short"}])])
    with pytest.raises(PlatformError, match="Video is too short"):
        fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)


def test_poll_timeout(session, vault, settings, video_file):
    sleeps = []
    fb = make(session, vault, settings, sleeps)
    reel_routes(session, polls=[status("processing")])
    with pytest.raises(PlatformError, match="15 minutes"):
        fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    assert sum(sleeps) == 900


def test_over_90_seconds_falls_back_to_page_video(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    session.add("POST", f"/{PAGE}/videos", FakeResp({"id": "V9"}))
    session.add("GET", "/V9?fields=permalink_url", FakeResp({"permalink_url": "/PageName/videos/V9"}))
    events = []
    out = fb.publish(video_file, {"description": "long one", "_media": {"duration": 120}}, lambda s, p=None: events.append((s, p)))
    call = session.find("POST", f"/{PAGE}/videos")[0]
    assert "graph-video.facebook.com" in call["url"]
    assert call["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    assert int(call["headers"]["Content-Length"]) == call["sent"] > video_file.stat().st_size
    assert not session.find("POST", "video_reels")
    assert out["id"] == "V9" and out["url"] == "https://www.facebook.com/PageName/videos/V9"
    assert "over 90 seconds" in out["note"]
    assert max(p for s, p in events if s == "uploading" and p is not None) == 100.0


def test_publishing_authorization_hint(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    session.add("POST", f"/{PAGE}/video_reels", FakeResp({"error": {
        "message": "This Page needs Page Publishing Authorization to publish.", "code": 200}}, 403))
    with pytest.raises(PlatformError) as e:
        fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    assert "Page Publishing Authorization" in e.value.hint and "Meta Business Suite" in e.value.hint


def test_rate_limit_and_auth_errors(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    session.add("POST", f"/{PAGE}/video_reels", FakeResp({"error": {"message": "Too many calls", "code": 32}}, 400))
    with pytest.raises(PlatformError) as e:
        fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    assert "30" in e.value.hint and not e.value.reconnect

    session.routes.clear()
    session.add("POST", f"/{PAGE}/video_reels", FakeResp({"error": {"message": "Invalid OAuth access token.", "code": 190}}, 401))
    with pytest.raises(PlatformError) as e:
        fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    assert e.value.reconnect


def test_server_errors_are_retried(session, vault, settings, video_file):
    sleeps = []
    fb = make(session, vault, settings, sleeps)
    reel_routes(session)
    session.route("POST", f"/{PAGE}/video_reels")["queue"] = [FakeResp({"error": {"message": "boom", "code": 2}}, 500),
                                  FakeResp({"video_id": "V1", "upload_url": UPLOAD}), FakeResp({"success": True})]
    fb.publish(video_file, {"_media": {"duration": 20}}, lambda *a, **k: None)
    assert 2 in sleeps


# ------------------------------------------------- Retry never posts twice ---
def finishes(session):
    return [c for c in session.find("POST", "video_reels") if c["data"]["upload_phase"] == "finish"]


def test_retry_after_failed_status_check_does_not_post_again(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    down = requests.ConnectionError("down")
    reel_routes(session, polls=[down, down, down, status("ready", "complete")])
    details = {"_media": {"duration": 20}, "_resume": {}}
    with pytest.raises(PlatformError):
        fb.publish(video_file, details, lambda *a, **k: None)
    assert fb.publish(video_file, details, lambda *a, **k: None)["url"] == "https://www.facebook.com/reel/V1"
    assert len(session.find("POST", UPLOAD)) == 1 and len(finishes(session)) == 1


def test_retry_finishes_the_same_reel_when_finish_was_refused(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    reel_routes(session)
    session.route("POST", f"/{PAGE}/video_reels")["queue"] = [
        FakeResp({"video_id": "V1", "upload_url": UPLOAD}),
        FakeResp({"error": {"message": "Too many calls", "code": 32}}, 400), FakeResp({"success": True})]
    details = {"_media": {"duration": 20}, "_resume": {}}
    with pytest.raises(PlatformError):
        fb.publish(video_file, details, lambda *a, **k: None)
    fb.publish(video_file, details, lambda *a, **k: None)
    assert len(session.find("POST", UPLOAD)) == 1
    assert [c["data"]["video_id"] for c in finishes(session)] == ["V1", "V1"]


def test_retry_uploads_again_when_facebook_rejected_the_reel(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    reel_routes(session, polls=[status("error", "error"), status("error", "error"), status("ready", "complete")])
    start = FakeResp({"video_id": "V1", "upload_url": UPLOAD})
    session.route("POST", f"/{PAGE}/video_reels")["queue"] = [start, FakeResp({"success": True}), start, FakeResp({"success": True})]
    details = {"_media": {"duration": 20}, "_resume": {}}
    with pytest.raises(PlatformError):
        fb.publish(video_file, details, lambda *a, **k: None)
    fb.publish(video_file, details, lambda *a, **k: None)
    assert len(session.find("POST", UPLOAD)) == 2 and len(finishes(session)) == 2


def test_long_video_with_lost_answer_says_to_check_the_page(session, vault, settings, video_file):
    fb = make(session, vault, settings, [])
    session.add("POST", f"/{PAGE}/videos", requests.ReadTimeout("no answer"))
    with pytest.raises(PlatformError, match="did not confirm") as e:
        fb.publish(video_file, {"_media": {"duration": 120}}, lambda *a, **k: None)
    assert "Look at your Page first" in e.value.hint
