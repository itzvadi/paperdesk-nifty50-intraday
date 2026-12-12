"""Research only: permutation test on the swing trend_breakout result. Spec: research/prereg-permutation.md.

    python research/run_permutation.py [PERMUTATIONS]      default 200, seed 19

Each stock keeps its first bar, dates and volumes; the per-day return structure (gap, open-high, open-low, open-close) is
shuffled as whole days and the bars rebuilt. trend_breakout is rerun on the shuffled history. Writes
research/results-permutation.json.
"""
import json
import random
import sys

from run_daily import ROOT, load, trend_breakout

SLIP = 0.0005
RECENT_FROM = "2024-01-01"
SEED = 19


def shuffle(bars, rng):
    days = [(b["o"] / a["c"], b["h"] / b["o"], b["l"] / b["o"], b["c"] / b["o"]) for a, b in zip(bars, bars[1:])]
    rng.shuffle(days)
    out, prev = [dict(bars[0])], bars[0]["c"]
    for b, (gap, hi, lo, cl) in zip(bars[1:], days):
        o = prev * gap
        out.append({"d": b["d"], "o": o, "h": o * hi, "l": o * lo, "c": o * cl, "v": b["v"]})
        prev = o * cl
    return out


def p_value(real, permuted):
    return (1 + sum(x >= real for x in permuted)) / (1 + len(permuted))


def avg_r(trades, since=None):
    rows = [t["r"] for t in trades if since is None or t["day"] >= since]
    return (sum(rows) / len(rows)) if rows else 0.0, len(rows)


def main(n=200):
    stocks, _ = load()
    real = trend_breakout(stocks, SLIP)
    real_all, real_recent = avg_r(real), avg_r(real, RECENT_FROM)
    rng = random.Random(SEED)
    perm_all, perm_recent = [], []
    for k in range(n):
        shuffled = {s: shuffle(b, rng) for s, b in stocks.items()}
        t = trend_breakout(shuffled, SLIP)
        perm_all.append(avg_r(t)[0])
        perm_recent.append(avg_r(t, RECENT_FROM)[0])
        if (k + 1) % 20 == 0:
            print(f"{k + 1}/{n} done", flush=True)
    blocks = {f"{y}-{y + 2}": avg_r([t for t in real if str(y) <= t["day"][:4] <= str(y + 2)])
              for y in range(2014, 2027, 3)}
    out = {"permutations": n, "seed": SEED, "slip": SLIP,
           "real": {"all": {"avg_r": round(real_all[0], 3), "trades": real_all[1]},
                    f"since_{RECENT_FROM}": {"avg_r": round(real_recent[0], 3), "trades": real_recent[1]}},
           "permuted": {"all": {"mean": round(sum(perm_all) / n, 3), "max": round(max(perm_all), 3), "p": p_value(real_all[0], perm_all)},
                        f"since_{RECENT_FROM}": {"mean": round(sum(perm_recent) / n, 3), "max": round(max(perm_recent), 3),
                                                 "p": p_value(real_recent[0], perm_recent)}},
           "blocks_3y_real": {k: {"avg_r": round(v[0], 3), "trades": v[1]} for k, v in blocks.items()}}
    (ROOT / "research" / "results-permutation.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
