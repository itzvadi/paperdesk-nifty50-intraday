"""Pivot levels and trend / momentum / volatility factors from candles."""
import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest

from paperdesk import feed as feed_module
from paperdesk import technicals as t
from paperdesk import web
from tests.conftest import IST


def bars(closes, start=datetime(2026, 11, 30, 9, 15, tzinfo=IST), step=15, wick=1.0):
    return [{"ts": (start + timedelta(minutes=step * i)).isoformat(), "open": c, "high": c + wick, "low": c - wick, "close": c}
            for i, c in enumerate(closes)]


def test_classic_pivots():
    p = t.pivots(high=110, low=90, close=100)
    assert p == {"S3": 60, "S2": 80, "S1": 90, "P": 100, "R1": 110, "R2": 120, "R3": 140}


def test_a_steady_rise_is_bullish_overbought():
    f = t.factors(bars([100 + i for i in range(80)]))
    assert f["trend"]["label"] == "Bullish trend"
    assert f["momentum"]["label"] == "Overbought" and f["momentum"]["value"] == 100


def test_a_steady_fall_is_bearish_oversold_and_flat_is_neutral():
    assert t.factors(bars([200 - i for i in range(80)]))["trend"]["label"] == "Bearish trend"
    assert t.factors(bars([200 - i for i in range(80)]))["momentum"]["label"] == "Oversold"
    flat = t.factors(bars([100.0] * 80))
    assert flat["trend"]["label"] == "No clear trend" and flat["momentum"]["label"] == "Neutral"
    assert flat["volatility"]["label"] == "Inside the bands"


def test_a_jump_stretches_the_upper_band():
    assert t.factors(bars([100.0] * 60 + [110.0]))["volatility"]["label"] == "Upper-band stretch"


def test_too_little_data_says_so():
    f = t.factors(bars([100.0] * 10))
    assert all(f[k]["label"] == "Not enough data" for k in ("trend", "momentum", "volatility"))


def test_five_minute_bars_combine_into_fifteen():
    out = t.resample(bars([1, 2, 3, 4], step=5), 15)
    assert [(b["open"], b["high"], b["low"], b["close"]) for b in out] == [(1, 4, 0, 3), (4, 5, 3, 4)]


def daily(rows):
    return [{"ts": f"{d}T09:15:00+05:30", "open": c, "high": h, "low": low, "close": c} for d, h, low, c in rows]


def test_intraday_pivots_use_the_previous_day_and_daily_pivots_the_previous_week():
    days = daily([("2026-11-23", 108, 90, 95), ("2026-11-27", 120, 100, 111), ("2026-11-30", 104, 96, 101),
                  ("2026-12-01", 160, 150, 151)])
    s = t.summary(bars([150, 151], start=datetime(2026, 12, 1, 9, 15, tzinfo=IST)), days)
    assert s["price"] == 151
    assert s["intraday"]["from"] == {"label": "30 Nov", "high": 104, "low": 96, "close": 101}
    assert s["intraday"]["pivots"]["P"] == pytest.approx(100.33)
    assert s["daily"]["from"] == {"label": "week of 23 Nov", "high": 120, "low": 90, "close": 111}
    assert s["daily"]["pivots"]["P"] == 107


def test_no_earlier_data_means_no_pivots():
    s = t.summary(bars([1, 2]), daily([("2026-11-30", 2, 1, 2)]))
    assert s["intraday"]["pivots"] is None and s["daily"]["pivots"] is None


def test_endpoint_serves_allowed_symbols_only(desk):
    def fetch(url):
        ts = [int(datetime(2026, 11, 30, 9, 15, tzinfo=IST).timestamp()), int(datetime(2026, 12, 1, 9, 15, tzinfo=IST).timestamp())]
        q = {k: [10, 12] for k in ("open", "high", "low", "close")}
        return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [q]}, "meta": {}}]}}
    server = web.make_server(lambda: desk.__class__(desk.dir, desk.cfg, desk.now), port=0, feed=feed_module.Feed(fetch))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/technicals?symbol="
    try:
        assert json.load(urllib.request.urlopen(url + "INFY"))["price"] == 12
        assert json.load(urllib.request.urlopen(url + "NIFTY"))["intraday"]["pivots"]["P"] == 10
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url + "..%2Fevil")
    finally:
        server.shutdown()
        server.server_close()


def test_cli_reads_stored_kite_candles(tmp_path):
    import os
    import subprocess
    import sys
    import tomllib

    from paperdesk.engine import Desk
    from tests.conftest import ROOT
    desk = Desk(tmp_path, {**tomllib.loads((ROOT / "config.toml").read_text()), "data": {"source": "kite"}})
    rows = [{"date": b["ts"], **{k: b[k] for k in ("open", "high", "low", "close")}}
            for b in bars([100 + i for i in range(60)]) + bars([200.0], start=datetime(2026, 12, 1, 9, 15, tzinfo=IST))]
    desk.ingest({"data": rows}, {"mode": "historical", "instrument_token": 1, "interval": "15minute"})
    out = subprocess.run([sys.executable, "-m", "paperdesk.cli", "technicals", "1"], cwd=ROOT, text=True, capture_output=True,
                         env={**os.environ, "PAPERDESK_DATA": str(tmp_path), "PAPERDESK_DATA_SOURCE": "kite"}, check=True).stdout
    assert json.loads(out)["price"] == 200
