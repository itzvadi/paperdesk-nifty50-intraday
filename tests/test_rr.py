"""Planned reward:risk after charges and current R, as shown per trade."""
import pytest

from paperdesk import web
from paperdesk.costs import leg_cost
from tests.test_engine import spread, submit as submit_fno
from tests.test_equity import put, submit, trade


def test_equity_trade_shows_reward_to_risk_after_charges_and_current_r(desk, clock):
    put(desk, clock)
    submit(desk, trade(side="SELL", stop=1010, target=970))
    p = web.snapshot(desk)["positions"][0]
    qty, entry = p["qty"], p["entry"]
    stop_fill = 1010 * 1.0002
    win = (entry - 970) * qty - leg_cost("EQ", "SELL", qty, entry) - leg_cost("EQ", "BUY", qty, 970)
    loss = (stop_fill - entry) * qty + leg_cost("EQ", "SELL", qty, entry) + leg_cost("EQ", "BUY", qty, stop_fill)
    assert p["plan_rr"] == pytest.approx(win / loss, abs=0.01)
    assert p["now_r"] == pytest.approx(p["open_pnl"] / p["risk"], abs=0.01)
    assert (p["stop_price"], p["target_price"]) == (1010, 970)


def test_spread_levels_are_shown_as_net_premium(desk, feed):
    feed(ce1=(99.9, 100.0), ce2=(40.0, 40.05))
    submit_fno(desk, spread())
    p = web.snapshot(desk)["positions"][0]
    assert p["stop_price"] == pytest.approx(p["entry"] + p["stop"])
    assert p["target_price"] == pytest.approx(p["entry"] + p["target"])
    assert 0 < p["plan_rr"] < p["target"] / -p["stop"]  # charges make it worse than the raw ratio


def test_snapshot_states_the_fixed_rules(desk):
    r = web.snapshot(desk)["rules"]
    assert r["min_reward_risk"] == 1.5 and r["risk_per_trade_pct"] == 1.0
    assert (r["no_entry_after"], r["square_off"]) == ("14:45", "15:15")
