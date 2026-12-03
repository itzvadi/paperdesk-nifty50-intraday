import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parents[1]
INFY = "NSE:INFY"
SYMBOLS = {"infy": INFY, "tcs": "NSE:TCS"}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 11, 0, tzinfo=IST)

    def __call__(self):
        return self.now


def equity_quote(clock, bid, ask, last=None, volume=2_000_000, avg=None, prev=1000.0):
    ts = clock.now.isoformat()
    last = last if last is not None else (bid + ask) / 2
    return {"timestamp": ts, "last_trade_time": ts, "last_price": last, "average_price": avg or last, "volume": volume,
            "ohlc": {"open": prev, "high": last + 5, "low": last - 5, "close": prev},
            "depth": {"buy": [{"price": bid, "quantity": 500}], "sell": [{"price": ask, "quantity": 500}]}}


@pytest.fixture
def cfg():
    c = tomllib.loads((ROOT / "config.toml").read_text())
    # Rules are tested against fixed numbers, so changing the live limits does not change the tests.
    c["approval"] = {"required": False, "timeout_minutes": 5}  # live config asks the user; engine tests fill directly
    c["data"] = {"source": "kite"}  # live config uses the collector; these tests feed Kite-shaped quotes
    c["market"]["index_token"] = 256265
    c["selection"] = {"only_setup": None}  # other setups stay testable; the live desk allows orb15 only
    c["risk"].update(max_open_risk_pct=4.0, max_positions=4, max_entries_per_day=6, max_capital_used_pct=60.0)
    return c


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def desk(tmp_path, cfg, clock):
    from paperdesk.engine import Desk
    return Desk(tmp_path, cfg, clock)


@pytest.fixture
def feed(desk, clock):
    def _feed(**prices):
        desk.ingest({"data": {SYMBOLS[k]: equity_quote(clock, *v) for k, v in prices.items()}})
    return _feed
