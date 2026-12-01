import json
import threading
import urllib.error
import urllib.request

import pytest

from paperdesk import web
from tests.test_engine import buy_option, lose_once, submit


def test_snapshot_shows_open_position_with_last_known_price_even_when_stale(desk, feed, clock):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
    clock.now = clock.now.replace(minute=30)
    p = web.snapshot(desk)["positions"][0]
    assert p["last"] == 99.9 and p["age_seconds"] == 1800
    assert p["open_pnl"] < 0


def test_snapshot_has_history_decisions_equity_and_last_cycle(desk, feed):
    lose_once(desk, feed, "c1")
    s = web.snapshot(desk)
    assert s["closed"][0]["setup"] == "breakout" and s["closed"][0]["net"] < 0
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
        assert "paperdesk" in urllib.request.urlopen(url + "/").read().decode()
        assert "positions" in json.load(urllib.request.urlopen(url + "/api"))
        for req in (urllib.request.Request(url + "/api", headers={"Host": "evil.example"}),
                    urllib.request.Request(url + "/api", data=b"x")):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(req)
    finally:
        server.shutdown()
        server.server_close()


def test_snapshot_reports_how_much_of_each_limit_is_used(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit(desk, buy_option())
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
                 "levels": [{"price": 25850, "label": "break: bear put spread"}]})
    assert web.snapshot(desk)["levels"] == [{"price": 25850, "label": "break: bear put spread"}]


def test_hook_passes_the_request_so_candles_are_stored(tmp_path):
    import os
    import subprocess
    import sys

    from tests.conftest import ROOT
    event = {"tool_input": {"mode": "historical", "instrument_token": 256265, "interval": "5minute"},
             "tool_response": {"data": [{"date": "2026-12-01T09:15:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2}]}}
    p = subprocess.run([sys.executable, str(ROOT / ".claude/hooks/capture_market.py")], input=json.dumps(event), check=False,
                       text=True, capture_output=True, env={**os.environ, "PAPERDESK_DATA": str(tmp_path)})
    assert "1 candles" in p.stdout, p.stdout + p.stderr
