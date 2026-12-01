"""Free Yahoo NIFTY bars for the dashboard chart ONLY.

Unofficial and possibly delayed. Nothing here is written to the desk database, so it can never
price a fill, trigger a stop or inform a decision; those use Kite quotes alone.
"""
import json
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI"
SOURCE = "Yahoo Finance (unofficial, display only)"


def _http(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


def candles(reply: dict, minutes: int = 5) -> list[dict]:
    result = reply["chart"]["result"][0]
    q = result["indicators"]["quote"][0]
    out: list[dict] = []
    for t, o, h, low, c in zip(result.get("timestamp", []), q["open"], q["high"], q["low"], q["close"]):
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
    return out


class Feed:
    def __init__(self, fetch=_http, clock=time.monotonic):
        self.fetch, self.clock = fetch, clock
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def _get(self, query: str, minutes: int, ttl: float) -> dict:
        with self._lock:
            hit = self._cache.get(query)
            if hit and self.clock() - hit[0] < ttl:
                return hit[1]
            try:
                reply = self.fetch(f"{BASE}?{query}")
                meta = reply["chart"]["result"][0]["meta"]
                data = {"candles": candles(reply, minutes), "price": meta.get("regularMarketPrice"),
                        "previous_close": meta.get("chartPreviousClose"), "source": SOURCE, "error": None}
            except Exception as e:  # noqa: BLE001 - show the last good data and say it failed
                old = hit[1] if hit else {"candles": [], "price": None, "previous_close": None, "source": SOURCE}
                data = {**old, "error": f"{type(e).__name__}: {e}"}
            self._cache[query] = (self.clock(), data)
            return data

    def live(self) -> dict:
        return self._get("interval=1m&range=1d", 5, ttl=10)

    def history(self, day: str | None = None) -> dict:
        data = self._get("interval=5m&range=1mo", 5, ttl=900)
        days = sorted({c["ts"][:10] for c in data["candles"]}, reverse=True)
        day = day if day in days else (days[0] if days else None)
        return {**data, "days": days, "day": day, "candles": [c for c in data["candles"] if c["ts"][:10] == day]}
