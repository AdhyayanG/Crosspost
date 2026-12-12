"""FastAPI app: bound to 127.0.0.1, session token on every API call, Host header allow list."""
from __future__ import annotations

import html
from contextlib import asynccontextmanager
import logging
import secrets
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, media as media_mod
from .config import Settings
from .demo import DEMO_ACCOUNTS, DemoPublisher
from .errors import PlatformError
from .history import History
from .jobs import PLATFORMS, JobManager
from .media import MediaStore
from .platforms.facebook import Facebook
from .platforms.instagram import Instagram
from .platforms.meta import MetaAuth
from .platforms.youtube import YouTube
from .validation import validate
from .vault import Vault, VaultError

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
TOKEN_HEADER = "x-crosspost-token"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class Services:
    """Everything the routes need. Tests build this with fakes."""

    def __init__(self, settings=None, vault=None, history=None, store=None, session=None, sleep=time.sleep,
                 demo_factory=None):
        self.settings = settings or Settings()
        self.vault = vault or Vault()
        self.history = history or History()
        self.store = store or MediaStore(retention_days=int(self.settings.get("retention_days")))
        self.meta = MetaAuth(self.vault, self.settings, session=session, sleep=sleep)
        self.youtube = YouTube(self.vault, self.settings, sleep=sleep)
        self.instagram = Instagram(self.meta, session=session, sleep=sleep)
        self.facebook = Facebook(self.meta, session=session, sleep=sleep)
        self._demo_factory = demo_factory or (lambda name: DemoPublisher(name))
        self._demo = {}
        self.jobs = JobManager(self.history, self.publisher_for, lambda: bool(self.settings.get("demo")), self.mark_reconnect)

    @property
    def demo(self) -> bool:
        return bool(self.settings.get("demo"))

    def publisher_for(self, name: str, demo: bool):
        """`demo` is the mode the job was created in, so a demo post can never turn into a real one."""
        if demo:
            if name not in self._demo:
                self._demo[name] = self._demo_factory(name)
            return self._demo[name]
        return {"youtube": self.youtube, "instagram": self.instagram, "facebook": self.facebook}[name]

    def mark_reconnect(self, platform: str) -> None:
        if platform == "youtube":
            self.settings.set(youtube_needs_reconnect=True)
        else:
            self.meta.mark_reconnect()

    def accounts(self) -> dict:
        if self.demo:
            return {**{k: dict(v) for k, v in DEMO_ACCOUNTS.items()}, "meta": {**self.meta.status(), "pending_pages": []}}
        return {
            "youtube": self.youtube.status(),
            "instagram": self.instagram.status(),
            "facebook": self.facebook.status(),
            "meta": self.meta.status(),
        }


def create_app(services: Services | None = None, session_token: str | None = None) -> FastAPI:
    svc = services or Services()
    token = session_token or secrets.token_urlsafe(32)
    # media cleanup on startup and hourly
    def janitor():
        while True:
            try:
                svc.store.cleanup()
            except Exception:
                log.exception("Media cleanup failed")
            time.sleep(3600)

    @asynccontextmanager
    async def lifespan(_app):
        threading.Thread(target=janitor, daemon=True).start()
        yield

    app = FastAPI(title="CrossPost", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.services = svc
    app.state.token = token
    app.state.last_heartbeat = None

    # --------------------------------------------------------- guard ---
    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = request.headers.get("host", "")
        hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
        if hostname not in ALLOWED_HOSTS:
            return JSONResponse({"error": "Host not allowed."}, status_code=403)
        path = request.url.path
        # The Meta redirect is a plain browser navigation, so it cannot carry the header; it is protected by `state`.
        if path.startswith("/api/") and path != "/api/meta/callback":
            if not secrets.compare_digest(request.headers.get(TOKEN_HEADER, ""), token):
                return JSONResponse({"error": "Missing or wrong session token. Reload CrossPost."}, status_code=401)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def err(message: str, status: int = 400, **extra):
        return JSONResponse({"error": message, **extra}, status_code=status)

    def platform_err(exc: PlatformError, status: int = 400):
        return JSONResponse({"error": exc.message, "hint": exc.hint, "reconnect": exc.reconnect}, status_code=status)

    # --------------------------------------------------------- pages ---
    @app.get("/", response_class=HTMLResponse)
    def index():
        page = (STATIC / "index.html").read_text(encoding="utf-8").replace("__SESSION_TOKEN__", token)
        return HTMLResponse(page)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ----------------------------------------------------------- state ---
    @app.get("/api/state")
    def state():
        return {
            "version": __version__,
            "demo": svc.demo,
            "ffmpeg": media_mod.tools_available(),
            "accounts": svc.accounts(),
            "settings": {k: svc.settings.get(k) for k in ("port", "graph_version", "retention_days")},
        }

    @app.post("/api/heartbeat")
    def heartbeat():
        app.state.last_heartbeat = time.time()
        return {"ok": True}

    @app.post("/api/demo")
    def set_demo(body: dict = Body(...)):
        svc.settings.set(demo=bool(body.get("enabled")))
        return {"demo": svc.demo, "accounts": svc.accounts()}

    @app.post("/api/settings")
    def set_settings(body: dict = Body(...)):
        updates = {}
        gv = str(body.get("graph_version", "")).strip()
        if gv:
            if not (gv.startswith("v") and gv[1:].replace(".", "").isdigit()):
                return err("Graph API version should look like v26.0.")
            updates["graph_version"] = gv
        if "retention_days" in body:
            try:
                days = int(body["retention_days"])
                if not 1 <= days <= 365:
                    raise ValueError
            except (TypeError, ValueError):
                return err("Keep uploaded videos for 1 to 365 days.")
            updates["retention_days"] = days
            svc.store.retention_days = days
        svc.settings.set(**updates)
        return {"ok": True}

    # ----------------------------------------------------------- media ---
    @app.post("/api/media")
    def upload_media(file: UploadFile = File(...)):
        try:
            rec = svc.store.save_upload(file.filename or "video", file.file)
        except ValueError as exc:
            return err(str(exc), 422)
        return svc.store.public(rec)

    def _media(media_id: str):
        try:
            return svc.store.get(media_id)
        except KeyError:
            return None

    @app.get("/api/media/{media_id}")
    def media_info(media_id: str):
        rec = _media(media_id)
        return svc.store.public(rec) if rec else err("Unknown video.", 404)

    @app.get("/api/media/{media_id}/thumb")
    def media_thumb(media_id: str):
        rec = _media(media_id)
        if not rec or not rec.get("thumb") or not Path(rec["thumb"]).exists():
            return err("No thumbnail.", 404)
        return FileResponse(rec["thumb"], media_type="image/jpeg")

    @app.delete("/api/media/{media_id}")
    def media_delete(media_id: str):
        if _media(media_id):
            svc.store.delete(media_id)
        return {"ok": True}

    @app.post("/api/media/{media_id}/convert")
    def convert_start(media_id: str):
        if not _media(media_id):
            return err("Unknown video.", 404)
        try:
            return svc.store.converter.start(media_id)
        except ValueError as exc:
            return err(str(exc), 422)

    @app.get("/api/media/{media_id}/convert")
    def convert_status(media_id: str):
        st = dict(svc.store.converter.status(media_id))
        if st["status"] == "done":
            st["media"] = svc.store.public(svc.store.get(media_id))
        return st

    # ------------------------------------------------------------ jobs ---
    @app.post("/api/jobs")
    def create_job(body: dict = Body(...)):
        rec = _media(str(body.get("media_id", "")))
        if not rec:
            return err("Upload a video first.", 404)
        selected = {p: v for p, v in (body.get("platforms") or {}).items() if p in PLATFORMS and isinstance(v, dict)}
        if not selected:
            return err("Turn on at least one platform.", 422)
        problems = {p: validate(p, d) for p, d in selected.items()}
        problems = {p: e for p, e in problems.items() if e}
        if problems:
            return err("Some fields need fixing.", 422, fields=problems)
        if not svc.demo:
            accounts = svc.accounts()
            missing = [p for p in selected if not accounts[p]["connected"]]
            if missing:
                return err("Connect these accounts first: " + ", ".join(missing) + ".", 409, missing=missing)
        return svc.jobs.create(rec, selected, str(body.get("request_id") or ""))

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        try:
            return svc.jobs.get(job_id)
        except KeyError:
            return err("Unknown job.", 404)

    @app.post("/api/jobs/{job_id}/retry/{platform}")
    def job_retry(job_id: str, platform: str):
        try:
            return svc.jobs.retry(job_id, platform)
        except KeyError:
            return err("Unknown job or platform.", 404)
        except ValueError as exc:
            return err(str(exc), 409)

    # --------------------------------------------------------- history ---
    @app.get("/api/history")
    def history_list():
        active = svc.jobs.active_ids()
        return {"items": [{**item, "active": item["id"] in active} for item in svc.history.list()]}

    @app.get("/api/history/{job_id}/thumb")
    def history_thumb(job_id: str):
        path = svc.history.thumb_path(job_id)
        return FileResponse(path, media_type="image/jpeg") if path else err("No thumbnail.", 404)

    @app.delete("/api/history/{job_id}")
    def history_delete(job_id: str):
        svc.history.delete(job_id)
        return {"ok": True}

    # -------------------------------------------------------- accounts ---
    @app.get("/api/accounts")
    def accounts():
        return svc.accounts()

    @app.post("/api/accounts/youtube/client-secret")
    def yt_secret(body: dict = Body(...)):
        try:
            svc.youtube.save_client_secret(str(body.get("text", "")))
        except PlatformError as exc:
            return platform_err(exc, 422)
        except VaultError as exc:
            return err(str(exc), 500)
        return svc.accounts()

    @app.post("/api/accounts/youtube/connect")
    def yt_connect():
        try:
            svc.youtube._client_config()
        except PlatformError as exc:
            return platform_err(exc, 409)
        svc.youtube.start_connect()
        return svc.accounts()

    @app.post("/api/accounts/youtube/cancel")
    def yt_cancel():
        svc.youtube.cancel_connect()
        return svc.accounts()

    @app.post("/api/accounts/youtube/disconnect")
    def yt_disconnect(body: dict = Body(default={})):
        (svc.youtube.forget_keys if body.get("forget_keys") else svc.youtube.disconnect)()
        return svc.accounts()

    @app.post("/api/accounts/meta/config")
    def meta_config(body: dict = Body(...)):
        try:
            svc.meta.save_app(str(body.get("app_id", "")), str(body.get("app_secret", "")), str(body.get("config_id", "")))
        except PlatformError as exc:
            return platform_err(exc, 422)
        except VaultError as exc:
            return err(str(exc), 500)
        return svc.accounts()

    @app.post("/api/accounts/meta/start")
    def meta_start():
        try:
            url = svc.meta.start()
        except PlatformError as exc:
            return platform_err(exc, 409)
        return {"url": url, "accounts": svc.accounts()}

    @app.post("/api/accounts/meta/cancel")
    def meta_cancel():
        svc.meta.cancel()
        return svc.accounts()

    @app.get("/api/meta/callback", response_class=HTMLResponse)
    def meta_callback(code: str | None = None, state: str | None = None, error: str | None = None):
        try:
            result = svc.meta.handle_callback(code, state, error)
            if result["status"] == "connected":
                title, body = "Connected", "Facebook and Instagram are connected. You can close this tab and go back to CrossPost."
            else:
                title, body = "Almost done", "Go back to CrossPost and choose which Page to use."
            ok = True
        except PlatformError as exc:
            title, body, ok = "Could not connect", f"{exc.message} {exc.hint}".strip(), False
        except Exception:
            log.exception("Meta callback failed")
            title, body, ok = "Could not connect", "Something unexpected went wrong. Go back to CrossPost and try again.", False
        return HTMLResponse(
            f'<!doctype html><meta charset="utf-8"><title>CrossPost</title>'
            f'<link rel="stylesheet" href="/static/css/callback.css">'
            f'<main class="{"ok" if ok else "bad"}"><h1>{html.escape(title)}</h1><p>{html.escape(body)}</p></main>'
        )

    @app.post("/api/accounts/meta/select-page")
    def meta_select(body: dict = Body(...)):
        try:
            svc.meta.select_page(str(body.get("page_id", "")))
        except PlatformError as exc:
            return platform_err(exc, 422)
        return svc.accounts()

    @app.post("/api/accounts/meta/token")
    def meta_token(body: dict = Body(...)):
        try:
            result = svc.meta.connect_with_token(str(body.get("token", "")))
        except PlatformError as exc:
            return platform_err(exc, 422)
        return {"result": result, "accounts": svc.accounts()}

    @app.post("/api/accounts/meta/disconnect")
    def meta_disconnect(body: dict = Body(default={})):
        (svc.meta.forget_keys if body.get("forget_keys") else svc.meta.disconnect)()
        return svc.accounts()

    return app
