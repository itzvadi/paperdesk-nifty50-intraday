"""Relative-volume watchlist and the orb15 setup (docs/stock-selection.md)."""
import json
import subprocess
import sys
from datetime import date, datetime, timedelta

import pytest

from paperdesk import watchlist as w
from tests.conftest import IST, ROOT
from tests.test_equity import equity_quote, submit, trade

TODAY = date(2026, 12, 1)


def days_before(n):
    out, d = [], TODAY
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out[::-1]


def bar(day, hh, mm, o, h, low, c, v):
    return {"ts": datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST).isoformat(), "open": o, "high": h,
            "low": low, "close": c, "volume": v}


def history(volume_today=300_000, opening=(1000, 1004, 999, 1003), daily_range=20, sessions=15):
    """Each earlier day: first bar 100k shares, range `daily_range` wide around 1000. Then today's first bar."""
    out = []
    for d in days_before(sessions):
        out += [bar(d, 9, 15, 1000, 1000 + daily_range / 2, 1000 - daily_range / 2, 1000, 100_000),
                bar(d, 9, 30, 1000, 1001, 999, 1000, 50_000)]
    return out + [bar(TODAY, 9, 15, *opening, volume_today)]


NIFTY = history(volume_today=0, opening=(100, 100.1, 99.9, 100.0))
TIGHT = {"bid": 1002.9, "ask": 1003.1}


def test_relative_volume_atr_range_and_stop():
    r = w.assess("INFY", history(), NIFTY, TIGHT, TODAY)
    assert r["rvol"] == 3.0 and r["side"] == "BUY" and (r["or_high"], r["or_low"]) == (1004, 999)
    assert r["atr_pct"] == pytest.approx(2.0, abs=0.05)
    # range 5 and a quarter of ATR 20 are equal: the stop is the wider, from the break level
    assert (r["stop"], r["target"]) == (999, 1014) and r["stop_pct"] == pytest.approx(0.5, abs=0.01)
    assert r["passes"] and r["why_not"] == []


def test_a_falling_first_candle_gives_a_short_with_levels_mirrored():
    r = w.assess("INFY", history(opening=(1000, 1001, 995, 996)), NIFTY, {"bid": 995.9, "ask": 996.1}, TODAY)
    assert r["side"] == "SELL" and r["stop"] > r["or_low"] > r["target"]


@pytest.mark.parametrize("kwargs,quote,why", [
    ({"volume_today": 120_000}, TIGHT, "volume"),
    ({"daily_range": 8}, TIGHT, "ATR"),
    ({}, {"bid": 1002, "ask": 1004}, "spread"),
    ({"opening": (1000, 1014, 999, 1012)}, {"bid": 1011.9, "ask": 1012.1}, "stop"),
    ({"opening": (1000, 1002, 998, 1000)}, TIGHT, "direction"),
    ({"sessions": 5}, TIGHT, "history"),
])
def test_each_filter_says_why(kwargs, quote, why):
    r = w.assess("INFY", history(**kwargs), NIFTY, quote, TODAY)
    assert not r["passes"] and any(why in x for x in r["why_not"]), r["why_not"]


def test_direction_must_agree_with_strength_against_nifty():
    strong_index = history(volume_today=0, opening=(100, 102, 100, 101.5))
    r = w.assess("INFY", history(), strong_index, TIGHT, TODAY)
    assert not r["passes"] and any("NIFTY" in x for x in r["why_not"])


def test_list_keeps_the_top_six_by_relative_volume():
    rows = [w.assess(f"S{i}", history(volume_today=200_000 + i * 10_000), NIFTY, TIGHT, TODAY) for i in range(8)]
    listed = w.select(rows)
    assert [r["symbol"] for r in listed] == ["S7", "S6", "S5", "S4", "S3", "S2"]


def store(desk, clock, symbol="NSE:INFY", token=408065, bars=None):
    """Default history is volatile enough (ATR 32, so risk 8) for a 2R target to clear charges."""
    q = equity_quote(clock, 1002.9, 1003.1)
    q["instrument_token"] = token
    desk.ingest({"data": {symbol: q}})
    for tok, rows in ((token, bars or history(daily_range=32)), (256265, NIFTY)):
        desk.ingest({"data": [{"date": b["ts"], **{k: b[k] for k in ("open", "high", "low", "close", "volume")}} for b in rows]},
                    {"mode": "historical", "instrument_token": tok, "interval": "15minute"})


@pytest.fixture
def orb(desk, clock):
    desk.cfg["selection"] = {"only_setup": "orb15"}
    clock.now = clock.now.replace(hour=9, minute=31)
    return desk


def go(desk, clock, bid=1004.0, ask=1004.1, stop=996, target=1020, **kw):
    """Enter at the list's own stop (996) and target (1020) just above the 1004 range high."""
    desk.ingest({"data": {"NSE:INFY": equity_quote(clock, bid, ask)}})
    return submit(desk, trade(side=kw.pop("side", "BUY"), stop=stop, target=target, setup=kw.pop("setup", "orb15")), **kw)


def test_the_list_is_built_after_0930_stored_and_frozen(desk, clock):
    clock.now = clock.now.replace(hour=9, minute=20)
    store(desk, clock)
    with pytest.raises(ValueError, match="09:30"):
        desk.build_watchlist()
    clock.now = clock.now.replace(minute=31)
    store(desk, clock)
    assert [r["symbol"] for r in desk.build_watchlist()["list"]] == ["INFY"]
    with pytest.raises(ValueError, match="frozen"):
        desk.build_watchlist()
    clock.now = clock.now.replace(hour=10, minute=31)
    store(desk, clock)
    desk.build_watchlist()
    with pytest.raises(ValueError, match="frozen"):
        desk.build_watchlist()
    assert desk.watchlist()["builds"] == 2


def test_orb15_trades_only_listed_names_in_the_listed_direction_before_1130(orb, clock):
    assert "no watchlist" in go(orb, clock, cycle="a")["reasons"][0]
    store(orb, clock)
    orb.build_watchlist()
    assert "only the orb15 setup" in go(orb, clock, cycle="b", setup="vwap")["reasons"][0]
    assert "listed as BUY" in go(orb, clock, cycle="c", side="SELL")["reasons"][0]
    clock.now = clock.now.replace(hour=11, minute=31)
    assert "11:30" in go(orb, clock, cycle="d")["reasons"][0]
    clock.now = clock.now.replace(hour=9, minute=40)
    assert go(orb, clock, cycle="e")["status"] == "filled"


def test_orb15_needs_the_range_broken_and_stops_at_three_a_day(orb, clock):
    store(orb, clock)
    orb.build_watchlist()
    orb.ingest({"data": {"NSE:INFY": equity_quote(clock, 1002.9, 1003.0)}})
    assert "not broken" in submit(orb, trade(stop=996, target=1020, setup="orb15"), cycle="a")["reasons"][0]
    for i in range(3):
        assert go(orb, clock, cycle=f"f{i}")["status"] == "filled"
        orb.db.execute("UPDATE positions SET status='closed', net=0, closed_at=opened_at")
        orb.db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?)", (i + 1, "t", "orb15", 0, "o", "l"))
        orb.db.commit()
    assert "3 orb15 entries" in go(orb, clock, cycle="g")["reasons"][0]


def test_an_older_database_gains_the_volume_column(tmp_path, cfg, clock):
    import sqlite3

    from paperdesk.engine import Desk
    old = sqlite3.connect(tmp_path / "desk.db")
    old.execute("CREATE TABLE candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL,"
                " PRIMARY KEY(token, interval, ts))")
    old.execute("INSERT INTO candles VALUES(1,'day','2026-11-30',1,2,0,1)")
    old.commit()
    old.close()
    desk = Desk(tmp_path, cfg, clock)
    assert desk.db.execute("SELECT close, volume FROM candles").fetchone()[:] == (1, None)


def test_hook_keeps_a_long_history_out_of_the_session(tmp_path):
    import os
    rows = [{"date": f"2026-11-{1 + i // 25:02d}T09:{i % 25:02d}:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}
            for i in range(120)]
    event = {"tool_input": {"mode": "historical", "instrument_token": 1, "interval": "15minute"}, "tool_response": {"data": rows}}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event), text=True,
                       capture_output=True, check=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path), "PAPERDESK_DATA_SOURCE": "kite"})
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert "120 candles" in out["updatedMCPToolOutput"][0]["text"]


def test_orb15_must_use_the_lists_stop_and_target(orb, clock):
    store(orb, clock)
    orb.build_watchlist()
    assert "stop 996" in go(orb, clock, cycle="a", stop=999.5)["reasons"][0]
    assert "target 1020" in go(orb, clock, cycle="b", target=1017)["reasons"][0]
    assert go(orb, clock, cycle="c")["status"] == "filled"


def test_orb15_does_not_chase_a_break_that_has_run_away(orb, clock):
    store(orb, clock)
    orb.build_watchlist()
    # range high 1004, risk 8: more than a quarter of that (2) beyond the level is chasing
    assert "chasing" in go(orb, clock, bid=1006.4, ask=1006.5, cycle="a")["reasons"][0]
    assert go(orb, clock, cycle="b")["status"] == "filled"


def test_a_placeholder_book_is_not_counted_as_a_checked_spread():
    """The collector sets bid = ask = last for untracked names: that is no spread at all, not a zero spread."""
    r = w.assess("INFY", history(), NIFTY, {"bid": 1003, "ask": 1003, "book": "last"}, TODAY)
    assert r["passes"] and r["spread_pct"] is None
    assert w.assess("INFY", history(), NIFTY, {**TIGHT, "book": "real"}, TODAY)["spread_pct"] == pytest.approx(0.02, abs=0.001)


def test_orb15_entry_applies_the_list_spread_limit_to_the_real_book(orb, clock):
    store(orb, clock)
    orb.build_watchlist()
    # 0.08% wide: inside the engine's general 0.10% limit, outside the watchlist's 0.05%
    r = go(orb, clock, bid=1004.0, ask=1004.8)
    assert r["status"] == "rejected" and "spread" in r["reasons"][0]
