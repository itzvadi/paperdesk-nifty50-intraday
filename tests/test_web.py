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
