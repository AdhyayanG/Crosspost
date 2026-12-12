import urllib.parse

import pytest

from crosspost.errors import PlatformError
from crosspost.platforms.meta import SCOPES, MetaAuth

from conftest import FakeResp

PAGES = {"data": [{"id": "P1", "name": "Crimsyn PvP", "access_token": "PAGETOKEN",
                   "instagram_business_account": {"id": "IG1", "username": "crimsyn.pvp"}}]}


def make(session, vault, settings, opened=None):
    meta = MetaAuth(vault, settings, session=session, sleep=lambda s: None, opener=(opened if opened is not None else []).append)
    meta.save_app("12345", "APPSECRET", "")
    return meta


def routes(session, pages=PAGES):
    session.add("GET", "grant_type=fb_exchange_token", FakeResp({"access_token": "LONG", "expires_in": 5183944}))
    session.add("GET", "code=CODE", FakeResp({"access_token": "SHORT"}))
    session.add("GET", "me/accounts", FakeResp(pages))


def state_of(url):
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["state"][0]


def test_authorize_url_uses_scopes_and_redirect(session, vault, settings):
    opened = []
    meta = make(session, vault, settings, opened)
    url = meta.start()
    assert opened == [url]
    parsed = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(parsed.query)
    assert parsed.path == "/v26.0/dialog/oauth"
    assert q["redirect_uri"] == ["http://localhost:8765/api/meta/callback"]
    assert q["scope"] == [",".join(SCOPES)] and q["client_id"] == ["12345"] and "config_id" not in q
    assert len(q["state"][0]) >= 24


def test_config_id_replaces_scopes(session, vault, settings):
    meta = make(session, vault, settings)
    meta.save_app("12345", "", "999")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(meta.authorize_url()).query)
    assert q["config_id"] == ["999"] and "scope" not in q


def test_callback_exchanges_code_then_long_lived_then_pages(session, vault, settings):
    meta = make(session, vault, settings)
    routes(session)
    state = state_of(meta.start())
    assert meta.handle_callback("CODE", state) == {"status": "connected"}

    code_call, long_call, pages_call = session.calls
    assert code_call["params"]["code"] == "CODE" and code_call["params"]["client_secret"] == "APPSECRET"
    assert code_call["params"]["redirect_uri"] == "http://localhost:8765/api/meta/callback"
    assert long_call["params"]["fb_exchange_token"] == "SHORT" and long_call["params"]["grant_type"] == "fb_exchange_token"
    assert pages_call["params"]["access_token"] == "LONG"
    assert pages_call["params"]["fields"] == "id,name,access_token,instagram_business_account{id,username}"

    assert vault.get("meta_page_token") == "PAGETOKEN" and vault.get("meta_user_token") == "LONG"
    st = meta.status()
    assert st["connected"] and st["page"] == "Crimsyn PvP" and st["instagram"] == "crimsyn.pvp" and st["instagram_linked"]
    assert settings.get("meta_ig_id") == "IG1"
    # secrets never land in the settings file
    assert "PAGETOKEN" not in settings.path.read_text() and "APPSECRET" not in settings.path.read_text()


def test_multiple_pages_need_a_choice(session, vault, settings):
    meta = make(session, vault, settings)
    two = {"data": PAGES["data"] + [{"id": "P2", "name": "Other Page", "access_token": "T2"}]}
    routes(session, two)
    assert meta.handle_callback("CODE", state_of(meta.start())) == {"status": "choose"}
    assert [p["id"] for p in meta.pending_pages()] == ["P1", "P2"]
    assert not meta.status()["connected"]
    meta.select_page("P2")
    st = meta.status()
    assert st["connected"] and st["page"] == "Other Page" and not st["instagram_linked"]
    assert vault.get("meta_page_token") == "T2"


def test_state_mismatch_and_reuse_rejected(session, vault, settings):
    meta = make(session, vault, settings)
    routes(session)
    state = state_of(meta.start())
    with pytest.raises(PlatformError, match="not valid"):
        meta.handle_callback("CODE", "forged")
    meta.handle_callback("CODE", state)
    with pytest.raises(PlatformError, match="not valid"):
        meta.handle_callback("CODE", state)  # single use


def test_denied_login(session, vault, settings):
    meta = make(session, vault, settings)
    meta.start()
    with pytest.raises(PlatformError, match="cancelled"):
        meta.handle_callback(None, None, error="access_denied")
    assert "cancelled" in meta.status()["error"]


def test_no_pages_found(session, vault, settings):
    meta = make(session, vault, settings)
    routes(session, {"data": []})
    with pytest.raises(PlatformError, match="No Facebook Pages"):
        meta.handle_callback("CODE", state_of(meta.start()))


def test_pasted_user_token_does_same_exchange(session, vault, settings):
    meta = make(session, vault, settings)
    routes(session)
    assert meta.connect_with_token("  EXPLORERTOKEN ") == {"status": "connected"}
    assert session.calls[0]["params"]["fb_exchange_token"] == "EXPLORERTOKEN"
    assert meta.status()["instagram"] == "crimsyn.pvp"
    with pytest.raises(PlatformError, match="Paste"):
        meta.connect_with_token("  ")


def test_disconnect_removes_tokens_but_keeps_app(session, vault, settings):
    meta = make(session, vault, settings)
    routes(session)
    meta.connect_with_token("T")
    meta.disconnect()
    st = meta.status()
    assert not st["connected"] and st["configured"] and vault.get("meta_page_token") is None
    meta.forget_keys()
    assert not meta.status()["configured"]


def test_setup_validation(session, vault, settings):
    meta = MetaAuth(vault, settings, session=session)
    with pytest.raises(PlatformError, match="number"):
        meta.save_app("abc", "x")
    with pytest.raises(PlatformError, match="App Secret"):
        meta.save_app("123", "")
    with pytest.raises(PlatformError, match="not set up"):
        meta.authorize_url()


def test_login_can_be_cancelled_or_started_again(session, vault, settings):
    opened = []
    meta = make(session, vault, settings, opened)
    meta.start()
    meta.start()
    assert len(opened) == 2 and meta.status()["connecting"]
    with pytest.raises(PlatformError):  # the first page was replaced
        meta.handle_callback("CODE", state_of(opened[0]))
    meta.start()
    meta.cancel()
    assert not meta.status()["connecting"] and meta.status()["error"] == ""
    with pytest.raises(PlatformError):
        meta.handle_callback("CODE", state_of(opened[2]))


def test_unfinished_login_expires(session, vault, settings):
    meta = make(session, vault, settings)
    meta.start()
    meta._state = (meta._state[0], 0)
    s = meta.status()
    assert not s["connecting"] and "not finished in time" in s["error"]
