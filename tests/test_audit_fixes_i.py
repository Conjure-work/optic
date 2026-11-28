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
