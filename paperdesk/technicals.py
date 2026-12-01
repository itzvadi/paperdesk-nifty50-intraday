"""Pivot levels and three plain factors from candles. Descriptive only: nothing here places or sizes a trade.

Intraday view: factors on 15-minute candles, pivots from the previous day.
Daily view: factors on daily candles, pivots from the previous week (what Kite's Technicals widget appears to use,
worked back from one BSE screenshot on 2026-12-01). Factor rules are ours, not Kite's.
"""
from datetime import date

NOT_ENOUGH = {"label": "Not enough data", "detail": "", "value": None}


def pivots(high: float, low: float, close: float) -> dict:
    p, span = (high + low + close) / 3, high - low
    levels = {"S3": p - 2 * span, "S2": p - span, "S1": 2 * p - high, "P": p,
              "R1": 2 * p - low, "R2": p + span, "R3": p + 2 * span}
    return {k: round(v, 2) for k, v in levels.items()}


def resample(bars: list[dict], minutes: int) -> list[dict]:
    out: list[dict] = []
    for b in bars:
        slot = f"{b['ts'][:14]}{int(b['ts'][14:16]) // minutes * minutes:02d}"
        if out and out[-1]["slot"] == slot:
            o = out[-1]
            o.update(high=max(o["high"], b["high"]), low=min(o["low"], b["low"]), close=b["close"])
        else:
            out.append({**{k: b[k] for k in ("ts", "open", "high", "low", "close")}, "slot": slot})
    return out


def ema(values: list[float], period: int) -> float:
    out = values[0]
    for v in values[1:]:
        out += (v - out) * 2 / (period + 1)
    return out


def rsi(closes: list[float], period: int = 14) -> float:
    moves = [b - a for a, b in zip(closes, closes[1:])]
    up = sum(max(m, 0) for m in moves[:period]) / period
    down = sum(max(-m, 0) for m in moves[:period]) / period
    for m in moves[period:]:
        up = (up * (period - 1) + max(m, 0)) / period
        down = (down * (period - 1) + max(-m, 0)) / period
    if not down:
        return 100.0 if up else 50.0
    return round(100 - 100 / (1 + up / down), 1)


def factors(bars: list[dict]) -> dict:
    closes = [b["close"] for b in bars]
    out = {"trend": NOT_ENOUGH, "momentum": NOT_ENOUGH, "volatility": NOT_ENOUGH}
    if len(closes) >= 50:
        fast, slow, last = ema(closes, 20), ema(closes, 50), closes[-1]
        label = "Bullish trend" if last > fast > slow else "Bearish trend" if last < fast < slow else "No clear trend"
        out["trend"] = {"label": label, "detail": f"close {last:.2f}, EMA20 {fast:.2f}, EMA50 {slow:.2f}", "value": None}
    if len(closes) >= 15:
        value = rsi(closes)
        label = "Overbought" if value >= 70 else "Oversold" if value <= 30 else "Neutral"
        out["momentum"] = {"label": label, "detail": f"RSI 14 at {value:g}", "value": value}
    if len(closes) >= 20:
        window = closes[-20:]
        mean = sum(window) / 20
        dev = (sum((c - mean) ** 2 for c in window) / 20) ** 0.5
        upper, lower, last = mean + 2 * dev, mean - 2 * dev, closes[-1]
        label = ("Upper-band stretch" if dev and last >= upper else "Lower-band stretch" if dev and last <= lower
                 else "Inside the bands")
        out["volatility"] = {"label": label, "detail": f"20-bar bands {lower:.2f} to {upper:.2f}", "value": None}
    return out


def _span(rows: list[dict], label: str) -> dict:
    return {"label": label, "high": max(r["high"] for r in rows), "low": min(r["low"] for r in rows), "close": rows[-1]["close"]}


def _view(bars: list[dict], source: dict | None) -> dict:
    return {"factors": factors(bars), "from": source,
            "pivots": pivots(source["high"], source["low"], source["close"]) if source else None}


def summary(intraday: list[dict], days: list[dict]) -> dict:
    """intraday: 5 or 15 minute bars; days: daily bars. Both oldest first."""
    if not intraday and not days:
        return {"price": None, "as_of": None, "intraday": _view([], None), "daily": _view([], None)}
    latest = (intraday or days)[-1]
    today = date.fromisoformat(latest["ts"][:10])
    week = lambda b: date.fromisoformat(b["ts"][:10]).isocalendar()[:2]  # noqa: E731
    before = [d for d in days if d["ts"][:10] < today.isoformat()]
    previous_day = None
    if before:
        previous_day = _span(before[-1:], date.fromisoformat(before[-1]["ts"][:10]).strftime("%-d %b"))
    earlier = [d for d in before if week(d) < today.isocalendar()[:2]]
    previous_week = None
    if earlier:
        rows = [d for d in earlier if week(d) == week(earlier[-1])]
        previous_week = _span(rows, "week of " + date.fromisoformat(rows[0]["ts"][:10]).strftime("%-d %b"))
    return {"price": latest["close"], "as_of": latest["ts"], "intraday": _view(resample(intraday, 15), previous_day),
            "daily": _view(days, previous_week)}
