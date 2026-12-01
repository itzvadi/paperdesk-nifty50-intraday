import pytest

from paperdesk import research
from paperdesk.costs import leg_cost


def b(hhmm, o, h, low, c, v=1000):
    return {"ts": f"2026-11-02T{hhmm}:00+05:30", "open": o, "high": h, "low": low, "close": c, "volume": v}


PLAN = {"side": "BUY", "or_high": 100.0, "or_low": 99.0, "stop": 99.0, "target": 102.0}


def test_five_minute_bars_make_fifteen_minute_bars_with_volume():
    out = research.fifteen([b("09:15", 1, 3, 1, 2, 5), b("09:20", 2, 4, 2, 3, 5), b("09:30", 3, 3, 2, 2, 7)])
    assert [(x["ts"][11:16], x["high"], x["close"], x["volume"]) for x in out] == [("09:15", 4, 3, 10), ("09:30", 3, 2, 7)]


def test_entry_on_the_break_then_target_after_costs_and_slippage():
    t = research.simulate(PLAN, [b("09:30", 99.5, 100.5, 99.4, 100.4), b("09:35", 100.4, 102.5, 100.3, 102.4)], slip=0.001)
    entry, out, qty = 100.0 * 1.001, 102.0 * 0.999, t["qty"]
    net = (out - entry) * qty - leg_cost("EQ", "BUY", qty, entry) - leg_cost("EQ", "SELL", qty, out)
    assert t["why"] == "target" and t["r"] == pytest.approx(net / (qty * 1.0), abs=0.001)


def test_stop_wins_when_one_bar_touches_both_and_no_entry_after_1130():
    both = research.simulate(PLAN, [b("09:30", 99.5, 100.5, 99.4, 100.4), b("09:35", 100.4, 103, 98, 100)], slip=0)
    assert both["why"] == "stop" and both["r"] < -1
    assert research.simulate(PLAN, [b("11:30", 99.5, 101, 99.4, 100.9)], slip=0) is None


def test_square_off_at_1515_and_short_side():
    plan = {"side": "SELL", "or_high": 101.0, "or_low": 100.0, "stop": 101.0, "target": 98.0}
    t = research.simulate(plan, [b("10:00", 100.2, 100.3, 99.5, 99.6), b("15:15", 99.0, 99.1, 98.9, 99.0)], slip=0)
    assert t["why"] == "square_off" and t["r"] > 0
