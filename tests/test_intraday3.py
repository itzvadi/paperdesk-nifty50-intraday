import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "research"))
import run_intraday3 as r  # noqa: E402


def bar(hhmm, o, high=None, low=None, c=None):
    return {"ts": f"2025-01-02T{hhmm}:00+05:30", "open": o, "high": high or o, "low": low or o, "close": c or o}


def test_exit_is_the_1515_open_unless_the_stop_is_touched_first():
    day = [bar("11:15", 100), bar("12:00", 100, high=101.5, low=99.5), bar("15:15", 102)]
    assert r.prices(day, "11:15", 1) == (100, 102)
    assert r.prices(day, "11:15", -1) == (100, pytest.approx(101.0))   # short: stop 1% above
    assert r.prices(day[:2], "11:15", 1) is None


def test_a_short_earns_when_price_falls_and_pays_costs_either_way():
    assert r.net_return(100, 99, -1, 0.0005) > 0.007
    assert -0.0025 < r.net_return(100, 100, -1, 0.0005) < -0.001
    assert r.net_return(100, 101, 1, 0.0005) > 0.007


def test_signals_use_only_bars_before_the_entry():
    day = [bar("09:15", 100, c=101), bar("09:30", 101, c=102), bar("11:00", 102, c=104), bar("11:15", 500, c=900)]
    index = [bar("09:15", 200, c=200), bar("11:00", 200, c=202)]
    assert r.first_half_hour(day, 100.0) == pytest.approx(0.02)
    assert r.relative_strength(day, index) == pytest.approx(0.04 - 0.01)
    assert r.first_half_hour(day[:1], 100.0) is None


def test_the_three_strongest_signals_are_kept():
    rows = [{"day": "d", "strength": s} for s in (0.01, -0.04, 0.02, -0.03)]
    assert [x["strength"] for x in r.top(rows, 3)] == [-0.04, -0.03, 0.02]
