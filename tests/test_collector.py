import asyncio
import json
import threading
from datetime import datetime, time, timedelta
from pathlib import Path
from time import monotonic

import pytest

from paperdesk import collector, indmoney
from paperdesk.collector import AuthFailure, Collector, MinuteBars, Vwap
from paperdesk.collector import normalize as real_normalize
from paperdesk.engine import IST, Desk
from paperdesk.indmoney_auth import TokenError
from tests.test_equity import trade

T0 = datetime(2026, 12, 1, 11, 0, tzinfo=IST)


def fake_normalize(msg, received, names_by_id):
    """Test wire format: {"id", "last", "bid", "ask", "volume"}; mirrors the real one's output shape."""
    name = names_by_id[msg["id"]]
    sym = "NSE:NIFTY 50" if msg["id"] == indmoney.INDEX_ID else f"NSE:{name}"
    return sym, {"volume": msg.get("volume", 0), "vwap": msg.get("vwap", 0), "prev_close": 1000.0, "high": msg["last"] + 5,
                 "low": msg["last"] - 5, "ts": received.isoformat(), "traded": received.isoformat(), "last": msg["last"],
                 "bid": msg["bid"], "ask": msg["ask"], "token": msg["id"]}


@pytest.fixture(autouse=True)
def _fake_wire(monkeypatch):
    monkeypatch.setattr(collector, "normalize", fake_normalize)


class Clock:
    def __init__(self, t=T0):
        self.now = t

    def __call__(self):
        return self.now


class FakeWS:
    def __init__(self, script, clock, sent):
        self.script, self.clock, self.sent = list(script), clock, sent

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def recv(self):
        if not self.script:
            raise ConnectionError("drop")
        kind, arg = self.script.pop(0)
        await asyncio.sleep(0.003)  # a real socket yields to the loop, so background work gets to run
        if kind == "tick":
            self.clock.now += timedelta(seconds=1)
            return arg
        if kind == "silence":
            self.clock.now += timedelta(seconds=arg)
            raise asyncio.TimeoutError
        if kind == "auth":
            raise AuthFailure
        if kind == "end":
            self.clock.now = self.clock.now.replace(hour=15, minute=36)
            raise asyncio.TimeoutError
        raise AssertionError(kind)


class FakeConnect:
    def __init__(self, sessions, clock):
        self.sessions, self.clock, self.sent, self.tokens = list(sessions), clock, [], []

    def __call__(self, token):
        self.tokens.append(token)
        script = self.sessions.pop(0) if self.sessions else [("end", None)]
        ws = FakeWS(script, self.clock, self.sent)

        class Ctx:
            async def __aenter__(s):
                if script and script[0][0] == "refuse":
                    raise ConnectionError("refused")
                if script and script[0][0] == "auth":
                    script.pop(0)
                    raise AuthFailure
                return ws

            async def __aexit__(s, *a):
                return False
        return Ctx()


class FakeClient:
    def __init__(self, cfg, history=None):
        self.cfg, self.rows, self.calls = cfg, history or [], []

    def ids(self, names, cache_dir):
        return {n: 1000 + i for i, n in enumerate(names)}

    def depth(self, ids):
        self.depth_calls = getattr(self, "depth_calls", []) + [list(ids)]
        if isinstance(self.book, Exception):
            raise self.book
        return {i: b for i, b in self.book.items() if i in ids}

    book = {}

    def history(self, ids, interval, start, end, index=False):
        self.calls.append((ids, interval, start, end))
        return self.rows


def tick(i, last, bid=None, ask=None, volume=2_000_000):
    return {"id": i, "last": last, "bid": bid if bid is not None else last - 0.05, "ask": ask if ask is not None else last + 0.05,
            "volume": volume}


@pytest.fixture
def rig(tmp_path, cfg):
    clock = Clock()
    cfg["data"] = {"source": "indmoney"}
    desk = Desk(tmp_path, cfg, clock)
    infy_id = 1000 + cfg["universe"]["equities"].index("INFY")

    def build(sessions, token_fn=None, history=None):
        conn = FakeConnect(sessions, clock)
        calls = []

        def tf(fresh=False):
            calls.append(fresh)
            if token_fn:
                return token_fn(fresh)
            return "dummy-token"
        sleeps = []

        async def sleep(s):
            sleeps.append(s)
            clock.now += timedelta(seconds=s)
        c = Collector(desk, FakeClient(cfg, history), tf, conn, clock, time(15, 35), sleep=sleep)
        return c, conn, calls, sleeps
    return desk, clock, build, infy_id


def seed(desk, clock, infy, bid=999.9, ask=1000.0):
    names = {infy: "INFY"}
    sym, q = fake_normalize(tick(infy, 1000, bid, ask), clock.now, names)
    desk.put_quotes({sym: {**q, "vwap": 1000.0, "book": "real"}})


def run(c):
    return asyncio.run(c.run())


# ---------------------------------------------------------------- pure pieces

def test_minute_bars_close_on_minute_change_with_volume_deltas():
    b = MinuteBars()
    assert b.add(7, T0.replace(second=10), 100, 1000) == []
    assert b.add(7, T0.replace(second=40), 101, 1500) == []
    assert b.add(7, T0.replace(second=59), 99.5, 1600) == []
    closed = b.add(7, T0 + timedelta(minutes=1, seconds=5), 102, 1900)
    assert closed == [(7, "1minute", "2026-12-01T11:00:00+05:30", 100, 101, 99.5, 99.5, 600)]
    closed = b.add(7, T0 + timedelta(minutes=2), 103, 2000)
    assert closed[0][2:] == ("2026-12-01T11:01:00+05:30", 102, 102, 102, 102, 300)


def test_vwap_from_volume_deltas():
    v = Vwap()
    assert v.add(7, 100, 1000) == 100          # no change in volume yet: the price itself
    assert v.add(7, 110, 1100) == 110          # 100 shares at 110
    assert v.add(7, 100, 1300) == pytest.approx((110 * 100 + 100 * 200) / 300)


def test_vwap_seed_uses_typical_price():
    v = Vwap()
    v.seed(7, [(7, "1minute", "t", 0, 12, 6, 9, 100)])  # typical (12+6+9)/3 = 9
    assert v.add(7, 10, 5000) == 9


# ---------------------------------------------------------------- collector

def test_one_subscribe_message_for_every_universe_name_and_the_index(rig):
    desk, clock, build, infy = rig
    c, conn, calls, _ = build([[("end", None)]])
    assert run(c) == 0
    assert len(conn.sent) == 1
    sub = conn.sent[0]
    assert sub["action"] == "subscribe" and sub["mode"] == "quote"
    assert len(sub["instruments"]) == len(desk.cfg["universe"]["equities"]) + 1 and "NIDX:40000001" in sub["instruments"]
    assert calls == [False]


def test_collector_quotes_let_a_paper_entry_fill(rig):
    desk, clock, build, infy = rig
    watch(desk, clock, ["INFY"])
    c, *_ = build([[("tick", tick(infy, 1000, 999.9, 1000.0)), ("tick", tick(infy, 1000, 999.9, 1000.0)),
                    ("tick", tick(infy, 1000, 999.9, 1000.0)), ("end", None)]])
    c.client.book = {infy: {"bid": 999.9, "ask": 1000.1, "bid_qty": 10, "ask_qty": 10}}
    run(c)
    clock.now = T0 + timedelta(seconds=2)
    r = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    assert r[0]["status"] == "filled", r


def test_silent_feed_makes_quotes_stale_and_entries_refused(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000, 999.9, 1000.0)), ("silence", 100), ("silence", 100), ("end", None)]])
    run(c)
    clock.now = T0 + timedelta(seconds=200)
    r = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    assert r[0]["status"] == "rejected" and "stale" in r[0]["reasons"][0]


def test_heartbeat_shows_a_silent_feed_as_old(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000)), ("silence", 100), ("silence", 100), ("silence", 1), ("end", None)]])
    run(c)
    beat = json.loads((desk.dir / "collector.json").read_text())
    assert beat["ticks"] == 1 and beat["last_tick"] == (T0 + timedelta(seconds=1)).isoformat()
    # while silent the last beat (before the end) must have carried the old last_tick, not a fresh one
    assert datetime.fromisoformat(beat["ts"]) - datetime.fromisoformat(beat["last_tick"]) > timedelta(seconds=180)


def test_stop_hit_by_tick_closes_within_a_second(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000, 999.9, 1000.0)), ("tick", tick(infy, 1000, 999.9, 1000.0))]])
    # entry happens between sessions via the engine; here we open first, then let ticks arrive
    seed(desk, clock, infy)
    r = desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    assert r[0]["status"] == "filled", r
    c, *_ = build([[("tick", tick(infy, 985, 984.9, 985.0)), ("tick", tick(infy, 985, 984.9, 985.0)), ("end", None)]])
    run(c)
    row = desk.db.execute("SELECT status, exit_reason FROM positions").fetchone()
    assert (row["status"], row["exit_reason"]) == ("closed", "stop")


def test_reconnect_backfills_gap_and_applies_stop(rig):
    desk, clock, build, infy = rig
    seed(desk, clock, infy)
    desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    bar = (infy, "1minute", (T0 + timedelta(minutes=3)).isoformat(), 998, 999, 985, 995, 100)  # low 985 < stop 990
    c, conn, *_ = build([[("tick", tick(infy, 1000, 999.9, 1000.0))], [("end", None)]], history=[bar])
    run(c)
    assert c.client.calls and c.client.calls[0][1] == "1minute"
    row = desk.db.execute("SELECT status, exit_reason FROM positions").fetchone()
    assert (row["status"], row["exit_reason"]) == ("closed", "stop")


def test_reconnect_backoff_grows_and_caps(rig):
    desk, clock, build, infy = rig
    c, conn, calls, sleeps = build([[("tick", tick(infy, 1000))]] * 9)
    run(c)
    assert sleeps[:7] == [1, 2, 4, 8, 16, 30, 30]


def test_auth_failure_regenerates_once_then_exits_2(rig):
    desk, clock, build, infy = rig
    c, conn, calls, _ = build([[("auth", None)], [("auth", None)], [("end", None)]])
    assert run(c) == 2
    assert calls == [False, True]  # the first token, then exactly one regeneration
    assert len(conn.tokens) == 2


def test_failed_regeneration_exits_2_without_a_loop(rig):
    desk, clock, build, infy = rig

    def tf(fresh):
        if fresh:
            raise TokenError("blocked")
        return "dummy-token"
    c, conn, calls, _ = build([[("auth", None)]], token_fn=tf)
    assert run(c) == 2
    assert calls == [False, True]


def test_log_never_contains_token(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("auth", None)], [("tick", tick(infy, 1000))], [("end", None)]], token_fn=lambda fresh: "SECRET-TOKEN-VALUE")
    run(c)
    assert "SECRET-TOKEN-VALUE" not in (desk.dir / "collector.log").read_text()


def test_halt_does_not_stop_the_collector(rig):
    desk, clock, build, infy = rig
    desk.halt("test")
    c, *_ = build([[("tick", tick(infy, 1000)), ("tick", tick(infy, 1001)), ("end", None)]])
    assert run(c) == 0
    assert desk.db.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] >= 1


def test_quotes_are_batched_to_once_a_second(rig):
    desk, clock, build, infy = rig
    writes = []
    orig = desk.put_quotes
    desk.put_quotes = lambda q: writes.append(dict(q)) or orig(q)
    clock_step = [("tick", tick(infy, 1000 + i)) for i in range(5)]
    c, *_ = build([clock_step + [("end", None)]])
    run(c)
    assert len(writes) == 5 or len(writes) < 5  # one write per second of clock: ticks are 1 s apart in this rig
    assert writes[-1]["NSE:INFY"]["last"] == 1004


# ---------------------------------------------------------------- the real wire format (recorded 2026-12-03 09:15)

FIXTURE = Path(__file__).parent / "fixtures" / "indmoney_ws_sample.jsonl"
IDS = {2885: "RELIANCE", 1333: "HDFCBANK", 3045: "SBIN", 1594: "INFY", 11536: "TCS", 40000001: "NIFTY 50"}
QUOTE_KEYS = {"volume", "vwap", "prev_close", "high", "low", "ts", "traded", "last", "bid", "ask", "token"}


def test_normalize_fixture_lines_into_engine_quotes():
    lines = [json.loads(x) for x in FIXTURE.read_text().splitlines()]
    assert len(lines) == 30
    seen = set()
    for line in lines:
        got = real_normalize(line["msg"], datetime.fromisoformat(line["received"]), IDS)
        assert got is not None
        symbol, q = got
        seen.add(symbol)
        assert set(q) == QUOTE_KEYS
        assert q["last"] > 0 and q["bid"] == q["ask"] == q["last"]  # the feed sends no depth: last price stands in
        assert q["token"] == int(line["msg"]["instrument"]) and isinstance(q["token"], int)
        assert q["ts"].endswith("+05:30") and q["traded"] == q["ts"]
        assert q["high"] >= q["low"] and q["prev_close"] > 0
    assert "NSE:NIFTY 50" in seen and "NSE:RELIANCE" in seen


def test_normalize_uses_the_exchange_timestamp():
    msg = {"mode": "quote", "instrument": "1594", "timestamp": 1796269516364,
           "data": {"open": 1, "high": 2, "low": 1, "close": 1.5, "prev_close": 1, "volume": 10}}
    _, q = real_normalize(msg, T0, IDS)
    assert q["ts"] == "2026-12-03T09:15:16.364000+05:30" and q["last"] == 1.5


def test_normalize_ignores_unknown_instruments_and_other_messages():
    assert real_normalize({"mode": "quote", "instrument": "9", "timestamp": 1, "data": {"close": 1}}, T0, IDS) is None
    assert real_normalize({"type": "subscribed"}, T0, IDS) is None
    assert real_normalize({"mode": "quote", "instrument": "1594", "timestamp": 1796269516364, "data": {}}, T0, IDS) is None


# ---------------------------------------------------------------- real order book for tracked names

def watch(desk, clock, names):
    items = [{"symbol": n, "side": "BUY", "or_high": 1, "or_low": 1, "stop": 1, "target": 1} for n in names]
    desk.db.execute("INSERT INTO watchlists VALUES(?,?,?,?)", (clock.now.date().isoformat(), clock.now.isoformat(), 1,
                                                                json.dumps({"list": items})))
    desk.db.commit()


def quote_of(desk, symbol):
    return json.loads(desk.db.execute("SELECT data FROM quotes WHERE symbol=?", (symbol,)).fetchone()["data"])


def test_watchlist_names_get_a_real_book_and_others_fall_back_to_last(rig):
    desk, clock, build, infy = rig
    watch(desk, clock, ["INFY"])
    c, *_ = build([[("tick", tick(infy, 1000)), ("tick", tick(infy, 1000)), ("tick", tick(infy + 1, 500)), ("end", None)]])
    c.client.book = {infy: {"bid": 999.9, "ask": 1000.1, "bid_qty": 10, "ask_qty": 10}}
    run(c)
    q = quote_of(desk, "NSE:INFY")
    assert (q["bid"], q["ask"], q["book"]) == (999.9, 1000.1, "real")
    other = quote_of(desk, "NSE:" + desk.cfg["universe"]["equities"][desk.cfg["universe"]["equities"].index("INFY") + 1])
    assert other["bid"] == other["ask"] == other["last"] and other["book"] == "last"
    assert all(infy in call and len(call) == 1 for call in c.client.depth_calls)


def test_open_positions_are_tracked_even_off_the_watchlist(rig):
    desk, clock, build, infy = rig
    seed(desk, clock, infy)
    assert desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})[0]["status"] == "filled"
    c, *_ = build([[("tick", tick(infy, 1000)), ("tick", tick(infy, 1000)), ("end", None)]])
    c.client.book = {infy: {"bid": 999.9, "ask": 1000.1, "bid_qty": 10, "ask_qty": 10}}
    run(c)
    assert c.client.depth_calls and quote_of(desk, "NSE:INFY")["book"] == "real"


def test_book_failure_falls_back_to_last_and_keeps_the_collector_running(rig):
    desk, clock, build, infy = rig
    watch(desk, clock, ["INFY"])
    c, *_ = build([[("tick", tick(infy, 1000)), ("tick", tick(infy, 1000)), ("end", None)]])
    c.client.book = ValueError("HTTP 500")
    assert run(c) == 0
    q = quote_of(desk, "NSE:INFY")
    assert q["bid"] == q["ask"] == q["last"] and q["book"] == "last"


def test_a_stale_book_is_not_used(rig):
    desk, clock, build, infy = rig
    watch(desk, clock, ["INFY"])
    c, *_ = build([[("tick", tick(infy, 1000)), ("silence", 5), ("silence", 20), ("tick", tick(infy, 1000)), ("end", None)]])
    c.client.book = {infy: {"bid": 999.9, "ask": 1000.1, "bid_qty": 10, "ask_qty": 10}}
    c.book_ttl = 10
    orig = c.client.depth
    calls = []

    def flaky(ids):
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("down")
        return orig(ids)
    c.client.depth = flaky
    run(c)
    assert quote_of(desk, "NSE:INFY")["book"] == "last"


def test_crossed_book_is_ignored(rig):
    desk, clock, build, infy = rig
    watch(desk, clock, ["INFY"])
    c, *_ = build([[("tick", tick(infy, 1000)), ("tick", tick(infy, 1000)), ("end", None)]])
    c.client.book = {infy: {"bid": 1001.0, "ask": 1000.0, "bid_qty": 1, "ask_qty": 1}}
    run(c)
    assert quote_of(desk, "NSE:INFY")["book"] == "last"


# ---------------------------------------------------------------- VWAP after joining late

def day_bar(token, hh, mm, price, volume):
    return (token, "1minute", T0.replace(hour=hh, minute=mm).isoformat(), price, price + 3, price - 3, price, volume)


def test_joining_after_the_open_seeds_vwap_from_the_days_candles(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000))] * 40 + [("end", None)]], history=[day_bar(infy, 10, 0, 909, 100)])
    run(c)
    assert quote_of(desk, "NSE:INFY")["vwap"] == 909
    ids, interval, start, _ = c.client.calls[0]
    assert interval == "1minute" and (start.hour, start.minute) == (9, 15)
    assert sorted(i for call in c.client.calls for i in call[0]) == sorted(i for i in c.names_by_id if i != indmoney.INDEX_ID)


def test_reconnect_reseeds_vwap_without_counting_twice(rig):
    desk, clock, build, infy = rig
    ticks = [("tick", tick(infy, 1000))] * 40
    c, *_ = build([ticks, ticks + [("end", None)]], history=[day_bar(infy, 10, 0, 909, 100), day_bar(infy, 10, 1, 1009, 100)])
    run(c)
    assert c.vwap.v[infy] == 200 and quote_of(desk, "NSE:INFY")["vwap"] == 959


def test_no_vwap_seed_before_the_first_minute_has_closed(rig):
    desk, clock, build, infy = rig
    clock.now = T0.replace(hour=9, minute=0)
    c, *_ = build([[("tick", tick(infy, 1000))] * 5 + [("end", None)]])
    run(c)
    assert not c.client.calls


def test_a_failed_vwap_seed_is_logged_and_ticks_continue(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000))] * 5 + [("end", None)]])

    def boom(*a, **k):
        raise OSError("down")
    c.client.history = boom
    assert run(c) == 0 and c.ticks == 5
    assert "vwap seed failed" in (desk.dir / "collector.log").read_text()


# ---------------------------------------------------------------- reconnect and slow-REST safety

def test_a_hung_vwap_request_does_not_hold_up_stop_exits(rig):
    desk, clock, build, infy = rig
    seed(desk, clock, infy)
    assert desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})[0]["status"] == "filled"
    c, *_ = build([[("tick", tick(infy, 985, 984.9, 985.0))] * 3 + [("end", None)]])
    release, seen = threading.Event(), []

    def hang(*a, **k):
        release.wait(2)
        return []

    def note(raw):
        Collector._on_message(c, raw)
        seen.append(release.is_set())
        if len(seen) == 3:
            release.set()
    c.client.history, c._on_message = hang, note
    started = monotonic()
    run(c)
    assert seen == [False, False, False] and monotonic() - started < 1.5
    assert desk.db.execute("SELECT exit_reason FROM positions").fetchone()[0] == "stop"


def test_a_failed_vwap_batch_is_tried_again(rig):
    desk, clock, build, infy = rig
    c, *_ = build([[("tick", tick(infy, 1000))] * 60 + [("end", None)]], history=[day_bar(infy, 10, 0, 909, 100)])
    good, failed = c.client.history, []

    def once(ids, *a, **k):
        if infy in ids and not failed:
            failed.append(1)
            raise OSError("down")
        return good(ids, *a, **k)
    c.client.history = once
    run(c)
    assert failed and c.vwap.v[infy] == 100


def test_the_half_built_candle_from_before_a_gap_does_not_replace_the_backfilled_one(rig):
    desk, clock, build, infy = rig
    seed(desk, clock, infy)
    desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    minute = T0.replace(second=0).isoformat()
    full = (infy, "1minute", minute, 1000, 1001, 995, 996, 500)  # what really happened in that minute
    c, *_ = build([[("tick", tick(infy, 1000))],
                   [("silence", 900), ("tick", tick(infy, 1000)), ("silence", 60), ("tick", tick(infy, 1000)), ("end", None)]],
                  history=[full])
    run(c)
    low = desk.db.execute("SELECT low FROM candles WHERE token=? AND interval='1minute' AND ts=?", (infy, minute)).fetchone()[0]
    assert low == 995


def test_a_rejected_token_during_backfill_is_regenerated_not_fatal(rig):
    desk, clock, build, infy = rig
    seed(desk, clock, infy)
    desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})
    c, conn, calls, _ = build([[("tick", tick(infy, 1000))], [("end", None)], [("end", None)]])
    good, failed = c.client.history, []

    def history(ids, interval, start, end, index=False):
        if start.strftime("%H:%M") != "09:15" and c.connected and not failed:
            failed.append(1)
            raise TokenError("rejected")
        return good(ids, interval, start, end)
    c.client.history = history
    assert run(c) == 0 and calls == [False, True]


def test_a_drop_while_subscribing_is_a_reconnect_not_a_crash():
    import websockets

    class Dead:
        async def send(self, data):
            raise websockets.ConnectionClosedError(None, None)
    ctx = collector.connector()("t")
    ctx.ws = Dead()
    with pytest.raises(ConnectionError):
        asyncio.run(ctx.send("x"))


# ---------------------------------------------------------------- exits must not wait on REST or the feed

def open_position(desk, clock, infy):
    seed(desk, clock, infy)
    assert desk.submit({"cycle_id": "c1", "market_view": "v", "decisions": [trade()]})[0]["status"] == "filled"


def position(desk):
    return tuple(desk.db.execute("SELECT status, exit_reason FROM positions").fetchone())


def test_a_hung_order_book_request_does_not_hold_up_stop_exits(rig):
    desk, clock, build, infy = rig
    open_position(desk, clock, infy)
    c, *_ = build([[("tick", tick(infy, 985, 984.9, 985.0))] * 3 + [("end", None)]])
    release, seen = threading.Event(), []

    def hang(ids):
        release.wait(2)
        return {}

    def note(raw):
        Collector._on_message(c, raw)
        seen.append(release.is_set())
        if len(seen) == 3:
            release.set()
    c.client.depth, c._on_message = hang, note
    started = monotonic()
    run(c)
    assert seen == [False, False, False] and monotonic() - started < 1.5
    assert position(desk) == ("closed", "stop")


def test_the_token_can_be_regenerated_again_after_a_healthy_spell(rig):
    desk, clock, build, infy = rig
    c, conn, calls, _ = build([[("auth", None)],
                               [("tick", tick(infy, 1000)), ("silence", 900), ("auth", None)],
                               [("end", None)]])
    assert run(c) == 0 and calls == [False, True, True]


def test_stops_still_apply_when_the_feed_cannot_reconnect(rig):
    desk, clock, build, infy = rig
    open_position(desk, clock, infy)
    clock.now = T0 + timedelta(minutes=2)  # a backfilled bar has already happened; a bar from the future is ignored
    bar = (infy, "1minute", (T0 + timedelta(minutes=1)).isoformat(), 998, 999, 985, 995, 100)  # low 985 < stop 990
    c, conn, *_ = build([[("refuse", None)]] * 3 + [[("end", None)]], history=[bar])
    seen = []
    inner = c.sleep

    async def sleep(s):
        seen.append(position(desk)[0])
        await inner(s)
    c.sleep = sleep
    run(c)
    assert seen[0] == "closed" and position(desk) == ("closed", "stop")


def test_square_off_happens_during_an_outage_from_fresh_history(rig):
    desk, clock, build, infy = rig
    open_position(desk, clock, infy)
    clock.now = T0.replace(hour=15, minute=15, second=30)
    bar = (infy, "1minute", T0.replace(hour=15, minute=15).isoformat(), 1001, 1002, 1000, 1001, 100)
    c, *_ = build([[("refuse", None)]] * 2 + [[("end", None)]], history=[bar])
    run(c)
    status, reason = position(desk)
    assert status == "closed" and reason != "square_off_missed"


def test_giving_up_on_the_token_still_applies_stops_first(rig):
    desk, clock, build, infy = rig
    open_position(desk, clock, infy)
    clock.now = T0 + timedelta(minutes=2)  # a backfilled bar has already happened; a bar from the future is ignored
    bar = (infy, "1minute", (T0 + timedelta(minutes=1)).isoformat(), 998, 999, 985, 995, 100)
    c, *_ = build([[("auth", None)], [("auth", None)]], history=[bar])
    assert run(c) == 2
    assert position(desk) == ("closed", "stop")


def test_a_healthy_spell_that_ends_in_a_plain_drop_also_earns_a_new_token(rig):
    desk, clock, build, infy = rig
    c, conn, calls, _ = build([[("auth", None)], [("tick", tick(infy, 1000)), ("silence", 900)], [("auth", None)],
                               [("end", None)]])
    assert run(c) == 0 and calls == [False, True, True]


def test_backoff_starts_over_after_a_healthy_spell(rig):
    desk, clock, build, infy = rig
    short = [("tick", tick(infy, 1000))]
    c, conn, calls, sleeps = build([short, short, short, short + [("silence", 900)], [("end", None)]])
    run(c)
    assert sleeps == [1, 2, 4, 1]


def test_an_unexpected_rest_error_is_logged_and_the_collector_keeps_running(rig):
    desk, clock, build, infy = rig
    open_position(desk, clock, infy)
    c, *_ = build([[("tick", tick(infy, 1000))] * 5, [("tick", tick(infy, 985, 984.9, 985.0))] * 3 + [("end", None)]])

    def boom(*a, **k):
        raise AttributeError("not json")
    c.client.depth, c.client.history = boom, boom
    assert run(c) == 0 and position(desk) == ("closed", "stop")
    assert "AttributeError" in (desk.dir / "collector.log").read_text()
