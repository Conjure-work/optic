"""Audit F04, live retest of 26bb7f7, run 1 (2026-11-28): the draft that became a limit answer with fifteen figures
under a "data does not carry" opener, five bare row lines and a false rank. Stand-in model: tests/pass3_milo_fakes.py."""
import pytest

from tests import pass3_milo_fakes as F
from tests.fixtures.milo_run1 import CASH, QUESTION, RAW, RUN1_BEFORE


@pytest.mark.parametrize("rewrite", [F.failing_round, lambda: F.text_round("Free cash flow was $0.63 billion lower. ")])
def test_before_the_fix_this_draft_became_run_1(monkeypatch, rewrite):
    sent = F.install(monkeypatch, [F.text_round(RAW), rewrite()])
    events = F.run(QUESTION, context={"cash_flow": CASH})
    amend = [d for k, d in events if k == "amend"]
    assert len(sent) == 2 and len(amend) == 1
    assert amend[0]["kind"] == "limited"
    assert amend[0]["text"] == RUN1_BEFORE
    assert amend[0]["note"].startswith("Milo removed 1 statement whose")
    assert "says above what it could not support" in amend[0]["note"]
