"""Facebook Page Reels (start / upload / finish) with a normal-video fallback for clips over 90 s."""
from __future__ import annotations

import logging
import os
import time

import requests

from ..errors import PlatformError
from .base import MultipartStream
from .meta import GraphClient, MetaAuth, bytes_transferred, upload_with_resume

log = logging.getLogger(__name__)

POLL_INTERVAL = 5
POLL_TIMEOUT = 900
REEL_MAX_SECONDS = 90
FB = "https://www.facebook.com"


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

        progress_callback("publishing", None)
        client.call("POST", f"{page_id}/video_reels", token=token, data={
            "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED", "description": description,
        })
        progress_callback("processing", None)
        self._wait_until_published(client, token, video_id)
        try:
            permalink = client.call("GET", video_id, token=token, params={"fields": "permalink_url"}).get("permalink_url")
        except PlatformError:
            permalink = None
        return {"url": absolute_link(permalink, video_id, reel=True), "id": video_id}

    def _wait_until_published(self, client: GraphClient, token: str, video_id: str) -> None:
        waited = 0
        while True:
            status = client.call("GET", video_id, token=token, params={"fields": "status"}).get("status") or {}
            phases = {k: status.get(k) or {} for k in ("uploading_phase", "processing_phase", "publishing_phase")}
            video_status = status.get("video_status")
            failed = [n for n, p in phases.items() if p.get("status") == "error"]
            if video_status == "error" or failed:
                messages = []
                for name in failed:
                    for e in phases[name].get("errors") or []:
                        messages.append(e.get("message", ""))
                detail = "; ".join(m for m in messages if m) or "no details given"
                raise PlatformError(
                    f"Facebook could not publish the Reel: {detail}",
                    "Check the video against Reels rules (3 to 90 s, 9:16, 24 to 60 fps, AAC 48 kHz) or use Make it fit everywhere.",
                )
            publishing = phases["publishing_phase"]
            if publishing.get("status") == "complete" or (
                video_status == "ready" and publishing.get("publish_status") == "published"
            ):
                return
            if waited >= self.poll_timeout:
                raise PlatformError(
                    "Facebook is still processing the Reel after 15 minutes.",
                    "Check your Page in a few minutes before retrying, so you do not post it twice.",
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
            raise PlatformError("The upload to Facebook broke.", "Check your internet connection and press Retry.") from exc
        finally:
            body.close()
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code >= 400 or "error" in payload:
            from ..errors import from_graph

            raise from_graph(payload, resp.status_code)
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
