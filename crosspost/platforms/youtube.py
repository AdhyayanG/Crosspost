"""YouTube Data API v3: OAuth desktop loopback flow and resumable videos.insert."""
from __future__ import annotations

import http.client
import json
import logging
import socket
import threading
import time
from pathlib import Path

from ..errors import PlatformError, from_google

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
CHUNK_SIZE = 8 * 1024 * 1024
RETRIABLE_STATUS = {500, 502, 503, 504}
MAX_RETRIES = 8
LOGIN_TIMEOUT = 600  # seconds to finish the Google sign-in page

EXPIRY_HINT = (
    "Google signs you out every 7 days while your Google Cloud app is in Testing mode. "
    "Reconnect now, and see the README for how to avoid the weekly expiry."
)


def youtube_url(video_id: str, media: dict | None) -> str:
    """Square or vertical videos of 3 minutes or less become Shorts."""
    media = media or {}
    w, h, d = media.get("width"), media.get("height"), media.get("duration")
    if w and h and d is not None and h >= w and d <= 180:
        return f"https://youtube.com/shorts/{video_id}"
    return f"https://www.youtube.com/watch?v={video_id}"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _retriable_exceptions():
    import httplib2

    return (ConnectionError, TimeoutError, socket.error, http.client.HTTPException, httplib2.HttpLib2Error)


def resumable_upload(request, progress, sleep=time.sleep, max_retries: int = MAX_RETRIES) -> dict:
    """Drive request.next_chunk() with progress and retries on 5xx and network errors."""
    from googleapiclient.errors import HttpError

    response, retries = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status is not None:
                progress("uploading", status.progress() * 100)
            retries = 0
        except HttpError as exc:
            code = getattr(exc.resp, "status", 0)
            if code in RETRIABLE_STATUS and retries < max_retries:
                retries += 1
                sleep(min(2 ** retries, 60))
                continue
            raise from_google(exc)
        except _retriable_exceptions() as exc:
            if retries >= max_retries:
                raise PlatformError(
                    "The connection to YouTube kept dropping during the upload.",
                    "Check your internet connection and press Retry.",
                ) from exc
            retries += 1
            sleep(min(2 ** retries, 60))
    if "id" not in response:
        raise PlatformError("YouTube accepted the upload but did not return a video id.", "Check your channel in YouTube Studio before retrying.")
    return response


class YouTube:
    name = "youtube"

    def __init__(self, vault, settings, sleep=time.sleep, service_factory=None,
                 flow_factory=None, media_upload_factory=None):
        self.vault = vault
        self.settings = settings
        self.sleep = sleep
        self._service_factory = service_factory
        self._flow_factory = flow_factory
        self._media_upload_factory = media_upload_factory
        self.last_error = ""
        self._lock = threading.RLock()
        self._login: dict | None = None  # the sign-in we are waiting for

    @property
    def connecting(self) -> bool:
        return self._login is not None

    # ------------------------------------------------------------- setup ---
    def save_client_secret(self, text: str) -> None:
        try:
            data = json.loads(text)
        except ValueError:
            raise PlatformError("That is not valid JSON.", "Load the client_secret.json file you downloaded from Google Cloud.")
        cfg = data.get("installed")
        if not cfg:
            hint = "This looks like a Web application client." if "web" in data else ""
            raise PlatformError(
                "This file is not a Desktop app OAuth client.",
                f"{hint} In Google Cloud, create an OAuth client of type Desktop app and download its JSON.".strip(),
            )
        if not cfg.get("client_id") or not cfg.get("client_secret"):
            raise PlatformError("The file has no client_id or client_secret.", "Download client_secret.json again.")
        self.vault.set("youtube_client_secret", json.dumps({"installed": cfg}))

    def _client_config(self) -> dict:
        raw = self.vault.get("youtube_client_secret")
        if not raw:
            raise PlatformError("No Google client secret is loaded yet.", "Open Accounts and load your client_secret.json first.")
        return json.loads(raw)

    # ----------------------------------------------------------- connect ---
    def connect(self, login: dict | None = None) -> dict:
        """Opens the browser for consent (loopback redirect) and stores the token.

        `login` is set by start_connect(). If it was cancelled or replaced meanwhile, the result is dropped."""
        cfg = self._client_config()
        if self._flow_factory:
            flow = self._flow_factory(cfg, SCOPES)
        else:
            from google_auth_oauthlib.flow import InstalledAppFlow

            flow = InstalledAppFlow.from_client_config(cfg, SCOPES)
        creds = flow.run_local_server(
            port=login["port"] if login else 0, open_browser=True, prompt="consent", timeout_seconds=LOGIN_TIMEOUT,
            authorization_prompt_message="",
            success_message="CrossPost is connected to YouTube. You can close this tab.",
        )
        with self._lock:
            if login is not None and self._login is not login:
                return self.status()
            self.vault.set("youtube_token", creds.to_json())
        name = self._fetch_channel_name(creds)
        self.settings.set(youtube_channel=name, youtube_needs_reconnect=False)
        return self.status()

    def _build(self, creds):
        if self._service_factory:
            return self._service_factory(creds)
        from googleapiclient.discovery import build

        return build("youtube", "v3", credentials=creds, cache_discovery=False)

    def _fetch_channel_name(self, creds) -> str:
        from googleapiclient.errors import HttpError

        try:
            resp = self._build(creds).channels().list(part="snippet", mine=True).execute()
        except HttpError as exc:
            raise from_google(exc)
        items = resp.get("items") or []
        if not items:
            raise PlatformError("This Google account has no YouTube channel.", "Create a channel on youtube.com, then connect again.")
        return items[0]["snippet"]["title"]

    def start_connect(self) -> None:
        """Run connect() on a background thread so the UI can poll.

        Nothing tells us when the sign-in page is closed, so starting again replaces the sign-in we were waiting for."""
        with self._lock:
            self.cancel_connect()
            login = {"port": _free_port()}
            self._login = login
        started = time.monotonic()

        def run():
            error = ""
            try:
                self.connect(login)
            except PlatformError as exc:
                error = exc.message
            except Exception as exc:
                if self._login is not login:
                    return  # cancelled, so this is expected
                if time.monotonic() - started >= LOGIN_TIMEOUT:
                    error = "The Google sign-in was not finished in time. Press Connect YouTube to try again."
                else:
                    log.exception("YouTube connect failed")
                    error = f"Sign-in did not finish: {exc}"
            finally:
                with self._lock:
                    if self._login is login:
                        self._login, self.last_error = None, error

        threading.Thread(target=run, daemon=True).start()

    def cancel_connect(self) -> None:
        """Stop waiting for a sign-in, for example because its page was closed."""
        with self._lock:
            login, self._login = self._login, None
            self.last_error = ""
        if login:
            # An empty request makes the waiting listener stop, so the old page cannot connect any more.
            try:
                with socket.create_connection(("127.0.0.1", login["port"]), timeout=1) as s:
                    s.sendall(b"GET / HTTP/1.0\r\n\r\n")
                    s.recv(1)
            except OSError:
                pass

    # ------------------------------------------------------- credentials ---
    def get_credentials(self):
        raw = self.vault.get("youtube_token")
        if not raw:
            raise PlatformError("YouTube is not connected.", "Connect YouTube on the Accounts screen.", reconnect=True)
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
        if not creds.valid:
            try:
                if not creds.refresh_token:
                    raise RefreshError("no refresh token")
                creds.refresh(Request())
            except RefreshError:
                self.settings.set(youtube_needs_reconnect=True)
                raise PlatformError("YouTube needs you to sign in again.", EXPIRY_HINT, reconnect=True)
            self.vault.set("youtube_token", creds.to_json())
        return creds

    # ------------------------------------------------------------ status ---
    def status(self) -> dict:
        configured = self.vault.has("youtube_client_secret")
        has_token = self.vault.has("youtube_token")
        needs = bool(self.settings.get("youtube_needs_reconnect")) and has_token
        return {
            "configured": configured,
            "connected": has_token and not needs,
            "needs_reconnect": needs,
            "name": self.settings.get("youtube_channel") if has_token else "",
            "connecting": self.connecting,
            "error": self.last_error,
            "message": EXPIRY_HINT if needs else "",
        }

    def disconnect(self) -> None:
        self.vault.delete("youtube_token")
        self.settings.set(youtube_channel="", youtube_needs_reconnect=False)

    def forget_keys(self) -> None:
        self.disconnect()
        self.vault.delete("youtube_client_secret")

    # ----------------------------------------------------------- publish ---
    def publish(self, video_path, details: dict, progress_callback) -> dict:
        media = details.get("_media") or {}
        creds = self.get_credentials()
        service = self._build(creds)

        tags = details.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        body = {
            "snippet": {
                "title": details["title"],
                "description": details.get("description", ""),
                "tags": tags,
                "categoryId": str(details.get("category", "20")),
            },
            "status": {
                "privacyStatus": details.get("privacy", "public"),
                "selfDeclaredMadeForKids": bool(details.get("made_for_kids", False)),
            },
        }
        if self._media_upload_factory:
            media_body = self._media_upload_factory(str(video_path), CHUNK_SIZE)
        else:
            from googleapiclient.http import MediaFileUpload

            media_body = MediaFileUpload(str(video_path), chunksize=CHUNK_SIZE, resumable=True, mimetype="video/*")
        request = service.videos().insert(
            part="snippet,status", body=body, media_body=media_body,
            notifySubscribers=bool(details.get("notify_subscribers", True)),
        )
        progress_callback("uploading", 0.0)
        response = resumable_upload(request, progress_callback, self.sleep)
        progress_callback("processing", None)
        video_id = response["id"]
        return {"url": youtube_url(video_id, media), "id": video_id}
