"""Audit final run (2026-11-27), fixes 3 and 4: the names of the scrolling table boxes.

Measured on the live pages at 375 px: the Earnings growth fold's box was named with a sentence cut mid-clause
(`... to $114.5B in Q4 FY26 (t, table 1 of 2`), and the four boxes in Financials' segments fold were all named
"Revenue, by geography: View data" and told apart only by number. The names are now whole words, a neighbouring
figure's heading no longer names a box outside it, and the heading over a table inside a fold names that table.
"""
from tests.test_frontend_v2_stage0 import V2
from tests.test_v2_p3 import _run

ALIGN = V2 / "js" / "ui" / "align.js"

LIVE = "Revenue of $102.5B in Q4 FY25 grew to $114.5B in Q4 FY26 (the latest quarter). Net income was $27.5B."
LONG_REVISIONS = "Estimate revisions by period: the current estimate, its change over 30 and 90 days, and how many analysts raised or cut it"
NOCLAUSE = "Revenue grew twelve percent from the same quarter a year before to a new record for the company"
H50 = "Operating income by business segment and region"
H50B = "Revenue by business segment and product family!!"


def test_a_name_is_never_cut_inside_a_word(tmp_path):
    got = _run(tmp_path, f"""
      const A = await import('{ALIGN.as_posix()}');
      print(JSON.stringify({{
        live: A.shortName({LIVE!r}), words: A.shortName({NOCLAUSE!r}), rev: A.shortName({LONG_REVISIONS!r}), per: A.shortName('Per share'),
        run: A.shortName('x'.repeat(90)),
        pair: A.joinName(['Segments and geography', 'Revenue, by geography']),
        long: A.joinName([{H50!r}, {H50B!r}]),
      }}));
    """)
    live = got["live"]
    assert len(live) <= 60 and LIVE.startswith(live) and LIVE[len(live)] in " ", live
    assert not live.endswith(("(", ",", ";", ":", ".", "-")), live
    words = got["words"]
    assert len(words) <= 60 and NOCLAUSE.startswith(words) and NOCLAUSE[len(words)] == " ", f"cut inside a word: {words!r}"
    assert got["rev"] == "Estimate revisions by period", got["rev"]
    assert got["per"] == "Per share"
    assert got["run"] == "x" * 60, "a run with no space is the one case a cut is unavoidable"
    assert got["pair"] == "Segments and geography: Revenue, by geography"
    assert got["long"] == H50B, "a pair too long for one name leaves the more specific part alone"


def test_the_name_rules_are_in_the_source():
    src = ALIGN.read_text()
    assert ".slice(0, 80)" not in src
    assert "export function shortName" in src and "export function joinName" in src
    assert "function innerHeading(det, sc)" in src
    assert "joinName(inner ? [head, inner] : [head, sum])" in src
    assert "if (h.closest('figure') && !h.closest('figure').contains(el)) return;" in src, "a neighbouring figure does not name a box outside it"
    assert "distinct(root);" in src
