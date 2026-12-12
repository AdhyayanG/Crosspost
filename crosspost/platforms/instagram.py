"""Instagram Reels through the Instagram API with Facebook Login (resumable upload from the PC)."""
from __future__ import annotations

import logging
import os
import time

from ..errors import PlatformError
from .meta import GraphClient, MetaAuth, bytes_transferred, resume_state, upload_with_resume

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

    def _graph(self, method: str, path: str, params: dict | None = None, data: dict | None = None,
               retries: int = 2) -> dict:
        """Call with the Page token. If Meta rejects it, retry once with the long-lived user token."""
        while True:
            try:
                return self._client().call(method, path, token=self._tokens[self._idx], params=params, data=data,
                                           retries=retries)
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
        resume = resume_state(details, "ig_id", ig_id)
        self._idx = min(resume.get("token_idx", 0), len(self._tokens) - 1)

        # An earlier attempt may have uploaded, or even published, this Reel. Carry on from there.
        container_id = resume.get("container_id")
        if container_id:
            progress_callback("processing", None)
            if self._container_status(container_id).get("status_code") in ("ERROR", "EXPIRED"):
                container_id = None  # never published and unusable, so a new upload is safe
        if not container_id:
            container_id = self._upload(video_path, ig_id, details, progress_callback)
            resume.update(container_id=container_id, token_idx=self._idx)
            progress_callback("processing", None)

        media_id = None
        if self._wait_until_finished(container_id) != "PUBLISHED":
            progress_callback("publishing", None)
            try:
                # No automatic resend: if the answer gets lost, the container tells us whether it went out.
                media_id = self._graph("POST", f"{ig_id}/media_publish", data={"creation_id": container_id}, retries=0)["id"]
            except PlatformError:
                if not self._was_published(container_id):
                    raise
        return self._result(media_id)

    def _upload(self, video_path, ig_id: str, details: dict, progress_callback) -> str:
        """Create the Reel container and send the file. Returns the container id."""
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
        return container_id

    def _result(self, media_id: str | None) -> dict:
        """The Reel is live by now, so a missing link must not count as a failure."""
        link = None
        if media_id:
            try:
                link = self._graph("GET", media_id, params={"fields": "permalink"}).get("permalink")
            except PlatformError:
                log.warning("Instagram published the Reel but its link could not be read")
        if link:
            return {"url": link, "id": media_id}
        username = self.meta.settings.get("meta_ig_username")
        return {
            "url": f"https://www.instagram.com/{username}/" if username else "https://www.instagram.com/",
            "id": media_id,
            "note": "The Reel is live, but Instagram did not return its link. This opens your profile instead.",
        }

    def _container_status(self, container_id: str) -> dict:
        return self._graph("GET", container_id, params={"fields": "status_code,status"})

    def _was_published(self, container_id: str) -> bool:
        try:
            return self._container_status(container_id).get("status_code") == "PUBLISHED"
        except PlatformError:
            return False

    def _wait_until_finished(self, container_id: str) -> str:
        """Returns FINISHED (ready to publish) or PUBLISHED (an earlier attempt already went through)."""
        waited = 0
        while True:
            st = self._container_status(container_id)
            code = st.get("status_code")
            if code in ("FINISHED", "PUBLISHED"):
                return code
            if code in ("ERROR", "EXPIRED"):
                detail = st.get("status") or "no details given"
                raise PlatformError(f"Instagram could not process the video ({code}): {detail}", PROCESSING_HINT)
            if waited >= self.poll_timeout:
                raise PlatformError(
                    "Instagram is still processing the video after 10 minutes.",
                    "Press Retry in a few minutes. CrossPost picks up this upload again instead of starting over.",
                )
            self.sleep(self.poll_interval)
            waited += self.poll_interval
