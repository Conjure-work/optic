"""Audit F04, live retest of 26bb7f7, run 1 (2026-11-28): the draft that became a limit answer with fifteen figures
under a "data does not carry" opener, five bare row lines and a false rank. Stand-in model: tests/pass3_milo_fakes.py."""
import copy
import json
import logging
import re
from pathlib import Path

import pytest

from app import ai_policy as P

from tests import pass3_milo_fakes as F
from tests.fixtures.milo_run1 import CASH, QUESTION, RAW, RUN1_BEFORE, TABLE

# The step zero reproduction (the unfixed code gave RUN1_BEFORE from RAW) was commit "the run 1 shape reproduced";
# the fix replaces it with the tests below and RUN1_BEFORE stays in the fixture as the record.

ROUNDS = [F.failing_round, lambda: F.text_round("Free cash flow was $0.63 billion lower. ")]
LEAD = RAW.split("\n\n")[0]
DATA = json.dumps(CASH)


def _amend(monkeypatch, rewrite, raw=RAW, question=QUESTION, cash=CASH):
    sent = F.install(monkeypatch, [F.text_round(raw), rewrite()])
    events = F.run(question, context={"cash_flow": cash})
    amend = [d for k, d in events if k == "amend"]
    assert len(amend) == 1
    return sent, amend[0], events


# ---------------------------------------------------------------- 7.3 run 1 after the fix (stream)
@pytest.mark.parametrize("rewrite", ROUNDS)
def test_the_run_1_draft_keeps_its_table_and_loses_the_false_opener(monkeypatch, rewrite):
    sent, amend, _ = _amend(monkeypatch, rewrite)
    text = amend["text"]
    assert amend["kind"] == "trimmed"
    assert text != RUN1_BEFORE
    assert P.LIMIT_LEAD not in text and "does not carry" not in text
    assert TABLE in text
    assert not [ln for ln in text.splitlines() if re.match(r"^- ?Q\d FY\d\d, ", ln)]
    assert "second lowest" not in text and "$0.63" not in text
    assert P.integrity(text) == []
    assert amend["removed"] == 2
    assert amend["rules"] == ["contradicted_claim", "unsupported_figure"]
    assert amend["note"] == P.ground_note(1, "trimmed", 1)
    assert len(sent) == 2


def test_a_clean_rewrite_of_the_run_1_draft_is_still_preferred(monkeypatch):
    good = LEAD + "\n\n" + TABLE + "\n\nQ4 FY26 free cash flow was the lowest of the five quarters."
    _, amend, _ = _amend(monkeypatch, lambda: F.text_round(good))
    assert amend["kind"] == "rewritten"
    assert amend["text"] == good
    assert amend["note"] == P.ground_note(1, "rewritten", 1)


def test_the_rewrite_is_told_why_each_statement_went(monkeypatch):
    sent, _, _ = _amend(monkeypatch, F.failing_round)
    last = sent[1]["messages"][-1]
    assert last["role"] == "user"
    told = last["content"]
    assert "[the table gives Q4 FY26 free cash flow as the lowest of its 5 rows]" in told
    assert "[a figure in it is not in the data]" in told
    assert "keep a table whole" in told


def test_a_rewrite_that_repeats_the_wrong_rank_is_not_used(monkeypatch):
    bad = LEAD + "\n\n" + TABLE + "\n\nFree cash flow was the second lowest of the five quarters."
    _, amend, _ = _amend(monkeypatch, lambda: F.text_round(bad))
    assert amend["kind"] == "trimmed"
    assert "second lowest" not in amend["text"]


def test_why_the_rewrite_was_not_used_is_logged(monkeypatch, caplog):
    def reasons(rewrite):
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            _amend(monkeypatch, rewrite)
        return [r.getMessage() for r in caplog.records if r.getMessage().startswith("milo rewrite not used:")]
    assert reasons(F.failing_round) == ["milo rewrite not used: the call failed or came back empty"]
    still = reasons(lambda: F.text_round("It will earn $500.00 a share. "))
    assert still == ["milo rewrite not used: 1 statement(s) in it failed the same check"]
    broken = reasons(lambda: F.text_round("Here it is:\n\n| A | B |\n|---|---|\n"))
    assert len(broken) == 1 and broken[0].startswith("milo rewrite not used: it did not read whole: ")


# ---------------------------------------------------------------- 7.4 unit tests
def _table_with(cell_swaps):
    t = TABLE
    for old, new in cell_swaps:
        t = t.replace(old, new)
    return t


def test_a_table_that_loses_a_row_keeps_its_header_and_says_so():
    lines = TABLE.split("\n")
    one = _table_with([("$34.37B", "$99.90B")])
    g = P.ground(LEAD + "\n\n" + one, DATA, [])
    kept = [ln for ln in lines if "Q3 FY26" not in ln]
    assert "\n".join(kept) + "\n\n" + P.TABLE_ROW_OUT in g["text"]
    assert g["removed"] == 1
    assert P.integrity(P.repair(g["text"])) == []
    two = _table_with([("$34.37B", "$99.90B"), ("$53.93B", "$88.80B")])
    g2 = P.ground(LEAD + "\n\n" + two, DATA, [])
    assert "\n\n" + P.TABLE_ROWS_OUT.format(n=2) in g2["text"] and g2["removed"] == 2
    assert P.integrity(P.repair(g2["text"])) == []


def test_a_table_that_loses_every_row_goes_as_one_with_a_sentence():
    answer = ("Intro.\n\nHere are the quarters:\n\n| Quarter | Free cash flow |\n|---|---|\n| Q1 | $77.70B |\n"
              "| Q2 | $88.80B |\n\nOutro.")
    text = P.repair(P.ground(answer, DATA, [])["text"])
    assert "|" not in text and "---" not in text
    assert text.count(P.TABLE_OUT) == 1
    assert "Here are the quarters:" not in text
    assert P.integrity(text) == []


def test_the_servers_answer_never_shows_a_row_without_its_table():
    out = P.limit_answer(P.ground(RAW, DATA, [])["supported_blocks"])
    assert out.startswith(P.LIMIT_PARTIAL_LEAD)
    assert TABLE in out
    for line in out.splitlines():
        if "$" in line and "|" not in line:
            assert line.startswith("- ") and not re.search(r"^- Q\d FY\d\d, \w{3} \d", line), line
    assert P.integrity(out) == []
    stray = P.limit_answer(["- one $1", "| Q4 | $2 |", "|---|---|"])
    assert "|" not in stray and "Q4" not in stray


def test_a_table_the_servers_answer_cannot_show_is_named_once():
    blocks = [{"kind": "table", "text": "| Quarter | Operating cash flow |\n|---|---|\n| Q4 | 28.1 |\n| Q3 | 34.4 |",
               "cut": 0, "figured": True},
              {"kind": "sentence", "text": "Operating cash flow was $28.1 billion."}]
    out = P.limit_answer(blocks)
    assert out.count(P.TABLE_BROKEN_OUT) == 1 and "|" not in out


def test_a_cut_table_in_the_servers_answer_is_followed_by_the_rows_sentence():
    t = "| Quarter | Free cash flow ($B) |\n|---|---|\n| Q4 | 25.9 |\n| Q3 | 31.9 |"
    out = P.limit_answer([{"kind": "table", "text": t, "cut": 2, "figured": True}])
    assert out.endswith(t + "\n\n" + P.TABLE_ROWS_OUT.format(n=2))


def test_the_data_does_not_carry_opener_is_only_for_an_answer_with_no_figure_left():
    assert P.limit_answer([]) == P.LIMIT_LEAD
    assert P.limit_answer([{"kind": "table", "text": "| A | B |\n| 1 | 2 |", "cut": 0, "figured": False}]) == P.LIMIT_LEAD
    part = P.limit_answer(["Operating cash flow was $28.1 billion"])
    assert part.startswith(P.LIMIT_PARTIAL_LEAD) and "does not carry some of the figures" not in part
    for kept in ([], ["Operating cash flow was $28.1 billion"], P.ground(RAW, DATA, [])["supported_blocks"]):
        out = P.limit_answer(kept)
        assert not (P.LIMIT_LEAD in out and "$" in out)


def test_answered_is_whether_a_figure_is_left():
    data = "Operating cash flow 28101000000 capital spending 2000000000"
    assert P.ground("It will earn $412.50 a share. Margins look fine.", data, [])["answered"] is False
    assert P.ground("It will earn $412.50 a share. Margins look fine. Operating cash flow was $28.1 billion.",
                    data, [])["answered"] is True
    assert P.ground("It will earn $412.50 a share. Margin was 31.3%.", data, [])["answered"] is True


def test_one_removed_statement_with_figures_left_never_gets_the_limit_opener(monkeypatch):
    raw = "Q4 FY26 operating cash flow was $28.1 billion. Next year it will earn $412.50 a share."
    _, amend, _ = _amend(monkeypatch, F.failing_round, raw=raw)
    assert amend["kind"] == "trimmed"
    assert amend["text"].strip() == "Q4 FY26 operating cash flow was $28.1 billion."
    assert amend["note"] == P.ground_note(1, "trimmed")


def test_nothing_left_still_gets_the_limit_opener(monkeypatch):
    _, amend, _ = _amend(monkeypatch, F.failing_round, raw="It will earn $412.50 a share. Margins look fine. ")
    assert amend["kind"] == "limited"
    assert amend["text"] == P.LIMIT_LEAD
    assert amend["note"] == P.ground_note(1, "limited")


def test_a_draft_that_cannot_be_trimmed_gets_the_servers_answer_with_its_table(monkeypatch):
    unitless = "| Quarter | Operating cash flow |\n|---|---|\n| Q4 | 28.1 |\n| Q3 | 34.4 |"
    raw = LEAD + "\n\n" + TABLE + "\n\n" + unitless + "\n\nNext year it will earn $412.50 a share."
    _, amend, _ = _amend(monkeypatch, F.failing_round, raw=raw)
    assert amend["kind"] == "figures_only"
    assert amend["text"].startswith(P.LIMIT_PARTIAL_LEAD)
    assert TABLE in amend["text"] and P.TABLE_BROKEN_OUT in amend["text"]
    assert amend["note"] == P.ground_note(1, "figures_only")
    assert P.integrity(amend["text"]) == []


# ---- rank and direction
def _rank(sentence, question=QUESTION, table=TABLE, cash=CASH):
    return P.ground("Lead.\n\n" + table + "\n\n" + sentence, json.dumps(cash), [], question=question)


@pytest.mark.parametrize("sentence,why", [
    ("Free cash flow was the second lowest of the five quarters shown.",
     "the table gives Q4 FY26 free cash flow as the lowest of its 5 rows"),
    ("Operating cash flow was the second lowest of the five quarters.",
     "the table gives Q4 FY26 operating cash flow as the lowest of its 5 rows"),
    ("Q4 FY26 free cash flow was the highest of the five quarters.",
     "the table gives Q4 FY26 free cash flow as number 5 counting from the highest of its 5 rows"),
    ("Q2 FY26 had the highest capital spending of the five quarters.", None),
    ("Free cash flow rose from $26.49B to $25.86B.", "it says rose but its own figures go from $26.49B to $25.86B"),
    ("FY26 free cash flow was $136.1B, down from $98.8B in FY25.", "it says down but its own figures go from $98.8B to $136.1B"),
])
def test_a_false_rank_or_direction_is_removed_with_its_reason(sentence, why):
    g = _rank(sentence)
    assert g["removed"] == 1 and g["removed_claims"] == 1, g["removed_items"]
    if why:
        assert g["removed_items"][0]["why"] == why
    assert sentence not in g["text"]


@pytest.mark.parametrize("sentence", [
    "Free cash flow was the lowest of the five quarters shown.",
    "Q4 free cash flow was the lowest of the five quarters.",
    "Q1 FY26 free cash flow was the highest of the five quarters.",
    "Q1 free cash flow was the highest of the five quarters.",
    "Q4 FY25 capital spending was the highest of the five quarters.",
    "Q2 FY26 capital spending was the lowest of the five quarters.",
    "Q2 FY26 had the lowest capital spending of the five quarters.",
    "Free cash flow fell slightly, from $26.49B to $25.86B.",
    "Capital spending fell about 31% (from $3.24B to $2.24B).",
    "FY26 free cash flow was $136.1B, up from $98.8B in FY25.",
])
def test_a_true_rank_or_direction_is_kept(sentence):
    g = _rank(sentence)
    assert g["removed"] == 0, g["removed_items"]


FALSE_RANK = "Free cash flow was the second lowest of the five quarters shown."


def _near_tie():
    cash = copy.deepcopy(CASH)
    cash["quarters"][4]["free_cash_flow"] = 25900e6
    return cash, TABLE.replace("$26.49B", "$25.90B")


def _two_tables():
    return TABLE + "\n\nBy year:\n\n| Year | Free cash flow |\n|---|---|\n| FY26 | $136.1B |\n| FY25 | $98.8B |"


@pytest.mark.parametrize("name", [
    "hedge", "negation", "four_quarters", "holiday_subject", "row_after_claim", "capex_not_heading", "other_row_before",
    "question_names_no_row", "near_tie", "two_tables", "unsupported_row", "other_clause", "signed_figures"])
def test_guards_leave_a_sentence_alone_when_the_row_or_column_is_not_certain(name):
    kw = {}
    s = FALSE_RANK
    if name == "hedge":
        s = "Free cash flow was one of the lowest of the five quarters."
    elif name == "negation":
        s = "Free cash flow was not the lowest of the five quarters."
    elif name == "four_quarters":
        s = "Free cash flow was the second lowest of the four quarters."   # false, so only the count guard leaves it
    elif name == "holiday_subject":
        s = "The holiday quarter's free cash flow was the highest of the five quarters."
    elif name == "row_after_claim":
        s = "Free cash flow was the highest of the five quarters in Q1 FY26."
    elif name == "capex_not_heading":
        s = "Capex was the highest of the five quarters."
    elif name == "other_row_before":
        s = "Q1 FY26 stands out at $51.55B. Free cash flow was the highest of the five quarters."
    elif name == "question_names_no_row":
        kw["question"] = "How is cash flow?"
    elif name == "near_tie":
        cash, table = _near_tie()
        kw.update(cash=cash, table=table)
    elif name == "two_tables":
        kw["table"] = _two_tables()
    elif name == "unsupported_row":
        kw["table"] = TABLE.replace("$34.37B", "$99.90B")
    elif name == "other_clause":
        s = "Operating cash flow fell 5%, while free cash flow went from $25.86B to $26.49B."
    elif name == "signed_figures":
        s = "Capital spending fell from -$3.24B to -$2.24B."
    g = _rank(s, **kw)
    assert g["removed_claims"] == 0, g["removed_items"]
    if name == "unsupported_row":
        assert g["removed"] == 1                      # the row, for its figure; never the sentence
    else:
        assert g["removed"] == 0


def test_a_row_label_that_is_a_hedge_word_is_not_checked():
    """The subject shape already leaves "if", "not" and "one of" alone; the hedge test is what stops a row labelled
    "May" being read as a claim about it, and only a table with such a label can tell the two apart."""
    table = "| Month | Free cash flow |\n|---|---|\n| Apr | $30.00B |\n| May | $10.00B |\n| Jun | $20.00B |"
    data = "30000000000.0 10000000000.0 20000000000.0"
    sentence = "May free cash flow was the second lowest of the three periods."
    g = P.ground("Lead.\n\n" + table + "\n\n" + sentence, data, [], question="How was May?")
    assert g["removed"] == 0
    wrong = P.ground("Lead.\n\n" + table + "\n\nApr free cash flow was the second lowest of the three periods.", data, [])
    assert wrong["removed_claims"] == 1, "the same table with a label that is not a hedge word is checked"


RUN3 = ("For AAPL, Q4 FY26 (quarter ended Sep 30, 2026) operating cash flow was $28.1 billion. Capital spending was "
        "$2.24 billion, and free cash flow (operating cash flow minus capital spending) was $25.9 billion. The figures "
        "come from the company's cash flow statements as Yahoo Finance carries them. Optic checked that the four FY26 "
        "quarters add up to the fiscal year's operating cash flow, so each row is one quarter alone.\n\n"
        "| Quarter (period end) | Operating cash flow | Capital spending | Free cash flow |\n|---|---|---|---|\n"
        "| Q4 FY26 (Sep 30, 2026) | $28.10B | $2.24B | $25.86B |\n| Q3 FY26 (Jun 30, 2026) | $34.37B | $2.46B | $31.91B |\n"
        "| Q2 FY26 (Mar 31, 2026) | $28.70B | $1.97B | $26.73B |\n| Q1 FY26 (Dec 31, 2025) | $53.93B | $2.37B | $51.55B |\n"
        "| Q4 FY25 (Sep 30, 2025) | $29.73B | $3.24B | $26.49B |\n\n"
        "What stands out. Q4 free cash flow was the lowest of the five quarters. It was about 2% below the same quarter "
        "a year earlier ($25.86B against $26.49B, my arithmetic). Operating cash flow fell about 5% over the same span, "
        "while capital spending fell about 31% (from $3.24B to $2.24B). Lower spending cushioned the drop.\n\n"
        "Q1 FY26 stands out at $51.55B. The data doesn't say why, and I won't guess. The other three FY26 quarters sit "
        "between about $26B and $32B.\n\n"
        "Full year. FY26 free cash flow was $136.1B, up from $98.8B in FY25. Capital spending was $9.04B, which is 1.9% "
        "of revenue. Free cash flow was 103% of net income, so profit is turning into cash.\n\n"
        "→ Why was Q1 FY26 operating cash flow so much higher?")


def test_run_2_and_run_3_answers_ground_with_nothing_removed():
    g = P.ground(RUN3, DATA, [], question=QUESTION)
    assert g["removed"] == 0, g["removed_items"]


def test_a_list_item_goes_whole_when_one_sentence_in_it_is_a_wrong_rank():
    g = P.ground(RAW, DATA, [], question=QUESTION)
    item = [i for i in g["removed_items"] if i.get("why")][0]
    assert item["kind"] == "list_item" and item["text"].endswith("about 2% below Q2 ($26.7B).")


@pytest.mark.parametrize("args,expect", [
    ((1, "rewritten", 0), "Milo removed 1 statement whose figures no Optic data behind this answer supports, and rewrote the answer from the figures that remain. " + P._GROUND_TAIL),
    ((3, "limited", 0), "Milo removed 3 statements whose figures no Optic data behind this answer supports, and says above what it could not support. " + P._GROUND_TAIL),
    ((1, "trimmed", 0), "Milo removed 1 statement whose figures no Optic data behind this answer supports, and kept the rest of the answer as written. " + P._GROUND_TAIL),
    ((0, "trimmed", 1), "Milo removed 1 statement whose ranking or direction did not match the figures in the answer, and kept the rest of the answer as written. " + P._GROUND_TAIL),
    ((2, "figures_only", 1), "Milo removed 2 statements whose figures no Optic data behind this answer supports and 1 whose ranking or direction did not match the figures in the answer, and shows only the statements the data supports. " + P._GROUND_TAIL),
    ((0, "figures_only", 0), "Milo left out part of this answer that did not read whole, and shows only the statements the data supports. " + P._GROUND_TAIL),
    ((0, "rewritten", 0), "Milo rewrote this answer because part of it did not read whole. " + P._GROUND_TAIL),
    ((0, "limited", 0), "Milo left out part of this answer that did not read whole, and says above what it could not support. " + P._GROUND_TAIL),
    ((0, "trimmed", 2), "Milo removed 2 statements whose ranking or direction did not match the figures in the answer, and kept the rest of the answer as written. " + P._GROUND_TAIL),
])
def test_ground_note_wording(args, expect):
    note = P.ground_note(*args)
    assert note == expect
    assert chr(0x2014) not in note and chr(0x2013) not in note


def test_the_longest_note_fits_what_the_page_stores():
    notes = " ".join([P.AMEND_NOTE, P.ground_note(100, "figures_only", 100), P.ECHO_NOTE, P.READ_NOTE])
    assert len(notes) < 900


def test_an_untouched_answer_still_comes_back_byte_for_byte():
    g = P.ground(RUN3, DATA, [], question=QUESTION)
    assert g["text"] == RUN3 and g["note"] is None


# ---------------------------------------------------------------- 7.5 the client stores what the server sends
def test_the_client_stores_the_amended_text_the_kind_and_the_note_for_history():
    js = Path("static/v2/js/ui/milo.js").read_text()
    amend = next(ln for ln in js.splitlines() if "ev === 'amend'" in ln)
    assert "S.conv.messages[ai].content = p.text" in amend and "amendKind = String(p.kind" in amend
    assert "meta.get(ai).amended = String(p.note" in amend
    save = next(ln for ln in js.splitlines() if "o.amended = String(inf.amended)" in ln)
    assert "o.kind = String(inf.amendKind)" in save
    reopen = next(ln for ln in js.splitlines() if "saved.amended" in ln)
    assert "amended: saved.amended" in reopen and "amendKind: saved.kind" in reopen
