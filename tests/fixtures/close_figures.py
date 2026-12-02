"""Round three close (2026-12-02): the statements Yahoo Finance returned for JPMorgan on the live copy, and companies
shaped like it, for the free cash flow rule and the quarter that was missing from View data.

JPMorgan's dates and its operating cash flow are the feed's own, read on 2026-12-02: quarterly income statement
columns Sep 30, 2026 / Jun 30, 2026 / Mar 31, 2026 / Dec 31, 2025 / Sep 30, 2025 / Mar 31, 2025 (no Jun 30, 2025, and
the last column with no revenue), a quarterly cash flow statement of five columns with operating cash flow and a free
cash flow row EQUAL to it and no capital expenditure row at all. The other banks (BAC, GS) are the same shape with
invented figures; BRK-B is an insurer with a full set of lines (invented); AAPL is the control (source_calendars).
"""
from __future__ import annotations

B = 1e9
JPM_INCOME_PERIODS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-03-31"]
JPM_REVENUE = [50172 * 1e6, 52852 * 1e6, 49833 * 1e6, 45796 * 1e6, 46430 * 1e6, None]
JPM_CASH_PERIODS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]
JPM_OCF = [33161e6, -25283e6, -211761e6, 119724e6, -45214e6]


def _stmt(periods, rows):
    return {"periods": list(periods), "rows": {k: list(v) for k, v in rows.items()}}


def bank(scale: float = 1.0, with_capex: bool = False):
    """A bank's statements as the feed gives them: no capital expenditure row, free cash flow equal to operating cash flow."""
    ocf = [v * scale for v in JPM_OCF]
    cash = {"Operating Cash Flow": ocf, "Free Cash Flow": list(ocf)}
    if with_capex:
        capex = [-2.0 * B * (1 + i) for i in range(5)]
        cash["Capital Expenditure"] = capex
        cash["Free Cash Flow"] = [o + c for o, c in zip(ocf, capex)]
    annual = {"Operating Cash Flow": [sum(ocf[:4]), 90 * B], "Free Cash Flow": [sum(ocf[:4]), 90 * B]}
    if with_capex:
        annual["Capital Expenditure"] = [-10 * B, -9 * B]
        annual["Free Cash Flow"] = [sum(ocf[:4]) - 10 * B, 81 * B]
    return {
        "income_annual": _stmt(["2025-12-31", "2024-12-31"], {"Total Revenue": [180 * B, 170 * B], "Net Income": [58 * B, 50 * B]}),
        "income_quarterly": _stmt(JPM_INCOME_PERIODS, {"Total Revenue": [None if v is None else v * scale for v in JPM_REVENUE],
                                                       "Net Income": [14.9 * B, 20.8 * B, 16.1 * B, 12.7 * B, 14.0 * B, None]}),
        "balance_annual": _stmt(["2025-12-31", "2024-12-31"], {"Cash And Cash Equivalents": [343.3 * B, 300 * B], "Total Debt": [500 * B, 480 * B]}),
        "cashflow_annual": _stmt(["2025-12-31", "2024-12-31"], annual),
        "cashflow_quarterly": _stmt(JPM_CASH_PERIODS, cash),
    }


def insurer():
    """An insurer that reports capital expenditure: every input present, free cash flow reconciles."""
    return bank(scale=0.1, with_capex=True)
