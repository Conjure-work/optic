"""Audit F04 round two (live check on 98ae72a, 2026-11-28): ranks with a figure for a subject, spans and the order
block. Fixtures: tests/fixtures/milo_live_98ae72a.py. Stand-in model: tests/pass3_milo_fakes.py."""
import json

from app import ai_policy as P
from tests.fixtures.milo_live_98ae72a import CASH, MSFT, N2, QUESTION, R1, R5, R5_ITEM, T5


def test_before_round_two_the_three_live_answers_pass_untouched():
    for text, data in ((R5, CASH), (R1, CASH), (N2, MSFT)):
        assert P.ground(text, json.dumps(data), [], question=QUESTION)["removed"] == 0
