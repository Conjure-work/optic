"""Six companies' fiscal calendars as their 10-Ks and 10-Qs file them, and the statements as Yahoo Finance dates them
(customer retest 2026-11-30, F04: Milo wrote the feed's calendar month ends where View data shows the filings' dates).

Nothing here is fetched. The dates are each company's own fiscal calendar as its filings give it (Apple, Costco and
Adobe end their years on a Saturday, a Sunday and a Friday, so their quarters do not end on a month end; Nike,
Walmart and Microsoft end theirs on a month end but not on a calendar quarter end; JPMorgan is the calendar year,
the control). Every money figure is invented for a test and labelled as such by its round values; only the dates and
names matter. Yahoo's dating is what the feed does: the last day of the month the period ends in.

`FILER[name]` gives `(filing rows, yahoo quarters, yahoo years, source quarters, source years, names)`; newest first
for every list. `calendar(name)` is `app.figures.periods.calendar` over the filings; `statements(name)` is the
provider's shape (what `app/providers/yf.py financials` hands `analyse_financials`).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List

from app.figures import periods as P
from app.valuation import inputs as vi

REV = "RevenueFromContractWithCustomerExcludingAssessedTax"
B = 1e9


def _row(start, end, accn, form, fy, fp, filed, val=80 * B):
    return {"val": val, "start": start, "end": end, "accn": accn, "form": form, "fy": fy, "fp": fp, "filed": filed}


def _month_end(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    nxt = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).isoformat()


# name: (year 10-Ks (fy, start, end), quarter 10-Qs (fy, fp, start, end), cik)
_FILINGS = {
    "AAPL": ([(2025, "2024-09-29", "2025-09-27"), (2026, "2025-09-28", "2026-09-26")],
             [(2026, "Q1", "2025-09-28", "2025-12-27"), (2026, "Q2", "2025-12-28", "2026-03-28"),
              (2026, "Q3", "2026-03-29", "2026-06-27")], "0000320193"),
    "COST": ([(2025, "2024-09-02", "2025-08-31"), (2026, "2025-09-01", "2026-08-30")],
             [(2026, "Q1", "2025-09-01", "2025-11-23"), (2026, "Q2", "2025-11-24", "2026-02-15"),
              (2026, "Q3", "2026-02-16", "2026-05-10")], "0000909832"),
    "ADBE": ([(2024, "2023-12-02", "2024-11-29"), (2025, "2024-11-30", "2025-11-28")],
             [(2025, "Q1", "2024-11-30", "2025-02-28"), (2025, "Q2", "2025-03-01", "2025-05-30"),
              (2025, "Q3", "2025-05-31", "2025-08-29"), (2026, "Q1", "2025-11-29", "2026-02-27"),
              (2026, "Q2", "2026-02-28", "2026-05-29"), (2026, "Q3", "2026-05-30", "2026-08-28")], "0000796343"),
    "NKE": ([(2025, "2024-06-01", "2025-05-31"), (2026, "2025-06-01", "2026-05-31")],
            [(2026, "Q1", "2025-06-01", "2025-08-31"), (2026, "Q2", "2025-09-01", "2025-11-30"),
             (2026, "Q3", "2025-12-01", "2026-02-28"), (2027, "Q1", "2026-06-01", "2026-08-31")], "0000320187"),
    "WMT": ([(2025, "2024-02-01", "2025-01-31"), (2026, "2025-02-01", "2026-01-31")],
            [(2026, "Q3", "2025-08-01", "2025-10-31"), (2027, "Q1", "2026-02-01", "2026-04-30"),
             (2027, "Q2", "2026-05-01", "2026-07-31"), (2027, "Q3", "2026-08-01", "2026-10-31")], "0000104169"),
    "JPM": ([(2024, "2024-01-01", "2024-12-31"), (2025, "2025-01-01", "2025-12-31")],
            [(2026, "Q1", "2026-01-01", "2026-03-31"), (2026, "Q2", "2026-04-01", "2026-06-30"),
             (2026, "Q3", "2026-07-01", "2026-09-30"), (2025, "Q3", "2025-07-01", "2025-09-30")], "0000019617"),
}
# the five latest fiscal quarters and the two latest fiscal years, as the company's filings end them (newest first)
SOURCE_QUARTERS = {
    "AAPL": ["2026-09-26", "2026-06-27", "2026-03-28", "2025-12-27", "2025-09-27"],
    "COST": ["2026-08-30", "2026-05-10", "2026-02-15", "2025-11-23", "2025-08-31"],
    "ADBE": ["2026-08-28", "2026-05-29", "2026-02-27", "2025-11-28", "2025-08-29"],
    "NKE": ["2026-08-31", "2026-05-31", "2026-02-28", "2025-11-30", "2025-08-31"],
    "WMT": ["2026-10-31", "2026-07-31", "2026-04-30", "2026-01-31", "2025-10-31"],
    "JPM": ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"],
}
SOURCE_YEARS = {
    "AAPL": ["2026-09-26", "2025-09-27"], "COST": ["2026-08-30", "2025-08-31"], "ADBE": ["2025-11-28", "2024-11-29"],
    "NKE": ["2026-05-31", "2025-05-31"], "WMT": ["2026-01-31", "2025-01-31"], "JPM": ["2025-12-31", "2024-12-31"],
}
# the company's own names for the same quarters, newest first
NAMES = {
    "AAPL": ["Q4 FY26", "Q3 FY26", "Q2 FY26", "Q1 FY26", "Q4 FY25"],
    "COST": ["Q4 FY26", "Q3 FY26", "Q2 FY26", "Q1 FY26", "Q4 FY25"],
    "ADBE": ["Q3 FY26", "Q2 FY26", "Q1 FY26", "Q4 FY25", "Q3 FY25"],
    "NKE": ["Q1 FY27", "Q4 FY26", "Q3 FY26", "Q2 FY26", "Q1 FY26"],
    "WMT": ["Q3 FY27", "Q2 FY27", "Q1 FY27", "Q4 FY26", "Q3 FY26"],
    "JPM": ["Q3 2026", "Q2 2026", "Q1 2026", "Q4 2025", "Q3 2025"],
}
COMPANIES = tuple(_FILINGS)
# the ones whose quarters do not end on a month end (the feed's dates differ from the filings')
OFF_MONTH_END = ("AAPL", "COST", "ADBE")


def filings(name: str) -> "vi.Filings":
    years, quarters, cik = _FILINGS[name]
    rows: List[Dict[str, Any]] = []
    for i, (fy, start, end) in enumerate(years):
        rows.append(_row(start, end, "{}-K-{}".format(cik, fy), "10-K", fy, "FY", (dt.date.fromisoformat(end) + dt.timedelta(days=35)).isoformat()))
    for (fy, fp, start, end) in quarters:
        rows.append(_row(start, end, "{}-Q-{}{}".format(cik, fy, fp), "10-Q", fy, fp, (dt.date.fromisoformat(end) + dt.timedelta(days=30)).isoformat()))
    facts = {"us-gaap": {REV: {"units": {"USD": rows}}}}
    return vi.Filings({"entityName": name, "facts": facts}, cik, "2026-12-01T12:00:00+00:00")


def calendar(name: str) -> Dict[str, Any]:
    return P.calendar(filings(name))


def yahoo_quarters(name: str) -> List[str]:
    return [_month_end(d) for d in SOURCE_QUARTERS[name]]


def yahoo_years(name: str) -> List[str]:
    return [_month_end(d) for d in SOURCE_YEARS[name]]


def _stmt(periods, rows):
    return {"periods": list(periods), "rows": {k: list(v) for k, v in rows.items()}}


def statements(name: str) -> Dict[str, Any]:
    """The provider's statements, dated as Yahoo dates them (month ends). Figures invented; the four quarters of the
    latest year add to its annual line so the basis reads as checked where four of them are on hand."""
    q, y = yahoo_quarters(name), yahoo_years(name)
    n = len(q)
    base = 20 + COMPANIES.index(name)
    ocf = [(base + 1.1 * (n - i)) * B for i in range(n)]
    capex = [-(2.0 + 0.3 * i) * B for i in range(n)]
    fcf = [o + c for o, c in zip(ocf, capex)]
    return {
        "income_annual": _stmt(y, {"Total Revenue": [400 * B, 380 * B], "Net Income": [100 * B, 90 * B]}),
        "income_quarterly": _stmt(q, {"Total Revenue": [100 * B] * n, "Net Income": [25 * B] * n}),
        "balance_annual": _stmt(y, {"Cash And Cash Equivalents": [30 * B, 29 * B], "Total Debt": [100 * B, 105 * B]}),
        "cashflow_annual": _stmt(y, {"Operating Cash Flow": [sum(ocf[:4]), 90 * B], "Capital Expenditure": [sum(capex[:4]), -9 * B],
                                      "Free Cash Flow": [sum(fcf[:4]), 80 * B]}),
        "cashflow_quarterly": _stmt(q, {"Operating Cash Flow": ocf, "Capital Expenditure": capex, "Free Cash Flow": fcf}),
    }
