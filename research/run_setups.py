"""Research only: replay intraday setups over ~2.3 years of INDmoney 15-minute candles (research/data/hist15.db).

    python research/run_setups.py SETUP      one of: orb15, orb_all, vwap_pullback, pdh_break, gap_go, gap_fade

Common rules: signal on a closed bar, entry at the NEXT bar's open (no look-ahead) worse by slippage, stop wins a shared
bar, a gap through the stop fills at the open, target 2R, square-off at 15:15, real Zerodha charges at the engine's size
(1% risk, 20% notional cap on 1,000,000), at most 3 entries a day. Slippage 0.05% a side and a 0.10% stress case.
Gate (docs/stock-selection.md): at least 500 trades, average R >= +0.10 and t >= 2, then a holdout (last 6 months) must agree.
Limits: today's Nifty 50 members (survivorship), no historical spread, 15-minute resolution.
Writes research/results-<setup>.json.
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperdesk import replay, watchlist  # noqa: E402

DATA = ROOT / "research" / "data"
HOLDOUT_FROM = "2026-06-01"
CAPITAL = 1_000_000
IDX = 40000001


def load():
    tokens = {k: v for k, v in json.loads((DATA / "tokens.json").read_text()).items() if k != "NIFTY 50"}
    import sqlite3
    c = sqlite3.connect(DATA / "hist15.db")

    def bars(tok):
        return [dict(zip(("ts", "open", "high", "low", "close", "volume"), r)) for r in c.execute(
            "SELECT ts, open, high, low, close, volume FROM candles WHERE token=? AND interval='15minute' ORDER BY ts", (tok,))]
    return {s: bars(t) for s, t in tokens.items() if s != "TMPV"}, bars(IDX)


def walk(sign, bars, i, stop, slip, target_r=2.0):
    """Enter at bars[i] open; return the closed trade (None if the stop distance is outside 0.3-1.0%)."""
    entry = bars[i]["open"] * (1 + sign * slip)
    distance = abs(entry - stop)
    if distance <= 0 or not 0.3 <= distance / entry * 100 <= 1.0 or sign * (entry - stop) <= 0:
        return None
    target = entry + sign * target_r * distance
    at = bars[i]["ts"][11:16]
    for k in range(i, len(bars)):
        x, clock = bars[k], bars[k]["ts"][11:16]
        fresh = k == i
        if clock >= "15:15" and not fresh:
            return replay._close(sign, entry, distance, x["open"], "square_off", slip, at, CAPITAL)
        if (x["low"] <= stop) if sign > 0 else (x["high"] >= stop):
            px = stop if fresh else (min(stop, x["open"]) if sign > 0 else max(stop, x["open"]))
            return replay._close(sign, entry, distance, px, "stop", slip, at, CAPITAL)
        if not fresh and ((x["high"] >= target) if sign > 0 else (x["low"] <= target)):
            return replay._close(sign, entry, distance, target, "target", slip, at, CAPITAL)
    return replay._close(sign, entry, distance, bars[-1]["close"], "square_off", slip, at, CAPITAL)


def vwap_series(bars):
    pv = v = 0.0
    out = []
    for x in bars:
        pv += (x["high"] + x["low"] + x["close"]) / 3 * (x["volume"] or 0)
        v += x["volume"] or 0
        out.append(pv / v if v else x["close"])
    return out


def signal_orb_all(day_bars, prev):
    first = day_bars[0]
    if first["ts"][11:16] != "09:15":
        return None
    sign = 1 if first["close"] > first["open"] else -1
    level = first["high"] if sign > 0 else first["low"]
    stop = first["low"] if sign > 0 else first["high"]
    for i in range(1, len(day_bars) - 1):
        clock = day_bars[i]["ts"][11:16]
        if clock >= "11:30":
            return None
        if (day_bars[i]["close"] > level) if sign > 0 else (day_bars[i]["close"] < level):
            return sign, i + 1, stop
    return None


def signal_vwap_pullback(day_bars, prev):
    vw = vwap_series(day_bars)
    open_px = day_bars[0]["open"]
    for i in range(2, len(day_bars) - 1):
        clock = day_bars[i]["ts"][11:16]
        if clock < "10:00":
            continue
        if clock >= "14:00":
            return None
        x, p = day_bars[i], day_bars[i - 1]
        if p["close"] > vw[i - 1] and x["close"] > open_px and x["low"] <= vw[i] * 1.001 and x["close"] > vw[i] and x["close"] > x["open"]:
            return 1, i + 1, min(x["low"], vw[i])
        if p["close"] < vw[i - 1] and x["close"] < open_px and x["high"] >= vw[i] * 0.999 and x["close"] < vw[i] and x["close"] < x["open"]:
            return -1, i + 1, max(x["high"], vw[i])
    return None


def signal_pdh_break(day_bars, prev):
    if not prev:
        return None
    hi, lo = max(b["high"] for b in prev), min(b["low"] for b in prev)
    for i in range(1, len(day_bars) - 1):
        clock = day_bars[i]["ts"][11:16]
        if clock >= "12:00":
            return None
        x = day_bars[i]
        if x["close"] > hi and day_bars[i - 1]["close"] <= hi:
            return 1, i + 1, x["low"]
        if x["close"] < lo and day_bars[i - 1]["close"] >= lo:
            return -1, i + 1, x["high"]
    return None


SIGNALS = {"orb_all": signal_orb_all, "vwap_pullback": signal_vwap_pullback, "pdh_break": signal_pdh_break}


def run_signal(stocks, nifty, name, slip):
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    days = sorted(watchlist.sessions(nifty))[10:]
    fn, trades = SIGNALS[name], []
    for day in days:
        cands = []
        for s, d in by.items():
            if day not in d:
                continue
            earlier = [k for k in sorted(d) if k < day]
            sig = fn(d[day], d[earlier[-1]] if earlier else None)
            if sig:
                cands.append((sig[1], s, sig))
        for _, s, (sign, i, stop) in sorted(cands)[:3]:
            t = walk(sign, by[s][day], i, stop, slip)
            if t:
                trades.append({**t, "day": day, "symbol": s})
    return trades


def part(rows):
    if not rows:
        return {"trades": 0}
    rs = [t["r"] for t in rows]
    mean = sum(rs) / len(rs)
    se = (sum((x - mean) ** 2 for x in rs) / max(1, len(rs) - 1)) ** 0.5 / len(rs) ** 0.5
    return {"trades": len(rs), "avg_r": round(mean, 3), "t": round(mean / se, 2) if se else 0.0,
            "win_pct": round(sum(x > 0 for x in rs) / len(rs) * 100), "net_rs": round(sum(t["net"] for t in rows))}


def report(trades):
    return {"all": part(trades), "holdout_last_6m": part([t for t in trades if t["day"] >= HOLDOUT_FROM]),
            "before_holdout": part([t for t in trades if t["day"] < HOLDOUT_FROM]),
            "by_year": {y: part([t for t in trades if t["day"][:4] == y]) for y in sorted({t["day"][:4] for t in trades})}}


def main(name):
    stocks, nifty = load()
    out = {"setup": name, "days": len(watchlist.sessions(nifty)), "first": nifty[0]["ts"][:10], "last": nifty[-1]["ts"][:10], "slip": {}}
    for label, slip in (("0.05%", 0.0005), ("0.10%", 0.001)):
        if name == "orb15":
            by_name = replay.run(stocks, nifty, {"v": {"slip": slip, "target_r": 2.0, "cutoff": "11:30", "capital": CAPITAL, "regime": False},
                                                 "nifty_regime": {"slip": slip, "target_r": 2.0, "cutoff": "11:30", "capital": CAPITAL, "regime": True}})
            out["slip"][label] = by_name["variants"]
        elif name in ("gap_go", "gap_fade"):
            out["slip"][label] = replay.run_gaps(stocks, nifty, "go" if name == "gap_go" else "fade", 0.5, slip)
        else:
            out["slip"][label] = report(run_signal(stocks, nifty, name, slip))
    (ROOT / "research" / f"results-{name}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
