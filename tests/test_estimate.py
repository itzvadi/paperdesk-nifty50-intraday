"""Indicative P&L from Yahoo for open equity positions: display only, never stored."""
import json
import threading
import urllib.request

import pytest

from paperdesk import feed as feed_module
from paperdesk import web
from tests.test_engine import buy_option, submit as submit_fno
from tests.test_equity import put, submit, trade
from tests.test_feed import reply


def yahoo(price, at):
    def fetch(url):
        r = reply((9, 15, price, price, price, price))
        r["chart"]["result"][0]["meta"]["regularMarketTime"] = int(at.timestamp())
        return r
    return feed_module.Feed(fetch)


def short_infy(desk, clock):
    put(desk, clock)
    assert submit(desk, trade(side="SELL", stop=1010, target=970))["status"] == "filled"
    clock.now = clock.now.replace(minute=5)


def test_open_equity_gets_an_estimate_net_of_slippage_and_charges(desk, clock):
    short_infy(desk, clock)
    e = web.estimates(desk, yahoo(990.0, clock.now))["estimates"][1]
    pos = desk.db.execute("SELECT qty, entry FROM positions").fetchone()
    assert e["price"] == 990.0 and e["exit"] == pytest.approx(990.20)  # buy back, plus slippage
    assert e["gross"] == pytest.approx((pos["entry"] - 990.20) * pos["qty"])
    assert 0 < e["net"] < e["gross"] and e["time"] == "2026-12-01T11:05:00+05:30"


def test_no_estimate_from_an_old_or_untimed_yahoo_price(desk, clock):
    short_infy(desk, clock)
    old = clock.now.replace(minute=1)
    assert web.estimates(desk, yahoo(990.0, old))["estimates"] == {}
    untimed = feed_module.Feed(lambda url: reply((9, 15, 990, 990, 990, 990)))
    assert web.estimates(desk, untimed)["estimates"] == {}


def test_no_estimate_when_the_kite_price_is_newer(desk, clock):
    short_infy(desk, clock)
    at = clock.now
    clock.now = clock.now.replace(minute=6)
    put(desk, clock)
    assert web.estimates(desk, yahoo(990.0, at))["estimates"] == {}


def test_no_estimate_for_fno(desk, feed):
    feed(ce1=(99.9, 100.0))
    submit_fno(desk, buy_option())
    assert web.estimates(desk, yahoo(1.0, desk.now()))["estimates"] == {}


def test_estimate_endpoint_stores_nothing(desk, clock):
    short_infy(desk, clock)
    before = desk.db.execute("SELECT * FROM quotes").fetchall()
    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0, feed=yahoo(990.0, clock.now))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body = json.load(urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/estimate"))
    finally:
        server.shutdown()
        server.server_close()
    assert body["estimates"]["1"]["price"] == 990.0
    assert [tuple(r) for r in desk.db.execute("SELECT * FROM quotes")] == [tuple(r) for r in before]
