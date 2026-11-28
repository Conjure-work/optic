"""Audit F04 round two (live check on 98ae72a, 2026-11-28): ranks with a figure for a subject, spans, the cash flow
block standing in for a missing table, and the order block. Fixtures: tests/fixtures/milo_live_98ae72a.py. The step
zero test (the three live answers pass untouched on 98ae72a) was commit "the live answers pass untouched"; test 1
replaces it."""
import copy
import json

import pytest

from app import ai, ai_policy as P, milo_data
from tests import pass3_milo_fakes as F
from tests.fixtures.milo_live_98ae72a import CASH, MSFT, N2, QUESTION, R1, R5, R5_ITEM, T1, T5, TN

DATA = json.dumps(CASH)


def _g(text, data=DATA, question=QUESTION, tools=()):
    return P.ground(text, data, list(tools), question=question)


def _over(table, sentence, data=DATA, question=QUESTION):
    return _g("Lead.\n\n" + table + "\n\n" + sentence, data, question)


def _check(g, kind, why=None):
    if kind == "K":
        assert g["removed"] == 0, g["removed_items"]
    else:
        assert g["removed"] == 1 and g["removed_claims"] == 1, g["removed_items"]
        if why:
            assert why in g["removed_items"][0]["why"], g["removed_items"][0]


# ---------------------------------------------------------------- rank, live
def test_run_5_third_lowest_is_removed():
    g = _g(R5)
    assert g["removed"] == 1 and g["removed_claims"] == 1
    item = g["removed_items"][0]
    assert item["kind"] == "list_item" and R5_ITEM in item["text"]
    assert item["why"] == "the table gives Q4 FY26 (Sep 30, 2026) capital spending as the second lowest of its 5 rows"
    for kept in ("Free cash flow of $25.86B was the lowest of the five quarters", "Operating cash flow of $28.10B was also the lowest of the five",
                 "Q1 FY26 stands out at $51.55B"):
        assert kept in g["text"]


def test_run_1_answer_is_left_whole():
    assert _g(R1)["removed"] == 0


def test_run_5_through_the_stream_is_trimmed_with_the_table_kept(monkeypatch):
    F.install(monkeypatch, [F.text_round(R5), F.failing_round()])
    events = F.run(QUESTION, context={"cash_flow": CASH})
    amend = [d for k, d in events if k == "amend"]
    assert len(amend) == 1 and amend[0]["kind"] == "trimmed"
    assert amend[0]["rules"] == ["contradicted_claim"]
    assert amend[0]["note"] == P.ground_note(0, "trimmed", 1)
    assert "third lowest" not in amend[0]["text"] and T5 in amend[0]["text"]


# ---------------------------------------------------------------- rank, cases
@pytest.mark.parametrize("kind,sentence,why", [
    ("K", "Capital spending of $2.24B was the second lowest of the five.", None),
    ("R", "Capital spending of $2.24B was the third lowest of the five.", "second lowest"),
    ("R", "$2.24B was the third lowest of the five.", "capital spending as the second lowest"),
    ("K", "$2.24B of capital spending was the fourth highest of the five quarters.", None),
    ("R", "$2.24B of capital spending was the third highest of the five quarters.", "fourth highest"),
    ("K", "Free cash flow of $25.86B was the lowest of the five quarters.", None),
    ("K", "Operating cash flow of $28.10B was also the lowest of the five.", None),
    ("R", "Q4 FY26 capital spending of $2.24B was the third lowest of the five.", None),
    ("R", "Q4 FY25 capital spending was the fourth lowest of the five quarters.", "the fifth lowest"),
    ("K", "Q4 FY25 capital spending was the fifth lowest of the five quarters.", None),
])
def test_a_figure_may_be_the_subject_of_a_rank(kind, sentence, why):
    _check(_over(T5, sentence), kind, why)


@pytest.mark.parametrize("kind,table,sentence,why", [
    ("R", T1, "Capital spending of $2.24 billion was the third lowest of the five.", "Q4 FY26 capital spending as the second lowest"),
    ("K", T1, "Capital spending of $2.24 billion was the second lowest of the five.", None),
    ("R", T1, "Q4 FY26 free cash flow was the highest of the five quarters.", "the fifth highest"),
    ("K", T1.replace(" ($B)", ""), "Capital spending of $2.24 billion was the third lowest of the five.", None),
    ("K", T1.replace(" ($B)", ""), "Capital spending of $2.24 billion was the second lowest of the five.", None),
    ("K", T1.replace(" ($B)", ""), "Q4 FY26 free cash flow was the highest of the five quarters.", None),
])
def test_bare_numbers_under_a_unit_heading_are_a_column(kind, table, sentence, why):
    _check(_over(table, sentence), kind, why)


def _two_equal_cells():
    cash = copy.deepcopy(CASH)
    cash["quarters"][3]["capital_spending"] = 2242e6
    cash["quarters"][3]["capital_expenditure"] = -2242e6
    return cash, T5.replace("$2.37B", "$2.24B")


def test_guards_for_a_figure_subject():
    cases = [(T5, DATA, "Q3 FY26 capital spending of $2.24B was the lowest of the five."),
             (T5, DATA, "Capital spending was the lowest of the five largest companies."),
             (T5, DATA, "Capital spending of $2.24B was one of the lowest of the five."),
             (T5, DATA, "Capital spending of $2.24B was the third lowest of the four."),
             (T5, DATA, "Capital spending of $9.04B was the lowest of the five.")]
    cash, table = _two_equal_cells()
    cases.append((table, json.dumps(cash), "Capital spending of $2.24B was the third lowest of the five."))
    for table_, data, sentence in cases:
        g = _over(table_, sentence, data)
        assert g["removed"] == 0, (sentence, g["removed_items"])
    # two cells that a coarsely written figure matches ($2.2B reads as $2.24B and $2.17B, which are not a near tie):
    # the first hit would make "second lowest" false, so only the one-cell rule leaves it alone
    cash = copy.deepcopy(CASH)
    cash["quarters"][3]["capital_spending"] = 2170e6
    cash["quarters"][3]["capital_expenditure"] = -2170e6
    g = _over(T5.replace("$2.37B", "$2.17B"), "Capital spending of $2.2B was the second lowest of the five.", json.dumps(cash))
    assert g["removed"] == 0, g["removed_items"]
    g = _over(T5, "Capital spending of $2.30B was the third lowest of the five.")
    assert g["removed"] == 1 and g["removed_claims"] == 0           # an unsupported figure, not a claim


# ---------------------------------------------------------------- no table: the block stands in
def test_with_no_table_the_cash_flow_block_stands_in():
    r = lambda s, **kw: _g(s, **kw)
    _check(r("Capital spending of $2.24B was the third lowest of the five quarters."), "R",
           "the data gives Q4 FY26 capital spending as the second lowest of its 5 quarters")
    _check(r("Capital spending of $2.24B was the second lowest of the five quarters."), "K")
    _check(r("Free cash flow was the second lowest of the five quarters."), "R")
    _check(r("Q4 FY26 free cash flow was the lowest of the five quarters."), "K")
    four = copy.deepcopy(CASH)
    four["quarters"] = four["quarters"][:4]
    _check(r("Capital spending of $2.24B was the third lowest of the five quarters.", data=json.dumps(four)), "K")
    tool = [({"tool": "get_cash_flow", "label": "x"}, DATA)]
    _check(P.ground("Capital spending of $2.24B was the third lowest of the five quarters.", "", tool, question=QUESTION), "R",
           "the data gives Q4 FY26")


def test_an_answer_with_a_table_is_never_checked_against_the_block():
    four = T5.split("\n")
    four = "\n".join(four[:-1])                                   # four rows
    _check(_over(four, "Capital spending of $2.24B was the third lowest of the five."), "K")


# ---------------------------------------------------------------- spans
def test_the_msft_opener_is_left_alone_and_why():
    # By decision (design section 6): "has risen over the last four quarters, with one dip" is true on net and its
    # qualifier has two honest readings, so no check removes it. Only the prompt addresses it. Do not "fix" this.
    assert _g(N2, json.dumps(MSFT))["removed"] == 0


@pytest.mark.parametrize("kind,sentence,why", [
    ("R", "The operating margin has fallen over the last four quarters.", "ends above where that span began"),
    ("R", "The operating margin has fallen over the last three quarters.", None),
    ("R", "The operating margin rose each quarter.", "which is not up every quarter"),
    ("R", "The operating margin has risen steadily over the last four quarters.", None),
    ("K", "The operating margin fell for three straight quarters.", None),
    ("K", "The operating margin fell for four straight quarters.", None),
    ("R", "The operating margin fell for five straight quarters.", "with no five quarters down in a row"),
    ("K", "Revenue rose each quarter.", None),
    ("K", "Operating income has risen steadily.", None),
    ("R", "Revenue fell each quarter.", None),
    ("K", "Revenue has grown over the last four quarters.", None),
    ("R", "Revenue has fallen over the past three quarters.", None),
    ("K", "The operating margin rose each quarter until June.", None),
    ("K", "Revenue has not fallen in every quarter.", None),
    ("K", "The margin rose each quarter.", None),
    ("K", "Operating income and revenue rose each quarter.", None),
    ("K", "Revenue fell each quarter, and operating income fell too.", None),
    ("K", "The operating margin rose.", None),
])
def test_a_direction_over_a_span_is_read_against_the_column_in_time_order(kind, sentence, why):
    _check(_over(TN, sentence, json.dumps(MSFT)), kind, why)


@pytest.mark.parametrize("kind,sentence", [
    ("R", "Free cash flow fell each quarter."), ("R", "Operating cash flow has risen over the last four quarters."),
    ("K", "Capital spending has fallen over the last four quarters."), ("R", "Capital spending has risen over the last four quarters.")])
def test_a_table_listed_newest_first_is_read_in_time_order(kind, sentence):
    _check(_over(T5, sentence), kind)


def test_a_table_that_is_not_consecutive_quarters_has_no_time_order():
    rows = TN.split("\n")
    gap = "\n".join(r for r in rows if "Q3 FY26" not in r)
    _check(_over(gap, "Revenue fell each quarter.", json.dumps(MSFT)), "K")
    years = "| Year | Revenue |\n|---|---|\n| FY24 | $10.00B |\n| FY25 | $20.00B |\n| FY26 | $30.00B |"
    _check(_over(years, "Revenue fell each quarter.", "10000000000.0 20000000000.0 30000000000.0"), "K")


def test_two_readings_of_a_window():
    # last four figures end below where they start (20 to 18), the last five end above (10 to 18): true as four moves
    table = ("| Quarter | Revenue |\n|---|---|\n| Q1 FY26 | $10.00B |\n| Q2 FY26 | $20.00B |\n| Q3 FY26 | $15.00B |\n"
             "| Q4 FY26 | $12.00B |\n| Q1 FY27 | $18.00B |")
    data = "10000000000.0 20000000000.0 15000000000.0 12000000000.0 18000000000.0"
    _check(_over(table, "Revenue has risen over the last four quarters.", data), "K")


# ---------------------------------------------------------------- the order block
def _cash_block():
    from tests.fixtures.milo_cash_flow import aapl_raw
    return milo_data.cash_flow(lambda t: aapl_raw(), lambda t: {"financial_currency": "USD"}, "AAPL")


def test_the_block_carries_the_order_of_its_quarters():
    r = _cash_block()
    order, rows = r["order"], r["quarters"]
    assert order["said"] == milo_data.ORDER_SAID
    for f in ("operating_cash_flow", "capital_spending", "free_cash_flow"):
        o = order[f]
        want = [q["period"] for q in sorted(rows, key=lambda q: q[f])]
        assert o["ascending"] == want
        assert o["lowest"]["period"] == want[0] and o["highest"]["period"] == want[-1]
        assert len(o["moves"]) == len(rows) - 1
        old = list(reversed(rows))
        for mv, a, b in zip(o["moves"], old, old[1:]):
            assert mv == "{} to {}: {}".format(a["period"], b["period"], "up" if b[f] > a[f] else "down")
        assert list(o["latest_five"]) == [q["period"] for q in rows[:5]]
        assert list(o["latest_four"]) == [q["period"] for q in rows[:4]]
        assert o["net"]["latest_five"] == "{} to {}: {}".format(rows[4]["period"], rows[0]["period"], "up" if rows[0][f] > rows[4][f] else "down")
        assert o["net"]["latest_four"] == "{} to {}: {}".format(rows[3]["period"], rows[0]["period"], "up" if rows[0][f] > rows[3][f] else "down")


def test_series_order_on_the_live_figures():
    qs = CASH["quarters"]
    cap = milo_data.series_order([q["period"] for q in qs], [q["capital_spending"] for q in qs])
    assert cap == {
        "ascending": ["Q2 FY26", "Q4 FY26", "Q1 FY26", "Q3 FY26", "Q4 FY25"],
        "lowest": {"period": "Q2 FY26", "value": 1970000000.0}, "highest": {"period": "Q4 FY25", "value": 3242000000.0},
        "highest_times_next": "1.3 times the next highest, Q3 FY26",
        "moves": ["Q4 FY25 to Q1 FY26: down", "Q1 FY26 to Q2 FY26: down", "Q2 FY26 to Q3 FY26: up", "Q3 FY26 to Q4 FY26: down"],
        "net": {"latest_five": "Q4 FY25 to Q4 FY26: down", "latest_four": "Q1 FY26 to Q4 FY26: down"},
        "latest_five": {"Q4 FY26": "second lowest", "Q3 FY26": "second highest", "Q2 FY26": "lowest", "Q1 FY26": "third lowest", "Q4 FY25": "highest"},
        "latest_four": {"Q4 FY26": "second lowest", "Q3 FY26": "highest", "Q2 FY26": "lowest", "Q1 FY26": "second highest"}}
    fcf = milo_data.series_order([q["period"] for q in qs], [q["free_cash_flow"] for q in qs])
    assert fcf["highest_times_next"] == "1.6 times the next highest, Q3 FY26"


def test_no_order_where_one_would_be_arguable():
    few = milo_data.series_order(["a", "b", "c"], [1.0, None, 2.0])
    assert few == {"unavailable": "fewer than three quarters in a row have this figure"}
    assert milo_data.series_order(["a", "b", "c"], [1.0, 1.0, 2.0]) == {"unavailable": "two quarters have the same figure"}
    nine = milo_data.series_order(list("abcdefghi"), [float(i + 1) for i in range(9)])
    assert len(nine["ascending"]) == 8
    gap = milo_data.series_order(list("abcde"), [1.0, 2.0, 3.0, None, 5.0])
    assert len(gap["ascending"]) == 3 and "latest_four" not in gap and "latest_five" not in gap


def test_place_words():
    table = {3: ["lowest", "second lowest", "highest"],
             4: ["lowest", "second lowest", "second highest", "highest"],
             5: ["lowest", "second lowest", "third lowest", "second highest", "highest"],
             8: ["lowest", "second lowest", "third lowest", "fourth lowest", "fourth highest", "third highest",
                 "second highest", "highest"]}
    for n, words in table.items():
        assert [milo_data._place(r, n) for r in range(1, n + 1)] == words


def test_the_order_adds_no_number_to_the_evidence_but_its_multiples():
    block = _cash_block()
    bare = {k: v for k, v in block.items() if k != "order"}
    added = set(P._evidence_numbers(json.dumps(block))) - set(P._evidence_numbers(json.dumps(bare)))
    multiples = {float(o["highest_times_next"].split()[0]) for o in block["order"].values()
                 if isinstance(o, dict) and o.get("highest_times_next")}
    assert added <= multiples, added - multiples


def test_the_prompts_tie_rank_and_direction_words_to_the_order_block():
    tools = " ".join(ai.SYSTEM_PROMPT.split())
    assert "`cash_flow.order`" in tools and 'never "double" or "twice" unless it is 2.0' in tools
    fmt = " ".join(ai.FORMAT_PROMPT.split())
    assert "read the moves in your own table in order of time" in fmt and "divide the two figures" in fmt
