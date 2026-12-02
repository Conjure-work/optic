"""Customer retest 2026-11-30, F04: Apple's five quarters of cash flow matched View data in every figure but "all five
period-end dates differed": Milo wrote Sep 30, Jun 30, Mar 31, Dec 31 and Sep 30 where View data shows Sep 26, Jun 27,
Mar 28, Dec 27 and Sep 27. Yahoo Finance dates every statement column to the last day of its month; the company's own
filing gives the real last day, and the page takes that (app/figures/periods.py describe). These tests hold Milo to the
page's dates on six companies (tests/fixtures/source_calendars.py): Apple, Costco and Adobe (quarters that do not end
on a month end), Nike and Walmart (a non-calendar year on month ends), JPMorgan (the calendar year, the control).
No network, no live model: filings and statements are fixtures, the model is the scripted stand-in."""
import copy
import datetime as dt
import json

import pytest

from app import ai_policy as P, milo_data
from app.analytics import fundamentals
from app.figures import periods as PER
from tests import pass3_milo_fakes as F
from tests.fixtures import source_calendars as SC
from tests.milo_eval import cases as C
from tests.milo_eval import harness as H

USD = lambda t: {"financial_currency": "USD"}                      # noqa: E731
QUESTION = "Show operating cash flow, capital spending and free cash flow for the last five fiscal quarters in a table."


def _block(name, with_calendar=True):
    cal = SC.calendar(name)
    return milo_data.cash_flow(lambda t: SC.statements(name), USD, name, calendar=(lambda t: cal) if with_calendar else None)


def view_data_ends(name):
    """The quarter end dates the Financials page's View data shows: the page's own period descriptions for the
    provider's statement columns (figures.periods.statements.quarterly, what colHead prints under each name)."""
    fin = fundamentals.analyse_financials(SC.statements(name))
    return [d["end"] for d in PER.for_statements(SC.calendar(name), fin)["quarterly"]][:5]


def _words(iso):
    d = dt.date.fromisoformat(iso)
    return "{} {}, {}".format(d.strftime("%b"), d.day, d.year)


def _table(block):
    rows = ["| Quarter | Period end | Operating cash flow | Capital spending | Free cash flow |", "|---|---|---|---|---|"]
    for q in block["quarters"]:
        rows.append("| {} | {} | ${:.1f} billion | ${:.1f} billion | ${:.1f} billion |".format(
            q["period"], _words(q["period_end"]) if q["period_end"] else "not given", q["operating_cash_flow"] / 1e9,
            q["capital_spending"] / 1e9, q["free_cash_flow"] / 1e9))
    return "\n".join(rows)


# ------------------------------------------------------------------------------------------ the fixtures are real
@pytest.mark.parametrize("name", SC.COMPANIES)
def test_the_feeds_columns_are_month_ends_and_differ_from_the_filings_where_a_quarter_is_off_a_month_end(name):
    feed = [c for c in SC.statements(name)["cashflow_quarterly"]["periods"]]
    assert all((dt.date.fromisoformat(d) + dt.timedelta(days=1)).day == 1 for d in feed)
    if name in SC.OFF_MONTH_END:
        # Costco's year happened to end on Aug 31, 2025, the month end itself: four of its five differ
        assert sum(f != s for f, s in zip(feed, SC.SOURCE_QUARTERS[name])) >= 4


# --------------------------------------------------------------------------------- the lookup: every place Milo reads
@pytest.mark.parametrize("name", SC.COMPANIES)
def test_the_cash_flow_lookup_gives_the_filings_quarter_ends_and_names(name):
    b = _block(name)
    assert [q["period_end"] for q in b["quarters"]] == SC.SOURCE_QUARTERS[name]
    assert [q["period"] for q in b["quarters"]] == SC.NAMES[name]
    assert [q["period_end"] for q in b["quarters"]] == view_data_ends(name)
    assert [f["period_end"] for f in b["fiscal_years"]] == SC.SOURCE_YEARS[name]
    assert b["as_of"] == SC.SOURCE_QUARTERS[name][0]
    if b["basis"]["fiscal_year_end"]:
        assert b["basis"]["fiscal_year_end"] in SC.SOURCE_YEARS[name]


@pytest.mark.parametrize("name", SC.OFF_MONTH_END)
def test_no_quarter_end_is_the_feeds_month_end_where_the_filing_ends_it_another_day(name):
    b = _block(name)
    feed = SC.yahoo_quarters(name)
    assert sum(q["period_end"] != f for q, f in zip(b["quarters"], feed)) >= 4
    assert any(f["period_end"] not in SC.yahoo_years(name) for f in b["fiscal_years"])


def test_without_filings_a_period_is_named_and_no_date_is_given():
    b = _block("AAPL", with_calendar=False)
    assert all(q["period_end"] is None and q["period_end_note"] == milo_data.NO_DATE_NOTE for q in b["quarters"])
    assert b["quarters"][0]["period"] == "Q4 FY26"                    # the name the feed's calendar gave: no date with it
    assert all(f["period_end"] is None for f in b["fiscal_years"]) and b["basis"]["fiscal_year_end"] is None
    assert b["as_of"] is None
    assert "2026-09-30" not in json.dumps(b)                          # the feed's month end is nowhere in what Milo reads


def test_a_calendar_that_raises_is_no_calendar():
    def boom(t):
        raise RuntimeError("EDGAR down")
    b = milo_data.cash_flow(lambda t: SC.statements("AAPL"), USD, "AAPL", calendar=boom)
    assert b["status"] == "ok" and b["quarters"][0]["period_end"] is None


def test_a_period_no_filing_reports_has_no_date_while_the_others_keep_theirs():
    cal = copy.deepcopy(SC.calendar("AAPL"))
    cal["quarters"] = [q for q in cal["quarters"] if q["end"] != "2026-03-28"]
    b = milo_data.cash_flow(lambda t: SC.statements("AAPL"), USD, "AAPL", calendar=lambda t: cal)
    ends = {q["period"]: q["period_end"] for q in b["quarters"]}
    assert ends["Q2 FY26"] is None and ends["Q3 FY26"] == "2026-06-27" and ends["Q1 FY26"] == "2025-12-27"


def test_the_fields_note_and_the_prompt_tell_milo_to_write_the_filing_date():
    assert "never a calendar month end" in milo_data.CASH_FIELDS
    from app import ai
    assert "`period_end` is the last day of that period as the company's own SEC filing gives it" in ai.SYSTEM_PROMPT


def test_source_period_unit():
    cal = SC.calendar("COST")
    assert milo_data.source_period(cal, "2026-05-31", "quarter") == ("2026-05-10", "Q3 FY26")
    assert milo_data.source_period(cal, "2026-08-31", "annual") == ("2026-08-30", "FY26")
    assert milo_data.source_period(cal, "2024-01-31", "quarter") == (None, None)
    assert milo_data.source_period(None, "2026-05-31", "quarter") == (None, None)
    assert milo_data.source_period({"available": False}, "2026-05-31", "quarter") == (None, None)


def test_a_month_end_reaches_a_filed_quarter_that_ends_three_weeks_before_it_and_a_mid_month_date_does_not():
    cal = SC.calendar("COST")
    assert PER.describe(cal, "2026-05-31", "quarter")["end"] == "2026-05-10"
    assert PER.describe(cal, "2026-05-31", "quarter")["provider_end"] == "2026-05-31"
    assert PER.describe(cal, "2026-05-25", "quarter")["dated_by"] != "filing"


# ------------------------------------------------------------------------------ the earnings and long-term tools
def test_earnings_growth_rows_carry_the_filings_dates():
    cal = SC.calendar("AAPL")
    q, y = SC.yahoo_quarters("AAPL"), SC.yahoo_years("AAPL")
    out = {"growth": {"quarterly": [{"period": p, "period_info": {"end": "x"}, "revenue": 1} for p in q],
                      "annual": [{"period": p, "revenue": 1} for p in y]}}
    got = milo_data.source_dated_earnings(out, cal)["growth"]
    assert [r["period"] for r in got["quarterly"]] == SC.SOURCE_QUARTERS["AAPL"]
    assert [r["period"] for r in got["annual"]] == SC.SOURCE_YEARS["AAPL"]
    assert got["quarterly"][0]["fiscal"] == "Q4 FY26" and "period_info" not in got["quarterly"][0]
    none = milo_data.source_dated_earnings({"growth": {"quarterly": [{"period": "2026-09-30"}]}}, None)
    assert none["growth"]["quarterly"][0]["period"] is None and "period_end_note" in none["growth"]["quarterly"][0]


def test_the_long_term_revenue_rows_carry_the_filings_dates_and_names():
    cal = SC.calendar("COST")
    rm = {"years": [{"period": p, "label": p[:4], "revenue": 1.0} for p in SC.yahoo_years("COST")[::-1]],
          "quarters": [{"period": p, "revenue": 1.0} for p in SC.yahoo_quarters("COST")[::-1]]}
    out = milo_data.source_dated_fundamentals({"holding": {"revenue_multiple": rm}}, cal)
    got = out["holding"]["revenue_multiple"]
    assert [r["period"] for r in got["years"]] == SC.SOURCE_YEARS["COST"][::-1]
    assert [r["label"] for r in got["years"]] == ["FY25", "FY26"]
    assert [r["period"] for r in got["quarters"]] == SC.SOURCE_QUARTERS["COST"][::-1]


# --------------------------------------------------------------------------------------- the page's context to Milo
def test_the_page_context_carries_the_filings_dates_not_the_feeds(tmp_path):
    from tests.test_frontend_v2_stage0 import _run, V2
    name = "COST"
    fin = fundamentals.analyse_financials(SC.statements(name))
    stmts = PER.for_statements(SC.calendar(name), fin)
    payload = {"company": {"financials": {k: fin[k] for k in ("annual_periods", "quarterly_periods", "quarterly_cash_basis")}},
               "block": {"periods": {"statements": stmts}}}
    got = _run(tmp_path, """
      const f = await import('%s');
      const p = %s;
      print(JSON.stringify(f.companyForMilo(p.company, p.block).financials));
    """ % ((V2 / "js/core/figures.js").as_posix(), json.dumps(payload)))
    assert got["quarterly_periods"] == SC.SOURCE_QUARTERS[name]
    assert got["annual_periods"] == SC.SOURCE_YEARS[name]
    assert got["quarterly_cash_basis"]["fiscal_year"] in SC.SOURCE_YEARS[name] + [None]
    assert "2026-05-31" not in json.dumps(got) and "2026-08-31" not in json.dumps(got)
    assert got["quarterly_period_labels"][0].startswith("Q4 FY26, Quarter ended Aug 30, 2026")


def test_the_page_context_without_the_registry_block_carries_no_dates(tmp_path):
    from tests.test_frontend_v2_stage0 import _run, V2
    got = _run(tmp_path, """
      const f = await import('%s');
      print(JSON.stringify(f.companyForMilo({ financials: { annual_periods: ['2026-09-30'], quarterly_periods: ['2026-09-30'] } }, null).financials));
    """ % (V2 / "js/core/figures.js").as_posix())
    assert "annual_periods" not in got and "quarterly_periods" not in got


# ------------------------------------------------------------------- the whole answer, through the route and the stream
def _context_block(name):
    case = {"id": "F04-D", "question": QUESTION, "context": C.page("financials", "AAPL"), "history": [], "web": False,
            "world": {"financials": lambda t: SC.statements(name),
                      "sec_filings": lambda t: (SC.filings(name), SC.filings(name).cik, None)},
            "user": None, "mode": None}
    out = H.assemble(case)
    assert out["status"] == 200
    return out["context"]["cash_flow"]


@pytest.mark.parametrize("name", SC.COMPANIES)
def test_the_block_the_route_puts_in_context_dates_each_quarter_as_view_data_does(name):
    block = _context_block(name)
    assert [q["period_end"] for q in block["quarters"]] == view_data_ends(name)


@pytest.mark.parametrize("name", SC.COMPANIES)
def test_a_whole_answer_states_each_of_the_five_period_ends_view_data_shows(monkeypatch, name):
    """The retest's own check, end to end: the question, the block the route builds, the model's table, the answer the
    reader keeps. Before the change the block carried the feed's month ends and the table said Sep 30, 2026."""
    block = _context_block(name)
    table = _table(block)
    sent = F.install(monkeypatch, [F.text_round(table)])
    events = F.run(QUESTION, context={"cash_flow": block})
    amend = [d for k, d in events if k == "amend"]
    text = amend[-1]["text"] if amend else table
    want = [_words(e) for e in view_data_ends(name)]
    rows = [ln for ln in text.splitlines() if ln.startswith("| ") and "Period end" not in ln and "---" not in ln]
    assert len(rows) == 5
    for row, w in zip(rows, want):
        assert w in row, (row, w)
    assert sent


@pytest.mark.parametrize("name", SC.OFF_MONTH_END)
def test_an_answer_that_writes_the_feeds_month_ends_is_put_right_before_it_is_stored(monkeypatch, name):
    block = _context_block(name)
    wrong = _table(block)
    for q, feed in zip(block["quarters"], SC.yahoo_quarters(name)):
        wrong = wrong.replace(_words(q["period_end"]), _words(feed))
    assert wrong != _table(block)
    F.install(monkeypatch, [F.text_round(wrong)])
    events = F.run(QUESTION, context={"cash_flow": block})
    amend = [d for k, d in events if k == "amend"]
    assert amend and "period_date" in amend[-1]["rules"] and "SEC filing gives" in amend[-1]["note"]
    assert amend[-1]["text"] == _table(block)
    assert amend[-1]["removed"] == 0


def test_an_answer_with_right_dates_or_a_calendar_year_company_needs_no_amend(monkeypatch):
    for name in ("AAPL", "JPM"):
        block = _context_block(name)
        F.install(monkeypatch, [F.text_round(_table(block))])
        events = F.run(QUESTION, context={"cash_flow": block})
        assert not any(k == "amend" and "period_date" in d.get("rules", []) for k, d in events)


# ---------------------------------------------------------------------------------------------------- the guard unit
def _ctx(name="AAPL"):
    return json.dumps({"cash_flow": _block(name)})


@pytest.mark.parametrize("written,fixed", [
    ("ended Sep 30, 2026", "ended Sep 26, 2026"), ("ended September 30, 2026", "ended September 26, 2026"),
    ("ended 2026-09-30", "ended 2026-09-26"), ("ended 30 Sep 2026", "ended 26 Sep 2026"),
    ("ended Sep. 30, 2026", "ended Sep. 26, 2026"), ("ended Dec 31, 2025", "ended Dec 27, 2025"),
    ("ended Sep 26, 2026", "ended Sep 26, 2026"),
    ("the year ended Sep 30, 2024", "the year ended Sep 30, 2024"),     # a month end no block row explains: left alone
])
def test_the_guard_puts_a_month_end_right_in_the_style_it_was_written(written, fixed):
    assert P.correct_period_dates(written, _ctx(), [])[0] == fixed


def test_the_guard_does_nothing_without_a_block_or_where_the_month_end_is_the_filing_date():
    assert P.correct_period_dates("ended Sep 30, 2026", json.dumps({"x": 1}), []) == ("ended Sep 30, 2026", 0)
    assert P.correct_period_dates("ended Sep 30, 2026", _ctx("JPM"), []) == ("ended Sep 30, 2026", 0)
    assert P.correct_period_dates("ended Sep 30, 2026", _ctx("NKE"), []) == ("ended Sep 30, 2026", 0)


def test_the_guard_reads_the_block_from_a_tool_result_too():
    body = json.dumps(_block("ADBE"))
    assert P.correct_period_dates("Q3 ended Aug 31, 2026", "{}", [({"tool": "get_cash_flow"}, body)])[0] == "Q3 ended Aug 28, 2026"
