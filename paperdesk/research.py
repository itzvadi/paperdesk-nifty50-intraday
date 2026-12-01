"""Rough historical check of orb15 on Yahoo 5-minute bars. Research only: nothing here touches the desk database.

Limits: about 60 days, today's Nifty 50 list (survivorship), no historical spread, and a bar that touches both stop and
target counts as the stop. It can reject an obviously bad idea; it cannot show an edge.
"""
import json
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime

from . import watchlist
from .costs import leg_cost
from .feed import HOST, IST

RISK, MAX_NOTIONAL = 10_000, 200_000


def fifteen(bars: list[dict]) -> list[dict]:
    out: list[dict] = []
    for x in bars:
        slot = f"{x['ts'][:14]}{int(x['ts'][14:16]) // 15 * 15:02d}{x['ts'][16:]}"
        if out and out[-1]["ts"] == slot:
            o = out[-1]
            o.update(high=max(o["high"], x["high"]), low=min(o["low"], x["low"]), close=x["close"],
                     volume=o["volume"] + x["volume"])
        else:
            out.append({**x, "ts": slot})
    return out


def simulate(plan: dict, bars: list[dict], slip: float) -> dict | None:
    """One day's 5-minute bars from 09:30. Returns the trade, or None if the range never broke in time."""
    sign = 1 if plan["side"] == "BUY" else -1
    level = plan["or_high"] if sign > 0 else plan["or_low"]
    entry = None
    for i, x in enumerate(bars):
        clock = x["ts"][11:16]
        if entry is None:
            if clock >= watchlist.RULES["no_entry_after"]:
                return None
            if clock < "09:30" or not (x["high"] > level if sign > 0 else x["low"] < level):
                continue
            raw = max(level, x["open"]) if sign > 0 else min(level, x["open"])
            entry, start, entry_clock = raw * (1 + sign * slip), i, clock
            continue  # the entry bar's own high and low may have come before the fill
        stop_hit = x["low"] <= plan["stop"] if sign > 0 else x["high"] >= plan["stop"]
        target_hit = x["high"] >= plan["target"] if sign > 0 else x["low"] <= plan["target"]
        if clock >= "15:15":
            return _close(plan, sign, entry, level, x["open"], "square_off", slip, entry_clock)
        if stop_hit:
            worst = min(plan["stop"], x["open"]) if sign > 0 else max(plan["stop"], x["open"])
            return _close(plan, sign, entry, level, worst, "stop", slip, entry_clock)
        if target_hit:
            return _close(plan, sign, entry, level, plan["target"], "target", slip, entry_clock)
    if entry is None or len(bars) <= start + 1:
        return None
    return _close(plan, sign, entry, level, bars[-1]["close"], "square_off", slip, entry_clock)


def _close(plan, sign, entry, level, price, why, slip, at):
    distance = abs(level - plan["stop"])
    qty = max(1, int(min(RISK / distance, MAX_NOTIONAL / entry)))
    out = price * (1 - sign * slip)
    sides = ("BUY", "SELL") if sign > 0 else ("SELL", "BUY")
    costs = leg_cost("EQ", sides[0], qty, entry) + leg_cost("EQ", sides[1], qty, out)
    net = sign * (out - entry) * qty - costs
    return {"why": why, "qty": qty, "net": net, "r": net / (qty * distance), "at": at}


def fetch(symbol: str) -> list[dict]:
    url = f"{HOST}{urllib.parse.quote(symbol, safe='')}?interval=5m&range=60d"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
        res = json.load(r)["chart"]["result"][0]
    q, out = res["indicators"]["quote"][0], []
    for i, t in enumerate(res.get("timestamp", [])):
        row = {k: q[k][i] for k in ("open", "high", "low", "close")}
        if None not in row.values():
            out.append({"ts": datetime.fromtimestamp(t, IST).isoformat(), **row, "volume": q["volume"][i] or 0})
    return out


def run(universe: list[str], slips=(0.0003, 0.0006)) -> dict:
    nifty = fifteen(fetch("^NSEI"))
    data, failed = {}, []
    for name in universe:
        try:
            data[name] = fetch(f"{name}.NS")
        except Exception as e:  # noqa: BLE001 - report which names are missing, do not guess them
            failed.append(f"{name}: {type(e).__name__}")
    quarters = {n: fifteen(v) for n, v in data.items()}
    five = {n: watchlist.sessions(v) for n, v in data.items()}
    days = sorted(watchlist.sessions(nifty))[watchlist.RULES["min_sessions"]:]
    tight = {"bid": 100.0, "ask": 100.0}  # no historical spread: assume it passes
    results = {s: [] for s in slips}
    for day in days:
        upto = lambda bars: [x for x in bars if x["ts"][:10] < day or (x["ts"][:10] == day and x["ts"][11:16] == "09:15")]  # noqa: E731,B023
        listed = watchlist.select([watchlist.assess(n, upto(v), upto(nifty), tight, date.fromisoformat(day))
                                   for n, v in quarters.items()])
        for slip in slips:
            trades = [t for t in (simulate(r, five[r["symbol"]].get(day, []), slip) for r in listed) if t]
            results[slip] += [{**t, "day": day} for t in sorted(trades, key=lambda t: t["at"])[:watchlist.RULES["max_per_day"]]]
    return {"days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None, "failed": failed,
            "by_slippage": {f"{s * 100:.2f}% a side": summarise(v, days) for s, v in results.items()}}


def summarise(trades: list[dict], days: list[str]) -> dict:
    def part(rows):
        if not rows:
            return {"trades": 0}
        rs = [t["r"] for t in rows]
        mean = sum(rs) / len(rs)
        sd = (sum((x - mean) ** 2 for x in rs) / max(1, len(rs) - 1)) ** 0.5
        return {"trades": len(rs), "avg_r": round(mean, 3), "std_error": round(sd / len(rs) ** 0.5, 3),
                "win_pct": round(sum(x > 0 for x in rs) / len(rs) * 100), "net_rs": round(sum(t["net"] for t in rows)),
                "stops": sum(t["why"] == "stop" for t in rows), "targets": sum(t["why"] == "target" for t in rows)}
    middle = days[len(days) // 2] if days else ""
    return {"all": part(trades), "first_half": part([t for t in trades if t["day"] < middle]),
            "second_half": part([t for t in trades if t["day"] >= middle])}


if __name__ == "__main__":
    import tomllib
    from pathlib import Path
    cfg = tomllib.loads((Path(__file__).resolve().parents[1] / "config.toml").read_text())
    json.dump(run(cfg["universe"]["equities"]), sys.stdout, indent=1)
