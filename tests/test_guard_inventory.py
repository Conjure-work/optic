"""Round three D4 (2026-11-25): every route is guarded with its guard, or public with a reason, and TESTING.md says
which, generated from the app's own route table (tests/support/guard_inventory.py)."""
from __future__ import annotations

import pytest

from app.auth import deps
from app.main import app
from tests.support import guard_inventory as G


@pytest.fixture(scope="module")
def inv():
    return G.inventory(app)


def test_every_route_is_guarded_or_public_with_a_reason(inv):
    missing = [r["line"] for r in inv["rows"] if r["class"] == "unclassified"]
    assert missing == [], ("routes with no guard and no public reason; give each a guard or a reason in "
                           "tests/support/guard_inventory.py PUBLIC: {}".format(missing))


def test_no_public_route_calls_a_guard_and_none_is_stale(inv):
    both = [r["line"] for r in inv["rows"] if r["class"] == "guarded" and r.get("listed_public")]
    assert both == [], "listed as public but guarded; take it out of PUBLIC: {}".format(both)
    assert inv["stale_public"] == [], "listed as public but no longer served: {}".format(inv["stale_public"])


def test_the_inventory_covers_the_whole_route_table(inv):
    served = {"{} {}".format(m, p) for m, p, _ in G.pairs(app)}
    assert {r["line"] for r in inv["rows"]} == served
    assert len(served) >= 285


def test_testing_md_carries_the_generated_inventory():
    section = G.section_in(G.TESTING.read_text())
    assert section is not None, "TESTING.md has lost its guard-inventory markers"
    assert section == G.markdown(app), "TESTING.md's guard inventory is out of date: python -m tests.support.guard_inventory --write"


def test_the_guards_are_found_by_identity():
    import importlib
    for mod, name in G.GUARDS:
        assert callable(getattr(importlib.import_module(mod), name)), "{}.{} no longer exists".format(mod, name)


@pytest.mark.parametrize("line,guard", [
    ("GET /api/admin/usage-signals", "_owner_session_guard"),
    ("GET /api/admin/owner-report", "_owner_only"),
    ("PUT /api/milo/stance", "require_user"),
    ("GET /api/brokerage/workspace/overview", "require_user"),   # through the module's _reader helper
    ("POST /api/tracker/mark", "_signed_in_or_operator"),   # was _write_guard, asked as a question through _is_operator
    ("POST /api/alerts/clear", "_write_guard"),
    ("POST /api/billing/webhook", "verify_signature"),
    ("POST /api/brokerage/webhook", "provider.verify_webhook"),
])
def test_known_guards_are_found_on_their_routes(inv, line, guard):
    row = next(r for r in inv["rows"] if r["line"] == line)
    assert row["class"] == "guarded" and guard in [g for g, _ in row["guards"]], row


def test_a_route_that_loses_its_guard_is_caught():
    """A guard taken out of a route moves it to unclassified, which the first test refuses."""
    from fastapi import FastAPI

    probe = FastAPI()

    @probe.get("/api/probe/guarded")
    async def guarded(request: "Request"):                    # noqa: F821 - the annotation is never resolved
        return deps.require_user(request)

    @probe.get("/api/probe/open")
    async def opened():
        return {}

    rows = {r["line"]: r["class"] for r in G.inventory(probe)["rows"]}
    assert rows["GET /api/probe/guarded"] == "guarded"
    assert rows["GET /api/probe/open"] == "unclassified"


# ---- the four addresses that started work for a signed-out visitor (audit of 2026-11-27, closed 2026-12-02)
FOUR = ["POST /api/tracker/scan", "POST /api/tracker/mark", "POST /api/catalysts/refresh", "GET /api/weekly"]


@pytest.mark.parametrize("line", FOUR)
def test_the_four_addresses_that_start_work_are_guarded_by_the_sign_in_guard(inv, line):
    row = next(r for r in inv["rows"] if r["line"] == line)
    assert row["class"] == "guarded" and "_signed_in_or_operator" in [g for g, _ in row["guards"]], row


def test_the_guard_as_a_question_hides_no_open_address():
    """A route that calls a guard only to ask who the caller is answers everyone; the denial sweep cannot send it.
    Only the inbox's read state may be one, and it starts nothing."""
    from tests.support import guard_denials
    assert set(guard_denials.PREDICATE) == {"POST /api/alerts/seen"}


def test_an_open_state_changing_address_needs_a_named_exemption(inv):
    exempt = G.state_changing_exempt_index()
    open_ones = G.open_state_changing(inv)
    assert [l for l in open_ones if l not in exempt] == [], (
        "public POST, PUT, PATCH or DELETE with no named exemption; guard it or name it in "
        "tests/support/guard_inventory.py STATE_CHANGING_EXEMPT with its limit")
    public = {r["line"] for r in inv["rows"] if r["class"] == "public"}
    assert [l for l in exempt if l not in public] == [], "named as exempt but guarded or no longer served"
    assert not set(FOUR) & set(exempt)
    assert all(reason.strip() for reason in exempt.values())
    assert len(open_ones) == 31 and len(exempt) == 38


def test_the_inventory_totals_after_the_four_were_closed(inv):
    rows = inv["rows"]
    guarded = [r for r in rows if r["class"] == "guarded"]
    assert len(rows) == 285 and len(guarded) == 116
    from tests.support import guard_denials
    # one signed-out request per guarded address bar the inbox's read state; was 111, the four were not among them
    assert len(guard_denials.probes(app)) == 115
