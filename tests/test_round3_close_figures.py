"""Round three close (2026-12-02), three observations on the live copy of the build that dates Milo's periods by the filings:

1. JPMorgan: free cash flow equal to operating cash flow beside capital spending "Unavailable" in every row. The feed has
   no capital expenditure line and prints free cash flow as operating cash flow (a missing line taken as zero). A derived
   figure is shown only where every input is present.
2. JPMorgan: View data had no Jun 30, 2025 column. The feed's income statement skips that quarter; nothing in Optic dropped
   it. The page now says a quarter is missing.
3. Adobe: a first answer with units in the column headings ("(US$ billions)", "(US$ millions)") and bare "$58" cells had
   all of its true rows removed as unsupported. A cell is a figure in the unit its heading names.

No network, no live model; the statements are fixtures (tests/fixtures/close_figures.py).
"""
import copy
import json

import pytest

from app import ai_policy as P, milo_data
from app.analytics import fundamentals
from app.figures import compute as figures_compute
from app.figures import periods as PER
from tests.fixtures import close_figures as CF
from tests.fixtures import source_calendars as SC

USD = lambda t: {"financial_currency": "USD"}                      # noqa: E731
BANKS = {"JPM": 1.0, "BAC": 0.4, "GS": 0.25}


def _fin(raw):
    return fundamentals.analyse_financials(copy.deepcopy(raw))


# ------------------------------------------------------------------------------------------ 1: free cash flow
@pytest.mark.parametrize("name", sorted(BANKS))
def test_a_bank_with_no_capital_expenditure_has_no_free_cash_flow_in_its_quarters(name):
    f = _fin(CF.bank(BANKS[name]))
    q, b = f["quarterly_cash"], f["quarterly_cash_basis"]
    assert all(v is not None for v in q["operating_cash_flow"][:5])
    assert q["capital_expenditure"] is None
    assert q["free_cash_flow"][:5] == [None] * 5                     # not the feed's figure, which is operating cash flow
    assert b["basis"] == "unchecked" and b["fcf_no_capex"] == [0, 1, 2, 3, 4] and b["fcf_source_own"] == []
    assert b["fcf_unavailable"] == [0, 1, 2, 3, 4]


@pytest.mark.parametrize("name", sorted(BANKS))
def test_a_bank_has_no_free_cash_flow_by_fiscal_year_either(name):
    f = _fin(CF.bank(BANKS[name]))
    assert f["annual"]["free_cash_flow"] == [None, None] and f["annual"]["capital_expenditure"] is None
    assert all(v is not None for v in f["annual"]["operating_cash_flow"])


@pytest.mark.parametrize("name,statements", [("BRK-B", CF.insurer()), ("AAPL", SC.statements("AAPL"))])
def test_a_company_with_every_input_keeps_its_free_cash_flow(name, statements):
    f = _fin(statements)
    q, b = f["quarterly_cash"], f["quarterly_cash_basis"]
    assert all(v is not None for v in q["free_cash_flow"][:5])
    for o, c, fc in zip(q["operating_cash_flow"][:5], q["capital_expenditure"][:5], q["free_cash_flow"][:5]):
        assert abs(o + c - fc) < 1.0
    assert b["fcf_unavailable"] == [] and b["fcf_no_capex"] == [] and b["fcf_source_own"] == []
    assert all(v is not None for v in f["annual"]["free_cash_flow"])


def test_milos_lookup_gives_jpmorgan_no_free_cash_flow_and_says_why():
    cal = SC.calendar("JPM")
    b = milo_data.cash_flow(lambda t: CF.bank(), USD, "JPM", calendar=lambda t: cal)
    assert [q["operating_cash_flow"] for q in b["quarters"]] == [v for v in CF.JPM_OCF]
    for q in b["quarters"]:
        assert q["free_cash_flow"] is None and q["capital_spending"] is None and q["capital_expenditure"] is None
        assert set(q["unavailable"]) == {"capital_expenditure", "free_cash_flow"}
        assert q["note"] == milo_data.NO_CAPEX_NOTE
        assert "free_cash_flow_source_own" not in q
    assert b["order"]["free_cash_flow"].get("unavailable") and b["order"]["capital_spending"].get("unavailable")
    from app import ai
    assert "never fill it with operating cash flow" in ai.SYSTEM_PROMPT


def test_a_source_figure_beside_a_missing_capital_expenditure_is_shown_and_said_to_be_the_sources_own():
    raw = CF.bank()
    raw["cashflow_quarterly"]["rows"]["Capital Expenditure"] = [None, -2.0 * CF.B, None, None, None]
    raw["cashflow_quarterly"]["rows"]["Free Cash Flow"][1] = CF.JPM_OCF[1] - 2.0 * CF.B     # reconciles with its capital expenditure
    raw["cashflow_quarterly"]["rows"]["Free Cash Flow"][2] = CF.JPM_OCF[2] - 3.0 * CF.B     # differs from operating cash flow
    b = milo_data.cash_flow(lambda t: raw, USD, "JPM", calendar=lambda t: SC.calendar("JPM"))
    own = [q for q in b["quarters"] if q.get("free_cash_flow_source_own")]
    assert len(own) == 1 and own[0]["free_cash_flow"] == CF.JPM_OCF[2] - 3.0 * CF.B
    assert own[0]["free_cash_flow_note"] == milo_data.OWN_FCF_NOTE
    assert own[0]["capital_expenditure"] is None
    assert sum(q["free_cash_flow"] is None for q in b["quarters"]) == 3          # the other three are the feed's operating cash flow again
    assert sum(q["free_cash_flow"] is not None for q in b["quarters"]) == 2      # the source's own, and the one that reconciles


def test_the_figure_registry_has_no_free_cash_flow_without_capital_expenditure():
    fin = _fin(CF.bank())
    out = figures_compute._from_yahoo(fin, "USD")
    f = out["free_cash_flow_fy"]
    assert f["status"] == "not_reported" and f.get("value") is None
    assert "a missing line is not taken as zero" in json.dumps(f)


def test_the_pages_caption_names_the_quarters_left_out_for_want_of_capital_spending(tmp_path):
    from tests.test_frontend_v2_stage0 import V2, _run
    f = _fin(CF.bank())
    got = _run(tmp_path, f"""
      const FIN = await import('{(V2 / "js/pages/financials.js").as_posix()}');
      const f = {json.dumps(f)};
      const t = {{ company: {{ financials: f }} }};
      const V = FIN.periodView(f, 'quarter', t), Y = FIN.periodView(f, 'year', t);
      print(JSON.stringify({{ cap: FIN.qcashCaption(f, V, Y) }}));
    """)["cap"]
    assert "because the data has no capital spending for it, and its own free cash flow only repeats operating cash flow." in got
    assert "do not reconcile" not in got


# ------------------------------------------------------------------------------------------ 2: the missing quarter
def test_the_feed_has_no_column_for_the_quarter_and_the_page_columns_are_the_feeds():
    f = _fin(CF.bank())
    assert f["quarterly_periods"] == CF.JPM_INCOME_PERIODS and "2025-06-30" not in f["quarterly_periods"]
    desc = PER.for_statements(SC.calendar("JPM"), f)["quarterly"]
    assert [d["end"] for d in desc] == CF.JPM_INCOME_PERIODS
    assert [d["short"] for d in desc[:5]] == ["Q3 2026", "Q2 2026", "Q1 2026", "Q4 2025", "Q3 2025"]


def test_a_quarter_between_two_columns_is_named_and_dated_from_the_filings():
    cal = copy.deepcopy(SC.calendar("JPM"))
    q = copy.deepcopy(next(x for x in cal["quarters"] if x["end"] == "2025-09-30"))
    q.update(fq=2, start="2025-04-01", end="2025-06-30")
    cal["quarters"].append(q)
    cal["quarters"].sort(key=lambda x: x["end"], reverse=True)
    gaps = PER.quarter_gaps(cal, CF.JPM_INCOME_PERIODS)
    assert len(gaps) == 1 and gaps[0]["end"] == "2025-06-30" and gaps[0]["label"] == "Q2 2025"
    assert gaps[0]["text"] == ("The statements Optic reads have no column for Q2 2025 (to Jun 30, 2025): they go from "
                               "Sep 30, 2025 to Mar 31, 2025 with nothing between, so that quarter is not shown.")


def test_without_a_filing_for_it_the_missing_quarter_is_said_by_its_approximate_date():
    gaps = PER.quarter_gaps(SC.calendar("JPM"), CF.JPM_INCOME_PERIODS)
    assert len(gaps) == 1 and "the quarter to about Jun 30, 2025" in gaps[0]["text"]


def test_contiguous_columns_and_a_52_week_filers_quarters_have_no_gap():
    for name in SC.COMPANIES:
        assert PER.quarter_gaps(SC.calendar(name), SC.yahoo_quarters(name)) == []
    assert PER.quarter_gaps(None, ["2026-03-31", "2025-12-31"]) == []


def test_the_statements_block_carries_the_gap_for_the_page():
    f = _fin(CF.bank())
    st = PER.for_statements(SC.calendar("JPM"), f)
    assert len(st["gaps"]["quarterly"]) == 1 and "no column for" in st["gaps"]["quarterly"][0]
    assert PER.for_statements(SC.calendar("AAPL"), _fin(SC.statements("AAPL")))["gaps"] == {"quarterly": []}


def test_the_page_prints_the_gap_under_the_period_line(tmp_path):
    from tests.test_frontend_v2_stage0 import V2, _run
    f = _fin(CF.bank())
    st = PER.for_statements(SC.calendar("JPM"), f)
    got = _run(tmp_path, f"""
      const PER = await import('{(V2 / "js/core/periods.js").as_posix()}');
      const t = {{ figures: {{ periods: {{ statements: {json.dumps(st)} }} }} }};
      print(JSON.stringify({{ gaps: PER.gapNotes(t), none: PER.gapNotes({{}}) }}));
    """)
    assert got["gaps"] == st["gaps"]["quarterly"] and got["none"] == []
    src = (V2 / "js" / "pages" / "financials.js").read_text()
    assert "PER.notes(V.desc, cal).concat(V.q ? PER.gapNotes(D.t) : [])" in src


def test_milos_lookup_names_a_quarter_missing_inside_the_rows_it_shows():
    raw = CF.bank()
    raw["cashflow_quarterly"] = CF._stmt(CF.JPM_INCOME_PERIODS, {"Operating Cash Flow": CF.JPM_OCF + [7.0 * CF.B]})
    b = milo_data.cash_flow(lambda t: raw, USD, "JPM", quarters=8, calendar=lambda t: SC.calendar("JPM"))
    assert len(b["quarters"]) == 6 and len(b["missing_quarters"]) == 1
    assert "no column for the quarter to about Jun 30, 2025" in b["missing_quarters"][0]
    five = milo_data.cash_flow(lambda t: CF.bank(), USD, "JPM", quarters=5, calendar=lambda t: SC.calendar("JPM"))
    assert "missing_quarters" not in five


# ------------------------------------------------------------------------------------------ 3: units in a heading
ADBE = [("Q3 FY26", "2026-08-28", 2.523e9, -85e6, 2.438e9), ("Q2 FY26", "2026-05-29", 2.165e9, -58e6, 2.107e9),
        ("Q1 FY26", "2026-02-27", 2.958e9, -37e6, 2.921e9), ("Q4 FY25", "2025-11-28", 3.160e9, -34e6, 3.126e9),
        ("Q3 FY25", "2025-08-29", 2.198e9, -72e6, 2.126e9)]
BLOCK = {"status": "ok", "ticker": "ADBE", "currency": "USD", "quarters": [
    {"period": p, "period_end": e, "operating_cash_flow": o, "capital_expenditure": c, "capital_spending": abs(c), "free_cash_flow": f}
    for p, e, o, c, f in ADBE]}
TOOLS = [({"tool": "get_cash_flow", "label": "Cash flow"}, json.dumps(BLOCK))]
HEAD = ("| Fiscal quarter | Period end | Operating cash flow (US$ billions) | Capital spending (US$ millions) | "
        "Free cash flow (US$ billions) |\n|---|---|---|---|---|")
# the first live answer's shape: the unit in the heading, a "$" and a bare number under it
FIRST_ANSWER = ("For ADBE, here are the last five fiscal quarters of cash flow.\n\n" + HEAD + "\n"
                + "\n".join("| {} | {} | ${:.3f} | ${:.0f} | ${:.3f} |".format(p, e, o / 1e9, abs(c) / 1e6, f / 1e9) for p, e, o, c, f in ADBE))


def test_the_first_adobe_answer_keeps_all_five_rows():
    r = P.ground(FIRST_ANSWER, "{}", TOOLS)
    assert r["removed"] == 0 and r["removed_items"] == [] and r["text"] == FIRST_ANSWER
    assert len(r["supported_blocks"][0]["text"].splitlines()) == 7 and r["cited"]
    assert P.integrity(FIRST_ANSWER) == []


def test_the_fault_was_that_the_row_was_read_without_its_heading():
    # the old reading, one row alone: "$58" is 58 dollars and "$2.165" is 2.165 dollars, neither in the data
    row = "| Q2 FY26 | 2026-05-29 | $2.165 | $58 | $2.107 |"
    sources = [({"tool": "get_cash_flow", "label": ""}, P._evidence_numbers(json.dumps(BLOCK)))]
    assert P._check_figures(row, sources, [])[0] is True
    assert P._check_figures(P.scaled_row(row, HEAD.splitlines()[0]), sources, [])[0] is False


def test_a_wrong_figure_under_a_heading_unit_is_still_removed():
    wrong = FIRST_ANSWER.replace("| $85 |", "| $99 |").replace("$2.165 |", "$2.265 |")
    r = P.ground(wrong, "{}", TOOLS)
    assert r["removed"] == 2
    kept = r["text"]
    assert "$99" not in kept and "$2.265" not in kept and "Q3 FY26" not in kept and "Q2 FY26" not in kept
    assert "Q1 FY26" in kept and "Q4 FY25" in kept and "Q3 FY25" in kept
    # a header kept, the rows gone said plainly
    assert "| Fiscal quarter |" in kept and "2 rows of the table above were left out" in kept


def test_a_right_number_in_the_wrong_unit_is_removed():
    # $58 under a billions heading is $58 billion: the capital spending was $58 million
    bad = FIRST_ANSWER.replace("Capital spending (US$ millions)", "Capital spending (US$ billions)")
    r = P.ground(bad, "{}", TOOLS)
    assert r["removed"] == 5 and "A table was left out here" in r["text"]


def test_a_cell_that_states_its_own_unit_is_never_rescaled():
    own = FIRST_ANSWER.replace("| $58 |", "| $58 million |")
    assert P.ground(own, "{}", TOOLS)["removed"] == 0
    assert P.ground(own.replace("$58 million", "$58 billion"), "{}", TOOLS)["removed"] == 1


@pytest.mark.parametrize("head,cell,scale", [("Capital spending (US$ millions)", "$58", 1e6), ("Free cash flow ($B)", "$2.1", 1e9),
                                             ("Revenue, US$ billions", "$50.2", 1e9), ("Capex (in $M)", "$58", 1e6),
                                             ("Shares (millions)", "2.7", 1e6), ("Operating margin (%)", "$5", None),
                                             ("Capital spending", "$58", None)])
def test_head_scale_and_which_cells_are_rescaled(head, cell, scale):
    assert P._head_scale(head) == scale
    row = P.scaled_row("| x | {} |".format(cell), "| Q | {} |".format(head))
    assert (row != "| x | {} |".format(cell)) == (scale is not None and cell.startswith("$"))


def test_the_prompt_asks_for_one_unit_in_a_table():
    from app import ai
    assert "never billions in one column and millions in another" in ai.SYSTEM_PROMPT
