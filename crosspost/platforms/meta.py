"""Meta (Facebook + Instagram) shared pieces: Graph client, resumable upload, OAuth."""
from __future__ import annotations

import logging
import secrets
import time
import urllib.parse
import webbrowser

import requests

from ..errors import PlatformError, from_graph
from .base import ProgressFileReader

log = logging.getLogger(__name__)

SCOPES = [
    "pages_show_list", "pages_read_engagement", "pages_manage_posts",
    "instagram_basic", "instagram_content_publish", "business_management",
]
STATE_TTL = 600


class GraphClient:
    def __init__(self, version: str, session=None, sleep=time.sleep):
        self.version = version
        self.session = session or requests.Session()
        self.sleep = sleep

    def url(self, path: str, host: str = "graph.facebook.com") -> str:
        return f"https://{host}/{self.version}/{path.lstrip('/')}"

    def call(self, method: str, path: str, token: str | None = None, params: dict | None = None,
             data=None, url: str | None = None, headers: dict | None = None, retries: int = 2) -> dict:
        full = url or self.url(path)
        query = dict(params or {})
        form = dict(data) if isinstance(data, dict) else data
        if token:
            if method == "GET":
                query["access_token"] = token
            elif isinstance(form, dict) or form is None:
                form = form or {}
                form["access_token"] = token
        attempt = 0
        while True:
            try:
                resp = self.session.request(method, full, params=query or None, data=form, headers=headers, timeout=60)
            except requests.RequestException as exc:
                if attempt < retries:
                    attempt += 1
                    self.sleep(2 * attempt)
                    continue
                raise PlatformError("Could not reach Meta's servers.", "Check your internet connection and retry.") from exc
            try:
                payload = resp.json()
            except ValueError:
                payload = None
            if resp.status_code >= 500 and attempt < retries:
                attempt += 1
                self.sleep(2 * attempt)
                continue
            if resp.status_code >= 400 or (isinstance(payload, dict) and "error" in payload):
                raise from_graph(payload, resp.status_code)
            return payload if isinstance(payload, dict) else {}


def upload_with_resume(session, sleep, url: str, token: str, path, size: int, progress,
                       get_offset, max_tries: int = 3) -> None:
    """POST the raw file to a rupload.facebook.com URL, resuming from the server's offset if it breaks."""
    offset = 0
    for attempt in range(max_tries):
        reader = ProgressFileReader(path, offset, progress)
        try:
            resp = session.request(
                "POST", url,
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": str(offset),
                    "file_size": str(size),
                    "Content-Length": str(size - offset),
                },
                data=reader, timeout=(15, 900),
            )
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if 200 <= resp.status_code < 300 and body.get("success", True) is not False:
                progress(100.0)
                return
            debug = (body or {}).get("debug_info") or {}
            if 400 <= resp.status_code < 500 and debug.get("retriable") is False:
                raise from_graph(body, resp.status_code)
            if "error" in (body or {}) and not (500 <= resp.status_code < 600):
                raise from_graph(body, resp.status_code)
        except requests.RequestException:
            pass
        finally:
            reader.close()
        sleep(2 * (attempt + 1))
        try:
            offset = max(0, int(get_offset()))
        except PlatformError:
            pass
        if offset >= size:
            progress(100.0)
            return
    raise PlatformError(
        "The upload to Meta kept breaking.",
        "Check your internet connection and press Retry. The upload resumes from where it stopped.",
    )


def bytes_transferred(status_payload: dict) -> int:
    """Pull uploading_phase.bytes_transferred out of a video_status / status object."""
    for key in ("video_status", "status"):
        node = status_payload.get(key)
        if isinstance(node, dict):
            phase = node.get("uploading_phase") or {}
            if "bytes_transferred" in phase:
                return int(phase["bytes_transferred"])
    return 0


def resume_state(details: dict, key: str, account_id: str) -> dict:
    """What an earlier attempt of this post already did. Forgotten if the account was changed since."""
    resume = details.get("_resume")
    if resume is None:
        resume = {}
    if resume.get(key) != account_id:
        resume.clear()
        resume[key] = account_id
    return resume


class MetaAuth:
    """Connect flow for Instagram and Facebook Page, plus stored account details."""

    def __init__(self, vault, settings, session=None, sleep=time.sleep, opener=webbrowser.open):
        self.vault = vault
        self.settings = settings
        self.session = session or requests.Session()
        self.sleep = sleep
        self.opener = opener
        self._state: tuple[str, float] | None = None
        self._pending: list[dict] = []
        self._pending_user_token = ""
        self.error = ""
        self.connecting = False

    @property
    def client(self) -> GraphClient:
        return GraphClient(self.settings.get("graph_version"), self.session, self.sleep)

    # --------------------------------------------------------------- app ---
    def save_app(self, app_id: str, app_secret: str, config_id: str = "") -> None:
        app_id, app_secret = app_id.strip(), app_secret.strip()
        if not app_id.isdigit():
            raise PlatformError("The App ID should be a number.", "Copy it from App settings > Basic in the Meta developer dashboard.")
        if app_secret:
            self.vault.set("meta_app_secret", app_secret)
        elif not self.vault.has("meta_app_secret"):
            raise PlatformError("Enter the App Secret too.", "Find it under App settings > Basic > App secret.")
        self.settings.set(meta_app_id=app_id, meta_config_id=config_id.strip())

    def redirect_uri(self) -> str:
        return f"http://localhost:{self.settings.get('port')}/api/meta/callback"

    def _app(self) -> tuple[str, str]:
        app_id, secret = self.settings.get("meta_app_id"), self.vault.get("meta_app_secret")
        if not app_id or not secret:
            raise PlatformError("The Meta app is not set up yet.", "Enter your App ID and App Secret on the Accounts screen first.")
        return app_id, secret

    # ----------------------------------------------------------- connect ---
    def authorize_url(self) -> str:
        app_id, _ = self._app()
        state = secrets.token_urlsafe(24)
        self._state = (state, time.time())
        params = {
            "client_id": app_id, "redirect_uri": self.redirect_uri(), "state": state, "response_type": "code",
        }
        config_id = self.settings.get("meta_config_id")
        if config_id:
            params["config_id"] = config_id
            params["override_default_response_type"] = "true"
        else:
            params["scope"] = ",".join(SCOPES)
        return f"https://www.facebook.com/{self.settings.get('graph_version')}/dialog/oauth?" + urllib.parse.urlencode(params)

    def start(self) -> str:
        url = self.authorize_url()
        self.error, self.connecting = "", True
        self.opener(url)
        return url

    def cancel(self) -> None:
        """Stop waiting for a login, for example because its page was closed. The old page stops working."""
        self._state, self.connecting, self.error = None, False, ""
        self._pending, self._pending_user_token = [], ""

    def handle_callback(self, code: str | None, state: str | None, error: str | None = None) -> dict:
        """Called by /api/meta/callback. Returns {"status": "connected"|"choose"}."""
        try:
            if error:
                raise PlatformError("Facebook login was cancelled or refused.", "Press Connect and accept all permissions.")
            if not self._state or not state or not secrets.compare_digest(self._state[0], state) \
                    or time.time() - self._state[1] > STATE_TTL:
                raise PlatformError("This login link is not valid any more.", "Press Connect in CrossPost to start again.")
            self._state = None
            if not code:
                raise PlatformError("Facebook did not return a login code.", "Press Connect and try again.")
            app_id, secret = self._app()
            short = self.client.call("GET", "oauth/access_token", params={
                "client_id": app_id, "redirect_uri": self.redirect_uri(), "client_secret": secret, "code": code,
            })["access_token"]
            return self._after_user_token(short)
        except PlatformError as exc:
            self.error = exc.message + (" " + exc.hint if exc.hint else "")
            self.connecting = False
            raise

    def connect_with_token(self, token: str) -> dict:
        """Fallback: a user token pasted from Graph API Explorer."""
        try:
            token = token.strip()
            if not token:
                raise PlatformError("Paste a user access token first.", "Generate one in Graph API Explorer with the permissions listed in the README.")
            return self._after_user_token(token)
        except PlatformError as exc:
            self.error = exc.message + (" " + exc.hint if exc.hint else "")
            raise

    def _after_user_token(self, short_token: str) -> dict:
        app_id, secret = self._app()
        long = self.client.call("GET", "oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret,
            "fb_exchange_token": short_token,
        })["access_token"]
        pages = self.client.call("GET", "me/accounts", token=long, params={
            "fields": "id,name,access_token,instagram_business_account{id,username}", "limit": 100,
        }).get("data", [])
        if not pages:
            raise PlatformError(
                "No Facebook Pages were found for this login.",
                "Make sure you are an admin of the Page and ticked the Page when Facebook asked which Pages to allow.",
            )
        self._pending, self._pending_user_token = pages, long
        if len(pages) == 1:
            self.select_page(pages[0]["id"])
            return {"status": "connected"}
        return {"status": "choose"}

    def pending_pages(self) -> list[dict]:
        return [
            {"id": p["id"], "name": p["name"], "instagram": (p.get("instagram_business_account") or {}).get("username", "")}
            for p in self._pending
        ]

    def select_page(self, page_id: str) -> None:
        page = next((p for p in self._pending if p["id"] == page_id), None)
        if not page:
            raise PlatformError("That Page is not in the list.", "Press Connect again.")
        ig = page.get("instagram_business_account") or {}
        self.vault.set("meta_page_token", page["access_token"])
        self.vault.set("meta_user_token", self._pending_user_token)
        self.settings.set(
            meta_page_id=page["id"], meta_page_name=page["name"],
            meta_ig_id=ig.get("id", ""), meta_ig_username=ig.get("username", ""),
            meta_needs_reconnect=False,
        )
        self._pending, self._pending_user_token = [], ""
        self.connecting, self.error = False, ""

    # ------------------------------------------------------------ status ---
    def page_token(self) -> str:
        token = self.vault.get("meta_page_token")
        if not token:
            raise PlatformError("Facebook is not connected.", "Connect on the Accounts screen.", reconnect=True)
        return token

    def user_token(self) -> str | None:
        return self.vault.get("meta_user_token")

    def status(self) -> dict:
        if self.connecting and self._state and time.time() - self._state[1] > STATE_TTL:
            self._state, self.connecting = None, False
            self.error = "The Facebook login was not finished in time. Press Connect to try again."
        connected = self.vault.has("meta_page_token") and bool(self.settings.get("meta_page_id"))
        needs = bool(self.settings.get("meta_needs_reconnect")) and connected
        ig_user = self.settings.get("meta_ig_username")
        return {
            "configured": bool(self.settings.get("meta_app_id")) and self.vault.has("meta_app_secret"),
            "app_id": self.settings.get("meta_app_id"),
            "config_id": self.settings.get("meta_config_id"),
            "redirect_uri": self.redirect_uri(),
            "connected": connected and not needs,
            "needs_reconnect": needs,
            "page": self.settings.get("meta_page_name") if connected else "",
            "instagram": ig_user if connected else "",
            "instagram_linked": bool(self.settings.get("meta_ig_id")) if connected else False,
            "pending_pages": self.pending_pages(),
            "connecting": self.connecting,
            "error": self.error,
        }

    def mark_reconnect(self) -> None:
        self.settings.set(meta_needs_reconnect=True)

    def disconnect(self) -> None:
        for name in ("meta_page_token", "meta_user_token"):
            self.vault.delete(name)
        self.settings.set(meta_page_id="", meta_page_name="", meta_ig_id="", meta_ig_username="", meta_needs_reconnect=False)
        self._pending, self.connecting, self.error = [], False, ""

    def forget_keys(self) -> None:
        self.disconnect()
        self.vault.delete("meta_app_secret")
        self.settings.set(meta_app_id="", meta_config_id="")
