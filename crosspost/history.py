"""Post history in SQLite at %APPDATA%\\CrossPost\\history.db."""
from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from .config import appdata_dir


class History:
    def __init__(self, path: Path | str | None = None, thumbs_dir: Path | str | None = None):
        self.path = Path(path) if path else appdata_dir() / "history.db"
        self.thumbs = Path(thumbs_dir) if thumbs_dir else self.path.parent / "thumbs"
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS posts (
                   id TEXT PRIMARY KEY,
                   created_at REAL NOT NULL,
                   file_name TEXT NOT NULL,
                   thumb TEXT,
                   demo INTEGER NOT NULL DEFAULT 0,
                   results TEXT NOT NULL
               )"""
        )
        self._db.commit()

    def upsert(self, job_id: str, file_name: str, results: dict, demo: bool,
               thumb_src: Path | str | None = None, created_at: float | None = None) -> None:
        with self._lock:
            thumb_name = None
            if thumb_src and Path(thumb_src).exists():
                thumb_name = f"{job_id}.jpg"
                dest = self.thumbs / thumb_name
                if not dest.exists():
                    shutil.copyfile(thumb_src, dest)
            existing = self._db.execute("SELECT created_at, thumb FROM posts WHERE id=?", (job_id,)).fetchone()
            if existing:
                created_at = existing["created_at"]
                thumb_name = thumb_name or existing["thumb"]
            self._db.execute(
                "INSERT OR REPLACE INTO posts (id, created_at, file_name, thumb, demo, results) VALUES (?,?,?,?,?,?)",
                (job_id, created_at or time.time(), file_name, thumb_name, int(demo), json.dumps(results)),
            )
            self._db.commit()

    def _row(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "created_at": row["created_at"],
            "file_name": row["file_name"],
            "has_thumb": bool(row["thumb"]),
            "demo": bool(row["demo"]),
            "results": json.loads(row["results"]),
        }

    def list(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM posts ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM posts WHERE id=?", (job_id,)).fetchone()
        return self._row(row) if row else None

    def thumb_path(self, job_id: str) -> Path | None:
        with self._lock:
            row = self._db.execute("SELECT thumb FROM posts WHERE id=?", (job_id,)).fetchone()
        if row and row["thumb"]:
            p = self.thumbs / row["thumb"]
            return p if p.exists() else None
        return None

    def delete(self, job_id: str) -> None:
        with self._lock:
            row = self._db.execute("SELECT thumb FROM posts WHERE id=?", (job_id,)).fetchone()
            self._db.execute("DELETE FROM posts WHERE id=?", (job_id,))
            self._db.commit()
        if row and row["thumb"]:
            (self.thumbs / row["thumb"]).unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self._db.close()
