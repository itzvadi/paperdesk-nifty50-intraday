import json

import pytest

from tests.conftest import INFY, equity_quote
from tests.test_equity import trade


def submit(desk, *decisions, cycle="c1"):
    return desk.submit({"cycle_id": cycle, "market_view": "v", "decisions": list(decisions)})


def reasons(results):
    return " | ".join(results[0]["reasons"])


# ---------------------------------------------------------------- entries

def test_missing_stop_rejects_the_whole_batch(desk, feed):
    feed(infy=(999.9, 1000.0))
    d = trade()
    del d["stop"]
    with pytest.raises(ValueError, match="stop"):
        submit(desk, d)


def test_stale_quote_fails_closed(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    clock.now = clock.now.replace(minute=10)
    assert "stale" in reasons(submit(desk, trade()))


def test_no_entry_after_cutoff_or_at_weekend(desk, feed, clock):
    clock.now = clock.now.replace(hour=14, minute=50)
    feed(infy=(999.9, 1000.0))
    assert "market" in reasons(submit(desk, trade()))
    clock.now = clock.now.replace(day=5, hour=11, minute=0)  # Saturday
    feed(infy=(999.9, 1000.0))
    assert "market" in reasons(submit(desk, trade(), cycle="c2"))


def test_same_stock_twice_and_duplicate_cycle_are_refused(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    assert "already" in reasons(submit(desk, trade(), cycle="c2"))
    with pytest.raises(ValueError, match="cycle"):
        submit(desk, trade(), cycle="c2")


def test_halt_blocks_entries_but_not_closes(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    desk.halt("stop now")
    assert "halt" in reasons(submit(desk, trade(), cycle="c2"))
    r = submit(desk, {"action": "close", "position_id": 1, "reason": "x"}, cycle="c3")
    assert r[0]["status"] == "closed"


# ---------------------------------------------------------------- exits

def test_stop_hit_fills_at_the_worse_current_bid_and_books_costs(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    feed(infy=(970.0, 970.5))  # gapped through the 990 stop
    closed = desk.mark()
    assert closed[0]["reason"] == "stop"
    assert closed[0]["exit"] == pytest.approx(969.52)
    assert closed[0]["costs"] > 0
    assert closed[0]["net"] == pytest.approx((969.52 - 1000.50) * 199 - closed[0]["costs"], abs=0.01)


def test_target_hit_on_a_short(desk, feed):
    feed(infy=(999.9, 1000.0))
    assert submit(desk, trade(side="SELL", stop=1010, target=970))[0]["status"] == "filled"
    feed(infy=(960.0, 960.1))
    c = desk.mark()[0]
    assert c["reason"] == "target" and c["net"] > 0


def test_intraday_position_is_squared_off(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    clock.now = clock.now.replace(hour=15, minute=16)
    feed(infy=(1001, 1001.1))
    assert desk.mark()[0]["reason"] == "square_off"


def test_mark_without_fresh_quote_does_not_invent_a_fill(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    clock.now = clock.now.replace(minute=30)
    assert desk.mark() == []
    assert INFY in desk.state()["quotes_needed"]


# ---------------------------------------------------------------- limits and learning

def lose_once(desk, feed, cycle):
    feed(infy=(999.9, 1000.0))
    r = submit(desk, trade(), cycle=cycle)
    feed(infy=(979, 979.1))
    desk.mark()
    return r


def test_unreviewed_closed_trade_blocks_the_next_entry(desk, feed):
    lose_once(desk, feed, "c1")
    feed(infy=(999.9, 1000.0))
    assert "review" in reasons(submit(desk, trade(), cycle="c2"))
    desk.review(1, "stopped out", "do not buy breakouts into resistance")
    assert submit(desk, trade(lessons_applied=["L1: respected"]), cycle="c3")[0]["status"] == "filled"


def test_lessons_are_returned_with_state(desk, feed):
    lose_once(desk, feed, "c1")
    desk.review(1, "stopped out", "wait for a 15 minute close")
    assert desk.state()["lessons"][0]["lesson"] == "wait for a 15 minute close"
    assert desk.state()["unreviewed"] == []


def test_daily_loss_limit_blocks_entries(desk, feed, cfg):
    cfg["risk"]["daily_loss_limit_pct"] = 0.1
    lose_once(desk, feed, "c1")
    desk.review(1, "o", "l")
    feed(infy=(999.9, 1000.0))
    assert "daily loss" in reasons(submit(desk, trade(), cycle="c2"))


def test_report_gives_expectancy_in_r_per_setup(desk, feed):
    lose_once(desk, feed, "c1")
    rep = desk.report()
    assert rep["trades"] == 1 and rep["by_setup"]["orb"]["expectancy_r"] < -0.9
    assert "too few" in rep["verdict"]


def test_every_decision_is_logged_with_the_quotes_it_saw(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    row = desk.db.execute("SELECT payload, results, quotes FROM decisions").fetchone()
    assert json.loads(row["quotes"])[INFY]["ask"] == 1000.0
    assert json.loads(row["results"])[0]["status"] == "filled"


def test_state_survives_a_restart(desk, feed, tmp_path, cfg, clock):
    from paperdesk.engine import Desk
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    assert len(Desk(tmp_path, cfg, clock).state()["positions"]) == 1


# ---------------------------------------------------------------- ingestion

def test_ingest_accepts_mcp_text_blocks(desk, clock):
    q = {"data": {INFY: equity_quote(clock, 1, 2)}}
    assert desk.ingest({"content": [{"type": "text", "text": json.dumps(q)}]}) == {"quotes": 1, "candles": 0}


def test_ltp_only_reply_is_not_tradable(desk):
    desk.ingest({"data": {INFY: {"last_price": 100}}})
    assert "no quote" in reasons(submit(desk, trade()))


def test_hook_script_ingests_a_post_tool_use_event(tmp_path, clock):
    import os
    import subprocess
    import sys

    from tests.conftest import ROOT
    event = {"tool_name": "mcp__claude_ai_Kite_Zerodha__market",
             "tool_response": [{"type": "text", "text": json.dumps({"data": {INFY: equity_quote(clock, 1, 2)}})}]}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event),
                       text=True, capture_output=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path)})
    assert p.returncode == 0, p.stderr
    assert "1 quotes, 0 candles" in p.stdout


def test_system_test_trades_are_listed_but_never_judged_as_edge(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade(setup="system-test"))
    feed(infy=(979, 979.1))
    desk.mark()
    rep = desk.report()
    assert rep["trades"] == 0 and rep["net"] == 0 and rep["system_tests"] == 1
    assert rep["by_setup"] == {} and "0 of 30" in rep["verdict"]
