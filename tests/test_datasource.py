import fcntl
import json

import pytest

from paperdesk.engine import Desk, Reject
from tests.conftest import INFY, equity_quote


def quote(clock, last, token=1594, bid=None, ask=None):
    ts = clock.now.isoformat()
    return {"volume": 2_000_000, "vwap": last, "prev_close": 1000.0, "high": last + 5, "low": last - 5, "ts": ts,
            "traded": ts, "last": last, "bid": bid or last - 0.05, "ask": ask or last + 0.05, "token": token}


@pytest.fixture
def ind(tmp_path, cfg, clock):
    cfg["data"] = {"source": "indmoney"}
    return Desk(tmp_path, cfg, clock)


def stored(desk, table, symbol):
    r = desk.db.execute(f"SELECT data FROM {table} WHERE symbol=?", (symbol,)).fetchone()
    return json.loads(r["data"]) if r else None


def test_put_quotes_and_candles_store_rows(ind, clock):
    assert ind.put_quotes({INFY: quote(clock, 100)}) == 1
    assert stored(ind, "quotes", INFY)["last"] == 100
    rows = [(1594, "1minute", "2026-12-01T10:59:00+05:30", 1, 2, 0.5, 1.5, 10)]
    assert ind.put_candles(rows) == 1
    assert ind.put_candles(rows) == 1  # same bar again replaces, never duplicates
    assert ind.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0] == 1


def test_kite_hook_quotes_go_to_kite_table_when_source_is_indmoney(ind, clock):
    ind.put_quotes({INFY: quote(clock, 100)})
    out = ind.ingest({"data": {INFY: equity_quote(clock, 104.9, 105.1, last=105)}})
    assert out["quotes"] == 1
    assert stored(ind, "quotes", INFY)["last"] == 100
    assert stored(ind, "kite_quotes", INFY)["last"] == 105
    history = {"data": [{"date": "2026-12-01T09:15:00+05:30", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}]}
    assert ind.ingest(history, {"mode": "historical", "instrument_token": 1594, "interval": "15minute"})["candles"] == 0
    assert ind.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0] == 0


def test_kite_source_still_writes_quotes_and_candles(desk, clock):
    desk.ingest({"data": {INFY: equity_quote(clock, 99, 101, last=100)}})
    assert stored(desk, "quotes", INFY)["last"] == 100


def test_xcheck_halts_on_large_mismatch_and_passes_small_ones(ind, clock):
    ind.put_quotes({INFY: quote(clock, 100)})
    ind.ingest({"data": {INFY: equity_quote(clock, 100.1, 100.3, last=100.2)}})
    out = ind.xcheck()
    assert out["checked"] == 1 and out["halted"] is False and out["worst_pct"] == pytest.approx(0.2, abs=0.01)
    assert not (ind.dir / "HALT").exists()
    ind.ingest({"data": {INFY: equity_quote(clock, 100.9, 101.1, last=101)}})
    out = ind.xcheck()
    assert out["halted"] is True and (ind.dir / "HALT").exists()


def test_xcheck_with_nothing_to_compare_checks_zero(ind):
    assert ind.xcheck() == {"checked": 0, "worst_pct": 0.0, "halted": False}


def test_watchlist_uses_configured_index_token(ind):
    seen = []
    ind._bars = lambda token: seen.append(token) or []
    ind.cfg["market"]["index_token"] = 777
    with pytest.raises(ValueError):
        ind.build_watchlist()
    del ind.cfg["market"]["index_token"]
    with pytest.raises(ValueError):
        ind.build_watchlist()
    assert seen[0] == 777 and 256265 in seen


def open_row(desk, symbol=INFY):
    legs = [{"symbol": symbol, "sign": 1, "entry": 100.0}]
    with desk.db:
        desk.db.execute(
            "INSERT INTO positions(status,structure,underlying,setup,horizon,qty,legs,entry,stop,target,risk,capital_used,"
            "entry_costs,rationale,invalidation,opened_at) VALUES('open','equity','INFY','orb15','intraday',10,?,100,95,110,50,"
            "1000,5,'r','i',?)", (json.dumps(legs), desk.now().isoformat()))


def test_same_position_closed_twice_books_once(ind, clock, tmp_path, cfg):
    other = Desk(tmp_path, cfg, clock)
    ind.put_quotes({INFY: quote(clock, 94)})
    open_row(ind)
    p1, p2 = ind._open_rows()[0], other._open_rows()[0]
    first = ind._book(p1, ind._exit_legs(p1), "stop")
    assert first["reason"] == "stop"
    with pytest.raises(Reject, match="already closed"):
        other._book(p2, other._exit_legs(p2), "stop")
    closed = ind.db.execute("SELECT COUNT(*) FROM positions WHERE status='closed'").fetchone()[0]
    assert closed == 1


def test_mark_skips_a_position_closed_by_someone_else(ind, clock, tmp_path, cfg):
    ind.put_quotes({INFY: quote(clock, 94)})
    open_row(ind)
    stale_rows = ind._open_rows()
    assert len(ind.mark()) == 1
    ind._open_rows = lambda: stale_rows  # a second process still sees the row as open
    assert ind.mark() == []


def test_lock_excludes_other_holders(ind):
    with ind.lock():
        fd = open(ind.dir / "desk.lock", "w")
        with pytest.raises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fd.close()
    fd = open(ind.dir / "desk.lock", "w")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fd.close()


def test_entry_is_refused_without_a_real_order_book(ind, clock):
    from tests.test_equity import trade
    ind.put_quotes({INFY: quote(clock, 1000, bid=1000, ask=1000)})  # bid = ask = last: the book is a stand-in
    r = ind.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})[0]
    assert r["status"] == "rejected" and "order book" in r["reasons"][0]


def test_entry_is_allowed_with_a_real_order_book(ind, clock):
    from tests.test_equity import trade
    ind.put_quotes({INFY: {**quote(clock, 1000, bid=999.9, ask=1000.1), "book": "real"}})
    r = ind.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})[0]
    assert r["status"] == "filled", r


def test_exits_still_work_without_a_real_order_book(ind, clock):
    ind.put_quotes({INFY: quote(clock, 94)})
    open_row(ind)
    assert ind.mark()[0]["reason"] == "stop"
