import json
import os
import subprocess
import sys

import pytest

from paperdesk.costs import leg_cost
from tests.conftest import ROOT

INFY = "NSE:INFY"


def equity_quote(clock, bid, ask, volume=2_000_000, avg=None, prev=1000.0):
    ts = clock.now.isoformat()
    last = (bid + ask) / 2
    return {"timestamp": ts, "last_trade_time": ts, "last_price": last, "average_price": avg or last, "volume": volume,
            "ohlc": {"open": prev, "high": last + 5, "low": last - 5, "close": prev},
            "depth": {"buy": [{"price": bid, "quantity": 500}], "sell": [{"price": ask, "quantity": 500}]}}


def trade(side="BUY", stop=990, target=1030, symbol=INFY, **kw):
    return {"action": "open", "structure": "EQ", "symbol": symbol, "side": side, "stop": stop, "target": target,
            "setup": "orb", "rationale": "r", "invalidation": "i", **kw}


def put(desk, clock, bid=999.9, ask=1000.0, symbol=INFY, **kw):
    desk.ingest({"data": {symbol: equity_quote(clock, bid, ask, **kw)}})


def submit(desk, d, cycle="e1"):
    return desk.submit({"cycle_id": cycle, "market_view": "v", "decisions": [d]})[0]


def test_intraday_equity_charges_match_hand_calculation():
    # 200 x 1000 = 2,00,000: brokerage 20, txn 6.14, sebi 0.20, ipft 0.0002, gst 4.7412; stt 50 on sell, stamp 6 on buy
    assert leg_cost("EQ", "BUY", 200, 1000) == pytest.approx(37.08, abs=0.01)
    assert leg_cost("EQ", "SELL", 200, 1000) == pytest.approx(81.08, abs=0.01)


def test_equity_is_sized_by_risk_and_capped_by_notional_without_leverage(desk, clock):
    put(desk, clock)
    r = submit(desk, trade())
    assert r["status"] == "filled", r
    # risk budget 10,000 / ~11 per share = 900 shares, but 20% of 10L notional = 199 shares
    assert r["qty"] == 199 and r["entry"] == pytest.approx(1000.20)
    pos = desk.state()["positions"][0]
    assert pos["symbols"] == [INFY] and pos["underlying"] == "INFY" and pos["horizon"] == "intraday"


def test_equity_short_and_square_off(desk, clock):
    put(desk, clock)
    assert submit(desk, trade(side="SELL", stop=1010, target=970))["status"] == "filled"
    clock.now = clock.now.replace(hour=15, minute=16)
    put(desk, clock, 995, 995.1)
    c = desk.mark()[0]
    assert c["reason"] == "square_off" and c["net"] > 0


def test_equity_stop_fills_at_the_worse_price(desk, clock):
    put(desk, clock)
    submit(desk, trade())
    put(desk, clock, 970, 970.1)
    c = desk.mark()[0]
    assert c["reason"] == "stop" and c["exit"] < 990 and c["net"] < 0


@pytest.mark.parametrize("quote_kw,decision,why", [
    ({"volume": 100_000}, trade(), "traded value"),
    ({"bid": 995, "ask": 1000}, trade(), "illiquid"),
    ({}, trade(stop=999.5, target=1002), "charges"),
    ({}, trade(target=1010), "reward"),
    ({}, trade(stop=1010), "stop"),
    ({"symbol": "NSE:PENNY"}, trade(symbol="NSE:PENNY"), "not in the allowed"),
])
def test_equity_rejections(desk, clock, quote_kw, decision, why):
    put(desk, clock, **quote_kw)
    r = submit(desk, decision)
    assert r["status"] == "rejected" and why in r["reasons"][0], r


def test_equity_cannot_be_carried_overnight(desk, clock):
    put(desk, clock)
    with pytest.raises(ValueError, match="horizon"):
        submit(desk, trade(horizon="positional"))


def test_screen_ranks_only_fresh_liquid_names(desk, clock):
    put(desk, clock, 1019.9, 1020.0, avg=1010)
    put(desk, clock, 979.9, 980.0, symbol="NSE:TCS", avg=990)
    put(desk, clock, 999.9, 1000.0, symbol="NSE:WIPRO", volume=10)
    rows = desk.screen()["rows"]
    assert [r["symbol"] for r in rows] == ["INFY", "TCS"]
    assert rows[0]["change_pct"] == pytest.approx(2.0, abs=0.01) and rows[0]["vs_vwap_pct"] > 0 > rows[1]["vs_vwap_pct"]
    assert rows[0]["value_cr"] > 100


def test_hook_replaces_a_bulk_quote_reply_with_a_short_note(tmp_path, clock):
    data = {f"NSE:S{i}": equity_quote(clock, 1, 2) for i in range(15)}
    event = {"tool_input": {"mode": "quote"}, "tool_response": [{"type": "text", "text": json.dumps({"data": data})}]}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event), check=False,
                       text=True, capture_output=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path)})
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert "15 quotes" in out["additionalContext"]
    assert "paperdesk screen" in json.dumps(out["updatedMCPToolOutput"]) and len(json.dumps(out["updatedMCPToolOutput"])) < 400
