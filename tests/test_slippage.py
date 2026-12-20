"""Paper fills use the same slippage as the replay's base case (0.05% a side), so paper and replay results compare."""
import tomllib

import pytest

from tests.conftest import INFY, ROOT, equity_quote


def test_the_checked_in_paper_slippage_matches_the_replay_base_case():
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    assert cfg["fills"]["slippage_pct_equity"] == 0.05


def fill(desk, clock, side, bid, ask):
    desk.cfg["selection"] = {"only_setup": None}
    desk.ingest({"data": {INFY: equity_quote(clock, bid, ask)}})
    out = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [
        {"action": "open", "structure": "EQ", "symbol": INFY, "side": side,
         "stop": 990.0 if side == "BUY" else 1010.0, "target": 1020.0 if side == "BUY" else 980.0,
         "setup": "t", "rationale": "t", "invalidation": "t"}]})
    assert out[0]["status"] == "filled", out
    return out[0]["entry"]


def test_a_buy_fills_at_the_ask_plus_five_hundredths_of_a_percent(desk, clock):
    assert fill(desk, clock, "BUY", 999.9, 1000.0) == pytest.approx(1000.0 * 1.0005)


def test_a_sell_fills_at_the_bid_less_five_hundredths_of_a_percent(desk, clock):
    assert fill(desk, clock, "SELL", 1000.0, 1000.1) == pytest.approx(1000.0 * 0.9995)
