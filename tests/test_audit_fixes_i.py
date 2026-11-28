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


# ---- round three: direction decided at the displayed precision, no negative zero ----
def test_capex_equal_as_printed_is_left_out(monkeypatch):
    monkeypatch.setattr(service.analysis, "per_share", lambda base, d, w=None: 10.0)
    drivers = {"capex_pct": {"start": 0.0468, "target": 0.0472}, "margin": {"start": 0.2, "target": 0.2},
               "terminal": {}}
    out = service.what_ifs({}, copy.deepcopy(drivers), 0.08, 10.0)
    assert "capex_stays" not in [w["key"] for w in out]


def test_capex_one_displayed_step_still_worded(monkeypatch):
    assert _label(0.0468, 0.0482, monkeypatch).endswith("instead of rising to 4.8%")
    assert _label(0.0482, 0.0468, monkeypatch).endswith("instead of easing to 4.7%")


def test_implied_growth_equal_as_printed_is_held(monkeypatch):
    assert "(held at the long-run rate as in the base case)" in _growth_text(monkeypatch, 0.0468, 0.0472)
    assert "(rising to" in _growth_text(monkeypatch, 0.0468, 0.0482)
    assert "(fading to" in _growth_text(monkeypatch, 0.0482, 0.0468)


def test_negative_zero_prints_as_zero(monkeypatch):
    from app.valuation import analysis
    assert analysis.pct1(-0.0004) == "0.0%" and analysis.pct1(-0.0123) == "-1.2%" and analysis.pct1(0.0004) == "0.0%"
    assert "first-year growth of 0.0% (rising" in _growth_text(monkeypatch, -0.0004, 0.03)
    assert "-0.0%" not in _growth_text(monkeypatch, -0.0004, 0.03)


def test_dcf_js_formatters_never_print_negative_zero():
    js = (ROOT / "static/v2/js/pages/dcf.js").read_text()
    assert "const unsign = " in js
    assert "Number(t) === 0 ? '+' : '−'" in js


def test_dcf_js_formatters_evaluated_under_node():
    import shutil, subprocess
    node = shutil.which("node") or "/opt/homebrew/bin/node"
    if not Path(node).exists():
        import pytest
        pytest.skip("node absent")
    script = ("const f=require('fs').readFileSync(process.argv[1],'utf8');"
              "const m=f.match(/const unsign[\\s\\S]*?export const pts[^\\n]*\\n/)[0].replace(/export /g,'');"
              "const has=(v)=>v!==null&&v!==undefined&&!Number.isNaN(v)&&v!=='';"
              "eval(m+';console.log([pct(-0.0004),signedPct(-0.0004,1),signedPct(-0.0123,1),signedPct(0.02,1),pts(-0.00001)].join(\"|\"))')")
    out = subprocess.run([node, "-e", script, str(ROOT / "static/v2/js/pages/dcf.js")], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "0.0%|+0.0%|−1.2%|+2.0%|+0.0 pts"
