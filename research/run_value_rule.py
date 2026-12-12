"""Research only: does the engine's "traded value today >= N crore" entry rule help orb15?

    python research/run_value_rule.py

Same point-in-time watchlist and fills as replay.run, on research/data/hist15.db. With 15-minute bars the value traded
at the instant of the break is unknown, so two readings bracket it:
  strict  = bars completed before the entry bar (what had certainly traded)
  lenient = those bars plus the whole entry bar
A blocked break is a lost trade (no later retry). The rule is applied before the 3-a-day cap.
Writes research/results-value_rule.json.
"""
import json
from datetime import date

from run_setups import CAPITAL, HOLDOUT_FROM, ROOT, load, part

from paperdesk import replay, watchlist

LEVELS = (0, 25, 50, 75, 100, 150, 200)


def value_cr(bars, at, include_entry_bar):
    rows = [x for x in bars if x["ts"][11:16] < at or (include_entry_bar and x["ts"][11:16] == at)]
    return sum((x["high"] + x["low"] + x["close"]) / 3 * (x["volume"] or 0) for x in rows) / 1e7


def candidates(stocks, nifty, slip):
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    days = sorted(watchlist.sessions(nifty))[watchlist.RULES["min_sessions"]:]
    out = []
    for day in days:
        def upto(b, day=day):
            return [x for x in b if x["ts"][:10] < day or (x["ts"][:10] == day and x["ts"][11:16] == "09:15")]
        up_nifty = upto(nifty)
        listed = watchlist.select([watchlist.assess(s, upto(b), up_nifty, replay.TIGHT, date.fromisoformat(day))
                                   for s, b in stocks.items() if by[s].get(day)])
        for r in listed:
            bars = by[r["symbol"]][day]
            t = replay.simulate(r, bars, slip, 2.0, "11:30", CAPITAL)
            if t:
                out.append({**t, "day": day, "symbol": r["symbol"], "strict": value_cr(bars, t["at"], False),
                            "lenient": value_cr(bars, t["at"], True)})
    return out


def capped(trades):
    days = {}
    for t in sorted(trades, key=lambda t: (t["day"], t["at"])):
        days.setdefault(t["day"], []).append(t)
    return [t for rows in days.values() for t in rows[:watchlist.RULES["max_per_day"]]]


def main():
    stocks, nifty = load()
    out = {}
    for label, slip in (("0.05%", 0.0005), ("0.10%", 0.001)):
        rows = candidates(stocks, nifty, slip)
        out[label] = {}
        for reading in ("strict", "lenient"):
            out[label][reading] = {}
            for level in LEVELS:
                kept = capped([t for t in rows if t[reading] >= level])
                out[label][reading][level] = {
                    "kept": part(kept), "blocked": part([t for t in rows if t[reading] < level]),
                    "kept_holdout": part([t for t in kept if t["day"] >= HOLDOUT_FROM])}
    (ROOT / "research" / "results-value_rule.json").write_text(json.dumps(out, indent=1))
    for label, readings in out.items():
        for reading, levels in readings.items():
            print(f"\nslippage {label} a side, {reading}")
            print("level | kept trades avgR t win% | blocked trades avgR | last-6-months trades avgR")
            for level, v in levels.items():
                k, b, h = v["kept"], v["blocked"], v["kept_holdout"]
                print(f"{level:>5} | {k['trades']:>4} {k.get('avg_r', '-'):>7} {k.get('t', '-'):>6} {k.get('win_pct', '-'):>3} "
                      f"| {b['trades']:>4} {b.get('avg_r', '-'):>7} | {h['trades']:>3} {h.get('avg_r', '-'):>7}")


if __name__ == "__main__":
    main()
