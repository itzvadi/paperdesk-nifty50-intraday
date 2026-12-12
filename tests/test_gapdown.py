import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "research"))
import run_gapdown as g  # noqa: E402


def bar(hhmm, o, low=None):
    return {"ts": f"2025-01-02T{hhmm}:00+05:30", "open": o, "high": o, "low": low or o, "close": o}


DAY = [bar("09:15", 98), bar("09:30", 99), bar("10:00", 99, low=97), bar("15:15", 101)]


def test_signal_needs_a_one_percent_gap_and_rejects_bad_data():
    assert g.gap_down(99.0, 99.0, 100.0) == pytest.approx(-0.01)
    assert g.gap_down(99.5, 99.5, 100.0) is None          # too small
    assert g.gap_down(80.0, 80.0, 100.0) is None          # beyond -15%: corporate action
    assert g.gap_down(98.0, 101.0, 100.0) is None         # daily and 15-minute opens disagree


def test_entry_at_0930_exit_at_1515_with_and_without_stop():
    assert g.prices(DAY, "09:30", None) == (99, 101)
    assert g.prices(DAY, "09:15", None) == (98, 101)
    assert g.prices(DAY, "09:30", 0.01) == (99, pytest.approx(99 * 0.99))
    assert g.prices(DAY[:2], "09:30", None) is None       # no 15:15 candle


def test_net_return_is_after_charges_and_slippage_on_both_sides():
    flat = g.net_return(100.0, 100.0, 0.0005)
    assert -0.0025 < flat < -0.0010
    assert g.net_return(100.0, 101.0, 0.0005) == pytest.approx(0.01 + flat, abs=0.0002)


def test_the_three_largest_gaps_are_kept_each_day():
    rows = [{"day": "d1", "gap": -x / 100} for x in (1, 4, 2, 3)] + [{"day": "d2", "gap": -0.01}]
    assert [(r["day"], r["gap"]) for r in g.top(rows, 3)] == [("d1", -0.04), ("d1", -0.03), ("d1", -0.02), ("d2", -0.01)]


def test_t_is_computed_on_daily_means_and_the_gate_needs_every_line():
    rows = [{"day": "2025-01-01", "ret": 0.01}] * 50 + [{"day": "2025-01-02", "ret": 0.01}]
    s = g.summarise(rows)
    assert s["trades"] == 51 and s["days"] == 2 and s["avg_pct"] == pytest.approx(1.0)
    good = {"trades": 600, "avg_pct": 0.2, "t": 2.5, "by_year": {"2025": 0.1}, "holdout_avg_pct": 0.1}
    stress = {"avg_pct": 0.05}
    assert g.gate(good, stress)["pass"]
    assert not g.gate({**good, "by_year": {"2025": -0.1}}, stress)["pass"]
    assert not g.gate({**good, "trades": 400}, stress)["pass"]
    assert not g.gate(good, {"avg_pct": -0.01})["pass"]
