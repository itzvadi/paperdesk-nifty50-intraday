"""INDmoney live-price collector: one WebSocket in, quotes and 1-minute candles out, tick-driven paper exits.

It never places or modifies anything at a broker. Only the engine fills, and only against quotes written here.
The token is passed to `connect` and nowhere else: it is never logged.
"""
import asyncio
import json
import os
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path

from . import indmoney
from .engine import IST, NIFTY
from .indmoney_auth import TokenError

BACKOFF = (1, 2, 4, 8, 16, 30)
SEED_TRIES, SEED_RETRY_SECONDS = 3, 5
HEALTHY = timedelta(minutes=10)  # a connection that lasted this long earns another token regeneration
SUBSCRIBE_MODE = "quote"


class AuthFailure(Exception):
    """The server refused or dropped the connection because of the token."""


def normalize(msg: dict, received: datetime, names_by_id: dict[int, str]) -> tuple[str, dict] | None:
    """One WebSocket message into ("NSE:INFY", engine quote). Field mapping: docs/indmoney-feed.md.

    The quote feed carries open/high/low/close (close is the live price), prev_close and the day's cumulative volume.
    It has no bid, ask or average price: bid and ask are the last price (user decision 2026-12-03) and the collector
    computes the day's VWAP from volume changes.
    """
    data = msg.get("data") if isinstance(msg, dict) else None
    if not isinstance(data, dict) or msg.get("mode") != "quote" or not data.get("close"):
        return None
    try:
        token = int(str(msg["instrument"]).split(":")[-1])
    except (KeyError, ValueError):
        return None
    name = names_by_id.get(token)
    if name is None:
        return None
    ts = datetime.fromtimestamp(msg["timestamp"] / 1000, IST).isoformat() if msg.get("timestamp") else received.isoformat()
    last = float(data["close"])
    return (f"NSE:{name}", {"volume": data.get("volume") or 0, "vwap": 0, "prev_close": data.get("prev_close") or 0,
                            "high": data.get("high") or last, "low": data.get("low") or last, "ts": ts, "traded": ts,
                            "last": last, "bid": last, "ask": last, "token": token})


class MinuteBars:
    """Builds 1-minute candles from ticks. Volume is the change in the day's cumulative volume."""

    def __init__(self):
        self.cur: dict[int, dict] = {}
        self.base: dict[int, float] = {}

    def add(self, token: int, ts: datetime, price: float, cum_volume: float) -> list[tuple]:
        minute, closed = ts.replace(second=0, microsecond=0), []
        c = self.cur.get(token)
        if c and minute > c["minute"]:
            closed.append(self._row(token, c))
            self.base[token] = c["cum"]
            c = None
        if c is None:
            self.base.setdefault(token, cum_volume)
            c = self.cur[token] = {"minute": minute, "o": price, "h": price, "l": price, "c": price, "cum": cum_volume}
        c["h"], c["l"], c["c"] = max(c["h"], price), min(c["l"], price), price
        c["cum"] = max(c["cum"], cum_volume)
        return closed

    def _row(self, token: int, c: dict) -> tuple:
        return (token, "1minute", c["minute"].isoformat(), c["o"], c["h"], c["l"], c["c"], max(0.0, c["cum"] - self.base[token]))

    def flush(self) -> list[tuple]:
        """Current partial bars, for the dashboard."""
        return [self._row(t, c) for t, c in self.cur.items()]


class Vwap:
    """Running sum(price x volume change) / sum(volume change) for feeds that send no average price."""

    def __init__(self):
        self.pv: dict[int, float] = {}
        self.v: dict[int, float] = {}
        self.last: dict[int, float] = {}

    def add(self, token: int, price: float, cum_volume: float) -> float:
        dv = max(0.0, cum_volume - self.last.get(token, cum_volume))
        self.last[token] = max(cum_volume, self.last.get(token, 0))
        self.pv[token] = self.pv.get(token, 0.0) + price * dv
        self.v[token] = self.v.get(token, 0.0) + dv
        return self.pv[token] / self.v[token] if self.v[token] else price

    def seed(self, token: int, rows: list[tuple]) -> None:
        """Restart from the day's REST 1-minute candles (typical price x volume) after joining late or a gap."""
        self.pv[token] = self.v[token] = 0.0
        self.last.pop(token, None)  # the next tick only sets the volume baseline, so the gap is not counted twice
        for r in rows:
            _, _, _, _o, h, lo, c, v = r
            self.pv[token] += (h + lo + c) / 3 * (v or 0)
            self.v[token] += v or 0


class Collector:
    def __init__(self, desk, client: indmoney.Client, token_fn: Callable[..., str], connect: Callable, now: Callable[[], datetime],
                 until: time = time(15, 35), sleep: Callable = asyncio.sleep):
        self.desk, self.client, self.token_fn, self.connect, self.now, self.until, self.sleep = (
            desk, client, token_fn, connect, now, until, sleep)
        self.bars, self.vwap = MinuteBars(), Vwap()
        self.connected_since: datetime | None = None
        self.dirty: dict[str, dict] = {}
        self.pending: list[tuple] = []
        self.ticks, self.last_tick, self.connected = 0, None, False
        self.last_flush = datetime.min.replace(tzinfo=IST)
        self.names_by_id: dict[int, str] = {}
        self.book: dict[str, tuple[float, float, datetime]] = {}  # symbol -> (bid, ask, fetched at)
        self.book_ttl, self.book_every = 10, 2.0
        self.last_book = datetime.min.replace(tzinfo=IST)
        self.heartbeat = desk.dir / "collector.json"
        self.logfile = desk.dir / "collector.log"

    # ------------------------------------------------------------ plumbing

    def log(self, text: str) -> None:
        with self.logfile.open("a") as f:
            f.write(f"{self.now().isoformat(timespec='seconds')} {text}\n")

    def _beat(self) -> None:
        tmp = self.heartbeat.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ts": self.now().isoformat(), "connected": self.connected, "ticks": self.ticks,
                                   "last_tick": self.last_tick.isoformat() if self.last_tick else None}))
        os.replace(tmp, self.heartbeat)

    def _flush(self) -> None:
        n = self.now()
        if (n - self.last_flush).total_seconds() < 1:
            return
        self.last_flush = n
        if self.dirty:
            self.desk.put_quotes(self.dirty)
            self.dirty = {}
        if self.pending:
            self.desk.put_candles(self.pending)
            self.pending = []
        if self.desk._open_rows():
            self.desk.mark()
        self._beat()

    # ------------------------------------------------------------ ticks

    def _on_message(self, raw) -> None:
        received = self.now()
        msg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        if isinstance(msg, str):
            msg = json.loads(msg)
        got = normalize(msg, received, self.names_by_id)
        if not got:
            return
        symbol, q = got
        token = q["token"]
        cum = q.get("volume") or 0
        self._apply_book(symbol, q)
        if not q.get("vwap"):
            q["vwap"] = round(self.vwap.add(token, q["last"], cum), 2)
        self.pending += self.bars.add(token, datetime.fromisoformat(q["ts"]), q["last"], cum)
        self.dirty[symbol] = q
        self.ticks += 1
        self.last_tick = received

    # ------------------------------------------------------------ order book

    def _apply_book(self, symbol: str, q: dict) -> None:
        """Real bid and ask for tracked names while fresh; otherwise the last price stands in and entries are refused."""
        b = self.book.get(symbol)
        if b and (self.now() - b[2]).total_seconds() <= self.book_ttl:
            q["bid"], q["ask"], q["book"] = b[0], b[1], "real"
        else:
            q["bid"] = q["ask"] = q["last"]
            q["book"] = "last"

    def _tracked(self) -> dict[str, int]:
        """Watchlist names and open positions: the only ones that can be entered or exited soon."""
        ids = {v: k for k, v in self.names_by_id.items()}
        symbols = {leg["symbol"] for p in self.desk._open_rows() for leg in json.loads(p["legs"])}
        wl = self.desk.watchlist()
        symbols |= {f"NSE:{x['symbol']}" for x in (wl or {}).get("list", [])}
        return {s: ids[s.split(":")[1]] for s in symbols if s.split(":")[1] in ids}

    async def _refresh_book(self) -> None:
        if (self.now() - self.last_book).total_seconds() < self.book_every:
            return
        self.last_book = self.now()
        tracked = self._tracked()
        if not tracked:
            return
        try:
            got = await asyncio.to_thread(self.client.depth, list(tracked.values()))
        except Exception as e:  # a bad reply must never end the collector: stops depend on it
            self.log(f"order book fetch failed: {type(e).__name__}")
            return
        for symbol, i in tracked.items():
            b = got.get(i)
            if b and b["bid"] <= b["ask"]:
                self.book[symbol] = (b["bid"], b["ask"], self.now())

    # ------------------------------------------------------------ gaps

    def _backfill(self) -> None:
        """Fetch the 1-minute bars missed for open positions and apply their stops.

        While disconnected the latest bar also becomes the quote, so the 15:15 square-off can still fill.
        """
        rows = self.desk._open_rows()
        for p in rows:
            symbol = json.loads(p["legs"])[0]["symbol"]
            token = self.desk._token(symbol)
            if not token:
                continue
            last = self.desk.db.execute("SELECT MAX(ts) AS t FROM candles WHERE token=? AND interval='1minute'", (token,)).fetchone()["t"]
            start = datetime.fromisoformat(last or p["opened_at"]) - timedelta(minutes=1)
            try:
                bars = self.client.history([token], "1minute", start, self.now())
                self.desk.put_candles(bars)
                if bars and not self.connected:
                    self._quote_from_bar(symbol, bars[-1])
            except TokenError:
                raise AuthFailure from None
            except Exception as e:  # as above: log it and go on to mark
                self.log(f"backfill failed: {type(e).__name__}")
        if rows:
            self.desk.mark()

    async def _seed_vwap(self) -> None:
        """Rebuild VWAP for every name. Runs beside the tick loop, so a slow request never delays a stop."""
        ids = [i for i in self.names_by_id if i != indmoney.INDEX_ID]
        queue = [(ids[i:i + indmoney.BATCH], 1) for i in range(0, len(ids), indmoney.BATCH)]
        while queue:
            batch, attempt = queue.pop(0)
            n = self.now()
            try:
                rows = await asyncio.to_thread(self.client.history, batch, "1minute",
                                               n.replace(hour=9, minute=15, second=0, microsecond=0), n)
            except (ValueError, OSError, TokenError) as e:
                self.log(f"vwap seed failed: {type(e).__name__} (attempt {attempt} of {SEED_TRIES})")
                if attempt < SEED_TRIES:
                    queue.append((batch, attempt + 1))
                    await self.sleep(SEED_RETRY_SECONDS)
                continue
            for token in batch:
                mine = [r for r in rows if r[0] == token]
                if mine:
                    self.vwap.seed(token, mine)

    def _quote_from_bar(self, symbol: str, bar: tuple) -> None:
        r = self.desk.db.execute("SELECT data FROM quotes WHERE symbol=?", (symbol,)).fetchone()
        q = json.loads(r["data"]) if r else None
        ts, close = bar[2], bar[6]
        if q and datetime.fromisoformat(ts) > datetime.fromisoformat(q["ts"]):
            self.desk.put_quotes({symbol: {**q, "last": close, "bid": close, "ask": close, "ts": ts, "traded": ts, "book": "last"}})

    def _save_unwritten(self) -> None:
        """Store what the feed built so far, so a later backfill overwrites it with whole candles."""
        if self.dirty:
            self.desk.put_quotes(self.dirty)
        self.desk.put_candles(self.pending + self.bars.flush())
        self.dirty, self.pending, self.bars = {}, [], MinuteBars()

    def _protect_exits(self) -> None:
        """No live feed: apply stops, targets and square-off to open positions from REST candles."""
        self._save_unwritten()
        try:
            self._backfill()
        except AuthFailure:
            self.log("backfill failed: token rejected")
            self.desk.mark()

    # ------------------------------------------------------------ main loop

    async def _session(self, token: str, reconnected: bool) -> None:
        instruments = [f"NSE:{i}" for i in self.names_by_id if i != indmoney.INDEX_ID] + [f"NIDX:{indmoney.INDEX_ID}"]
        async with self.connect(token) as ws:
            await ws.send(json.dumps({"action": "subscribe", "mode": SUBSCRIBE_MODE, "instruments": instruments}))
            self.connected, self.connected_since = True, self.now()
            self.log("connected" + (" (reconnect)" if reconnected else ""))
            if reconnected:
                self._save_unwritten()
                self._backfill()
            seeding = asyncio.create_task(self._seed_vwap()) if self.now().time() >= time(9, 16) else None
            booking = None
            try:
                while self.now().time() < self.until:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        self._on_message(raw)
                    except asyncio.TimeoutError:
                        pass
                    if booking is None or booking.done():
                        if booking:
                            booking.result()  # an unexpected error still surfaces
                        booking = asyncio.create_task(self._refresh_book())  # never awaited here: stops come first
                    self._flush()
                    await asyncio.sleep(0)  # let the seeding task run even when ticks are queued
            finally:
                for task in (seeding, booking):
                    if task:
                        task.cancel()

    def _was_healthy(self) -> bool:
        """Did the session that just ended last long enough to count as working?"""
        return bool(self.connected_since) and self.now() - self.connected_since >= HEALTHY

    async def run(self) -> int:
        try:
            ids = self.client.ids(self.desk.cfg["universe"]["equities"], self.desk.dir)
            self.names_by_id = {v: k for k, v in ids.items()}
            self.names_by_id[indmoney.INDEX_ID] = NIFTY.split(":")[1]
            token = self.token_fn()
        except (TokenError, ValueError) as e:
            self.log(f"startup failed: {e}")
            return 2
        attempt, regenerated, reconnected = 0, False, False
        while self.now().time() < self.until:
            self.connected_since = None
            try:
                await self._session(token, reconnected)
                break
            except AuthFailure:
                self.connected = False
                if self._was_healthy():
                    attempt, regenerated = 0, False
                if regenerated:
                    self.log("token rejected again after one regeneration; stopping")
                    self._protect_exits()
                    return 2
                regenerated = True
                self.log("token rejected; regenerating once")
                try:
                    token = self.token_fn(fresh=True)
                except TokenError as e:
                    self.log(f"could not regenerate: {e}")
                    self._protect_exits()
                    return 2
            except (ConnectionError, OSError, asyncio.TimeoutError) as e:
                self.connected = False
                if self._was_healthy():
                    attempt, regenerated = 0, False
                self.log(f"disconnected: {type(e).__name__}")
                self._protect_exits()
                self._beat()
                await self.sleep(BACKOFF[min(attempt, len(BACKOFF) - 1)])
                attempt += 1
            reconnected = True
        self.connected = False
        self._flush()
        self._beat()
        return 0


def connector(url: str = "wss://ws-prices.indstocks.com/api/v1/ws/prices"):
    """Real WebSocket connect: maps handshake and close errors to AuthFailure or ConnectionError."""
    import websockets

    class _Ctx:
        def __init__(self, token):
            self.token, self.ws = token, None

        async def __aenter__(self):
            try:
                self.ws = await websockets.connect(url, additional_headers={"Authorization": self.token})
            except websockets.InvalidStatus as e:
                if e.response.status_code in (401, 403):
                    raise AuthFailure from None
                raise ConnectionError(f"HTTP {e.response.status_code}") from None
            except (websockets.WebSocketException, OSError) as e:
                raise ConnectionError(type(e).__name__) from None
            return self

        async def send(self, data):
            try:
                await self.ws.send(data)
            except websockets.ConnectionClosed as e:
                raise self._closed(e) from None

        async def recv(self):
            try:
                return await self.ws.recv()
            except websockets.ConnectionClosed as e:
                raise self._closed(e) from None

        @staticmethod
        def _closed(e) -> Exception:
            reason = (e.rcvd.reason if e.rcvd else "") or ""
            if e.rcvd and (e.rcvd.code in (1008, 4001, 4003) or any(w in reason.lower() for w in ("auth", "token", "unauthor"))):
                return AuthFailure()
            return ConnectionError("closed")

        async def __aexit__(self, *exc):
            if self.ws:
                await self.ws.close()

    return _Ctx


def run_collect(open_desk, until: str | None) -> int:
    from .cli import data_dir, token_manager
    desk, mgr = open_desk(), token_manager()
    hh, mm = (until or "15:35").split(":")

    def token_fn(fresh: bool = False) -> str:
        return mgr.refresh() if fresh else mgr.token()

    c = Collector(desk, indmoney.Client(mgr.token), token_fn, connector(), lambda: datetime.now(IST), time(int(hh), int(mm)))
    Path(data_dir()).mkdir(parents=True, exist_ok=True)
    return asyncio.run(c.run())
