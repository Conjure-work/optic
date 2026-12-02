"""The four addresses that started work for a signed-out visitor now need sign-in (audit of 2026-11-27, accepted
2026-12-01, closed 2026-12-02).

    POST /api/tracker/scan       the portfolio scan: screens the universe and trades the shared record
    POST /api/tracker/mark       re-marks open positions: a quote per position
    POST /api/catalysts/refresh  the catalyst scan: reads the news, a model call under CATALYST_READER=model
    GET  /api/weekly             a plain load can write the week's update: one model call a week

Who may call each after the change: a signed-in account (a reader, under the cooldowns the addresses always had),
the owner's session, or the write token in X-Optic-Token (the operator's machine caller). A signed-out visitor, and a
caller with a wrong token, is refused 401 with the sentence every signed-in address uses (`require_user`). The weekly
update's `cached=true` read, which never writes, stays open to everyone.

Every legitimate caller still works: the page's buttons (a signed-in reader, CSRF header as the page sends it), the
operator with the token, the owner, and the background loops, which call `paper.run_scan`, `paper.mark_open_positions`
and `catalysts.run_if_due` in process and never reach these addresses. tests/test_public_scans.py holds the
cooldowns and tests/test_weekly_force.py the `force` rules.
"""
from __future__ import annotations

import inspect
import json
import sys
import types

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import ai, weekly_store
from app.auth import admin
from tests.support.readers import sign_in_reader

TOKEN = "a-write-token"
OWNER = "owner@example.com"
SENTENCE = "Sign in to use this. Reading the terminal does not need an account."
PLATFORM = ("RAILWAY_ENVIRONMENT", "RAILWAY_GIT_COMMIT_SHA", "RENDER", "FLY_APP_NAME")
FOUR = [
    ("POST", "/api/tracker/scan"),
    ("POST", "/api/tracker/mark"),
    ("POST", "/api/catalysts/refresh"),
    ("GET", "/api/weekly"),
]
IDS = [m + " " + p for m, p in FOUR]


class _Model:
    calls: list = []

    def __init__(self, **kwargs):
        self.messages = self

    def create(self, **kwargs):
        _Model.calls.append(kwargs)
        text = json.dumps({"headline": "The week", "subhead": "s", "paragraphs": ["## a", "b"]})
        return types.SimpleNamespace(content=[types.SimpleNamespace(text=text)], stop_reason="end_turn")


@pytest.fixture
def work(accounts, monkeypatch, tmp_path):
    """What each address would start, counted and not run; a token set; the owner named; no platform variable (a
    hosted copy marks the session cookie Secure and the test client speaks plain http)."""
    for name in PLATFORM:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(admin.ENV_NAME, OWNER)
    monkeypatch.setattr(main, "WRITE_TOKEN", TOKEN)
    main._PUBLIC_LAST.clear()
    started = {"scan": [], "mark": [], "catalysts": [], "weekly": []}

    def fake_scan(tickers, trigger):
        started["scan"].append(tickers)

        async def nothing():
            return {}
        return nothing()

    monkeypatch.setattr(main, "_do_scan", fake_scan)
    monkeypatch.setattr(main.paper, "progress", lambda: {"running": False})
    monkeypatch.setattr(main.paper, "mark_scan_queued", lambda trigger: None)
    monkeypatch.setattr(main.paper, "seconds_since_last_scan", lambda: None)
    monkeypatch.setattr(main.paper, "mark_open_positions",
                        lambda provider, rf: started["mark"].append(1) or {"marked": 0})
    monkeypatch.setattr(main.live_mirror, "active", lambda: False)
    monkeypatch.setattr(main.catalysts_mod, "seconds_since_last_scan", lambda: None)
    monkeypatch.setattr(main.catalysts_mod, "refresh",
                        lambda hours, trigger: started["catalysts"].append(hours) or {"available": True})
    _Model.calls = []
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=_Model))
    monkeypatch.setattr(ai, "available", lambda: {"enabled": True})
    monkeypatch.setattr(weekly_store, "DB_PATH", str(tmp_path / "weekly.db"))
    monkeypatch.setattr(main.weekly_mod, "gather", lambda provider: {"spy": {}})
    ai._WEEKLY_CACHE.clear()
    ai._WEEKLY_FAILED.clear()
    return started


def _started(work):
    return sum(len(v) for v in work.values()) + len(_Model.calls)


def _call(client, method, path, **kw):
    return client.request(method, path, **({"json": {}} if method == "POST" else {}), **kw)


# ---------------------------------------------------------------- signed out


@pytest.mark.parametrize("method,path", FOUR, ids=IDS)
def test_a_signed_out_visitor_is_refused_and_nothing_starts(work, method, path):
    r = _call(TestClient(main.app), method, path)
    assert r.status_code == 401 and r.json() == {"detail": SENTENCE}
    assert _started(work) == 0


@pytest.mark.parametrize("method,path", FOUR, ids=IDS)
def test_a_wrong_token_is_refused_the_same_way(work, method, path):
    r = _call(TestClient(main.app), method, path, headers={"X-Optic-Token": "guess"})
    assert r.status_code == 401 and r.json() == {"detail": SENTENCE}
    assert _started(work) == 0


@pytest.mark.parametrize("method,path", FOUR, ids=IDS)
def test_a_copy_with_no_token_is_refused_too(work, monkeypatch, method, path):
    """The write guard lets everyone through on a local copy with no token ("the historical behaviour"); the sign-in
    guard does not, so a deployment that never set OPTIC_WRITE_TOKEN is still closed to a signed-out visitor."""
    monkeypatch.setattr(main, "WRITE_TOKEN", "")
    monkeypatch.delenv(admin.ENV_NAME)
    r = _call(TestClient(main.app), method, path)
    assert r.status_code == 401 and r.json() == {"detail": SENTENCE}
    assert _started(work) == 0


@pytest.mark.parametrize("method,path", FOUR, ids=IDS)
def test_a_hosted_copy_with_no_token_is_refused_too(work, monkeypatch, method, path):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setattr(main, "WRITE_TOKEN", "")
    r = _call(TestClient(main.app), method, path)
    assert r.status_code == 401 and r.json() == {"detail": SENTENCE}
    assert _started(work) == 0


# ------------------------------------------------------- a signed-in reader


@pytest.mark.parametrize("method,path,key", [("POST", "/api/tracker/scan", "scan"),
                                            ("POST", "/api/tracker/mark", "mark"),
                                            ("POST", "/api/catalysts/refresh", "catalysts"),
                                            ("GET", "/api/weekly", None)],
                         ids=IDS)
def test_a_signed_in_reader_starts_it_as_the_page_does(work, method, path, key):
    reader = sign_in_reader(TestClient(main.app))
    r = _call(reader, method, path)
    assert r.status_code == 200, r.text
    if key:
        assert len(work[key]) == 1
    else:
        assert len(_Model.calls) == 1 and r.json()["headline"] == "The week"


@pytest.mark.parametrize("method,path", FOUR[:3], ids=IDS[:3])
def test_a_reader_without_the_pages_csrf_value_is_refused(work, method, path):
    """A session cookie authorises a state change here, so it carries the double-submit check the owner's does."""
    reader = sign_in_reader(TestClient(main.app))
    reader.headers.pop("x-optic-csrf")
    r = _call(reader, method, path)
    assert r.status_code == 403
    assert _started(work) == 0


def test_a_reader_stays_under_the_cooldowns_the_addresses_always_had(work, monkeypatch):
    reader = sign_in_reader(TestClient(main.app))
    monkeypatch.setattr(main.paper, "seconds_since_last_scan", lambda: 600.0)
    assert reader.post("/api/tracker/scan", json={}).status_code == 429
    assert reader.post("/api/tracker/mark", json={}).status_code == 200
    assert reader.post("/api/tracker/mark", json={}).status_code == 429
    monkeypatch.setattr(main.catalysts_mod, "seconds_since_last_scan", lambda: 60.0)
    assert reader.post("/api/catalysts/refresh", json={}).status_code == 429
    assert len(work["scan"]) == 0 and len(work["catalysts"]) == 0


def test_a_reader_cannot_force_the_weekly_rewrite(work):
    reader = sign_in_reader(TestClient(main.app))
    r = reader.get("/api/weekly", params={"force": "true"})
    assert r.status_code == 401 and "force" in r.json()["detail"]
    assert _started(work) == 0


# --------------------------------------------- the operator: token and owner


@pytest.mark.parametrize("method,path,key", [("POST", "/api/tracker/scan", "scan"),
                                            ("POST", "/api/tracker/mark", "mark"),
                                            ("POST", "/api/catalysts/refresh", "catalysts"),
                                            ("GET", "/api/weekly", None)],
                         ids=IDS)
def test_the_write_token_starts_it_with_no_session(work, method, path, key):
    r = _call(TestClient(main.app), method, path, headers={"X-Optic-Token": TOKEN})
    assert r.status_code == 200, r.text
    assert (len(work[key]) == 1) if key else (len(_Model.calls) == 1)


def test_the_token_lifts_the_cooldowns_and_may_hand_the_scan_a_list(work, monkeypatch):
    monkeypatch.setattr(main.paper, "seconds_since_last_scan", lambda: 60.0)
    op = TestClient(main.app)
    h = {"X-Optic-Token": TOKEN}
    assert op.post("/api/tracker/scan", json={"tickers": ["ZZZZ"]}, headers=h).status_code == 200
    assert work["scan"] == [["ZZZZ"]]
    assert op.post("/api/tracker/mark", json={}, headers=h).status_code == 200
    assert op.post("/api/tracker/mark", json={}, headers=h).status_code == 200


def test_the_owner_signed_in_starts_the_scan_with_the_pages_csrf_value(work):
    owner = sign_in_reader(TestClient(main.app), OWNER)
    from app.auth import store
    store.mark_verified(store.get_user_by_email(OWNER)["id"])
    assert owner.post("/api/tracker/scan", json={"tickers": ["ZZZZ"]}).status_code == 200
    assert work["scan"] == [["ZZZZ"]]


# ------------------------------------------------- the weekly cached read


def test_a_signed_out_visitor_still_reads_the_kept_weekly_update_and_it_never_writes(work):
    guest = TestClient(main.app)
    before = guest.get("/api/weekly", params={"cached": "true"})
    assert before.status_code == 200 and before.json()["available"] is False and before.json()["not_written"] is True
    assert len(_Model.calls) == 0
    sign_in_reader(TestClient(main.app)).get("/api/weekly")
    after = guest.get("/api/weekly", params={"cached": "true"})
    assert after.status_code == 200 and after.json()["headline"] == "The week"
    assert len(_Model.calls) == 1, "the guest's read wrote nothing"


# ------------------------------------------- the callers that have no session


def test_the_background_loops_reach_none_of_the_four_over_http():
    """The tracker loop and the catalyst loop run in the process and call the work itself. Nothing in them, or in the
    deployment files, sends a request to these addresses, so none needs a session or a token."""
    loops = inspect.getsource(main._tracker_loop) + inspect.getsource(main._catalyst_loop)
    for _, path in FOUR:
        assert path not in loops
    for name in ("urlopen", "httpx", "requests.", "TestClient"):
        assert name not in loops
    assert "paper.run_scan" in loops and "paper.mark_open_positions" in loops and "catalysts_mod.run_if_due" in loops
