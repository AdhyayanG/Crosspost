import threading

import pytest

from crosspost.errors import PlatformError
from crosspost.jobs import JobManager
from crosspost.server import Services

MEDIA = {"name": "clip.mp4", "path": "clip.mp4"}


class Fake:
    """Publisher that fails the given number of times, then succeeds."""

    def __init__(self, url="https://x/1", fails=0, gate=None):
        self.url, self.fails, self.gate, self.calls = url, fails, gate, []

    def publish(self, path, details, progress):
        self.calls.append(details)
        if self.gate:
            self.gate.wait(5)
        if len(self.calls) <= self.fails:
            raise PlatformError("nope", reconnect=True)
        return {"url": self.url, "id": "1"}


@pytest.fixture
def svc(settings, vault, history, store):
    s = Services(settings=settings, vault=vault, history=history, store=store, sleep=lambda x: None)
    s.facebook = Fake("https://real/1", fails=1)
    s._demo["facebook"] = Fake("https://demo/1", fails=1)
    return s


def test_demo_post_stays_a_demo_post_after_demo_is_turned_off(svc):
    svc.settings.set(demo=True)
    job = svc.jobs.create(MEDIA, {"facebook": {}})
    assert svc.jobs.wait(job["id"])["platforms"]["facebook"]["status"] == "failed"
    svc.settings.set(demo=False)
    svc.jobs.retry(job["id"], "facebook")
    assert svc.jobs.wait(job["id"])["platforms"]["facebook"]["url"] == "https://demo/1"
    assert svc.facebook.calls == []
    assert not svc.settings.get("meta_needs_reconnect")


def test_real_post_cannot_be_retried_in_demo_mode(svc):
    svc.settings.set(demo=False)
    job = svc.jobs.create(MEDIA, {"facebook": {}})
    svc.jobs.wait(job["id"])
    svc.settings.set(demo=True)
    with pytest.raises(ValueError, match="Turn off demo mode"):
        svc.jobs.retry(job["id"], "facebook")
    svc.settings.set(demo=False)
    svc.jobs.retry(job["id"], "facebook")
    assert svc.jobs.wait(job["id"])["platforms"]["facebook"]["url"] == "https://real/1"


def test_same_request_id_posts_once(history):
    pub = Fake()
    jobs = JobManager(history, lambda name, demo: pub)
    first = jobs.create(MEDIA, {"facebook": {}}, "req-1")
    again = jobs.create(MEDIA, {"facebook": {}}, "req-1")
    other = jobs.create(MEDIA, {"facebook": {}}, "req-2")
    for j in (first, other):
        jobs.wait(j["id"])
    assert first["id"] == again["id"] != other["id"]
    assert len(pub.calls) == 2 and len(history.list()) == 2


def test_retry_hands_back_what_the_first_attempt_did(history):
    pub = Fake(fails=1)
    jobs = JobManager(history, lambda name, demo: pub)
    job = jobs.create(MEDIA, {"facebook": {}})
    jobs.wait(job["id"])
    pub.calls[0]["_resume"]["video_id"] = "V1"
    jobs.retry(job["id"], "facebook")
    jobs.wait(job["id"])
    assert pub.calls[1]["_resume"] == {"video_id": "V1"}


def test_busy_while_publishing(history):
    gate = threading.Event()
    jobs = JobManager(history, lambda name, demo: Fake(gate=gate))
    assert not jobs.busy()
    job = jobs.create(MEDIA, {"facebook": {}})
    assert jobs.busy() and jobs.active_ids() == {job["id"]}
    gate.set()
    jobs.wait(job["id"])
    assert not jobs.busy()
