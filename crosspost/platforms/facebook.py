"""Facebook Page Reels (start / upload / finish) with a normal-video fallback for clips over 90 s."""
from __future__ import annotations

import logging
import os
import time

import requests

from ..errors import PlatformError, from_graph
from .base import MultipartStream
from .meta import GraphClient, MetaAuth, bytes_transferred, resume_state, upload_with_resume

log = logging.getLogger(__name__)

POLL_INTERVAL = 5
POLL_TIMEOUT = 900
REEL_MAX_SECONDS = 90
FB = "https://www.facebook.com"
CHECK_PAGE_HINT = "Look at your Page first. Press Retry only if the video is not there, so you do not post it twice."


def absolute_link(permalink: str | None, video_id: str, reel: bool = True) -> str:
    if permalink:
        return permalink if permalink.startswith("http") else FB + (permalink if permalink.startswith("/") else "/" + permalink)
    return f"{FB}/reel/{video_id}" if reel else f"{FB}/watch/?v={video_id}"


class Facebook:
    name = "facebook"

    def __init__(self, meta: MetaAuth, session=None, sleep=time.sleep,
                 poll_interval: int = POLL_INTERVAL, poll_timeout: int = POLL_TIMEOUT):
        self.meta = meta
        self.session = session or meta.session
        self.sleep = sleep
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout

    def status(self) -> dict:
        s = self.meta.status()
        return {"configured": s["configured"], "connected": s["connected"], "needs_reconnect": s["needs_reconnect"],
                "name": s["page"]}

    def connect(self) -> str:
        return self.meta.start()

    def disconnect(self) -> None:
        self.meta.disconnect()

    def _client(self) -> GraphClient:
        return GraphClient(self.meta.settings.get("graph_version"), self.session, self.sleep)

    def publish(self, video_path, details: dict, progress_callback) -> dict:
        page_id = self.meta.settings.get("meta_page_id")
        if not page_id:
            raise PlatformError("No Facebook Page is connected.", "Connect on the Accounts screen.", reconnect=True)
        token = self.meta.page_token()
        media = details.get("_media") or {}
        description = details.get("description", "")
        duration = media.get("duration")
        if duration is not None and duration > REEL_MAX_SECONDS:
            return self._publish_video(video_path, page_id, token, description, progress_callback)

        client = self._client()
        resume = resume_state(details, "page_id", page_id)

        # An earlier attempt may have uploaded, or even published, this Reel. Carry on from there.
        video_id = resume.get("video_id")
        if video_id:
            progress_callback("processing", None)
            status = self._status(client, token, video_id)
            if self._has_failed(status):
                video_id = None  # Facebook rejected that copy, so a new upload is safe
                resume.pop("finished", None)
            elif self._is_published(status):
                return self._result(client, token, video_id)
        if not video_id:
            video_id = self._upload(client, token, page_id, video_path, progress_callback)
            resume["video_id"] = video_id

        if not resume.get("finished"):
            progress_callback("publishing", None)
            client.call("POST", f"{page_id}/video_reels", token=token, data={
                "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED", "description": description,
            })
            resume["finished"] = True
        progress_callback("processing", None)
        self._wait_until_published(client, token, video_id)
        return self._result(client, token, video_id)

    def _upload(self, client: GraphClient, token: str, page_id: str, video_path, progress_callback) -> str:
        size = os.path.getsize(video_path)
        progress_callback("uploading", 0.0)
        start = client.call("POST", f"{page_id}/video_reels", token=token, data={"upload_phase": "start"})
        video_id, upload_url = start["video_id"], start["upload_url"]

        def get_offset() -> int:
            return bytes_transferred(client.call("GET", video_id, token=token, params={"fields": "status"}))

        upload_with_resume(
            self.session, self.sleep, upload_url, token, video_path, size,
            lambda pct: progress_callback("uploading", pct), get_offset,
        )
        return video_id

    def _result(self, client: GraphClient, token: str, video_id: str) -> dict:
        try:
            permalink = client.call("GET", video_id, token=token, params={"fields": "permalink_url"}).get("permalink_url")
        except PlatformError:
            permalink = None
        return {"url": absolute_link(permalink, video_id, reel=True), "id": video_id}

    @staticmethod
    def _status(client: GraphClient, token: str, video_id: str) -> dict:
        return client.call("GET", video_id, token=token, params={"fields": "status"}).get("status") or {}

    @staticmethod
    def _failed_phases(status: dict) -> list[dict]:
        phases = [status.get(k) or {} for k in ("uploading_phase", "processing_phase", "publishing_phase")]
        return [p for p in phases if p.get("status") == "error"]

    @classmethod
    def _has_failed(cls, status: dict) -> bool:
        return status.get("video_status") == "error" or bool(cls._failed_phases(status))

    @staticmethod
    def _is_published(status: dict) -> bool:
        publishing = status.get("publishing_phase") or {}
        return publishing.get("status") == "complete" or (
            status.get("video_status") == "ready" and publishing.get("publish_status") == "published"
        )

    def _wait_until_published(self, client: GraphClient, token: str, video_id: str) -> None:
        waited = 0
        while True:
            status = self._status(client, token, video_id)
            if self._has_failed(status):
                messages = [e.get("message", "") for p in self._failed_phases(status) for e in p.get("errors") or []]
                detail = "; ".join(m for m in messages if m) or "no details given"
                raise PlatformError(
                    f"Facebook could not publish the Reel: {detail}",
                    "Check the video against Reels rules (3 to 90 s, 9:16, 24 to 60 fps, AAC 48 kHz) or use Make it fit everywhere.",
                )
            if self._is_published(status):
                return
            if waited >= self.poll_timeout:
                raise PlatformError(
                    "Facebook is still processing the Reel after 15 minutes.",
                    "Press Retry in a few minutes. CrossPost checks on this Reel again instead of posting a second one.",
                )
            self.sleep(self.poll_interval)
            waited += self.poll_interval

    def _publish_video(self, video_path, page_id: str, token: str, description: str, progress_callback) -> dict:
        """Over 90 s: post as a normal Page video (POST /{page_id}/videos)."""
        client = self._client()
        progress_callback("uploading", 0.0)
        body = MultipartStream(
            {"access_token": token, "description": description, "published": "true"},
            "source", video_path, os.path.basename(str(video_path)),
            lambda pct: progress_callback("uploading", pct),
        )
        try:
            resp = self.session.request(
                "POST", client.url(f"{page_id}/videos", host="graph-video.facebook.com"),
                headers={"Content-Type": body.content_type, "Content-Length": str(len(body))},
                data=body, timeout=(15, 1800),
            )
        except requests.RequestException as exc:
            if len(body) == 0:  # everything was sent, only the answer got lost
                raise PlatformError("Facebook received the video but did not confirm the post.", CHECK_PAGE_HINT) from exc
            raise PlatformError("The upload to Facebook broke.", "Check your internet connection and press Retry.") from exc
        finally:
            body.close()
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code >= 400 or "error" in payload:
            error = from_graph(payload, resp.status_code)
            if resp.status_code >= 500:
                error.hint = CHECK_PAGE_HINT
            raise error
        video_id = payload["id"]
        progress_callback("processing", None)
        try:
            permalink = client.call("GET", video_id, token=token, params={"fields": "permalink_url"}).get("permalink_url")
        except PlatformError:
            permalink = None
        return {
            "url": absolute_link(permalink, video_id, reel=False), "id": video_id,
            "note": "This video is over 90 seconds, so it was posted as a normal Page video instead of a Reel.",
        }
