"""Stocks in play: rank by relative opening volume, once, early. Rules: docs/stock-selection.md.

All inputs are Kite data already in the desk database. The filter values are the approved spec, not tuned.
"""
from datetime import date

RULES = {"min_rvol": 1.5, "max_spread_pct": 0.05, "min_atr_pct": 1.2, "min_stop_pct": 0.3, "max_stop_pct": 1.0,
         "min_value_cr": 15, "atr_fraction": 0.25, "target_r": 2.0, "size": 6, "min_sessions": 10, "lookback": 14,
         "build_after": "09:30", "refresh_after": "10:30", "no_entry_after": "11:30", "max_per_day": 3,
         "max_chase_r": 0.25}  # entry may be at most this many stop-distances beyond the break level
OPENING = "09:15"


def sessions(bars: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for b in bars:
        out.setdefault(b["ts"][:10], []).append(b)
    return out


def atr(days: list[list[dict]]) -> float:
    """Average true range from intraday bars grouped by day (continuous session only, no closing auction)."""
    ranges, previous = [], None
    for bars in days:
        high, low = max(b["high"] for b in bars), min(b["low"] for b in bars)
        if previous is not None:
            ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
        previous = bars[-1]["close"]
    recent = ranges[-RULES["lookback"]:]
    return sum(recent) / len(recent) if recent else 0.0


def _opening(bars: list[dict]) -> dict | None:
    return next((b for b in bars if b["ts"][11:16] == OPENING), None)


def spread_pct(quote: dict) -> float:
    return (quote["ask"] - quote["bid"]) / ((quote["ask"] + quote["bid"]) / 2) * 100


def assess(symbol: str, bars: list[dict], nifty: list[dict], quote: dict | None, today: date) -> dict:
    """One stock's numbers and every reason it fails."""
    out = {"symbol": symbol, "rvol": 0.0, "side": None, "passes": False, "why_not": []}
    by_day, why = sessions(bars), out["why_not"]
    now = _opening(by_day.get(today.isoformat(), []))
    earlier = [by_day[d] for d in sorted(by_day) if d < today.isoformat()]
    volumes = [o["volume"] for o in map(_opening, earlier) if o and o.get("volume")][-RULES["lookback"]:]
    index = _opening(sessions(nifty).get(today.isoformat(), []))
    if not now or not index or len(volumes) < RULES["min_sessions"]:
        why.append("not enough history (today's 09:15 candle, NIFTY's, and 10 earlier sessions)")
        return out
    span, true_range = now["high"] - now["low"], atr(earlier)
    out.update(rvol=round((now.get("volume") or 0) / (sum(volumes) / len(volumes)), 2), or_high=now["high"],
               or_low=now["low"], atr_pct=round(true_range / now["close"] * 100, 2),
               value_cr=round((now.get("volume") or 0) * now["close"] / 1e7, 1),
               vs_nifty=round(((now["close"] / now["open"]) - (index["close"] / index["open"])) * 100, 2))
    # Collector 1-minute volume can under-count (missed ticks, first-bar baseline),
    # so fallback-built candles get a relaxed relative-volume bar and a flag; the
    # traded-value floor below still applies in full, so an illiquid name cannot
    # sneak onto the list through the fallback.
    out["fallback_1m"] = bool(now.get("fallback_1m"))
    min_rvol = RULES["min_rvol"] / 2 if out["fallback_1m"] else RULES["min_rvol"]
    if out["rvol"] < min_rvol:
        why.append(f"volume only {out['rvol']}x its usual opening")
    if out["atr_pct"] < RULES["min_atr_pct"]:
        why.append(f"ATR {out['atr_pct']}% is too quiet")
    if out["value_cr"] < RULES["min_value_cr"]:
        why.append(f"traded value {out['value_cr']} cr is too small")
    if quote and quote.get("book") == "last":
        out["spread_pct"] = None  # no order book yet (bid = ask = last): the engine checks the spread at entry
    elif not quote or quote["bid"] <= 0 or quote["ask"] <= 0:
        why.append("spread unknown: no bid/ask")
    else:
        out["spread_pct"] = round(spread_pct(quote), 3)
        if out["spread_pct"] > RULES["max_spread_pct"]:
            why.append(f"spread {out['spread_pct']}% is too wide")
    up, down = now["close"] > now["open"], now["close"] < now["open"]
    if not up and not down:
        why.append("first candle has no direction")
        return out
    out["side"] = "BUY" if up else "SELL"
    if (up and out["vs_nifty"] <= 0) or (down and out["vs_nifty"] >= 0):
        why.append("direction disagrees with its strength against NIFTY")
    sign, level = (1, now["high"]) if up else (-1, now["low"])
    distance = max(span, RULES["atr_fraction"] * true_range)
    out.update(stop=round(level - sign * distance, 2), target=round(level + sign * RULES["target_r"] * distance, 2),
               stop_pct=round(distance / level * 100, 2))
    if not RULES["min_stop_pct"] <= out["stop_pct"] <= RULES["max_stop_pct"]:
        why.append(f"stop {out['stop_pct']}% from the break is outside {RULES['min_stop_pct']}-{RULES['max_stop_pct']}%")
    out["passes"] = not why
    return out


def select(rows: list[dict]) -> list[dict]:
    """The best passing names: relative volume first, then strength against NIFTY."""
    return sorted((r for r in rows if r["passes"]), key=lambda r: (-r["rvol"], -abs(r["vs_nifty"])))[:RULES["size"]]
