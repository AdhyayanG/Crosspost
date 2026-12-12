"""Paths and non-secret settings. Secrets never live here (see vault.py)."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

APP_NAME = "CrossPost"

DEFAULTS: dict = {
    "port": 8765,
    "graph_version": "v26.0",
    "retention_days": 7,
    "demo": False,
    "meta_app_id": "",
    "meta_config_id": "",
    "meta_page_id": "",
    "meta_page_name": "",
    "meta_ig_id": "",
    "meta_ig_username": "",
    "meta_needs_reconnect": False,
    "youtube_channel": "",
    "youtube_needs_reconnect": False,
}


def appdata_dir() -> Path:
    """%APPDATA%\\CrossPost on Windows (CROSSPOST_APPDATA overrides, used by tests)."""
    override = os.environ.get("CROSSPOST_APPDATA")
    base = Path(override) if override else Path(os.environ.get("APPDATA") or Path.home() / ".config") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def localdata_dir() -> Path:
    """%LOCALAPPDATA%\\CrossPost on Windows (CROSSPOST_LOCALAPPDATA overrides)."""
    override = os.environ.get("CROSSPOST_LOCALAPPDATA")
    base = Path(override) if override else Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


class Settings:
    """Small JSON-backed settings store. Thread-safe, atomic writes."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else appdata_dir() / "settings.json"
        self._lock = threading.RLock()
        self._data = dict(DEFAULTS)
        self._load()
        if os.environ.get("CROSSPOST_PORT", "").isdigit():
            self._data["port"] = int(os.environ["CROSSPOST_PORT"])
        if os.environ.get("CROSSPOST_DEMO") == "1":
            self._data["demo"] = True

    def _load(self) -> None:
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                self._data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def get(self, key: str):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def set(self, **values) -> None:
        with self._lock:
            for k, v in values.items():
                if k in DEFAULTS:
                    self._data[k] = v
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def as_dict(self) -> dict:
        with self._lock:
            return dict(self._data)


_SECRET_PATTERN = re.compile(
    r"(access_token=|client_secret=|fb_exchange_token=|refresh_token=|code=|OAuth |Bearer )[^&\s'\"]+"
)


class RedactFilter(logging.Filter):
    """Belt and braces: scrub anything token-shaped before it reaches a log."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = _SECRET_PATTERN.sub(r"\1[redacted]", record.getMessage())
            record.args = ()
        except Exception:  # pragma: no cover
            pass
        return True


def setup_logging() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactFilter) for h in root.handlers for f in h.filters):
        handler = logging.StreamHandler()
        handler.addFilter(RedactFilter())
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("googleapiclient").setLevel(logging.WARNING)
