"""Replay of orb15 over stored Kite 15-minute history. Research only: reads the desk database, writes nothing to it.

Rules: the stop wins when one bar touches stop and target (and on the entry bar), entries fill at the break price (or the
bar's open if it gapped through) worse by `slip`, real Zerodha charges at the intended size, point-in-time watchlist
(only data up to that day's 09:15 candle). Limits: today's Nifty 50 list (survivorship), no historical spread.
"""
import sqlite3
from datetime import date
from pathlib import Path

from . import watchlist
from .costs import leg_cost

TIGHT = {"bid": 100.0, "ask": 100.0}


def simulate(plan: dict, bars: list[dict], slip: float, target_r: float | None, cutoff: str, capital: float, confirm: bool = False) -> dict | None:
    """One day's 15-minute bars. Returns the trade, or None if the range never broke before the cutoff."""
    sign = 1 if plan["side"] == "BUY" else -1
    level = plan["or_high"] if sign > 0 else plan["or_low"]
    distance = abs(level - plan["stop"])
    target = level + sign * target_r * distance if target_r else None
    entry = at = None
    armed = False
    for x in bars:
        clock = x["ts"][11:16]
        if entry is None:
            if clock >= cutoff:
                return None
            if clock < "09:30":
                continue
            if confirm:
                if armed:
                    entry, at = x["open"] * (1 + sign * slip), clock
                    fresh = False
                    armed = False
                else:
                    armed = x["close"] > level if sign > 0 else x["close"] < level
                    continue
            elif not (x["high"] > level if sign > 0 else x["low"] < level):
                continue
            else:
                entry = (max(level, x["open"]) if sign > 0 else min(level, x["open"])) * (1 + sign * slip)
                at = clock
                fresh = True
        else:
            fresh = False
        if clock >= "15:15" and not fresh:
            return _close(sign, entry, distance, x["open"], "square_off", slip, at, capital)
        if (x["low"] <= plan["stop"] if sign > 0 else x["high"] >= plan["stop"]):
            worst = min(plan["stop"], x["open"]) if sign > 0 and not fresh else (max(plan["stop"], x["open"]) if sign < 0 and not fresh else plan["stop"])
            return _close(sign, entry, distance, worst, "stop", slip, at, capital)
        if target is not None and not fresh and (x["high"] >= target if sign > 0 else x["low"] <= target):
            return _close(sign, entry, distance, target, "target", slip, at, capital)
        if target is not None and fresh and (x["high"] >= target if sign > 0 else x["low"] <= target):
            continue  # entry bar reached the target but we cannot know it came after the entry
    return None if entry is None else _close(sign, entry, distance, bars[-1]["close"], "square_off", slip, at, capital)


def _close(sign, entry, distance, price, why, slip, at, capital):
    qty = max(1, int(min(capital * 0.01 / distance, capital * 0.20 / entry)))
    out = price * (1 - sign * slip)
    sides = ("BUY", "SELL") if sign > 0 else ("SELL", "BUY")
    costs = leg_cost("EQ", sides[0], qty, entry) + leg_cost("EQ", sides[1], qty, out)
    net = sign * (out - entry) * qty - costs
    return {"why": why, "qty": qty, "net": net, "r": net / (qty * distance), "at": at, "costs": costs}


def summarise(trades: list[dict]) -> dict:
    def part(rows):
        if not rows:
            return {"trades": 0}
        rs = [t["r"] for t in rows]
        mean = sum(rs) / len(rs)
        se = (sum((x - mean) ** 2 for x in rs) / max(1, len(rs) - 1)) ** 0.5 / len(rs) ** 0.5
        return {"trades": len(rs), "avg_r": round(mean, 3), "se": round(se, 3), "t": round(mean / se, 2) if se else 0.0,
                "win_pct": round(sum(x > 0 for x in rs) / len(rs) * 100), "net_rs": round(sum(t["net"] for t in rows))}
    out = part(trades)
    out["by_year"] = {y: part([t for t in trades if t["day"][:4] == y]) for y in sorted({t["day"][:4] for t in trades})}
    return out


def load(db: Path, tokens: dict[str, int], skip=("TMPV",)) -> tuple[dict, list[dict]]:
    c = sqlite3.connect(db)
    def bars(tok):
        return [dict(zip(("ts", "open", "high", "low", "close", "volume"), r)) for r in c.execute(
            "SELECT ts, open, high, low, close, volume FROM candles WHERE token=? AND interval='15minute' ORDER BY ts", (tok,))]
    return {s: bars(t) for s, t in tokens.items() if s not in skip}, bars(256265)


def run(stocks: dict, nifty: dict, variants: dict[str, dict]) -> dict:
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    index = watchlist.sessions(nifty)
    days = sorted(index)[watchlist.RULES["min_sessions"]:]
    results = {name: [] for name in variants}
    for day in days:
        upto = lambda b: [x for x in b if x["ts"][:10] < day or (x["ts"][:10] == day and x["ts"][11:16] == "09:15")]  # noqa: E731,B023
        up_nifty = upto(nifty)
        listed = watchlist.select([watchlist.assess(s, upto(b), up_nifty, TIGHT, date.fromisoformat(day)) for s, b in stocks.items()
                                   if by[s].get(day)])
        first = next((x for x in index[day] if x["ts"][11:16] == "09:15"), None)
        for name, v in variants.items():
            trades = []
            for r in listed:
                if v.get("regime") and first and (first["close"] > first["open"]) != (r["side"] == "BUY"):
                    continue
                t = simulate(r, by[r["symbol"]][day], v["slip"], v["target_r"], v["cutoff"], v["capital"], v.get("confirm", False))
                if t:
                    trades.append({**t, "day": day, "symbol": r["symbol"]})
            results[name] += sorted(trades, key=lambda t: t["at"])[:watchlist.RULES["max_per_day"]]
    return {"days": len(days), "first": days[0], "last": days[-1], "variants": {n: summarise(t) for n, t in results.items()}}
