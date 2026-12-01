import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parents[1]
CE1, CE2 = "NFO:NIFTY26D0826000CE", "NFO:NIFTY26D0826200CE"
FUT = "NFO:NIFTY26DECFUT"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 11, 0, tzinfo=IST)

    def __call__(self):
        return self.now


def quote(clock, bid, ask, last=None):
    ts = clock.now.isoformat()
    return {"timestamp": ts, "last_trade_time": ts, "last_price": last if last is not None else (bid + ask) / 2,
            "depth": {"buy": [{"price": bid, "quantity": 500}], "sell": [{"price": ask, "quantity": 500}]}}


def instrument(sym, kind, strike=0, expiry="2026-12-08", lot=65, name="NIFTY"):
    ex, ts = sym.split(":")
    return {"exchange": ex, "tradingsymbol": ts, "name": name, "instrument_type": kind, "strike": strike,
            "expiry_date": expiry, "lot_size": lot}


@pytest.fixture
def cfg():
    c = tomllib.loads((ROOT / "config.toml").read_text())
    # Rules are tested against fixed numbers, so changing the live limits does not change the tests.
    c["selection"] = {"only_setup": None}  # other setups stay testable; the live desk allows orb15 only
    c["scope"] = {"fno": True}  # F&O rules are still tested; the live config switches them off
    c["risk"].update(max_open_risk_pct=4.0, max_positions=4, max_entries_per_day=6, max_capital_used_pct=60.0)
    return c


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def desk(tmp_path, cfg, clock):
    from paperdesk.engine import Desk
    d = Desk(tmp_path, cfg, clock)
    d.ingest({"data": [instrument(CE1, "CE", 26000), instrument(CE2, "CE", 26200),
                       instrument(FUT, "FUT", expiry="2026-12-29")]})
    return d


@pytest.fixture
def feed(desk, clock):
    def _feed(**prices):
        names = {"ce1": CE1, "ce2": CE2, "fut": FUT}
        desk.ingest({"data": {names[k]: quote(clock, *v) for k, v in prices.items()}})
    return _feed
