"""Free Yahoo bars (NIFTY and held stocks) for the dashboard charts and estimates ONLY.

Unofficial and possibly delayed. Nothing here is written to the desk database, so it can never
price a fill, trigger a stop or inform a decision; those use Kite quotes alone.
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
HOST = "https://query1.finance.yahoo.com/v8/finance/chart/"
INDEX = "%5ENSEI"
SOURCE = "Yahoo Finance (unofficial, display only)"


def _http(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def candles(reply: dict, minutes: int = 5) -> list[dict]:
    result = reply["chart"]["result"][0]
    q = result["indicators"]["quote"][0]
    out: list[dict] = []
    stamps = result.get("timestamp", [])
    volumes = q.get("volume") or [None] * len(stamps)
    traded = value = 0.0
    for t, o, h, low, c, v in zip(stamps, q["open"], q["high"], q["low"], q["close"], volumes):
        if None in (o, h, low, c):
            continue
        at = datetime.fromtimestamp(t, IST)
        at = at.replace(minute=at.minute - at.minute % minutes, second=0, microsecond=0)
        o, h, low, c = (round(v, 2) for v in (o, h, low, c))
        if out and out[-1]["ts"] == at.isoformat():
            bar = out[-1]
            bar.update(high=max(bar["high"], h), low=min(bar["low"], low), close=c)
        else:
            out.append({"ts": at.isoformat(), "open": o, "high": h, "low": low, "close": c})
        if v:
            traded += v
            value += v * (h + low + c) / 3
        if traded:  # indices report no volume, so they get no VWAP
            out[-1]["vwap"] = round(value / traded, 2)
    ema = None
    for bar in out:
        ema = bar["close"] if ema is None else ema + (bar["close"] - ema) * 2 / 21
        bar["ema20"] = round(ema, 2)
    return out


class Feed:
    def __init__(self, fetch=_http, clock=time.monotonic):
        self.fetch, self.clock = fetch, clock
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def _get(self, query: str, minutes: int, ttl: float, symbol: str = INDEX) -> dict:
        with self._lock:
            key = f"{symbol}?{query}"
            hit = self._cache.get(key)
            if hit and self.clock() - hit[0] < ttl:
                return hit[1]
            try:
                reply = self.fetch(HOST + key)
                meta = reply["chart"]["result"][0]["meta"]
                data = {"candles": candles(reply, minutes), "price": meta.get("regularMarketPrice"),
                        "previous_close": meta.get("chartPreviousClose"), "price_time": meta.get("regularMarketTime"),
                        "source": SOURCE, "error": None}
            except Exception as e:  # noqa: BLE001 - show the last good data and say it failed
                old = hit[1] if hit else {"candles": [], "price": None, "previous_close": None, "source": SOURCE}
                data = {**old, "error": f"{type(e).__name__}: {e}"}
            self._cache[key] = (self.clock(), data)
            return data

    def live(self, stock: str | None = None) -> dict:
        symbol = urllib.parse.quote(f"{stock}.NS", safe="") if stock else INDEX
        return self._get("interval=1m&range=1d", 5, ttl=10, symbol=symbol)

    def technical_bars(self, symbol: str) -> tuple[dict, dict]:
        """(5-minute bars for a month, daily bars for six months) for a stock or NIFTY / BANKNIFTY."""
        index = {"NIFTY": INDEX, "BANKNIFTY": "%5ENSEBANK"}.get(symbol)
        code = index or urllib.parse.quote(f"{symbol}.NS", safe="")
        return (self._get("interval=5m&range=1mo", 5, ttl=60, symbol=code),
                self._get("interval=1d&range=6mo", 5, ttl=900, symbol=code))

    def history(self, day: str | None = None) -> dict:
        data = self._get("interval=5m&range=1mo", 5, ttl=900)
        days = sorted({c["ts"][:10] for c in data["candles"]}, reverse=True)
        day = day if day in days else (days[0] if days else None)
        return {**data, "days": days, "day": day, "candles": [c for c in data["candles"] if c["ts"][:10] == day]}
