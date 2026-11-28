"""Audit F04 (2026-11-27), in a real browser: Milo's final answer after the grounding check.

From AAPL Financials the reader asks the question the audit asked. The recording stub plays a scripted draft (a table
of dollar figures that are not in the page's data) and then a scripted rewrite. The finished bubble has no table
fragment, no empty table and no lead-in with nothing after it; the note counts the statements removed; and after a
reload the conversation is reopened from Milo's history with the same text and the same note. A second journey
scripts a rewrite that is still unsupported and asserts the server's limit answer, final and reopened.
"""
from __future__ import annotations

import re

import pytest

from tests.e2e.conftest import make_account
from tests.e2e.test_pass1_journeys import DESKTOP, open_page
from tests.e2e.test_pass2_milo_view import PERIOD_KEY, route_statements, statements_payload

QUESTION = ("What were Apple's operating cash flow, capital spending and free cash flow in Q4 FY2026, and how did they "
            "compare with the previous four quarters? Show a table.")

# every dollar figure here is absent from the page's data (the fixture's cash flow is 32, 3 and 29 billion)
DRAFT = ("**Free cash flow strengthened in Q4.** Apple's operating cash flow was $91.2 billion.\n\n"
         "Here are the figures:\n\n"
         "| Quarter | Operating cash flow | Capex | Free cash flow |\n|---|---|---|---|\n"
         "| Q4 FY2026 | $91.2 billion | $12.4 billion | $78.8 billion |\n"
         "| Q3 FY2026 | $88.0 billion | $11.9 billion | $76.1 billion |\n\n"
         "**What stands out**\n\nCash conversion held up.\n\n→ What drove the change?")
REWRITE = ("The page carries Apple's quarterly cash flow, but not at the precision this answer first gave, so those "
           "figures are left out.\n\nCash conversion held up across the quarters shown.\n\n→ What drove the change?")
STILL_BAD = "Free cash flow was $78.8 billion in Q4.\n\n→ What drove the change?"


def _ask_and_wait(page, server, stub):
    held = []
    route_statements(page, held)
    page.goto(server["base"] + "/#/AAPL/financials", wait_until="domcontentloaded")
    page.wait_for_selector("[data-v2-account].avatar")
    page.click(".topbar-milo")
    page.wait_for_selector("#milo-q")
    page.fill("#milo-q", QUESTION)
    page.press("#milo-q", "Enter")
    page.wait_for_selector(".milo-amended", timeout=60000)
    page.wait_for_function("() => { const s = document.querySelector('[data-v2-milo-stop]'); return !s || s.hidden; }", timeout=30000)


def _answer(page):
    return page.evaluate("""() => { const log = document.querySelector('.milo-log');
      const bots = [...log.querySelectorAll('[data-v2-milo-i]')], last = bots[bots.length - 1] || log;
      return { text: log.innerText, tables: log.querySelectorAll('table').length, emptyTables: [...log.querySelectorAll('table')].filter(t => !t.querySelector('tbody tr')).length,
               note: (log.querySelector('.milo-amended') || {}).textContent || '',
               botText: last.innerText, botTables: [...last.querySelectorAll('table')].map(t => [...t.querySelectorAll('tr')].map(r => [...r.children].map(c => c.textContent.trim()))),
               headRows: [...last.querySelectorAll('table')].map(t => t.querySelectorAll('thead tr').length),
               bodyRows: [...last.querySelectorAll('table')].map(t => t.querySelectorAll('tbody tr').length) }; }""")


def _no_fragments(got):
    assert "|---" not in got["text"] and "|" not in got["text"]
    assert got["emptyTables"] == 0
    for para in re.split(r"\n\s*\n", got["text"]):
        assert not para.strip().endswith(":") or para.strip() == got["text"].strip(), "a lead-in with nothing after it: " + para


def _reopen(page):
    page.click("[data-v2-milo-history]")
    page.wait_for_selector("[data-v2-milo-open]")
    page.click("[data-v2-milo-open]")
    page.wait_for_selector(".milo-amended")


def test_the_audit_question_gives_a_whole_answer_final_and_reopened(chrome, server, stub):
    stub.reset("script")
    stub.script = [DRAFT, REWRITE]
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=DESKTOP, cookies=jar, store={PERIOD_KEY: "quarter"})
    try:
        _ask_and_wait(page, server, stub)
        got = _answer(page)
        assert "Cash conversion held up across the quarters shown." in got["text"]
        assert "$91.2" not in got["text"] and "$78.8" not in got["text"]
        _no_fragments(got)
        assert "Milo removed 3 statements" in got["note"] and "rewrote the answer from the figures that remain" in got["note"], got["note"]
        assert len(stub.messages()) == 2, "the draft and one rewrite"
        # the rewrite's request carries no tool use and what was removed
        rewrite = stub.messages()[1]["body"]
        assert rewrite.get("tool_choice") == {"type": "none"} and "$91.2 billion" in str(rewrite["messages"][-1]["content"])
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-v2-account].avatar")
        page.click(".topbar-milo")
        page.wait_for_selector("#milo-q")
        _reopen(page)
        again = _answer(page)
        assert again["note"] == got["note"]
        assert "Cash conversion held up across the quarters shown." in again["text"]
        _no_fragments(again)
        assert not page.errors
    finally:
        ctx.close()


def test_a_rewrite_that_is_still_unsupported_gives_the_limit_answer_final_and_reopened(chrome, server, stub):
    stub.reset("script")
    stub.script = [DRAFT, STILL_BAD]
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=DESKTOP, cookies=jar, store={PERIOD_KEY: "quarter"})
    try:
        _ask_and_wait(page, server, stub)
        got = _answer(page)
        assert "does not carry some of the figures this question asks for" in got["text"]
        assert "$78.8" not in got["text"] and "$91.2" not in got["text"]
        _no_fragments(got)
        assert "Milo removed 3 statements" in got["note"] and "says above what it could not support" in got["note"], got["note"]
        assert len(stub.messages()) == 2
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-v2-account].avatar")
        page.click(".topbar-milo")
        page.wait_for_selector("#milo-q")
        _reopen(page)
        again = _answer(page)
        assert again["note"] == got["note"] and "does not carry some of the figures" in again["text"]
        _no_fragments(again)
        assert not page.errors
    finally:
        ctx.close()


def _quarter_rows():
    """The draft's table rows, built from the fixture's own quarterly statements as dollars, so every row grounds.
    (The page's context reaches the server as compact JSON; until the evidence reader parsed JSON, the integer lists
    in it read as one number and a dollar table could not ground here. The one money sentence below is the only
    statement removed, and the note's count is the self check. Capital spending is left out of the table: the fixture
    holds it as negative numbers and the figure check matches "$3.00B" only to a positive number.)"""
    c = statements_payload()["company"]["financials"]
    cash, rows = c["quarterly_cash"], []
    for i, end in enumerate(c["quarterly_periods"][:5]):
        fy = int(end[:4]) + (1 if end[5:7] == "12" else 0)
        qn = {"12": 1, "03": 2, "06": 3, "09": 4}[end[5:7]]
        money = lambda key: "${:.2f}B".format(abs(cash[key][i]) / 1e9)
        rows.append("| Q{} FY{} | {} | {} |".format(qn, str(fy)[2:], money("operating_cash_flow"), money("free_cash_flow")))
    return rows


TRIM_DRAFT = ("For AAPL, Q4 FY26 operating cash flow was $32.00B.\n\n"
              "| Quarter | Operating cash flow | Free cash flow |\n|---|---|---|\n"
              + "\n".join(_quarter_rows()) + "\n\nNext year it will earn $412.50 a share.\n\n"
              "Cash conversion held up across the quarters shown.\n\n\u2192 What drove the change?")


def test_a_trimmed_answer_keeps_its_table_final_and_reopened(chrome, server, stub):
    """A stand-in model check: the scripted draft carries one unsupported sentence and the scripted rewrite is
    still unsupported, so the answer is the draft less that sentence ("trimmed"), table whole."""
    stub.reset("script")
    stub.script = [TRIM_DRAFT, STILL_BAD]
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=DESKTOP, cookies=jar, store={PERIOD_KEY: "quarter"})
    try:
        _ask_and_wait(page, server, stub)
        got = _answer(page)
        assert "Milo removed 1 statement" in got["note"], got["note"]       # every table figure grounded
        assert "kept the rest of the answer as written" in got["note"], got["note"]
        assert got["tables"] == 1 and got["emptyTables"] == 0
        assert got["headRows"] == [1] and got["bodyRows"] == [5]
        assert "does not carry some of the figures" not in got["text"]
        assert "$412.50" not in got["text"] and "Cash conversion held up" in got["text"]
        assert len(got["botTables"][0]) == 6 and got["botTables"][0][0] == ["Quarter", "Operating cash flow", "Free cash flow"]
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("[data-v2-account].avatar")
        page.click(".topbar-milo")
        page.wait_for_selector("#milo-q")
        _reopen(page)
        again = _answer(page)
        assert again["botText"] == got["botText"]
        assert again["botTables"] == got["botTables"]
        assert again["note"] == got["note"]
        assert not page.errors
    finally:
        ctx.close()
