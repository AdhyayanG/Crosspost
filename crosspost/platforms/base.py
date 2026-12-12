"""Shared plumbing for the platform modules.

Every platform exposes the same interface:

    connect(...) / status() / disconnect() /
    publish(video_path, details, progress_callback) -> {"url": str, "id": str}

progress_callback(stage, pct=None) where stage is "uploading", "processing" or
"publishing" and pct is 0..100 (or None when unknown).
"""
from __future__ import annotations

import io
import os
import uuid
from typing import Callable

ProgressCallback = Callable[..., None]


class ProgressFileReader:
    """File wrapper that reports upload progress.

    Defines __len__ (remaining bytes) but no tell/seek, so `requests` sends a
    Content-Length header instead of chunked transfer encoding.
    """

    def __init__(self, path, offset: int = 0, callback: Callable[[float], None] | None = None):
        self._f = open(path, "rb")
        self.total = os.path.getsize(path)
        self._f.seek(offset)
        self.sent = offset
        self._cb = callback
        self._last = -1

    def __len__(self) -> int:
        return self.total - self.sent

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = 1024 * 1024
        data = self._f.read(n)
        self.sent += len(data)
        if self._cb and self.total:
            pct = int(self.sent * 100 / self.total)
            if pct != self._last:
                self._last = pct
                self._cb(float(pct))
        return data

    def close(self) -> None:
        self._f.close()


class MultipartStream:
    """Streams a multipart/form-data body with one file part, reporting progress."""

    def __init__(self, fields: dict, file_field: str, path, filename: str,
                 callback: Callable[[float], None] | None = None):
        self.boundary = uuid.uuid4().hex
        head = b""
        for key, value in fields.items():
            head += (f'--{self.boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n').encode()
        head += (f'--{self.boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
                 f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        tail = f"\r\n--{self.boundary}--\r\n".encode()
        self._file = ProgressFileReader(path, 0, callback)
        self._parts = [io.BytesIO(head), self._file, io.BytesIO(tail)]
        self._remaining = len(head) + self._file.total + len(tail)

    @property
    def content_type(self) -> str:
        return f"multipart/form-data; boundary={self.boundary}"

    def __len__(self) -> int:
        return self._remaining

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = 1024 * 1024
        while self._parts:
            chunk = self._parts[0].read(n)
            if chunk:
                self._remaining -= len(chunk)
                return chunk
            self._parts.pop(0)
        return b""

    def close(self) -> None:
        self._file.close()
