"""Audit round 2026-11-27 (F03, F01) in a real browser: AAPL Financials, Overview and Home with fixed statements.

The statements are invented (tests/fixtures/audit_financials.py), served at the page's own /api/ticker boundary."""
from __future__ import annotations

import json
import re

from tests.e2e.conftest import make_account
from tests.e2e.test_pass1_journeys import DESKTOP, open_page
from tests.fixtures import audit_financials as fx

PERIOD_KEY = "optic.v2.financials.period.v1"


def serve(page, payload):
    def ticker(route):
        if "/api/ticker/AAPL" not in route.request.url:
            return route.fallback()
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))
    page.route(re.compile(r".*/api/ticker/[A-Za-z0-9.^=-]+(\?.*)?$"), ticker)


def _financials(chrome, server, stub, payload, store=None):
    stub.reset("ok")
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=DESKTOP, cookies=jar, store=store or {})
    serve(page, payload)
    return ctx, page


def _quarters(chrome, server, stub, kind):
    ctx, page = _financials(chrome, server, stub, fx.ticker_payload_with(kind), {PERIOD_KEY: "quarter"})
    page.goto(server["base"] + "/#/AAPL/financials", wait_until="domcontentloaded")
    page.wait_for_selector("#fin-statements .fv-grid", timeout=30000)
    return ctx, page


def _view_data(page):
    page.locator("#fin-statements details.fv-data summary").click()
    return page.locator("#fin-statements details.fv-data table").inner_text()


def test_discrete_quarters_are_labelled_and_listed_with_their_periods(chrome, server, stub):
    ctx, page = _quarters(chrome, server, stub, "discrete")
    try:
        page.wait_for_selector("#main .chart-slot[data-chart='qcash'] svg")
        main = page.locator("#main").inner_text()
        assert "carry no quarterly cash flow" not in main
        assert "Quarters are in Cash flow by quarter, below." in main
        fig = page.locator("#main figure[data-v2-metric]", has=page.locator("h3", has_text=re.compile(r"^Cash flow by quarter$"))).inner_text()
        assert "Each bar is one fiscal quarter alone, three months, not the year to date." in fig
        assert "which is shown as cash out." in fig and "add up to the fiscal-year total." in fig
        table = _view_data(page)
        for row in ("Operating cash flow", "Capital expenditure", "Free cash flow"):
            assert row in table
        assert "Sep 30, 2025" in table and "$36" in table, table
        assert not page.errors
    finally:
        ctx.close()


def test_year_to_date_quarters_show_the_converted_values_and_say_so(chrome, server, stub):
    ctx, page = _quarters(chrome, server, stub, "year_to_date")
    try:
        page.wait_for_selector("#main .chart-slot[data-chart='qcash'] svg")
        fig = page.locator("#main figure[data-v2-metric]", has=page.locator("h3", has_text=re.compile(r"^Cash flow by quarter$"))).inner_text()
        assert "The statements give these year to date; each quarter here is that figure less the quarter before it in the same fiscal year." in fig
        table = _view_data(page)
        ocf = [l for l in table.split("\n") if l.startswith("Operating cash flow")][0]
        assert ocf.split("\t")[1:5] == ["$36", "$28", "$24", "$32"], ocf
        assert "Unavailable" in table, "the quarter with no predecessor on hand"
        assert not page.errors
    finally:
        ctx.close()


def test_without_quarterly_cash_flow_the_true_sentence_shows_and_no_quarterly_chart(chrome, server, stub):
    ctx, page = _quarters(chrome, server, stub, "none")
    try:
        main = page.locator("#main").inner_text()
        assert "The statements Optic reads carry no quarterly cash flow for AAPL." in main
        assert page.locator("#main .chart-slot[data-chart='qcash']").count() == 0
        assert not page.errors
    finally:
        ctx.close()


# ------------------------------------------------------------------------------------------------ F01: insiders
NEVER = ("Neutral", "Even", "No net")


def _three_surfaces(chrome, server, stub, kind):
    """Overview, Financials and the Home Ownership panel for AAPL in one browser, from one ownership block."""
    stub.reset("ok")
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=DESKTOP, cookies=jar)
    serve(page, fx.ticker_payload_insiders(kind))
    out = {}
    page.goto(server["base"] + "/#/AAPL", wait_until="domcontentloaded")
    page.wait_for_selector("#oc-own ~ .ov-fig-c", state="attached", timeout=30000)
    out["overview"] = page.locator("section.ov-card", has=page.locator("#oc-own")).inner_text()
    page.goto(server["base"] + "/#/AAPL/financials", wait_until="domcontentloaded")
    page.wait_for_selector("#fin-ownership", timeout=30000)
    out["financials"] = page.locator("#fin-ownership").inner_text()
    page.goto(server["base"] + "/#/", wait_until="domcontentloaded")
    page.wait_for_selector("[data-ws-panel]")
    page.click("[data-ws-preset='longterm']")
    page.wait_for_selector("[data-ws-panel='own']")
    page.fill("#ws-link", "AAPL")
    page.press("#ws-link", "Enter")
    page.wait_for_function("() => { const p = document.querySelector(\"[data-ws-panel='own']\"); return p && /Insiders, 6 months/.test(p.innerText) && p.innerText.includes('AAPL'); }", timeout=30000)
    out["home"] = page.locator("[data-ws-panel='own'] dl.ws-kv").first.inner_text()
    out["page"] = page
    out["ctx"] = ctx
    return out


def test_recent_sales_read_the_same_on_overview_financials_and_home(chrome, server, stub):
    got = _three_surfaces(chrome, server, stub, "recent_sales")
    try:
        win = "May 29, 2026 to Nov 27, 2026"
        assert "Insiders sold, net, from May 29, 2026 to Nov 27, 2026." in got["overview"]
        fin = got["financials"]
        assert "Net selling on the open market from " + win in fin and "2 sales" in fin and "0 (0 shares)" in fin
        assert "Window: " + win + "." in fin and "Not counted: awards, grants, gifts and option exercises." in fin
        assert "Selling" in got["home"] and "0 buys, 2 sales, " + win in got["home"]
        assert not got["page"].errors
    finally:
        got["ctx"].close()


def test_genuinely_none_shows_zeros_and_its_dates_on_all_three(chrome, server, stub):
    got = _three_surfaces(chrome, server, stub, "none")
    try:
        win = "May 29, 2026 to Nov 27, 2026"
        assert "No open-market purchases or sales by insiders from " + win in got["overview"]
        assert "No open-market purchases or sales by insiders from " + win in got["financials"]
        assert "0 (0 shares)" in got["financials"] and "Window: " + win in got["financials"]
        assert "None" in got["home"] and "0 buys, 0 sales, " + win in got["home"]
        assert not got["page"].errors
    finally:
        got["ctx"].close()


def test_unavailable_says_so_on_all_three_and_never_neutral_even_or_no_net(chrome, server, stub):
    got = _three_surfaces(chrome, server, stub, "unavailable")
    try:
        assert "unavailable right now. That is not the same as no activity." in got["overview"]
        assert "unavailable right now. That is not the same as no activity." in got["financials"] and "Unavailable" in got["financials"]
        assert "Unavailable" in got["home"]
        for name in ("overview", "financials", "home"):
            for word in NEVER:
                assert word not in got[name], (name, word, got[name])
        assert "n/a buys" not in got["home"]
        assert not got["page"].errors
    finally:
        got["ctx"].close()


# ------------------------------------------------------------------ F03 and F04: the names of the scrolling table boxes
PHONE_375 = {"width": 375, "height": 812}
NAMES = "() => [...document.querySelectorAll('.tscroll[data-scroll-stop]')].map((b) => b.getAttribute('aria-label'))"
# every heading, summary and caption on the page, as the whole trimmed text a name part may equal, and shortName of each
PARTS = """async () => {
  const shortName = (await import('/v2/js/ui/align.js')).shortName || ((x) => x);   // the whole text before shortName existed
  const t = (e) => e.textContent.replace(/\\s+/g, ' ').trim();
  const all = [...document.querySelectorAll('h2, h3, h4, h5, summary, caption')].map(t);
  return { all, short: all.map((x) => shortName(x)) };
}"""
TAIL = re.compile(r", table( \d+ of \d+)?$")


def _growth():
    q = [("2026-09-30", 114.5e9, 12.2, 27.5e9, 9.0, 47.1, 33.2), ("2026-06-30", 102.5e9, 9.5, 24.5e9, 7.0, 46.5, 32.4),
         ("2026-03-31", 99.0e9, 8.0, 23.0e9, 6.1, 46.1, 31.8), ("2025-12-31", 124.3e9, 11.0, 36.3e9, 10.3, 47.0, 33.9)]
    row = lambda r: {"period": r[0], "revenue": r[1], "revenue_yoy_pct": r[2], "net_income": r[3], "net_income_yoy_pct": r[4],
                     "gross_margin_pct": r[5], "operating_margin_pct": r[6]}
    return {"basis": "GAAP", "quarterly": [row(r) for r in q],
            "annual": [row(r) for r in (("2025-09-27", 416e9, 6.0, 112e9, 4.0, 46.9, 31.5), ("2024-09-28", 391e9, 2.0, 94e9, -3.0, 46.2, 31.5))],
            "forward": [{"period": "+1q", "label": "Next quarter", "eps_avg": 1.9, "eps_growth_pct": 5.0, "revenue_avg": 120e9,
                         "revenue_label": "$120.0B", "revenue_growth_pct": 4.8, "eps_analysts": 30}]}


def _segments():
    ends = ["2021-09-25", "2022-09-24", "2023-09-30", "2024-09-28", "2025-09-27", "2026-09-26"]
    rows = lambda *ms: [{"member": m, "values": [10e9 * (i + 2) + 1e9 * j for j in range(6)]} for i, m in enumerate(ms)]
    mk = lambda axis, label, metric, mlabel, *ms: {
        "axis": axis, "axis_label": label, "metric": metric, "metric_label": mlabel, "annual_only": True,
        "annual": {"ends": ends, "rows": rows(*ms)}, "reported": {"year": [{"value": 1e11, "form": "10-K"}] * 6}}
    return {"available": True, "ticker": "AAPL", "quarters": [], "basis": "GAAP", "filings_read": 4, "filings_listed": 4, "filings_unread": 0,
            "tables": [], "annual_only_tables": [
                mk("segment", "By business segment", "revenue", "Revenue", "Americas", "Europe", "Greater China", "Japan"),
                mk("segment", "By business segment", "operating_income", "Operating income", "Americas", "Europe", "Greater China", "Japan"),
                mk("geography", "By geography", "revenue", "Revenue", "United States", "China", "Other countries", "Europe"),
                mk("product", "By product", "revenue", "Revenue", "iPhone", "Services", "Mac", "iPad")]}


def _names(chrome, server, stub, where, folds, viewport=PHONE_375):
    """The aria-label of every focusable table box on a page, with its folds opened; also the page's own headings."""
    from tests.e2e.test_pass2_milo_view import statements_payload
    from tests.e2e.visual_fixtures import _json, earnings_payload, route_company
    stub.reset("ok")
    _, jar = make_account(server)
    ctx, page = open_page(chrome, server, level="advanced", viewport=viewport, cookies=jar, store={PERIOD_KEY: "quarter"})
    route_company(page)
    serve(page, statements_payload())
    page.route(re.compile(r".*/api/earnings/AAPL(\?.*)?$"), lambda r: _json(r, dict(earnings_payload(), growth=_growth())))
    page.route(re.compile(r".*/api/segments/AAPL(\?.*)?$"), lambda r: _json(r, _segments()))
    page.goto(server["base"] + "/#/AAPL/" + where, wait_until="domcontentloaded")
    page.wait_for_selector(folds[0], timeout=30000)
    for sel in folds:
        for i in range(page.locator(sel).count()):
            page.locator(sel).nth(i).evaluate("(d) => { d.open = true; }")
    page.wait_for_timeout(600)
    return ctx, page


def _shape(page):
    got, parts = page.evaluate(NAMES), page.evaluate(PARTS)
    assert got, "no focusable table box was found"
    for n in got:
        assert TAIL.search(n), n
        assert n.count("(") == n.count(")") and len(n) <= 100, n
        for part in TAIL.sub("", n).split(": "):
            assert part in parts["all"] or part in parts["short"], (part, n)
    return got


def test_earnings_table_boxes_are_named_by_whole_headings(chrome, server, stub):
    ctx, page = _names(chrome, server, stub, "earnings", ["#ern-history details.fv-data", "section:has(#gr-h) details.fv-data"])
    try:
        got = _shape(page)
        assert "Earlier reports: View data, table" in got, got
        assert not [n for n in got if n.startswith("What the price did after")], got
        grew = [n for n in got if n.startswith("The business behind the reports: ")]
        assert [n for n in grew] == ["The business behind the reports: Quarters, table", "The business behind the reports: Fiscal years, table",
                                     "The business behind the reports: What analysts expect, table"], got
        assert not page.errors
    finally:
        ctx.close()


def test_financials_segment_boxes_are_told_apart_by_their_own_headings(chrome, server, stub):
    ctx, page = _names(chrome, server, stub, "financials", ["#fin-statements details.fv-data", "#fin-segments details.fv-data"])
    try:
        got = _shape(page)
        seg = page.evaluate("""() => [...document.querySelectorAll('#fin-segments details .tscroll[data-scroll-stop]')].map((b) => ({
          name: b.getAttribute('aria-label'),
          head: [...b.parentElement.querySelectorAll('h3')].filter((h) => h.compareDocumentPosition(b) & 4).pop().textContent.trim() }))""")
        assert len(seg) == 4, seg
        assert len({s["name"] for s in seg}) == 4, seg
        for s in seg:
            assert not re.search(r"\d+ of \d+$", s["name"]), s
            assert s["head"] in s["name"], s
            assert s["name"].startswith("Segments and geography: "), s
        assert [n for n in got if n.startswith("Financials") or "View data" in n], got
        assert not page.errors
    finally:
        ctx.close()
