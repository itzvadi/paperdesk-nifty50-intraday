"""Research only: orb15 with the opening-range-midpoint stop (india-day-trader-skill idea). Spec: research/prereg-midpoint.md.

    python research/run_midpoint.py

Same point-in-time watchlist, fills and costs as replay.run on research/data/hist15.db. Only the stop and target change.
Writes research/results-midpoint.json.
"""
import json
from datetime import date

from run_setups import CAPITAL, HOLDOUT_FROM, ROOT, load, part

from paperdesk import replay, watchlist


def midpoint(row):
    """Plan with the stop at the middle of the opening range (the break level is the far side)."""
    distance = (row["or_high"] - row["or_low"]) / 2
    level = row["or_high"] if row["side"] == "BUY" else row["or_low"]
    stop = level - distance if row["side"] == "BUY" else level + distance
    return {**row, "stop": round(stop, 4), "stop_pct": distance / level * 100}


def in_band(plan, low, high):
    return low <= plan["stop_pct"] <= high


def listed_by_day(stocks, nifty):
    """Per day: names that pass every filter except the stop-distance band (the band is applied per variant)."""
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    days = sorted(watchlist.sessions(nifty))[watchlist.RULES["min_sessions"]:]
    keep = (watchlist.RULES["min_stop_pct"], watchlist.RULES["max_stop_pct"])
    watchlist.RULES["min_stop_pct"], watchlist.RULES["max_stop_pct"] = 0.0, 1e9
    out = {}
    try:
        for day in days:
            def upto(b, day=day):
                return [x for x in b if x["ts"][:10] < day or (x["ts"][:10] == day and x["ts"][11:16] == "09:15")]
            up_nifty = upto(nifty)
            out[day] = [r for r in (watchlist.assess(s, upto(b), up_nifty, replay.TIGHT, date.fromisoformat(day))
                                    for s, b in stocks.items() if by[s].get(day)) if r["passes"]]
    finally:
        watchlist.RULES["min_stop_pct"], watchlist.RULES["max_stop_pct"] = keep
    return by, out


def trades_for(by, rows_by_day, plan_of, band, target_r, slip):
    out = []
    for day, rows in rows_by_day.items():
        plans = [p for p in map(plan_of, rows) if in_band(p, *band)]
        for p in watchlist.select([{**p, "passes": True} for p in plans]):
            t = replay.simulate(p, by[p["symbol"]][day], slip, target_r, "11:30", CAPITAL)
            if t:
                out.append({**t, "day": day, "symbol": p["symbol"]})
    days = {}
    for t in sorted(out, key=lambda t: (t["day"], t["at"])):
        days.setdefault(t["day"], []).append(t)
    return [t for rows in days.values() for t in rows[: watchlist.RULES["max_per_day"]]]


def main():
    stocks, nifty = load()
    by, rows_by_day = listed_by_day(stocks, nifty)
    lo, hi = watchlist.RULES["min_stop_pct"], watchlist.RULES["max_stop_pct"]
    variants = {
        "control": (lambda r: r, (lo, hi), 2.0),
        "M1 midpoint 1R": (midpoint, (lo, hi), 1.0),
        "M2 midpoint 2R": (midpoint, (lo, hi), 2.0),
        "info M1 no lower band": (midpoint, (0.0, hi), 1.0),
        "info M2 no lower band": (midpoint, (0.0, hi), 2.0),
    }
    out = {}
    for label, slip in (("0.05%", 0.0005), ("0.10%", 0.001)):
        out[label] = {}
        for name, (plan_of, band, target_r) in variants.items():
            t = trades_for(by, rows_by_day, plan_of, band, target_r, slip)
            out[label][name] = {"all": part(t), "holdout_last_6m": part([x for x in t if x["day"] >= HOLDOUT_FROM])}
    (ROOT / "research" / "results-midpoint.json").write_text(json.dumps(out, indent=1))
    for label, rows in out.items():
        print(f"\nslippage {label} a side")
        print(f"{'variant':<24} | trades avgR t win% | last 6m trades avgR")
        for name, v in rows.items():
            a, h = v["all"], v["holdout_last_6m"]
            print(f"{name:<24} | {a['trades']:>5} {a.get('avg_r', '-'):>7} {a.get('t', '-'):>6} {a.get('win_pct', '-'):>3} "
                  f"| {h['trades']:>3} {h.get('avg_r', '-'):>7}")


if __name__ == "__main__":
    main()
