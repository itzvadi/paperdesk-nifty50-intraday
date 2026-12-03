"""Research only: daily-bar swing and rotation tests on the Nifty 50 universe (research/data/hist1d.db).

    python research/run_daily.py SETUP     one of: trend_breakout, dip_buy, momentum

Delivery costs (Zerodha, equity delivery): brokerage 0, STT 0.1% both sides, exchange 0.00297% + 18% GST, stamp 0.015% on
buys, DP charge 15.34 rupees per sell, on a Rs 100,000 position. Slippage 0.05% a side (0.10% stress). Signals use closed
daily bars; fills are at the NEXT open (stops fill at the stop, or the open if it gapped through).
Gate for the trade setups: >= 300 trades, average R >= +0.10 and t >= 2, and the last 6 months must not contradict it.
Momentum is portfolio-level: judged against the equal-weight portfolio of the same 50 names (same survivorship bias).
Limits: today's Nifty 50 members only (survivorship bias flatters every long-only strategy), no taxes, no gaps/halts.
Writes research/results-daily-<setup>.json.
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "research" / "data"
HOLDOUT_FROM = "2026-06-01"
SIZE = 100_000
IDX = 40000001


def load():
    tokens = json.loads((DATA / "tokens.json").read_text())
    c = sqlite3.connect(DATA / "hist1d.db")

    def bars(tok):
        rows = c.execute("SELECT ts, open, high, low, close, volume FROM candles WHERE token=? AND interval='1day' ORDER BY ts", (tok,))
        return [{"d": r[0][:10], "o": r[1], "h": r[2], "l": r[3], "c": r[4], "v": r[5]} for r in rows]
    stocks = {n: bars(t) for n, t in tokens.items() if n not in ("NIFTY 50", "TMPV")}
    return {n: b for n, b in stocks.items() if len(b) > 300}, bars(IDX)


def side_cost(buy: bool) -> float:
    """One side of a delivery trade as a fraction of turnover (excluding slippage)."""
    txn = 0.0000297 * 1.18
    return 0.001 + txn + (0.00015 if buy else 0.0) + (0.0 if buy else 15.34 / SIZE)


def sma(xs, n):
    out, s = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def rsi2(closes):
    out, ag, al = [None] * len(closes), 0.0, 0.0
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        g, ls = max(ch, 0.0), max(-ch, 0.0)
        if i <= 2:
            ag, al = ag + g / 2, al + ls / 2
        else:
            ag, al = (ag + g) / 2, (al + ls) / 2  # Wilder smoothing with period 2
        if i >= 2:
            out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr(bars, n=14):
    out, prev = [None] * len(bars), None
    trs = []
    for i, b in enumerate(bars):
        tr = b["h"] - b["l"] if prev is None else max(b["h"] - b["l"], abs(b["h"] - prev), abs(b["l"] - prev))
        trs.append(tr)
        prev = b["c"]
        if i >= n:
            out[i] = sum(trs[i - n + 1:i + 1]) / n
    return out


def finish(entry_px, exit_px, risk_pct, slip, d0, d1, why, name):
    buy, sell = entry_px * (1 + slip), exit_px * (1 - slip)
    net = sell / buy - 1 - side_cost(True) - side_cost(False)
    risk = max(risk_pct, 0.01)
    return {"day": d0, "exit": d1, "why": why, "symbol": name, "net_pct": net * 100, "r": net / risk, "days": 0}


def trend_breakout(stocks, slip):
    trades = []
    for name, b in stocks.items():
        c, lo = [x["c"] for x in b], [x["l"] for x in b]
        s200, i, n = sma(c, 200), 200, len(b)
        while i < n - 2:
            if c[i] > max(c[i - 50:i]) and c[i] > s200[i]:
                e = b[i + 1]["o"]
                stop = min(lo[i - 19:i + 1])
                risk = (e - stop) / e
                if risk <= 0:
                    i += 1
                    continue
                j, done = i + 1, None
                while j < n:
                    stop = max(stop, min(lo[j - 20:j]))
                    if b[j]["l"] <= stop:
                        done = (min(stop, b[j]["o"]), "stop")
                        break
                    j += 1
                if done is None:
                    done = (b[-1]["c"], "open")
                    j = n - 1
                t = finish(e, done[0], risk, slip, b[i + 1]["d"], b[j]["d"], done[1], name)
                trades.append(t)
                i = j + 1
            else:
                i += 1
    return trades


def dip_buy(stocks, slip):
    trades = []
    for name, b in stocks.items():
        c = [x["c"] for x in b]
        s200, s5, r2, a14, i, n = sma(c, 200), sma(c, 5), rsi2(c), atr(b), 200, len(b)
        while i < n - 2:
            if c[i] > s200[i] and r2[i] is not None and r2[i] < 10 and a14[i]:
                e = b[i + 1]["o"]
                stop = e - 2 * a14[i]
                risk = (e - stop) / e
                j, done = i + 1, None
                while j < min(n, i + 12):
                    if b[j]["l"] <= stop:
                        done = (min(stop, b[j]["o"]), "stop")
                        break
                    if c[j] > s5[j] and j > i + 1:
                        done = (b[j + 1]["o"] if j + 1 < n else c[j], "target")
                        j = min(j + 1, n - 1)
                        break
                    j += 1
                if done is None:
                    j = min(j, n - 1)
                    done = (b[j]["c"], "time")
                trades.append(finish(e, done[0], risk, slip, b[i + 1]["d"], b[j]["d"], done[1], name))
                i = j + 1
            else:
                i += 1
    return trades


def part(rows):
    if not rows:
        return {"trades": 0}
    rs = [t["r"] for t in rows]
    mean = sum(rs) / len(rs)
    se = (sum((x - mean) ** 2 for x in rs) / max(1, len(rs) - 1)) ** 0.5 / len(rs) ** 0.5
    return {"trades": len(rs), "avg_r": round(mean, 3), "t": round(mean / se, 2) if se else 0.0,
            "win_pct": round(sum(x > 0 for x in rs) / len(rs) * 100), "avg_net_pct": round(sum(t["net_pct"] for t in rows) / len(rows), 2)}


def report(trades):
    return {"all": part(trades), "before_holdout": part([t for t in trades if t["day"] < HOLDOUT_FROM]),
            "holdout_last_6m": part([t for t in trades if t["day"] >= HOLDOUT_FROM]),
            "by_year": {y: part([t for t in trades if t["day"][:4] == y]) for y in sorted({t["day"][:4] for t in trades})}}


def momentum(stocks, nifty, slip, top=10, lookback=126, skip=21):
    """Monthly rebalance: top `top` names by 6-month return (skipping the last month), cash when NIFTY < its 200-day average."""
    dates = sorted({x["d"] for x in nifty})
    px = {n: {x["d"]: x for x in b} for n, b in stocks.items()}
    ncl = {x["d"]: x["c"] for x in nifty}
    n200 = dict(zip([x["d"] for x in nifty], sma([x["c"] for x in nifty], 200)))
    first = [d for k, d in enumerate(dates) if k > 0 and d[:7] != dates[k - 1][:7]]
    first = [d for d in first if dates.index(d) > lookback + skip + 5]
    held, rows = set(), []
    for k in range(len(first) - 1):
        d0, d1 = first[k], first[k + 1]
        ix = dates.index(d0)
        regime = n200.get(dates[ix - 1]) is not None and ncl[dates[ix - 1]] > n200[dates[ix - 1]]
        scores = {}
        for n, p in px.items():
            a, b = dates[ix - 1 - skip], dates[ix - 1 - skip - lookback]
            if a in p and b in p and d0 in p and d1 in p:
                scores[n] = p[a]["c"] / p[b]["c"] - 1
        pick = set(sorted(scores, key=scores.get, reverse=True)[:top]) if regime else set()
        bought, sold = len(pick - held) / top, len(held - pick) / top
        rets = [px[n][d1]["o"] / px[n][d0]["o"] - 1 for n in pick]
        r = sum(rets) / len(rets) if rets else 0.0
        r -= bought * (slip + side_cost(True)) + sold * (slip + side_cost(False))
        ew = [px[n][d1]["o"] / px[n][d0]["o"] - 1 for n in px if d0 in px[n] and d1 in px[n]]
        bench = sum(ew) / len(ew)
        rows.append({"day": d0, "ret": r, "ew": bench, "nifty": ncl[d1] / ncl[d0] - 1, "in": bool(pick)})
        held = pick
    return rows


def stats(rets, ann=12):
    n = len(rets)
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
    m = sum(rets) / n
    sd = (sum((x - m) ** 2 for x in rets) / max(1, n - 1)) ** 0.5
    return {"months": n, "cagr_pct": round((eq ** (ann / n) - 1) * 100, 1), "sharpe": round(m / sd * ann ** 0.5, 2) if sd else 0,
            "max_dd_pct": round(dd * 100, 1)}


def momentum_report(rows):
    ex = [r["ret"] - r["ew"] for r in rows]
    m = sum(ex) / len(ex)
    sd = (sum((x - m) ** 2 for x in ex) / max(1, len(ex) - 1)) ** 0.5
    def cut(rs):
        return {"strategy": stats([r["ret"] for r in rs]), "equal_weight_50": stats([r["ew"] for r in rs]),
                "nifty": stats([r["nifty"] for r in rs]), "months_invested": sum(r["in"] for r in rs)}
    return {"all": cut(rows), "excess_vs_equal_weight_monthly_pct": round(m * 100, 2),
            "excess_t": round(m / (sd / len(ex) ** 0.5), 2) if sd else 0,
            "before_holdout": cut([r for r in rows if r["day"] < HOLDOUT_FROM]),
            "holdout_last_6m": cut([r for r in rows if r["day"] >= HOLDOUT_FROM])}


def main(name):
    stocks, nifty = load()
    out = {"setup": name, "names": len(stocks), "first": nifty[0]["d"], "last": nifty[-1]["d"], "slip": {}}
    for label, slip in (("0.05%", 0.0005), ("0.10%", 0.001)):
        if name == "momentum":
            out["slip"][label] = momentum_report(momentum(stocks, nifty, slip))
        else:
            out["slip"][label] = report({"trend_breakout": trend_breakout, "dip_buy": dip_buy}[name](stocks, slip))
    (ROOT / "research" / f"results-daily-{name}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
