"""Publish jobs: three platforms in parallel threads, per-platform state, retry, history."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .errors import PlatformError

log = logging.getLogger(__name__)

PLATFORMS = ("youtube", "instagram", "facebook")
TERMINAL = ("done", "failed")


class JobManager:
    def __init__(self, history, publisher_for: Callable[[str, bool], object], is_demo: Callable[[], bool] = lambda: False,
                 on_reconnect: Callable[[str], None] | None = None):
        self.history = history
        self.publisher_for = publisher_for
        self.is_demo = is_demo
        self.on_reconnect = on_reconnect or (lambda p: None)
        self._jobs: dict[str, dict] = {}
        self._by_request: dict[str, str] = {}
        self._lock = threading.RLock()

    # --------------------------------------------------------------- api ---
    def create(self, media: dict, selected: dict[str, dict], request_id: str = "") -> dict:
        """Start a post. A repeated request_id (double click, resent request) returns the first job instead."""
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id,
            "file_name": media["name"],
            "path": media["path"],
            "thumb": media.get("thumb"),
            "media_info": media.get("info") or {},
            "created_at": time.time(),
            "demo": self.is_demo(),
            "details": selected,
            "resume": {p: {} for p in selected},  # what each platform already did, so Retry never posts twice
            "platforms": {
                p: {"status": "queued", "progress": 0.0, "url": None, "id": None, "error": None, "note": None, "attempt": 0}
                for p in selected
            },
        }
        with self._lock:
            if request_id and request_id in self._by_request:
                return self.public(self._jobs[self._by_request[request_id]])
            self._jobs[job_id] = job
            if request_id:
                self._by_request[request_id] = job_id
        self._save(job)
        for p in selected:
            self._start(job, p)
        return self.public(job)

    def retry(self, job_id: str, platform: str) -> dict:
        job = self._get(job_id)
        with self._lock:
            st = job["platforms"].get(platform)
            if st is None:
                raise KeyError(platform)
            if st["status"] != "failed":
                raise ValueError("Only a failed platform can be retried.")
            if not job["demo"] and self.is_demo():
                raise ValueError("This is a real post. Turn off demo mode to retry it.")
            st.update(status="queued", progress=0.0, error=None, attempt=st["attempt"] + 1)
        self._start(job, platform)
        return self.public(job)

    def get(self, job_id: str) -> dict:
        return self.public(self._get(job_id))

    def busy(self) -> bool:
        """True while any platform of any job is still being published."""
        return bool(self.active_ids())

    def active_ids(self) -> set[str]:
        with self._lock:
            return {j["id"] for j in self._jobs.values()
                    if any(s["status"] not in TERMINAL for s in j["platforms"].values())}

    def public(self, job: dict) -> dict:
        with self._lock:
            platforms = {p: dict(s) for p, s in job["platforms"].items()}
        done = all(s["status"] in TERMINAL for s in platforms.values())
        return {
            "id": job["id"], "file_name": job["file_name"], "created_at": job["created_at"], "demo": job["demo"],
            "platforms": platforms, "finished": done,
            "ok": done and all(s["status"] == "done" for s in platforms.values()),
        }

    def wait(self, job_id: str, timeout: float = 30.0) -> dict:
        """Test helper: block until every platform is finished."""
        end = time.time() + timeout
        while time.time() < end:
            job = self.get(job_id)
            if job["finished"]:
                return job
            time.sleep(0.02)
        raise TimeoutError(job_id)

    # ---------------------------------------------------------- internals ---
    def _get(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise KeyError(job_id)
            return self._jobs[job_id]

    def _start(self, job: dict, platform: str) -> None:
        threading.Thread(target=self._run, args=(job, platform), daemon=True, name=f"publish-{platform}").start()

    def _set(self, job: dict, platform: str, **fields) -> None:
        with self._lock:
            job["platforms"][platform].update(fields)

    def _run(self, job: dict, platform: str) -> None:
        state = job["platforms"][platform]

        def progress(stage: str, pct: float | None = None) -> None:
            fields = {"status": stage}
            if pct is not None:
                fields["progress"] = round(float(pct), 1)
            self._set(job, platform, **fields)

        details = dict(job["details"][platform])
        details["_media"] = job["media_info"]
        details["_attempt"] = state["attempt"]
        details["_resume"] = job["resume"][platform]
        try:
            self._set(job, platform, status="uploading", progress=0.0)
            result = self.publisher_for(platform, job["demo"]).publish(job["path"], details, progress)
            self._set(job, platform, status="done", progress=100.0, url=result["url"], id=result.get("id"),
                      note=result.get("note"))
        except PlatformError as exc:
            if exc.reconnect and not job["demo"]:
                self.on_reconnect(platform)
            self._set(job, platform, status="failed", error=exc.to_dict())
        except Exception as exc:  # never let a thread die silently
            log.exception("Unexpected error publishing to %s", platform)
            self._set(job, platform, status="failed", error={
                "message": f"Something unexpected went wrong ({type(exc).__name__}).",
                "hint": "Press Retry. If it keeps happening, check the README troubleshooting section.",
                "reconnect": False,
            })
        self._save(job)

    def _save(self, job: dict) -> None:
        try:
            with self._lock:  # platforms finish on their own threads; an older snapshot must not be saved last
                results = {p: {k: s[k] for k in ("status", "url", "error", "note")} for p, s in job["platforms"].items()}
                self.history.upsert(job["id"], job["file_name"], results, job["demo"], job.get("thumb"), job["created_at"])
        except Exception:  # history must never break publishing
            log.exception("Could not save history")
