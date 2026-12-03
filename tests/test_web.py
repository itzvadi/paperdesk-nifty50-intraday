import json
from datetime import timedelta
import threading
import urllib.error
import urllib.request

import pytest

from paperdesk import web
from tests.test_engine import lose_once, submit
from tests.test_equity import trade


def test_snapshot_shows_open_position_with_last_known_price_even_when_stale(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    clock.now = clock.now.replace(minute=30)
    p = web.snapshot(desk)["positions"][0]
    assert p["last"] == 999.9 and p["age_seconds"] == 1800
    assert p["open_pnl"] < 0


def test_snapshot_has_history_decisions_equity_and_last_cycle(desk, feed):
    lose_once(desk, feed, "c1")
    s = web.snapshot(desk)
    assert s["closed"][0]["setup"] == "orb" and s["closed"][0]["net"] < 0
    assert s["equity"][-1]["net"] == s["closed"][0]["net"]
    assert s["decisions"][0]["cycle_id"] == "c1" and s["decisions"][0]["market_view"] == "v"
    assert s["last_cycle_age_seconds"] == 0


def test_empty_desk_snapshot(desk):
    s = web.snapshot(desk)
    assert s["positions"] == [] and s["last_cycle_age_seconds"] is None


def test_server_is_read_only_and_refuses_foreign_hosts(desk):
    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert "SV Investments and Trading" in urllib.request.urlopen(url + "/").read().decode()
        assert "positions" in json.load(urllib.request.urlopen(url + "/api"))
        for req in (urllib.request.Request(url + "/api", headers={"Host": "evil.example"}),
                    urllib.request.Request(url + "/api", data=b"x")):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(req)
    finally:
        server.shutdown()
        server.server_close()


def test_snapshot_reports_how_much_of_each_limit_is_used(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    lim = {x["name"]: x for x in web.snapshot(desk)["limits"]}
    assert lim["Open risk"]["limit"] == 40_000 and 0 < lim["Open risk"]["used"] <= 10_000
    assert lim["Open positions"] == {"name": "Open positions", "used": 1, "limit": 4, "unit": ""}
    assert lim["Entries today"]["used"] == 1
    assert lim["Daily loss"]["limit"] == 30_000 and lim["Daily loss"]["used"] > 0


def test_candles_from_a_historical_reply_reach_the_snapshot(desk):
    reply = {"data": [{"date": "2026-12-01T09:20:00+05:30", "open": 2, "high": 3, "low": 1, "close": 2.5},
                      {"date": "2026-12-01T09:15:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2}]}
    request = {"mode": "historical", "instrument_token": 256265, "interval": "5minute"}
    assert desk.ingest(reply, request)["candles"] == 2
    desk.ingest(reply, request)  # re-fetch must not duplicate
    desk.ingest(reply, {**request, "interval": "day"})
    assert [c["close"] for c in web.snapshot(desk)["candles"]] == [2, 2.5]


def test_levels_claude_is_waiting_for_come_from_the_latest_decision(desk, clock):
    desk.submit({"cycle_id": "a", "market_view": "v", "levels": [{"price": 1, "label": "old"}], "decisions": []})
    clock.now = clock.now.replace(minute=10)
    desk.submit({"cycle_id": "b", "market_view": "v", "decisions": [],
                 "levels": [{"price": 25850, "label": "break: opening range high"}]})
    assert web.snapshot(desk)["levels"] == [{"price": 25850, "label": "break: opening range high"}]


def test_hook_passes_the_request_so_candles_are_stored(tmp_path):
    import os
    import subprocess
    import sys

    from tests.conftest import ROOT
    event = {"tool_input": {"mode": "historical", "instrument_token": 256265, "interval": "5minute"},
             "tool_response": {"data": [{"date": "2026-12-01T09:15:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2}]}}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event), check=False,
                       text=True, capture_output=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path), "PAPERDESK_DATA_SOURCE": "kite"})
    assert "1 candles" in p.stdout, p.stdout + p.stderr


def test_snapshot_has_full_history_by_day(desk, feed, clock):
    lose_once(desk, feed, "c1")
    desk.review(1, "o", "l")
    clock.now = clock.now.replace(day=2)
    for i in range(120):
        submit(desk, cycle=f"n{i}")
    s = web.snapshot(desk)
    assert len(s["decisions"]) == 121
    assert [d["date"] for d in s["days"]] == ["2026-12-02", "2026-12-01"]
    first = s["days"][1]
    assert (first["cycles"], first["entries"], first["closed"]) == (1, 1, 1) and first["net"] < 0
    assert s["days"][0]["net"] == 0 and s["days"][0]["cycles"] == 120


def test_server_serves_candles_from_the_feed_without_storing_them(desk):
    from paperdesk import feed as feed_module
    from tests.test_feed import reply

    f = feed_module.Feed(lambda url: reply((9, 15, 10, 12, 9, 11)))
    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0, feed=f)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert json.load(urllib.request.urlopen(url + "/live"))["candles"][0]["close"] == 11
        hist = json.load(urllib.request.urlopen(url + "/history?day=2026-12-01"))
        assert hist["days"] == ["2026-12-01"] and len(hist["candles"]) == 1
    finally:
        server.shutdown()
        server.server_close()
    assert desk.db.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] == 0
    assert desk.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0] == 0


def test_equity_trade_label_and_stock_chart_endpoint(desk, clock):
    from paperdesk import feed as feed_module
    from tests.test_equity import put, trade
    from tests.test_feed import reply

    put(desk, clock)
    submit(desk, trade(side="SELL", stop=1010, target=970))
    assert web.snapshot(desk)["positions"][0]["trade"] == {"product": "Equity intraday", "side": "Short",
                                                          "horizon": "Intraday", "name": "INFY"}
    f = feed_module.Feed(lambda url: reply((9, 15, 10, 12, 9, 11)))
    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0, feed=f)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert json.load(urllib.request.urlopen(url + "/live?symbol=INFY"))["candles"]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url + "/live?symbol=..%2Fevil")
    finally:
        server.shutdown()
        server.server_close()


def test_one_pnl_number_everywhere_and_it_includes_exit_charges(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    snap = web.snapshot(desk)
    p = snap["positions"][0]
    assert p["open_pnl"] == desk.state()["positions"][0]["open_pnl"] == snap["day_pnl"] == snap["unrealised"]
    # sell at bid less slippage, minus entry and exit charges
    gross = (round(999.9 * 0.9998, 2) - 1000.20) * 199
    assert p["open_pnl"] < gross - 50


def test_stale_quote_is_not_displayed_as_a_full_loss(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    clock.now = clock.now.replace(minute=30)
    snap = web.snapshot(desk)
    assert -400 < snap["day_pnl"] < 0 and snap["positions"][0]["age_seconds"] == 1800


def test_each_decision_keeps_its_equity_verdict(desk):
    desk.submit({"cycle_id": "a", "market_view": "v", "decisions": [], "equity": "NO TRADE: empty watchlist"})
    submit(desk, cycle="b")
    newest, first = web.snapshot(desk)["decisions"]
    assert newest["equity"] == "" and first["equity"] == "NO TRADE: empty watchlist" and "fno" not in first


def test_history_rows_carry_everything_needed_for_a_breakdown(desk, feed, clock):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    clock.now = clock.now.replace(minute=14)
    feed(infy=(979, 979.1))
    desk.mark()
    c = web.snapshot(desk)["closed"][0]
    assert c["gross"] == pytest.approx(c["net"] + c["costs"])
    assert (c["stop"], c["target"], c["rationale"], c["minutes"]) == (990, 1030, "r", 14)


def test_an_after_close_quote_without_bid_or_ask_is_valued_at_the_last_price(desk, feed):
    feed(infy=(999.9, 1000.0))
    submit(desk, trade())
    feed(infy=(0, 0, 1005.0))
    s = web.snapshot(desk)
    p = s["positions"][0]
    assert p["last"] == 1005.0 and 0 < p["open_pnl"] < 5 * 199 * 2 and s["day_pnl"] == p["open_pnl"]
    assert s["book"][0]["exit"] == pytest.approx(1005 * 0.9998, abs=0.01)


# ---------------------------------------------------------------- collector-backed dashboard (INDmoney source)

def one_minute(token, start_min, n, base=100.0):
    rows = []
    for i in range(n):
        m = start_min + i
        ts = f"2026-12-01T{9 + m // 60:02d}:{m % 60:02d}:00+05:30"
        rows.append((token, "1minute", ts, base + i, base + i + 2, base + i - 1, base + i + 1, 10 + i))
    return rows


def test_one_minute_bars_aggregate_to_five_minute_bars_aligned_to_0915(desk):
    desk.put_candles(one_minute(7, 15, 10))  # 09:15 .. 09:24
    out = web.bars(desk, 7, 5, "2026-12-01")
    assert [b["ts"][11:16] for b in out] == ["09:15", "09:20"]
    assert out[0] == {"ts": "2026-12-01T09:15:00+05:30", "open": 100.0, "high": 106.0, "low": 99.0, "close": 105.0,
                      "volume": 10 + 11 + 12 + 13 + 14}
    assert out[1]["open"] == 105.0 and out[1]["close"] == 110.0 and out[1]["volume"] == 15 + 16 + 17 + 18 + 19


def test_api_charts_nifty_from_collector_candles(desk, clock):
    desk.cfg["data"] = {"source": "indmoney"}
    desk.put_candles(one_minute(desk._index_token(), 15, 10))
    s = web.snapshot(desk)
    assert [c["ts"][11:16] for c in s["candles"]] == ["09:15", "09:20"]


def test_live_uses_collector_quotes_when_source_is_indmoney(desk, clock):
    desk.cfg["data"] = {"source": "indmoney"}
    q = {"volume": 1, "vwap": 1, "prev_close": 1, "high": 1, "low": 1, "ts": clock.now.isoformat(), "traded": None,
         "last": 1234.5, "bid": 1234.4, "ask": 1234.6, "token": 7}
    desk.put_quotes({"NSE:INFY": q})
    desk.put_candles(one_minute(7, 15, 3))

    class Boom:
        def live(self, *a):
            raise AssertionError("Yahoo must not be called")

    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0, feed=Boom())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        got = json.load(urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/live?symbol=INFY"))
    finally:
        server.shutdown()
        server.server_close()
    assert got["price"] == 1234.5 and got["ts"] == clock.now.isoformat() and len(got["candles"]) == 3


def test_api_reports_feed_state_and_a_stale_feed(desk, clock):
    last = (clock.now - timedelta(seconds=60)).isoformat()
    (desk.dir / "collector.json").write_text(json.dumps({"ts": clock.now.isoformat(), "connected": True, "ticks": 5, "last_tick": last}))
    f = web.snapshot(desk)["feed"]
    assert f["connected"] is True and f["age_seconds"] >= 60


def test_api_feed_is_empty_without_a_collector(desk):
    assert web.snapshot(desk)["feed"] == {"connected": False, "last_tick": None, "age_seconds": None}
