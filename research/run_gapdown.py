"""Research only: buy a gap down, sell the same day. Spec and pass mark: research/prereg-gapdown.md.

    python research/run_gapdown.py

Reads research/data/hist15.db and hist1d.db, writes research/results-gapdown.json.
"""
import json
import sqlite3

from run_setups import HOLDOUT_FROM, ROOT

from paperdesk.costs import leg_cost

DATA = ROOT / "research" / "data"
NOTIONAL = 200_000
MIN_GAP, MAX_GAP = 0.01, 0.15


def gap_down(open15: float, open_day: float, prev_close: float) -> float | None:
    """The gap as a fraction (negative) if it qualifies and the two data sets agree, else None."""
    if not prev_close or abs(open15 / open_day - 1) > 0.01:
        return None
    gap = open15 / prev_close - 1
    return gap if -MAX_GAP <= gap <= -MIN_GAP else None


def prices(day: list[dict], entry_at: str, stop_frac: float | None) -> tuple[float, float] | None:
    """(entry, exit) before slippage: buy at the open of `entry_at`, sell at the 15:15 open or the stop."""
    bars = {b["ts"][11:16]: b for b in day}
    if entry_at not in bars or "15:15" not in bars:
        return None
    entry = bars[entry_at]["open"]
    if stop_frac:
        stop = entry * (1 - stop_frac)
        for b in day:
            if entry_at <= b["ts"][11:16] < "15:15" and b["low"] <= stop:
                return entry, min(stop, b["open"])
    return entry, bars["15:15"]["open"]


def net_return(entry: float, out: float, slip: float) -> float:
    bought, sold = entry * (1 + slip), out * (1 - slip)
    qty = max(1, int(NOTIONAL / bought))
    costs = leg_cost("EQ", "BUY", qty, bought) + leg_cost("EQ", "SELL", qty, sold)
    return ((sold - bought) * qty - costs) / (bought * qty)


def top(rows: list[dict], n: int) -> list[dict]:
    days: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["day"], r["gap"])):
        days.setdefault(r["day"], []).append(r)
    return [r for d in days.values() for r in d[:n]]


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def summarise(rows: list[dict]) -> dict:
    """t is computed on each day's average: gap-downs on one day move together."""
    if not rows:
        return {"trades": 0, "days": 0, "avg_pct": 0.0, "t": 0.0, "win_pct": 0, "profit_factor": 0.0, "by_year": {},
                "holdout_avg_pct": 0.0}
    days: dict[str, list[float]] = {}
    for r in rows:
        days.setdefault(r["day"], []).append(r["ret"])
    daily = [_mean(v) for v in days.values()]
    mean = _mean(daily)
    spread = (sum((x - mean) ** 2 for x in daily) / max(1, len(daily) - 1)) ** 0.5
    rets = [r["ret"] for r in rows]
    lost = -sum(x for x in rets if x < 0)
    years = sorted({r["day"][:4] for r in rows})
    return {"trades": len(rows), "days": len(daily), "avg_pct": round(_mean(rets) * 100, 3),
            "t": round(mean / (spread / len(daily) ** 0.5), 2) if spread else 0.0,
            "win_pct": round(sum(x > 0 for x in rets) / len(rets) * 100),
            "profit_factor": round(sum(x for x in rets if x > 0) / lost, 2) if lost else 0.0,
            "by_year": {y: round(_mean([r["ret"] for r in rows if r["day"][:4] == y]) * 100, 3) for y in years},
            "holdout_avg_pct": round(_mean([r["ret"] for r in rows if r["day"] >= HOLDOUT_FROM]) * 100, 3)}


def gate(base: dict, stress: dict) -> dict:
    checks = {"500 trades": base["trades"] >= 500, "+0.10% a trade": base["avg_pct"] >= 0.10, "t >= 2": base["t"] >= 2,
              "every year positive": all(v > 0 for v in base["by_year"].values()),
              "last 6 months positive": base["holdout_avg_pct"] > 0, "positive at 0.10% slippage": stress["avg_pct"] > 0}
    return {"checks": checks, "pass": all(checks.values())}


def load():
    tokens = json.loads((DATA / "tokens.json").read_text())
    fifteen, daily = (sqlite3.connect(f"file:{DATA / name}?mode=ro", uri=True) for name in ("hist15.db", "hist1d.db"))
    out = {}
    for name, token in tokens.items():
        if name in ("NIFTY 50", "TMPV"):
            continue
        days: dict[str, list[dict]] = {}
        for ts, o, low, c in fifteen.execute("SELECT ts, open, low, close FROM candles WHERE token=? AND interval='15minute' "
                                             "ORDER BY ts", (token,)):
            days.setdefault(ts[:10], []).append({"ts": ts, "open": o, "low": low, "close": c})
        rows = daily.execute("SELECT ts, open, close FROM candles WHERE token=? AND interval='1day' ORDER BY ts", (token,))
        out[name] = (days, [(ts[:10], o, c) for ts, o, c in rows])
    return out


def intraday_rows(data, entry_at: str, stop_frac: float | None, slip: float) -> list[dict]:
    rows = []
    for name, (days, daily) in data.items():
        for (_, _, prev_close), (day, open_day, _) in zip(daily, daily[1:]):
            bars = days.get(day)
            if not bars or bars[0]["ts"][11:16] != "09:15":
                continue
            gap = gap_down(bars[0]["open"], open_day, prev_close)
            got = gap is not None and prices(bars, entry_at, stop_frac)
            if got:
                rows.append({"day": day, "symbol": name, "gap": gap, "ret": net_return(*got, slip)})
    return rows


def daily_rows(data, slip: float) -> list[dict]:
    """The source's rule: buy the daily open, sell the daily close, every signal."""
    rows = []
    for name, (_, daily) in data.items():
        for (_, _, prev_close), (day, o, c) in zip(daily, daily[1:]):
            gap = gap_down(o, o, prev_close)
            if gap is not None:
                rows.append({"day": day, "symbol": name, "gap": gap, "ret": net_return(o, c, slip)})
    return rows


def main():
    data = load()
    out = {}
    for label, slip in (("0.05%", 0.0005), ("0.10%", 0.001)):
        out[label] = {
            "gate variant: 09:30, top 3": summarise(top(intraday_rows(data, "09:30", None, slip), 3)),
            "info: 09:15 open, top 3": summarise(top(intraday_rows(data, "09:15", None, slip), 3)),
            "info: 09:30, all signals": summarise(intraday_rows(data, "09:30", None, slip)),
            "info: 09:30, top 3, 1% stop": summarise(top(intraday_rows(data, "09:30", 0.01, slip), 3)),
            "info: daily open to close, 2013 on": summarise(daily_rows(data, slip)),
        }
    name = "gate variant: 09:30, top 3"
    out["gate"] = gate(out["0.05%"][name], out["0.10%"][name])
    (ROOT / "research" / "results-gapdown.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
