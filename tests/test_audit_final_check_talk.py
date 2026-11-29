"""Final audit run 2026-11-28 (b1aa898), MSFT Financials: the live answer carried the sentence
`The numbers don't match "rose steadily".` The model wrote it in its first draft, narrating its own check; nothing was
removed and no rewrite ran (n2.json has an empty note). Stand-in model: tests/pass3_milo_fakes.py."""
import logging

import pytest

from app import ai
from app import ai_policy as P

from tests import pass3_milo_fakes as F
from tests.fixtures.milo_run1 import CASH, QUESTION as RUN1_QUESTION, RAW as RUN1_RAW, TABLE as RUN1_TABLE

QUESTION = "How has Microsoft's operating margin moved over the last four quarters?"
SAID = 'The numbers don\'t match "rose steadily".'
TABLE = ("| Quarter | Operating income | Revenue | Operating margin |\n|---|---|---|---|\n"
         "| Q1 FY26 (Sep 2025) | $37.96B | $77.67B | 48.9% |\n| Q2 FY26 (Dec 2025) | $38.28B | $81.27B | 47.1% |\n"
         "| Q3 FY26 (Mar 2026) | $38.40B | $82.89B | 46.3% |\n| Q4 FY26 (Jun 2026) | $40.60B | $90.01B | 45.1% |\n"
         "| Q1 FY27 (Sep 2026) | $45.92B | $92.28B | 49.8% |")
OPENER = ("For MSFT, operating margin has risen over the last four quarters, with one dip along the way. Operating "
          "margin is operating income divided by revenue, so it shows how much of each sales dollar is left after "
          "running costs.")
POINTS = 'A "points" change is the simple difference between two percentages.'
BODY = ("Over the last four quarters, from Q2 FY26 to Q1 FY27, the margin fell for two quarters (47.1% to 46.3% to "
        "45.1%), then jumped about 4.7 points to 49.8% in the latest quarter. " + POINTS +
        " Against the same quarter a year earlier (48.9%), the latest quarter is about 0.9 points higher.")
LIVE = (OPENER + "\n\nI worked these out from the quarterly revenue and operating income on the Financials tab:\n\n"
        + TABLE + "\n\n" + SAID + " " + BODY)
CONTEXT = {"quarters": [{"period": p, "operating_income": o, "revenue": r} for p, o, r in [
    ("Q1 FY26", 37960000000, 77670000000), ("Q2 FY26", 38280000000, 81270000000),
    ("Q3 FY26", 38400000000, 82890000000), ("Q4 FY26", 40600000000, 90010000000),
    ("Q1 FY27", 45920000000, 92280000000)]]}


def _stream(monkeypatch, rounds, question=QUESTION, context=CONTEXT):
    sent = F.install(monkeypatch, rounds)
    events = F.run(question, context=context)
    return sent, [d for k, d in events if k == "amend"], events


def test_the_live_sentence_goes_and_nothing_else():
    text, n, said = P.check_talk(LIVE, QUESTION)
    assert n == 1 and said == [SAID]
    assert OPENER in text and POINTS in text and TABLE in text
    assert "\n\n" + BODY in text
    assert text == LIVE.replace(SAID + " ", "")
    assert P.integrity(text) == []


def test_the_live_opener_is_kept_as_true_on_net():
    # "risen over the last four quarters": on one reading of "four quarters" (four figures, 47.1% to 49.8%) it is up,
    # and on the other (four moves, 48.9% to 49.8%) it is up 0.9 points, more than the tie band. True both ways, so
    # the span rule keeps it; "with one dip" is deliberately not read. That is the documented decision, no change.
    g = P.ground(LIVE, str(CONTEXT), [], question=QUESTION)
    assert g["removed"] == 0


def test_the_stream_amends_the_live_draft_without_a_rewrite(monkeypatch):
    sent, amend, _ = _stream(monkeypatch, [F.text_round(LIVE)])
    assert len(amend) == 1
    assert amend[0]["rules"] == ["check_talk"]
    assert amend[0]["note"] == P.talk_note(1)
    assert "rose steadily" not in amend[0]["text"]
    assert TABLE in amend[0]["text"]
    assert len(sent) == 1


@pytest.mark.parametrize("sentence,question", [
    (POINTS, QUESTION),
    ('The label "non-GAAP" does not match the company\'s own wording.', QUESTION),
    ('The label "non-GAAP" does not match the table\'s wording.', QUESTION),
    ('Management said margins "rose steadily", which the table does not support.', QUESTION),
    ("Revenue did not match the estimate of $92.0B.", QUESTION),
    (SAID, "Did Microsoft's margin rise steadily?"),
    ('Is "rose steadily" wrong here?', QUESTION),
])
def test_sentences_that_are_not_check_talk_are_kept(sentence, question):
    text = "Intro line. " + sentence + " Closing line."
    out, n, said = P.check_talk(text, question)
    assert n == 0 and said == [] and out == text


def test_an_untouched_answer_comes_back_as_the_same_object():
    x = OPENER + "\n\n" + TABLE + "\n\n" + BODY
    assert P.check_talk(x)[0] is x


def test_a_list_item_that_is_one_check_sentence_goes_and_others_stay():
    text = "Notes:\n\n- " + SAID + "\n- The margin ended at 49.8%."
    out, n, _ = P.check_talk(text, QUESTION)
    assert n == 1 and out == "Notes:\n\n- The margin ended at 49.8%."


REMOVED = [{"kind": "sentence", "text": "Operating margin rose steadily over the five quarters.",
            "why": "the table's operating margin runs 48.9%, 47.1%, 46.3%, 45.1%, 49.8% oldest to newest, which is "
                   "not up every quarter"}]


@pytest.mark.parametrize("rewrite,why", [
    ("Operating margin ended at 49.8%. " + SAID + " It fell for three quarters first.", "it talked about the check"),
    ("Here is the rewritten answer. Operating margin ended at 49.8%.", "it mentioned the instruction"),
    ("Operating margin runs 48.9%, 47.1%, 46.3%, 45.1%, 49.8% oldest to newest, which is not up every quarter.",
     "it repeated a check's reason"),
    ('Operating margin, once described as "rose steadily over the five quarters", ended at 49.8%.',
     "it quoted a removed statement"),
    ("Operating margin went 48.9%, 47.1%, 46.3%, 45.1%, 49.8% across the five quarters.", None),
    ("Operating margin fell for three quarters, then rose to 49.8% in the latest.", None),
])
def test_rewrite_echo(rewrite, why):
    assert P.rewrite_echo(rewrite, REMOVED, QUESTION) == why


def _run1(monkeypatch, caplog, rewrite):
    caplog.clear()
    sent = F.install(monkeypatch, [F.text_round(RUN1_RAW), F.text_round(rewrite)])
    with caplog.at_level(logging.WARNING):
        events = F.run(RUN1_QUESTION, context={"cash_flow": CASH})
    amend = [d for k, d in events if k == "amend"]
    assert len(amend) == 1
    return amend[0], [r.getMessage() for r in caplog.records if r.getMessage().startswith("milo rewrite not used:")]


def test_a_rewrite_that_echoes_is_not_used(monkeypatch, caplog):
    lead = RUN1_RAW.split("\n\n")[0]
    reason = "the table gives Q4 FY26 free cash flow as the lowest of its 5 rows"
    echoed = lead + "\n\n" + RUN1_TABLE + "\n\nQ4 FY26 free cash flow was the lowest of the five quarters, and " + reason + "."
    amend, log = _run1(monkeypatch, caplog, echoed)
    assert amend["kind"] == "trimmed"
    assert log == ["milo rewrite not used: it repeated a check's reason"]
    talky = lead + "\n\n" + RUN1_TABLE + "\n\n" + SAID + " Q4 FY26 free cash flow was the lowest of the five quarters."
    amend, log = _run1(monkeypatch, caplog, talky)
    assert amend["kind"] == "trimmed"
    assert log == ["milo rewrite not used: it talked about the check"]


def test_the_instruction_and_the_prompt_say_it():
    assert "with no mention of this instruction" not in ai._REWRITE_INSTRUCTION
    assert "Do not repeat or quote any removed statement or any part of one" in ai._REWRITE_INSTRUCTION
    assert "never quote a wording you decided against" in " ".join(ai.FORMAT_PROMPT.split())
    for s in (ai._REWRITE_INSTRUCTION, ai.FORMAT_PROMPT):
        assert chr(0x2014) not in s and chr(0x2013) not in s


def test_a_run_of_figures_in_a_reason_is_not_an_echo_on_its_own():
    # the reason lists the column's figures in order; a clean rewrite may list the same figures after one word
    removed = [{"kind": "sentence", "text": "Margin rose steadily.",
                "why": "the column runs 48.9%, 47.1%, 46.3%, 45.1%, 49.8%"}]
    rewrite = "Operating margin runs 48.9%, 47.1%, 46.3%, 45.1%, 49.8% across the five quarters."
    assert P.rewrite_echo(rewrite, removed, QUESTION) is None


# ------------------------------------------------ a removed sentence leaves its neighbours spaced (not glued)
BAD = "Two costs $99.90B."          # a figure the data does not carry, so ground takes the sentence out


@pytest.mark.parametrize("text,want", [
    ("One is here. " + BAD + " Three is here.", "One is here. Three is here."),
    (BAD + " Two is here. Three is here.", "Two is here. Three is here."),
    ("One is here. Two is here. " + BAD, "One is here. Two is here."),
    ("One is here. " + BAD + "\nThree is here.", "One is here.\nThree is here."),
    ("One is here.\n" + BAD + " Three is here.", "One is here. Three is here."),
])
def test_ground_keeps_the_gap_when_a_sentence_goes(text, want):
    g = P.ground(text, "{}", [])
    assert g["removed"] == 1 and g["text"] == want


def test_ground_removes_a_list_item_and_keeps_the_others_apart():
    g = P.ground("Notes:\n\n- One is here.\n- " + BAD + "\n- Three is here.", "{}", [])
    assert g["text"] == "Notes:\n\n- One is here.\n- Three is here."


def test_the_spans_carry_the_real_separator():
    assert P._sentence_spans("One is here. Two is here.\nThree is here.") == [
        ("", "One is here."), (" ", "Two is here."), ("\n", "Three is here.")]


def test_the_run_1_trimmed_answer_reads_with_correct_spacing(monkeypatch):
    sent = F.install(monkeypatch, [F.text_round(RUN1_RAW), F.failing_round()])
    amend = [d for k, d in F.run(RUN1_QUESTION, context={"cash_flow": CASH}) if k == "amend"][0]
    assert amend["kind"] == "trimmed"
    import re
    assert not re.search(r"[a-z0-9][.!?](?=[A-Z])", amend["text"].replace("FY26", "")), amend["text"]
    assert "Against Q4 FY25, free cash flow fell slightly" in amend["text"]
