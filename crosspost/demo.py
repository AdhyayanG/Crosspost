"""Demo mode: fake publishers with realistic progress, processing time and the odd failure."""
from __future__ import annotations

import os
import random
import string
import time

from .errors import PlatformError
from .platforms.youtube import youtube_url

DEMO_ACCOUNTS = {
    "youtube": {"configured": True, "connected": True, "needs_reconnect": False, "name": "Crimsyn PvP (demo)",
                "connecting": False, "error": "", "message": ""},
    "instagram": {"configured": True, "connected": True, "needs_reconnect": False, "name": "@crimsyn.pvp (demo)", "linked": True},
    "facebook": {"configured": True, "connected": True, "needs_reconnect": False, "name": "Crimsyn PvP Page (demo)"},
}

# Titles, captions or descriptions containing this text force a failure on the first attempt,
# so the failure and Retry states can be tried on demand.
FAIL_TRIGGER = "demo-fail"

FAILURES = {
    "youtube": PlatformError(
        "YouTube says your Google project has used up its daily quota.",
        "The quota resets at midnight Pacific time. Try again after that, or request more quota in Google Cloud.",
    ),
    "instagram": PlatformError(
        "Instagram could not process the video (ERROR): Media upload has failed with error code 2207026.",
        "Check the video against Instagram's limits or use Make it fit everywhere, then retry.",
    ),
    "facebook": PlatformError(
        "This Page must finish Page Publishing Authorization before apps can post.",
        "Do it in Meta Business Suite, then retry.",
    ),
}


def _rand(n: int, alphabet: str) -> str:
    return "".join(random.choice(alphabet) for _ in range(n))


class DemoPublisher:
    def __init__(self, name: str, sleep=time.sleep, speed: float | None = None, fail_rate: float | None = None,
                 rng: random.Random | None = None):
        self.name = name
        self.sleep = sleep
        self.speed = speed if speed is not None else float(os.environ.get("CROSSPOST_DEMO_SPEED", "1"))
        self.fail_rate = fail_rate if fail_rate is not None else float(os.environ.get("CROSSPOST_DEMO_FAIL", "0.12"))
        self.rng = rng or random.Random()

    def _wait(self, seconds: float) -> None:
        self.sleep(seconds / max(self.speed, 0.001))

    def _should_fail(self, details: dict) -> bool:
        if details.get("_attempt", 0) > 0:
            return False
        blob = " ".join(str(details.get(k, "")) for k in ("title", "caption", "description")).lower()
        return FAIL_TRIGGER in blob or self.rng.random() < self.fail_rate

    def publish(self, video_path, details: dict, progress_callback) -> dict:
        will_fail = self._should_fail(details)
        base = {"youtube": 3.2, "instagram": 2.6, "facebook": 3.8}[self.name]
        steps = 24
        for i in range(steps + 1):
            progress_callback("uploading", i * 100 / steps)
            self._wait(base / steps * self.rng.uniform(0.6, 1.4))
        progress_callback("processing", None)
        self._wait({"youtube": 1.6, "instagram": 3.4, "facebook": 2.2}[self.name])
        if will_fail:
            raise FAILURES[self.name]
        progress_callback("publishing", None)
        self._wait(1.0)
        media = details.get("_media")
        if self.name == "youtube":
            vid = _rand(11, string.ascii_letters + string.digits + "-_")
            return {"url": youtube_url(vid, media), "id": vid}
        if self.name == "instagram":
            code = _rand(11, string.ascii_letters + string.digits)
            return {"url": f"https://www.instagram.com/reel/{code}/", "id": _rand(17, string.digits)}
        vid = _rand(15, string.digits)
        out = {"url": f"https://www.facebook.com/reel/{vid}", "id": vid}
        if (media or {}).get("duration", 0) > 90:
            out["url"] = f"https://www.facebook.com/watch/?v={vid}"
            out["note"] = "This video is over 90 seconds, so it was posted as a normal Page video instead of a Reel."
        return out
