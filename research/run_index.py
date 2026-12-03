"""Research only: index trend and rotation tests on 19 NSE indices that exist as ETFs/index funds (research/data/hist_idx.db).

    python research/run_index.py

Monthly rebalance at the first trading day's OPEN, using signals from the previous close.
  trend_all      each index is held (equal weight of 1/N) while its close is above its 200-day average, else cash
  rotation_top3  hold the 3 strongest indices by 6-month return (last month skipped) that are also above their 200-day average
Benchmarks: buy-and-hold NIFTY 50, and the equal-weight basket of all available indices rebalanced monthly.
Costs: per rebalance, traded fraction x (0.05% slippage + 0.1% STT + exchange + stamp; DP charge ignored), a conservative
equity-delivery estimate; ETF costs may be lower. Cash earns 0. Price indices: dividends (about 1.3% a year) are excluded for
all strategies and benchmarks alike. No tax. Writes research/results-index.json.
"""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "research" / "data"
HOLDOUT_FROM = "2026-06-01"
SIDE = 0.0005 + 0.001 + 0.0000297 * 1.18 + 0.00015 / 2  # slippage + STT + exchange + half the stamp, per side
LOOKBACK, SKIP = 126, 21


def load():
    names = {v: k for k, v in json.loads((DATA / "idx_tokens.json").read_text()).items()}
    c = sqlite3.connect(DATA / "hist_idx.db")
    out = {}
    for tok, name in names.items():
        rows = c.execute("SELECT ts, open, close FROM candles WHERE token=? AND interval='1day' ORDER BY ts", (tok,)).fetchall()
        bad = [i for i, r in enumerate(rows) if not (r[1] and r[1] > 0 and r[2] and r[2] > 0)]
        rows = rows[bad[-1] + 1:] if bad else rows  # zero-price bars in an index's old history: use only data after the last one
        if len(rows) > 400:
            out[name] = {r[0][:10]: {"o": r[1], "c": r[2]} for r in rows}
    return out


def sma(series, n):
    out, s = [None] * len(series), 0.0
    for i, x in enumerate(series):
        s += x
        if i >= n:
            s -= series[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def run(data, mode, top=3):
    dates = sorted(data["NIFTY 50"])  # NIFTY's trading calendar; stray holiday bars in other indices are ignored
    pos = {d: i for i, d in enumerate(dates)}
    closes = {n: [d[x]["c"] if x in d else None for x in dates] for n, d in data.items()}
    # forward-fill closes so every index has a value each day it exists
    for n, cs in closes.items():
        last = None
        for i, v in enumerate(cs):
            if v is None:
                cs[i] = last
            else:
                last = v
    s200 = {n: sma([v or 0 for v in cs], 200) for n, cs in closes.items()}
    starts = {n: next(i for i, v in enumerate(cs) if v) for n, cs in closes.items()}
    firsts = [d for k, d in enumerate(dates) if k > 0 and d[:7] != dates[k - 1][:7]]
    firsts = [d for d in firsts if pos[d] > 260]
    held, rows = {}, []
    for k in range(len(firsts) - 1):
        d0, d1 = firsts[k], firsts[k + 1]
        i0 = pos[d0]
        avail = [n for n in data if starts[n] + 200 < i0 - 1 and d0 in data[n] and d1 in data[n]]
        up = [n for n in avail if closes[n][i0 - 1] > s200[n][i0 - 1]]
        if mode == "trend_all":
            w = {n: 1 / len(avail) for n in up}
        else:
            sc = {n: closes[n][i0 - 1 - SKIP] / closes[n][i0 - 1 - SKIP - LOOKBACK] - 1 for n in up
                  if starts[n] < i0 - 1 - SKIP - LOOKBACK}
            pick = sorted(sc, key=sc.get, reverse=True)[:top]
            w = {n: 1 / top for n in pick}
        traded = sum(abs(w.get(n, 0) - held.get(n, 0)) for n in set(w) | set(held))
        ret = sum(w[n] * (data[n][d1]["o"] / data[n][d0]["o"] - 1) for n in w) - traded * SIDE
        ew = sum(data[n][d1]["o"] / data[n][d0]["o"] - 1 for n in avail) / len(avail)
        nifty = data["NIFTY 50"][d1]["o"] / data["NIFTY 50"][d0]["o"] - 1
        rows.append({"day": d0, "ret": ret, "ew": ew, "nifty": nifty, "invested": sum(w.values())})
        held = w
    return rows


def stats(rets):
    n = len(rets)
    if n < 2:
        return {"months": n}
    eq = peak = 1.0
    dd = 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
    m = sum(rets) / n
    sd = (sum((x - m) ** 2 for x in rets) / (n - 1)) ** 0.5
    return {"months": n, "cagr_pct": round((eq ** (12 / n) - 1) * 100, 1), "sharpe": round(m / sd * 12 ** 0.5, 2) if sd else 0,
            "max_dd_pct": round(dd * 100, 1)}


def cut(rows):
    ex = [r["ret"] - r["nifty"] for r in rows]
    m = sum(ex) / max(1, len(ex))
    sd = (sum((x - m) ** 2 for x in ex) / max(1, len(ex) - 1)) ** 0.5
    return {"strategy": stats([r["ret"] for r in rows]), "nifty50_buy_hold": stats([r["nifty"] for r in rows]),
            "equal_weight_all": stats([r["ew"] for r in rows]),
            "excess_vs_nifty_monthly_pct": round(m * 100, 2), "excess_t": round(m / (sd / len(ex) ** 0.5), 2) if sd else 0,
            "avg_invested": round(sum(r["invested"] for r in rows) / len(rows), 2)}


def by_year(rows):
    out = {}
    for y in sorted({r["day"][:4] for r in rows}):
        rs = [r for r in rows if r["day"][:4] == y]
        f = lambda key: round(((1 + 0) * __import__("math").prod(1 + r[key] for r in rs) - 1) * 100, 1)  # noqa: E731
        out[y] = {"strategy": f("ret"), "nifty": f("nifty")}
    return out


def main():
    data = load()
    out = {"indices": sorted(data), "n": len(data)}
    for mode in ("trend_all", "rotation_top3"):
        rows = run(data, mode)
        out[mode] = {"all": cut(rows), "before_holdout": cut([r for r in rows if r["day"] < HOLDOUT_FROM]),
                     "holdout_last_6m": cut([r for r in rows if r["day"] >= HOLDOUT_FROM]), "by_year": by_year(rows),
                     "first": rows[0]["day"], "last": rows[-1]["day"]}
    (ROOT / "research" / "results-index.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    sys.exit(main())
