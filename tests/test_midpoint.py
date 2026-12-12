import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "research"))
import run_midpoint as m  # noqa: E402


def row(side, high, low, stop):
    return {"symbol": "X", "side": side, "or_high": high, "or_low": low, "stop": stop}


def test_midpoint_buy_stop_is_half_the_range_below_the_high():
    p = m.midpoint(row("BUY", 102.0, 100.0, 99.0))
    assert p["stop"] == pytest.approx(101.0) and p["stop_pct"] == pytest.approx(1.0 / 102.0 * 100, abs=0.01)


def test_midpoint_sell_stop_is_half_the_range_above_the_low():
    p = m.midpoint(row("SELL", 102.0, 100.0, 103.0))
    assert p["stop"] == pytest.approx(101.0)


def test_band_keeps_only_stops_between_limits_and_lower_limit_can_be_dropped():
    narrow = m.midpoint(row("BUY", 100.2, 100.0, 99.0))   # half range 0.1 -> 0.1%
    wide = m.midpoint(row("BUY", 102.0, 100.0, 99.0))     # 0.98%
    assert not m.in_band(narrow, 0.3, 1.0) and m.in_band(wide, 0.3, 1.0)
    assert m.in_band(narrow, 0.0, 1.0)


def test_midpoint_plan_replays_with_one_r_target_at_the_distance():
    from paperdesk import replay
    p = m.midpoint(row("BUY", 102.0, 100.0, 99.0))
    bars = [{"ts": "2026-11-02T09:30:00+05:30", "open": 101.5, "high": 102.5, "low": 101.4, "close": 102.4, "volume": 1},
            {"ts": "2026-11-02T09:45:00+05:30", "open": 102.4, "high": 103.6, "low": 102.3, "close": 103.5, "volume": 1}]
    t = replay.simulate(p, bars, 0.0, 1.0, "11:30", 1_000_000)
    assert t["why"] == "target" and t["r"] > 0.9
