"""Instagram Reels through the Instagram API with Facebook Login (resumable upload from the PC)."""
from __future__ import annotations

import logging
import os
import time

from ..errors import PlatformError
from .meta import GraphClient, MetaAuth, bytes_transferred, upload_with_resume

log = logging.getLogger(__name__)

POLL_INTERVAL = 5
POLL_TIMEOUT = 600

PROCESSING_HINT = (
    "Check the video against Instagram's limits (MP4 or MOV, H.264 or HEVC, AAC up to 48 kHz, 3 s to 15 min, "
    "max 300 MB, max 1920 px wide, 23 to 60 fps) or use Make it fit everywhere, then retry."
)


class Instagram:
    name = "instagram"

    def __init__(self, meta: MetaAuth, session=None, sleep=time.sleep,
                 poll_interval: int = POLL_INTERVAL, poll_timeout: int = POLL_TIMEOUT, check_limit: bool = True):
        self.meta = meta
        self.session = session or meta.session
        self.sleep = sleep
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.check_limit = check_limit
        self._tokens: list[str] = []
        self._idx = 0

    # status / connection live on the shared Meta account
    def status(self) -> dict:
        s = self.meta.status()
        return {
            "configured": s["configured"], "connected": s["connected"] and s["instagram_linked"],
            "needs_reconnect": s["needs_reconnect"], "name": ("@" + s["instagram"]) if s["instagram"] else "",
            "linked": s["instagram_linked"],
        }

    def connect(self) -> str:
        return self.meta.start()

    def disconnect(self) -> None:
        self.meta.disconnect()

    # -------------------------------------------------------------- graph ---
    def _client(self) -> GraphClient:
        return GraphClient(self.meta.settings.get("graph_version"), self.session, self.sleep)

    def _graph(self, method: str, path: str, params: dict | None = None, data: dict | None = None) -> dict:
        """Call with the Page token. If Meta rejects it, retry once with the long-lived user token."""
        while True:
            try:
                return self._client().call(method, path, token=self._tokens[self._idx], params=params, data=data)
            except PlatformError as exc:
                if exc.auth_like and self._idx + 1 < len(self._tokens):
                    log.info("Instagram call rejected the Page token; retrying with the user token")
                    self._idx += 1
                    continue
                raise

    def _check_publishing_limit(self, ig_id: str) -> None:
        try:
            resp = self._graph("GET", f"{ig_id}/content_publishing_limit", params={"fields": "quota_usage,config"})
            row = (resp.get("data") or [{}])[0]
            used = row.get("quota_usage")
            total = (row.get("config") or {}).get("quota_total", 100)
        except PlatformError:
            return  # best effort only
        if used is not None and used >= total:
            raise PlatformError(
                f"Instagram's limit of {total} API posts per 24 hours has been reached.",
                "Wait until older posts fall out of the rolling 24 hour window, then retry.",
            )

    # ------------------------------------------------------------ publish ---
    def publish(self, video_path, details: dict, progress_callback) -> dict:
        ig_id = self.meta.settings.get("meta_ig_id")
        if not ig_id:
            raise PlatformError(
                "No Instagram account is linked to your Facebook Page.",
                "Switch Instagram to a Creator or Business account, link it to the Page, then reconnect.",
            )
        self._tokens = [self.meta.page_token()]
        user = self.meta.user_token()
        if user and user != self._tokens[0]:
            self._tokens.append(user)
        self._idx = 0
        size = os.path.getsize(video_path)

        if self.check_limit:
            self._check_publishing_limit(ig_id)

        progress_callback("uploading", 0.0)
        data = {
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": details.get("caption", ""),
            "share_to_feed": "true" if details.get("share_to_feed", True) else "false",
        }
        offset = details.get("cover_offset")
        if offset not in (None, ""):
            data["thumb_offset"] = str(int(float(offset) * 1000))
        container = self._graph("POST", f"{ig_id}/media", data=data)
        container_id, upload_url = container["id"], container["uri"]

        def get_offset() -> int:
            return bytes_transferred(self._graph("GET", container_id, params={"fields": "video_status"}))

        upload_with_resume(
            self.session, self.sleep, upload_url, self._tokens[self._idx], video_path, size,
            lambda pct: progress_callback("uploading", pct), get_offset,
        )

        progress_callback("processing", None)
        self._wait_until_finished(container_id)

        progress_callback("publishing", None)
        published = self._graph("POST", f"{ig_id}/media_publish", data={"creation_id": container_id})
        media_id = published["id"]
        link = self._graph("GET", media_id, params={"fields": "permalink"}).get("permalink")
        if not link:
            raise PlatformError("Instagram published the Reel but did not return its link.", "Open Instagram to find the Reel.")
        return {"url": link, "id": media_id}

    def _wait_until_finished(self, container_id: str) -> None:
        waited = 0
        while True:
            st = self._graph("GET", container_id, params={"fields": "status_code,status"})
            code = st.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                detail = st.get("status") or "no details given"
                raise PlatformError(f"Instagram could not process the video ({code}): {detail}", PROCESSING_HINT)
            if waited >= self.poll_timeout:
                raise PlatformError(
                    "Instagram is still processing the video after 10 minutes.",
                    "Press Retry in a few minutes. If it keeps happening, convert the video with Make it fit everywhere.",
                )
            self.sleep(self.poll_interval)
            waited += self.poll_interval
