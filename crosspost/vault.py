"""Secret storage in Windows Credential Manager through keyring.

One entry per secret. Windows stores the password as UTF-16 with a 2.5 KB blob
limit, so a long secret is split over several entries (name, name#1, name#2...)
that are reassembled on read.
"""
from __future__ import annotations

from typing import Protocol

SERVICE = "CrossPost"
CHUNK_CHARS = 900  # 900 chars * 2 bytes (UTF-16) stays well under 2560 bytes
_MARK = "\x1fchunks:"

SECRET_NAMES = (
    "youtube_client_secret",
    "youtube_token",
    "meta_app_secret",
    "meta_user_token",
    "meta_page_token",
)


class VaultError(Exception):
    pass


class _Backend(Protocol):
    def get_password(self, service: str, username: str): ...
    def set_password(self, service: str, username: str, password: str): ...
    def delete_password(self, service: str, username: str): ...


class InMemoryBackend:
    """Backend for tests and demo runs where no OS keyring is wanted."""

    def __init__(self):
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


class Vault:
    def __init__(self, backend: _Backend | None = None, service: str = SERVICE):
        if backend is None:
            import keyring

            backend = keyring
        self._kr = backend
        self._service = service

    def _wrap(self, fn, *args):
        try:
            return fn(self._service, *args)
        except Exception as exc:  # keyring raises many backend specific errors
            raise VaultError(
                "Windows Credential Manager is not available, so the secret could not be stored or read."
            ) from exc

    def get(self, name: str) -> str | None:
        head = self._wrap(self._kr.get_password, name)
        if head is None:
            return None
        if not head.startswith(_MARK):
            return head
        count = int(head[len(_MARK):])
        parts = []
        for i in range(1, count):
            part = self._wrap(self._kr.get_password, f"{name}#{i}")
            if part is None:
                return None
            parts.append(part)
        first = self._wrap(self._kr.get_password, f"{name}#0")
        if first is None:
            return None
        return first + "".join(parts)

    def set(self, name: str, value: str) -> None:
        self.delete(name)
        if len(value) <= CHUNK_CHARS:
            self._wrap(self._kr.set_password, name, value)
            return
        chunks = [value[i:i + CHUNK_CHARS] for i in range(0, len(value), CHUNK_CHARS)]
        for i, chunk in enumerate(chunks):
            self._wrap(self._kr.set_password, f"{name}#{i}", chunk)
        self._wrap(self._kr.set_password, name, f"{_MARK}{len(chunks)}")

    def delete(self, name: str) -> None:
        head = None
        try:
            head = self._kr.get_password(self._service, name)
        except Exception:
            return
        if head is None:
            return
        names = [name]
        if head.startswith(_MARK):
            names += [f"{name}#{i}" for i in range(int(head[len(_MARK):]))]
        for n in names:
            try:
                self._kr.delete_password(self._service, n)
            except Exception:
                pass

    def has(self, name: str) -> bool:
        try:
            return self.get(name) is not None
        except VaultError:
            return False
