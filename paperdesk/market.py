"""Parse raw Kite connector replies and judge whether a quote can be traded on."""
import json
from datetime import datetime


def parse(payload) -> tuple[dict, list]:
    """Walk any reply shape (MCP text blocks, search results, option chains)."""
    quotes, instruments = {}, []

    def walk(o):
        if isinstance(o, str):
            if o.lstrip()[:1] in ("{", "["):
                try:
                    walk(json.loads(o))
                except json.JSONDecodeError:
                    pass
        elif isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            if o.get("expiry_date") and o.get("lot_size") and o.get("tradingsymbol"):
                instruments.append(o)
            for k, v in o.items():
                if ":" in str(k) and isinstance(v, dict) and "last_price" in v:
                    quotes[k] = _quote(v)
                else:
                    walk(v)

    walk(payload)
    return {k: q for k, q in quotes.items() if q}, instruments


def candles(payload, request: dict | None) -> list[tuple]:
    """Rows (token, interval, ts, o, h, l, c, volume). A candle reply names no instrument, so the request is needed."""
    if not request or request.get("mode") != "historical":
        return []
    rows = []

    def walk(o):
        if isinstance(o, str) and o.lstrip()[:1] in ("{", "["):
            try:
                walk(json.loads(o))
            except json.JSONDecodeError:
                pass
        elif isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            if {"date", "open", "high", "low", "close"} <= o.keys():
                rows.append((int(request["instrument_token"]), request["interval"], o["date"],
                             o["open"], o["high"], o["low"], o["close"], o.get("volume")))
            else:
                for v in o.values():
                    walk(v)

    walk(payload)
    return rows


def _quote(v: dict) -> dict | None:
    if not v.get("timestamp"):
        return None  # ltp/ohlc replies carry no timestamp, so freshness cannot be proven
    depth = v.get("depth") or {}
    top = lambda side: float((depth.get(side) or [{}])[0].get("price") or 0)  # noqa: E731
    return {"volume": v.get("volume") or 0, "vwap": v.get("average_price") or 0,
            "prev_close": (v.get("ohlc") or {}).get("close") or 0, "high": (v.get("ohlc") or {}).get("high") or 0,
            "low": (v.get("ohlc") or {}).get("low") or 0, "ts": v["timestamp"], "traded": v.get("last_trade_time"), "last": float(v["last_price"]),
            "bid": top("buy"), "ask": top("sell"), "token": v.get("instrument_token")}


def stale(q: dict, now: datetime, max_age: int) -> bool:
    try:
        age = (now - datetime.fromisoformat(q["ts"])).total_seconds()
        traded = q.get("traded")
        old_trade = bool(traded) and traded[:4] > "1" and traded[:10] != now.date().isoformat()
    except (ValueError, TypeError):
        return True
    return old_trade or not -60 <= age <= max_age
