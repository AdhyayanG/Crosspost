"""python -m crosspost [--demo] [--port N] [--no-window]"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import __version__
from .config import Settings, setup_logging

EDGE_PATHS = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
)
HEARTBEAT_GRACE = 180  # seconds without a heartbeat before the app closes itself
FIRST_HEARTBEAT_GRACE = 60  # seconds to wait for the window to show up at all
SLEEP_GAP = 30  # the loop ticks every second, so a longer gap means the PC was asleep


class IdleWatch:
    """Decides when the app may close itself after its window has gone away."""

    def __init__(self, now: float):
        self._since = now  # start of the current idle period
        self._last_tick = now

    def should_quit(self, now: float, beat: float | None, busy: bool) -> bool:
        # Never quit during a post, and give the window time to check in again after the PC wakes up.
        if busy or now - self._last_tick > SLEEP_GAP:
            self._since = now
        self._last_tick = now
        grace = FIRST_HEARTBEAT_GRACE if beat is None else HEARTBEAT_GRACE
        return now - max(self._since, beat or 0) > grace


def find_edge() -> str | None:
    found = shutil.which("msedge")
    if found:
        return found
    for raw in EDGE_PATHS:
        path = os.path.expandvars(raw)
        if os.path.exists(path):
            return path
    return None


def open_window(url: str) -> None:
    """Edge in --app mode (an app-like window), falling back to the default browser."""
    edge = find_edge()
    if edge:
        try:
            subprocess.Popen([edge, f"--app={url}", "--window-size=1280,880"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        except OSError:
            pass
    webbrowser.open(url)


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crosspost", description="Publish one video to YouTube, Instagram and Facebook.")
    parser.add_argument("--demo", action="store_true", help="Start in demo mode: nothing is posted.")
    parser.add_argument("--port", type=int, help="Port to listen on (default 8765).")
    parser.add_argument("--no-window", action="store_true", help="Do not open a window; keep running.")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    setup_logging()
    settings = Settings()
    if args.port:
        settings.set(port=args.port)
    if args.demo:
        settings.set(demo=True)
    port = int(settings.get("port"))
    url = f"http://127.0.0.1:{port}/"

    if port_in_use(port):
        # Already running: just open another window onto it.
        if not args.no_window:
            open_window(url)
        return 0

    import uvicorn

    from .server import create_app

    app = create_app()
    # log_config=None: uvicorn's own log setup needs a console, and the installed app has none.
    # Its messages go through setup_logging() instead.
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    if not args.no_window:
        open_window(url)
    print(f"CrossPost {__version__} running at {url}  (Ctrl+C to quit)")

    watch = IdleWatch(time.time())
    jobs = app.state.services.jobs
    try:
        while thread.is_alive():
            time.sleep(1)
            if args.no_window:
                continue
            if watch.should_quit(time.time(), app.state.last_heartbeat, jobs.busy()):
                break
    except KeyboardInterrupt:
        pass
    server.should_exit = True
    thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
