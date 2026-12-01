import json

import pytest

from tests.conftest import CE1, CE2, FUT, quote


def buy_option(symbol=CE1, stop=80, target=140, **kw):
    return {"action": "open", "structure": "OPTION", "symbol": symbol, "stop": stop, "target": target,
            "setup": "breakout", "rationale": "r", "invalidation": "i", **kw}


def spread(buy=CE1, sell=CE2, **kw):
    return {"action": "open", "structure": "SPREAD", "buy": buy, "sell": sell, "setup": "trend",
            "rationale": "r", "invalidation": "i", **kw}


def future(side="BUY", stop=25900, target=26200, **kw):
    return {"action": "open", "structure": "FUT", "symbol": FUT, "side": side, "stop": stop, "target": target,
            "setup": "trend", "rationale": "r", "invalidation": "i", **kw}


def submit(desk, *decisions, cycle="c1"):
    return desk.submit({"cycle_id": cycle, "market_view": "v", "decisions": list(decisions)})


def reasons(results):
    return " | ".join(results[0]["reasons"])


# ---------------------------------------------------------------- entries

def test_long_option_is_sized_by_engine_in_whole_lots_and_fills_at_ask_plus_slippage(desk, feed):
    feed(ce1=(99.9, 100.0))
    r = submit(desk, buy_option())
    assert r[0]["status"] == "filled", r
    # risk budget 1% = 10,000; ~20.1/unit risk -> 7 lots; premium cap 3% = 30,000 -> 4 lots
    assert r[0]["qty"] == 4 * 65
    pos = desk.state()["positions"][0]
    assert pos["entry"] == pytest.approx(100.10)
    assert pos["risk"] <= 10_000


@pytest.mark.parametrize("decision,why", [
    (buy_option(stop=110), "stop"),
    (buy_option(target=105), "reward"),
    (buy_option(symbol="NFO:NOPE"), "unknown instrument"),
])
def test_bad_option_proposals_are_rejected(desk, feed, decision, why):
    feed(ce1=(99.9, 100.0))
    r = submit(desk, decision)
    assert r[0]["status"] == "rejected" and why in reasons(r).lower()


def test_missing_stop_rejects_the_whole_batch(desk, feed):
    feed(ce1=(99.9, 100.0))
    d = buy_option()
    del d["stop"]
    with pytest.raises(ValueError, match="stop"):
        submit(desk, d)


def test_stale_quote_fails_closed(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    clock.now = clock.now.replace(minute=10)
    r = submit(desk, buy_option())
    assert "stale" in reasons(r)


def test_wide_bid_ask_is_illiquid(desk, feed):
    feed(ce1=(90, 100))
    assert "illiquid" in reasons(submit(desk, buy_option()))


def test_no_entry_after_cutoff_or_at_weekend(desk, feed, clock):
    clock.now = clock.now.replace(hour=14, minute=50)
    feed(ce1=(99.9, 100.0))
    assert "market" in reasons(submit(desk, buy_option()))
    clock.now = clock.now.replace(day=5, hour=11, minute=0)  # Saturday
    feed(ce1=(99.9, 100.0))
    assert "market" in reasons(submit(desk, buy_option(), cycle="c2"))


def test_contract_expiring_today_is_refused(desk, feed, clock):
    clock.now = clock.now.replace(day=8)
    feed(ce1=(99.9, 100.0))
    assert "expir" in reasons(submit(desk, buy_option()))


def test_debit_spread_risk_is_net_debit(desk, feed):
    feed(ce1=(99.9, 100.0), ce2=(40.0, 40.05))
    r = submit(desk, spread())
    assert r[0]["status"] == "filled", r
    pos = desk.state()["positions"][0]
    assert pos["entry"] == pytest.approx(100.10 - 39.96, abs=0.01)
    assert pos["risk"] <= 10_000 and r[0]["qty"] % 65 == 0


def test_spread_legs_must_match(desk, feed):
    feed(ce1=(99.9, 100.0), fut=(25999, 26000))
    assert "same" in reasons(submit(desk, spread(sell=FUT)))


def test_short_future_needs_stop_above_entry(desk, feed):
    feed(fut=(26000, 26001))
    assert "stop" in reasons(submit(desk, future(side="SELL")))


def test_future_too_wide_for_one_lot_is_rejected(desk, feed):
    feed(fut=(26000, 26001))
    assert "one lot" in reasons(submit(desk, future(stop=25500, target=27000)))


def test_same_instrument_twice_and_duplicate_cycle_are_refused(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    assert "already" in reasons(submit(desk, buy_option(), cycle="c2"))
    with pytest.raises(ValueError, match="cycle"):
        submit(desk, buy_option(), cycle="c2")


def test_halt_blocks_entries_but_not_closes(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    desk.halt("stop now")
    assert "halt" in reasons(submit(desk, buy_option(), cycle="c2"))
    r = submit(desk, {"action": "close", "position_id": 1, "reason": "x"}, cycle="c3")
    assert r[0]["status"] == "closed"


# ---------------------------------------------------------------- exits

def test_stop_hit_fills_at_the_worse_current_bid_and_books_costs(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    feed(ce1=(70.0, 70.5))  # gapped well through the 80 stop
    closed = desk.mark()
    assert closed[0]["reason"] == "stop"
    assert closed[0]["exit"] == pytest.approx(69.93)
    assert closed[0]["costs"] > 0
    assert closed[0]["net"] == pytest.approx((69.93 - 100.10) * 260 - closed[0]["costs"], abs=0.01)


def test_target_hit_on_short_future(desk, feed):
    feed(fut=(26000, 26001))
    assert submit(desk, future(side="SELL", stop=26100, target=25800))[0]["status"] == "filled"
    feed(fut=(25780, 25781))
    c = desk.mark()[0]
    assert c["reason"] == "target" and c["net"] > 0


def test_intraday_position_is_squared_off(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    clock.now = clock.now.replace(hour=15, minute=16)
    feed(ce1=(101, 101.1))
    assert desk.mark()[0]["reason"] == "square_off"


def test_positional_trade_survives_square_off(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option(horizon="positional"))
    clock.now = clock.now.replace(hour=15, minute=16)
    feed(ce1=(101, 101.1))
    assert desk.mark() == []


def test_mark_without_fresh_quote_does_not_invent_a_fill(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    clock.now = clock.now.replace(minute=30)
    assert desk.mark() == []
    assert CE1 in desk.state()["quotes_needed"]


def test_spread_take_profit(desk, feed):
    feed(ce1=(99.9, 100.0), ce2=(40.0, 40.05))
    submit(desk, spread(take_profit_pct=30))
    feed(ce1=(170, 170.1), ce2=(60, 60.05))
    assert desk.mark()[0]["reason"] == "target"


# ---------------------------------------------------------------- limits and learning

def lose_once(desk, feed, cycle):
    feed(ce1=(99.9, 100.0))
    r = submit(desk, buy_option(), cycle=cycle)
    feed(ce1=(79, 79.1))
    desk.mark()
    return r


def test_unreviewed_closed_trade_blocks_the_next_entry(desk, feed):
    lose_once(desk, feed, "c1")
    feed(ce1=(99.9, 100.0))
    assert "review" in reasons(submit(desk, buy_option(), cycle="c2"))
    desk.review(1, "stopped out", "do not buy breakouts into resistance")
    assert submit(desk, buy_option(lessons_applied=["L1: respected"]), cycle="c3")[0]["status"] == "filled"


def test_lessons_are_returned_with_state(desk, feed):
    lose_once(desk, feed, "c1")
    desk.review(1, "stopped out", "wait for a 15 minute close")
    assert desk.state()["lessons"][0]["lesson"] == "wait for a 15 minute close"
    assert desk.state()["unreviewed"] == []


def test_daily_loss_limit_blocks_entries(desk, feed, cfg):
    cfg["risk"]["daily_loss_limit_pct"] = 0.1
    lose_once(desk, feed, "c1")
    desk.review(1, "o", "l")
    feed(ce1=(99.9, 100.0))
    assert "daily loss" in reasons(submit(desk, buy_option(), cycle="c2"))


def test_report_gives_expectancy_in_r_per_setup(desk, feed):
    lose_once(desk, feed, "c1")
    rep = desk.report()
    assert rep["trades"] == 1 and rep["by_setup"]["breakout"]["expectancy_r"] < -0.9
    assert "too few" in rep["verdict"]


def test_every_decision_is_logged_with_the_quotes_it_saw(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    row = desk.db.execute("SELECT payload, results, quotes FROM decisions").fetchone()
    assert json.loads(row["quotes"])[CE1]["ask"] == 100.0
    assert json.loads(row["results"])[0]["status"] == "filled"


def test_state_survives_a_restart(desk, feed, tmp_path, cfg, clock):
    from paperdesk.engine import Desk
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    assert len(Desk(tmp_path, cfg, clock).state()["positions"]) == 1


# ---------------------------------------------------------------- ingestion

def test_ingest_accepts_mcp_text_blocks_and_option_chains(desk, clock):
    chain = {"data": {"strikes": [{"strike": 1, "call": {
        "exchange": "NFO", "tradingsymbol": "X1", "name": "NIFTY", "instrument_type": "CE", "strike": 1,
        "expiry_date": "2026-12-08", "lot_size": 65}}]}}
    assert desk.ingest([{"type": "text", "text": json.dumps(chain)}])["instruments"] == 1
    q = {"data": {"NFO:X1": quote(clock, 1, 2)}}
    assert desk.ingest({"content": [{"type": "text", "text": json.dumps(q)}]})["quotes"] == 1


def test_ltp_only_reply_is_not_tradable(desk, clock):
    desk.ingest({"data": {CE1: {"last_price": 100}}})
    assert "no quote" in reasons(submit(desk, buy_option()))


def test_hook_script_ingests_a_post_tool_use_event(tmp_path, clock):
    import os
    import subprocess
    import sys

    from tests.conftest import ROOT
    event = {"tool_name": "mcp__claude_ai_Kite_Zerodha__market",
             "tool_response": [{"type": "text", "text": json.dumps({"data": {CE2: quote(clock, 1, 2)}})}]}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event),
                       text=True, capture_output=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path)})
    assert p.returncode == 0, p.stderr
    assert "1 quotes" in p.stdout


def test_system_test_trades_are_listed_but_never_judged_as_edge(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option(setup="system-test"))
    feed(ce1=(79, 79.1))
    desk.mark()
    rep = desk.report()
    assert rep["trades"] == 0 and rep["net"] == 0 and rep["system_tests"] == 1
    assert rep["by_setup"] == {} and "0 of 30" in rep["verdict"]
