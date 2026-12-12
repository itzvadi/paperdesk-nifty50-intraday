"""INDmoney REST client (read-only market data): instrument ids and paged candle history.

`get(path, params)` returns `(status, body)`; the client passes the token as the reserved param `Authorization`, which
the transport (`http_get`) turns into a header. The token never appears in a URL.
"""
import csv
import io
import json
import threading
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .engine import IST
from .indmoney_auth import TokenError

REST = "https://api.indstocks.com"
INDEX_ID = 40000001
BATCH = 5
DEPTH_BATCH = 100
RANGE_DAYS = {**dict.fromkeys(("1minute", "2minute", "3minute", "4minute", "5minute", "10minute", "15minute", "30minute"), 7),
              **dict.fromkeys(("60minute", "120minute", "180minute", "240minute"), 15),
              **dict.fromkeys(("1day", "1week", "1month"), 365)}


def http_get(path: str, params: dict) -> tuple[int, object]:
    q = dict(params)
    headers = {"Authorization": q.pop("Authorization")} if "Authorization" in q else {}
    url = REST + path + ("?" + urllib.parse.urlencode(q) if q else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            raw, status = r.read().decode(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read().decode(errors="replace"), e.code
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw


class Client:
    def __init__(self, token: Callable[[], str], get: Callable[[str, dict], tuple[int, object]] = http_get,
                 sleep: Callable[[float], None] = _time.sleep):
        self.token, self.get, self.sleep = token, get, sleep
        self.pace = threading.Lock()  # one spacing queue for every thread using this client

    def _call(self, path: str, params: dict) -> object:
        for attempt in (0, 1):
            with self.pace:
                self.sleep(0.2)  # the data APIs allow 5 requests a second
            try:
                status, body = self.get(path, {**params, "Authorization": self.token()})
            except TokenError:
                raise
            except Exception:
                if attempt:
                    raise
                continue
            if status == 403:
                raise TokenError("token rejected")
            if status >= 500 and not attempt:
                continue
            if status != 200:
                raise ValueError(f"INDmoney {path} returned HTTP {status}")
            return body
        raise ValueError(f"INDmoney {path} failed")

    def ids(self, names: list[str], cache_dir: Path) -> dict[str, int]:
        cache = Path(cache_dir) / f"instruments-{datetime.now(IST).date().isoformat()}.json"
        table = None
        if cache.exists():
            table = json.loads(cache.read_text())
        if table is None or any(n not in table for n in names):
            body = self._call("/market/instruments", {"source": "equity"})
            table = {r["TRADING_SYMBOL"]: int(r["SECURITY_ID"]) for r in csv.DictReader(io.StringIO(str(body)))
                     if r["EXCH"] == "NSE" and r["SERIES"] == "EQ"}
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(table))
        missing = [n for n in names if n not in table]
        if missing:
            raise ValueError(f"no INDmoney id for: {', '.join(missing)}")
        return {n: table[n] for n in names}

    def depth(self, ids: list[int]) -> dict[int, dict]:
        """Best bid and ask per instrument from the 5-level order book. Instruments with an empty or one-sided book are left out."""
        num = lambda v: float(str(v).replace(",", ""))  # noqa: E731 - INDmoney sends "1,161.50"
        out = {}
        for i in range(0, len(ids), DEPTH_BATCH):
            batch = ids[i:i + DEPTH_BATCH]
            body = self._call("/market/quotes/mkt", {"scrip-codes": ",".join(f"NSE_{x}" for x in batch)})
            for x in batch:
                levels = (((body.get("data") or {}).get(f"NSE_{x}") or {}).get("market_depth") or {}).get(f"NSE_{x}", {}).get("depth") or []
                if not levels:
                    continue
                bid, ask = num(levels[0]["buy"]["price"]), num(levels[0]["sell"]["price"])
                if bid > 0 and ask > 0:
                    out[x] = {"bid": bid, "ask": ask, "bid_qty": int(num(levels[0]["buy"]["quantity"])),
                              "ask_qty": int(num(levels[0]["sell"]["quantity"]))}
        return out

    def history(self, ids: list[int], interval: str, start: datetime, end: datetime, index: bool = False) -> list[tuple]:
        if interval not in RANGE_DAYS:
            raise ValueError(f"unsupported interval {interval}")
        prefix, span, rows = ("NIDX" if index else "NSE"), timedelta(days=RANGE_DAYS[interval]), {}
        lo = start
        while lo < end:
            hi = min(lo + span, end)
            for i in range(0, len(ids), BATCH):
                batch = ids[i:i + BATCH]
                body = self._call(f"/market/historical/{interval}", {
                    "scrip-codes": ",".join(f"{prefix}_{x}" for x in batch),
                    "start_time": int(lo.timestamp() * 1000), "end_time": int(hi.timestamp() * 1000)})
                for x in batch:
                    for c in ((body.get("data") or {}).get(f"{prefix}_{x}") or {}).get("candles") or []:
                        ts = datetime.fromtimestamp(c["ts"], IST).isoformat()
                        rows[(x, ts)] = (x, interval, ts, c["o"], c["h"], c["l"], c["c"], c["v"])
            lo = hi
        return [rows[k] for k in sorted(rows)]
