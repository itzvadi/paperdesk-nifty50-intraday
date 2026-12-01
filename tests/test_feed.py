from datetime import datetime

from paperdesk import feed
from tests.conftest import IST


def reply(*rows):
    """rows: (HH, MM, o, h, l, c)"""
    ts = [int(datetime(2026, 12, 1, h, m, tzinfo=IST).timestamp()) for h, m, *_ in rows]
    cols = {k: [r[i] for r in rows] for i, k in enumerate(("open", "high", "low", "close"), start=2)}
    return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [cols]},
                                  "meta": {"regularMarketPrice": rows[-1][5], "chartPreviousClose": 100}}]}}


def test_one_minute_bars_are_grouped_into_five_minute_candles_skipping_gaps():
    bars = feed.candles(reply((9, 15, 10, 12, 9, 11), (9, 16, 11, 15, 11, 14), (9, 19, None, None, None, None),
                              (9, 20, 14, 14, 8, 9)), minutes=5)
    assert bars == [{"ts": "2026-12-01T09:15:00+05:30", "open": 10, "high": 15, "low": 9, "close": 14},
                    {"ts": "2026-12-01T09:20:00+05:30", "open": 14, "high": 14, "low": 8, "close": 9}]


def test_feed_caches_and_keeps_failures_visible():
    calls, now = [], [0.0]

    def fetch(url):
        calls.append(url)
        if len(calls) > 1:
            raise OSError("down")
        return reply((9, 15, 10, 12, 9, 11))

    f = feed.Feed(fetch, clock=lambda: now[0])
    first = f.live()
    assert first["price"] == 11 and first["previous_close"] == 100 and first["error"] is None
    assert f.live() is not None and len(calls) == 1      # within the cache window
    now[0] = 60
    stale = f.live()
    assert stale["price"] == 11 and "down" in stale["error"]


def test_feed_failure_with_nothing_cached_returns_no_candles():
    f = feed.Feed(lambda url: {"chart": {"result": None}})
    r = f.live()
    assert r["candles"] == [] and r["price"] is None and r["error"]
