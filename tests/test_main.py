import sys

from crosspost import __main__ as main_mod
from crosspost.__main__ import FIRST_HEARTBEAT_GRACE, HEARTBEAT_GRACE, IdleWatch


def run(watch, start, seconds, beat, busy=False):
    """Tick once a second like main() does. Returns the second it decided to quit, or None."""
    for t in range(1, seconds + 1):
        if watch.should_quit(start + t, beat, busy):
            return t
    return None


def test_quits_after_the_window_is_gone():
    assert run(IdleWatch(1000), 1000, 600, beat=1000) == HEARTBEAT_GRACE + 1
    assert run(IdleWatch(1000), 1000, 600, beat=None) == FIRST_HEARTBEAT_GRACE + 1


def test_never_quits_while_publishing():
    watch = IdleWatch(1000)
    assert run(watch, 1000, 3600, beat=1000, busy=True) is None
    assert run(watch, 4600, 600, beat=1000) == HEARTBEAT_GRACE + 1  # full grace once the post is done


def test_waking_from_sleep_does_not_quit():
    watch = IdleWatch(1000)
    assert run(watch, 1000, 10, beat=1005) is None
    assert not watch.should_quit(1010 + 8 * 3600, 1005, False)
    assert run(watch, 1010 + 8 * 3600, 600, beat=1005) == HEARTBEAT_GRACE + 1


def test_starts_without_a_console(monkeypatch, tmp_path):
    """The installed app has no stdout or stderr. uvicorn's default log setup crashes there."""
    import uvicorn

    class Started(Exception):
        pass

    def fake_server(config):
        raise Started

    monkeypatch.setenv("CROSSPOST_APPDATA", str(tmp_path))
    monkeypatch.setattr(uvicorn, "Server", fake_server)
    monkeypatch.setattr(main_mod, "port_in_use", lambda port: False)
    monkeypatch.setattr("crosspost.server.create_app", lambda: None)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    try:
        main_mod.main(["--no-window"])
    except Started:
        return
    raise AssertionError("server was never created")
