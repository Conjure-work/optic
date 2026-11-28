"""F09 capex what-if sentence follows direction; F11 no bare "Settlement ." in Financials short interest."""
import copy
from pathlib import Path

from app.valuation import service

ROOT = Path(__file__).resolve().parent.parent


def _label(start, target, monkeypatch):
    monkeypatch.setattr(service.analysis, "per_share", lambda base, d, w=None: 10.0)
    drivers = {"capex_pct": {"start": start, "target": target}, "margin": {"start": 0.2, "target": 0.2},
               "terminal": {}}
    out = service.what_ifs({}, copy.deepcopy(drivers), 0.08, 10.0)
    return next(w["label"] for w in out if w["key"] == "capex_stays")


def test_capex_rising_says_rising(monkeypatch):
    assert _label(0.019, 0.022, monkeypatch) == "Capex stays at last year's 1.9% of revenue instead of rising to 2.2%"


def test_capex_falling_says_easing(monkeypatch):
    assert _label(0.05, 0.03, monkeypatch) == "Capex stays at last year's 5.0% of revenue instead of easing to 3.0%"


def test_financials_settlement_only_with_a_date():
    js = (ROOT / "static/v2/js/pages/financials.js").read_text()
    assert "Settlement ${fullDate(si.settlement_date)}. ${clean" not in js
    assert "${fullDate(si.settlement_date) ? `Settlement ${fullDate(si.settlement_date)}. ` : ''}" in js


def _growth_text(monkeypatch, y1, long_run):
    from app.valuation import analysis
    monkeypatch.setattr(analysis, "per_share", lambda base, d, w=None: 10.0)
    monkeypatch.setattr(analysis.engine, "solve", lambda f, price, lo, hi: None if hi > 0.85 and lo < -0.1 and hi < 0.95 else 0.0)
    monkeypatch.setattr(analysis.engine, "run_dcf", lambda b, d, r: {"rows": [{"revenue": 110.0}, {"revenue": 121.0}]})
    drivers = {"growth": {"y1": y1, "y2": None}, "terminal": {"growth": long_run}, "margin": {"target": 0.2}}
    out = analysis.reverse_dcf({"price": 10.0, "revenue": 100.0}, drivers, 0.08)
    return next(s["text"] for s in out["solves"] if s["key"] == "growth")


def test_implied_growth_above_long_run_fades(monkeypatch):
    assert "first-year growth of 8.0% (fading to the long-run rate as in the base case)" in _growth_text(monkeypatch, 0.08, 0.03)


def test_implied_growth_below_or_negative_rises(monkeypatch):
    assert "(rising to the long-run rate as in the base case)" in _growth_text(monkeypatch, 0.01, 0.03)
    assert "first-year growth of -5.0% (rising to" in _growth_text(monkeypatch, -0.05, 0.03)


def test_implied_growth_equal_is_held(monkeypatch):
    assert "(held at the long-run rate as in the base case)" in _growth_text(monkeypatch, 0.03, 0.03)
