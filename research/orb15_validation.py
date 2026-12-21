"""Research only: orb15 validation experiment. Reads candles, writes research/orb15-validation-*.json. No desk writes, no orders.

    python research/orb15_validation.py baseline     recompute the baseline (task 4) and live-vs-replay (task 5)
    python research/orb15_validation.py variants     run the pre-registered variants (task 7); refuses unless the
                                                     pre-registration file is committed, and records its commit hash

The live thresholds are never touched: a variant overrides ``watchlist.RULES`` inside ``mock.patch.dict`` for one
replay, then the original values come back. Rules of the replay are those of ``paperdesk.replay.simulate`` (stop wins a
shared bar, entry at the break or the bar's open, 0.05% slippage a side, Zerodha charges at the engine's sizing).
Universe: today's Nifty 50 list in research/data/tokens.json (survivorship bias: no point-in-time membership exists here).
"""
import json
import math
import os
import random
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperdesk import replay, watchlist  # noqa: E402

DATA = ROOT / "research" / "data"
DESK = Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db"))
PREREG = ROOT / "docs" / "research" / "orb15-validation-preregistration.md"
CAPITAL = 1_000_000
TIGHT = {"bid": 100.0, "ask": 100.0}
INDEX = 40000001
SLIP = 0.0005
DEV_END, HOLDOUT_FROM = "2025-12-31", "2026-01-01"


# ---------------------------------------------------------------- data
def load(extend_from_desk: bool = True):
    """15-minute bars: hist15.db (to 2026-12-02), extended with the desk database for the same tokens."""
    tokens = {k: v for k, v in json.loads((DATA / "tokens.json").read_text()).items() if k not in ("NIFTY 50", "TMPV")}
    cols = ("ts", "open", "high", "low", "close", "volume")
    h = sqlite3.connect(DATA / "hist15.db")
    d = sqlite3.connect(DESK) if extend_from_desk else None

    def bars(token):
        rows = {r[0]: dict(zip(cols, r)) for r in h.execute(
            "SELECT ts,open,high,low,close,volume FROM candles WHERE token=? AND interval='15minute'", (token,))}
        if d is not None:
            for r in d.execute("SELECT ts,open,high,low,close,volume FROM candles WHERE token=? AND interval='15minute'", (token,)):
                rows.setdefault(r[0], dict(zip(cols, r)))  # the older file wins where both exist (they agree on overlap)
        return [rows[k] for k in sorted(rows)]
    return {s: bars(t) for s, t in tokens.items()}, bars(INDEX)


def months(first: str, last: str) -> float:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    return max((b - a).days / 30.4375, 1e-9)


# ---------------------------------------------------------------- replay with detail

LOOKBACK_SESSIONS = 40  # assess() needs 14 valid opening volumes and 15 sessions for ATR; 40 leaves room for skipped sessions


def upto_fast(sess: dict, bars: list[dict], day: str) -> list[dict]:
    """Only data available at the 09:30 build of ``day``: earlier sessions plus that day's 09:15 candle (no later bars)."""
    earlier = [d for d in sorted(sess) if d < day][-LOOKBACK_SESSIONS:]
    out = [x for d in earlier for x in sess[d]]
    return out + [x for x in sess.get(day, []) if x["ts"][11:16] == "09:15"]

def classify(row: dict) -> dict:
    """Which pre-registered gates a name passed, from the checks assess() stored (None = not evaluated)."""
    checks = {c["name"]: c["passed"] for c in row["rvol_diag"].get("checks", [])}
    why = " | ".join(row["why_not"])
    return {"rvol": checks.get("rvol"), "value": checks.get("value_cr"), "atr": checks.get("atr_pct"),
            "direction": None if "no direction" in why or "not enough history" in why else "disagrees" not in why,
            "stop": None if "stop_pct_min" not in checks else checks["stop_pct_min"] and checks["stop_pct_max"],
            "passes": row["passes"]}


def replay_detail(stocks, nifty, overrides=None, cutoff="11:30", start="09:30", days=None):
    """Replay orb15 day by day. ``start`` is the earliest clock an entry may be taken (the baseline lists at 09:31, so 09:30)."""
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    index = watchlist.sessions(nifty)
    all_days = sorted(index)[watchlist.RULES["min_sessions"]:]
    days = [d for d in all_days if (days is None or d in days)]
    trades, per_day, funnel = [], {}, defaultdict(int)
    with mock.patch.dict(watchlist.RULES, overrides or {}):
        for day in days:
            up_nifty = upto_fast(index, nifty, day)
            rows = [watchlist.assess(s, upto_fast(by[s], stocks[s], day), up_nifty, TIGHT, date.fromisoformat(day))
                    for s in stocks if by[s].get(day)]
            seq = {"assessed": len(rows)}
            alive = rows
            for name in ("rvol", "value", "atr", "direction", "stop"):
                alive = [r for r in alive if classify(r)[name]]
                seq[name] = len(alive)
            for k, v in seq.items():
                funnel[k] += v
            listed = watchlist.select(rows)
            first = next((x for x in index[day] if x["ts"][11:16] == "09:15"), None)
            day_trades = []
            for r in listed:
                bars = [x for x in by[r["symbol"]][day] if x["ts"][11:16] >= start]
                t = replay.simulate(r, bars, SLIP, 2.0, cutoff, CAPITAL)
                if t:
                    day_trades.append({**t, "day": day, "symbol": r["symbol"], "side": r["side"],
                                       "stop_pct": r.get("stop_pct"), "rvol": r["rvol"],
                                       "nifty_up": bool(first and first["close"] > first["open"])})
            day_trades = sorted(day_trades, key=lambda t: t["at"])[:watchlist.RULES["max_per_day"]]
            trades += day_trades
            per_day[day] = {"listed": [r["symbol"] for r in listed], "funnel": seq, "traded": [t["symbol"] for t in day_trades]}
    return {"trades": trades, "days": per_day, "funnel": dict(funnel)}


# ---------------------------------------------------------------- statistics
def mean(x):
    return sum(x) / len(x) if x else 0.0


def cluster_se(trades):
    """Standard error of the mean R with trades clustered by day (same-day trades share the market's move)."""
    n = len(trades)
    if n < 3:
        return float("nan")
    m = mean([t["r"] for t in trades])
    groups = defaultdict(float)
    for t in trades:
        groups[t["day"]] += t["r"] - m
    g = len(groups)
    if g < 2:
        return float("nan")
    return math.sqrt(g / (g - 1) * sum(v * v for v in groups.values())) / n


def bootstrap_ci(trades, level=0.95, n=4000, seed=7):
    """Day-block bootstrap percentile interval for the mean R."""
    by_day = defaultdict(list)
    for t in trades:
        by_day[t["day"]].append(t["r"])
    keys = list(by_day)
    if len(keys) < 5:
        return [float("nan")] * 2
    rnd, out = random.Random(seed), []
    for _ in range(n):
        s = c = 0
        for _ in keys:
            xs = by_day[rnd.choice(keys)]
            s += sum(xs)
            c += len(xs)
        out.append(s / c)
    out.sort()
    lo = (1 - level) / 2
    return [out[int(lo * n)], out[int((1 - lo) * n) - 1]]


def drawdown(trades):
    """Max peak-to-trough of cumulative net rupees and of cumulative R, trades in time order."""
    peak = cum = worst = 0.0
    cpeak = ccum = cworst = 0.0
    for t in sorted(trades, key=lambda t: (t["day"], t["at"])):
        cum += t["net"]
        ccum += t["r"]
        peak, cpeak = max(peak, cum), max(cpeak, ccum)
        worst, cworst = max(worst, peak - cum), max(cworst, cpeak - ccum)
    return worst, cworst


def worst_week(trades):
    weeks = defaultdict(float)
    for t in trades:
        y, w, _ = date.fromisoformat(t["day"]).isocalendar()
        weeks[(y, w)] += t["net"]
    return min(weeks.values()) if weeks else 0.0


def stats(trades, first=None, last=None, days_total=None, list_days=None):
    if not trades:
        return {"trades": 0}
    r = [t["r"] for t in trades]
    m, n = mean(r), len(r)
    naive = (sum((x - m) ** 2 for x in r) / max(1, n - 1)) ** 0.5 / n ** 0.5
    cse = cluster_se(trades)
    gain = sum(t["net"] for t in trades if t["net"] > 0)
    loss = -sum(t["net"] for t in trades if t["net"] < 0)
    dd, ddr = drawdown(trades)
    first, last = first or min(t["day"] for t in trades), last or max(t["day"] for t in trades)
    out = {"trades": n, "avg_r": round(m, 4), "se_naive": round(naive, 4), "t_naive": round(m / naive, 2) if naive else 0.0,
           "se_cluster": round(cse, 4), "t_cluster": round(m / cse, 2) if cse and cse == cse else None,
           "ci95_cluster": [round(m - 1.96 * cse, 3), round(m + 1.96 * cse, 3)] if cse == cse else None,
           "ci99_cluster": [round(m - 2.576 * cse, 3), round(m + 2.576 * cse, 3)] if cse == cse else None,
           "ci95_bootstrap": [round(x, 3) for x in bootstrap_ci(trades)],
           "win_pct": round(sum(x > 0 for x in r) / n * 100, 1), "net_rs": round(sum(t["net"] for t in trades)),
           "profit_factor": round(gain / loss, 3) if loss else None,
           "max_dd_rs": round(dd), "max_dd_pct_capital": round(dd / CAPITAL * 100, 2), "max_dd_r": round(ddr, 2),
           "worst_week_rs": round(worst_week(trades)), "trades_per_month": round(n / months(first, last), 2),
           "trade_days": len({t["day"] for t in trades})}
    if days_total:
        out["list_rate_pct"] = round(list_days / days_total * 100, 1)
    return out


def split(trades):
    return {"dev": [t for t in trades if t["day"] <= DEV_END], "holdout": [t for t in trades if t["day"] >= HOLDOUT_FROM]}


def half_years(trades):
    out = defaultdict(list)
    for t in trades:
        out[f"{t['day'][:4]}H{1 if int(t['day'][5:7]) <= 6 else 2}"].append(t)
    return {k: {"trades": len(v), "avg_r": round(mean([t["r"] for t in v]), 3), "net_rs": round(sum(t["net"] for t in v))}
            for k, v in sorted(out.items())}


# ---------------------------------------------------------------- baseline audit (tasks 4 and 5)
def baseline():
    stocks, nifty = load()
    res = replay_detail(stocks, nifty)
    t = res["trades"]
    days = sorted(res["days"])
    list_days = sum(1 for d in days if res["days"][d]["listed"])
    out = {"sample": {"first": days[0], "last": days[-1], "sessions": len(days), "names": len(stocks)},
           "full": stats(t, days[0], days[-1], len(days), list_days), "half_years": half_years(t),
           "funnel_sequential_name_days": res["funnel"]}
    # same-day correlation and concentration
    by_day = defaultdict(list)
    for x in t:
        by_day[x["day"]].append(x)
    multi = [v for v in by_day.values() if len(v) > 1]
    out["same_day"] = {"days_with_trades": len(by_day), "days_with_2plus": len(multi),
                       "multi_days_all_same_side": sum(1 for v in multi if len({x["side"] for x in v}) == 1),
                       "design_effect": round((out["full"]["se_cluster"] / out["full"]["se_naive"]) ** 2, 2)}
    out["regime"] = {"long": stats([x for x in t if x["side"] == "BUY"]), "short": stats([x for x in t if x["side"] == "SELL"]),
                     "nifty_candle_up": stats([x for x in t if x["nifty_up"]]), "nifty_candle_down": stats([x for x in t if not x["nifty_up"]])}
    ranked = sorted(t, key=lambda x: x["net"])
    out["concentration"] = {"net_rs": out["full"]["net_rs"], "worst_10_trades_rs": round(sum(x["net"] for x in ranked[:10])),
                            "best_10_trades_rs": round(sum(x["net"] for x in ranked[-10:])),
                            "by_exit": {k: {"n": sum(1 for x in t if x["why"] == k), "avg_r": round(mean([x["r"] for x in t if x["why"] == k]), 3)}
                                        for k in ("stop", "target", "square_off")},
                            "avg_cost_r": round(mean([x["costs"] / (x["net"] / x["r"]) if x["r"] else 0 for x in t]), 3)}
    # RVOL vs stop-distance correlation over every assessed name-day that passes direction and spread (the audit's +0.52)
    out["corr_rvol_stop"] = rvol_stop_corr(stocks, nifty)
    out["split"] = {k: stats(v) for k, v in split(t).items()}
    (ROOT / "research" / "orb15-validation-baseline.json").write_text(json.dumps(out, indent=1))
    return out


def rvol_stop_corr(stocks, nifty):
    by = {s: watchlist.sessions(b) for s, b in stocks.items()}
    days = sorted(watchlist.sessions(nifty))[watchlist.RULES["min_sessions"]:]
    xs, ys = [], []
    for day in days:
        up_nifty = upto_fast(watchlist.sessions(nifty), nifty, day)
        for s, b in stocks.items():
            if not by[s].get(day):
                continue
            r = watchlist.assess(s, upto_fast(by[s], b, day), up_nifty, TIGHT, date.fromisoformat(day))
            if r.get("stop_pct") is not None and r["rvol"] > 0:
                xs.append(r["rvol"])
                ys.append(r["stop_pct"])
    mx, my = mean(xs), mean(ys)
    cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    pearson = cov / math.sqrt(sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys))

    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for k, i in enumerate(order):
            r[i] = k
        return r
    rx, ry = rank(xs), rank(ys)
    mrx, mry = mean(rx), mean(ry)
    spearman = sum((a - mrx) * (b - mry) for a, b in zip(rx, ry)) / math.sqrt(sum((a - mrx) ** 2 for a in rx) * sum((b - mry) ** 2 for b in ry))
    return {"n": len(xs), "pearson": round(pearson, 3), "spearman": round(spearman, 3)}


# ---------------------------------------------------------------- variants (task 7)
VARIANTS = {
    "baseline": {"overrides": {}},
    "RVOL-A": {"overrides": {"min_rvol": 1.2}},
    "RVOL-B": {"overrides": {"min_rvol": 1.0}},
    "Stop-A": {"overrides": {"max_stop_pct": 1.5}},
    "Timing-L": {"overrides": {}, "start": "10:30"},  # list known only at the 10:30 refresh: entries from 10:30
}


def committed(path: Path) -> str:
    if not path.exists():
        raise SystemExit(f"refusing to run variants: {path} does not exist")
    rel = str(path.relative_to(ROOT))
    if subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=ROOT, capture_output=True, text=True).stdout.strip():
        raise SystemExit("refusing to run variants: the pre-registration has uncommitted changes")
    h = subprocess.run(["git", "log", "-1", "--format=%H %cI", "--", rel], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if not h:
        raise SystemExit("refusing to run variants: the pre-registration is not committed")
    return h


def gate(dev: dict, hold: dict | None, blocks: dict) -> dict:
    """The pre-registered pass gate (docs/research/orb15-validation-preregistration.md section 5)."""
    def ok_dev():
        return {"G1_dev_expectancy_gt_0": dev.get("avg_r", -1) > 0,
                "G1_dev_ci95_lower_gt_0": bool(dev.get("ci95_cluster")) and dev["ci95_cluster"][0] > 0,
                "G2_dev_profit_factor_gt_1": (dev.get("profit_factor") or 0) > 1,
                "G3_dev_drawdown_within_budget": dev.get("max_dd_pct_capital", 99) <= 10 and dev.get("worst_week_rs", -1e9) >= -0.06 * CAPITAL,
                "G4_dev_min_trades_300": dev.get("trades", 0) >= 300,
                "G5_dev_blocks_positive_2_of_3": sum(1 for k in ("2024H2", "2025H1", "2025H2") if blocks.get(k, {}).get("avg_r", -1) > 0) >= 2}
    res = {"dev": ok_dev()}
    res["dev_pass"] = all(res["dev"].values())
    if hold is not None:
        res["holdout"] = {"H1_expectancy_gt_0": hold.get("avg_r", -1) > 0,
                          "H1_ci95_lower_gt_0": bool(hold.get("ci95_cluster")) and hold["ci95_cluster"][0] > 0,
                          "H1_ci99_lower_gt_0_bonferroni": bool(hold.get("ci99_cluster")) and hold["ci99_cluster"][0] > 0,
                          "H2_profit_factor_gt_1": (hold.get("profit_factor") or 0) > 1,
                          "H3_drawdown_within_budget": hold.get("max_dd_pct_capital", 99) <= 10 and hold.get("worst_week_rs", -1e9) >= -0.06 * CAPITAL,
                          "H4_min_trades_100": hold.get("trades", 0) >= 100,
                          "H5_both_holdout_halves_positive": all(blocks.get(k, {}).get("avg_r", -1) > 0 for k in ("2026H1", "2026H2"))}
        res["holdout_pass"] = all(res["holdout"].values())
    res["pass"] = res["dev_pass"] and res.get("holdout_pass", False)
    return res


def variants():
    commit = committed(PREREG)
    stocks, nifty = load()
    out = {"preregistration_commit": commit, "variants": {}}
    for name, v in VARIANTS.items():
        res = replay_detail(stocks, nifty, v["overrides"], start=v.get("start", "09:30"))
        days = sorted(res["days"])
        sp = split(res["trades"])
        dev_days = [d for d in days if d <= DEV_END]
        blocks = half_years(res["trades"])
        dev_stats = stats(sp["dev"], days[0], DEV_END, len(dev_days), sum(1 for d in dev_days if res["days"][d]["listed"]))
        entry = {"overrides": v["overrides"], "start": v.get("start", "09:30"), "blocks": blocks,
                 "funnel_sequential_name_days": res["funnel"], "dev": dev_stats}
        g = gate(dev_stats, None, blocks)
        if g["dev_pass"] or name == "baseline":
            # The holdout is opened only for a variant that passed on development data (and for the control, for reference).
            hold_days = [d for d in days if d >= HOLDOUT_FROM]
            entry["holdout"] = stats(sp["holdout"], HOLDOUT_FROM, days[-1], len(hold_days), sum(1 for d in hold_days if res["days"][d]["listed"]))
            g = gate(dev_stats, entry["holdout"], blocks)
        else:
            entry["holdout"] = "sealed: variant failed the development gate, so the holdout was never evaluated"
        entry["gate"] = g
        entry["full"] = stats(res["trades"], days[0], days[-1], len(days), sum(1 for d in days if res["days"][d]["listed"]))
        out["variants"][name] = entry
    (ROOT / "research" / "orb15-validation-variants.json").write_text(json.dumps(out, indent=1))
    return out


# ---------------------------------------------------------------- live vs replay (task 5)
def reconcile():
    """Recompute every stored live build with the replay's inputs and compare name by name.

    Same candles (desk.db), same current ``assess``; only the spread input differs (live: the quote's book, replay: TIGHT).
    Any other difference would be a data or implementation mismatch; none found means the gap is regime/universe/spread."""
    d = sqlite3.connect(DESK)
    tokens = {r[0][4:]: json.loads(r[1])["token"] for r in d.execute("SELECT symbol, data FROM quotes WHERE symbol LIKE 'NSE:%'")
              if "token" in json.loads(r[1])}
    cols = ("ts", "open", "high", "low", "close", "volume")

    def bars(tok):
        return [dict(zip(cols, r)) for r in d.execute(
            "SELECT ts,open,high,low,close,volume FROM candles WHERE token=? AND interval='15minute' ORDER BY ts", (tok,))]
    nifty = bars(INDEX)
    cache = {}
    out, mismatch = {}, []
    for day, data in d.execute("SELECT day, data FROM watchlists WHERE day < '2026-12-21' ORDER BY day"):
        w = json.loads(data)
        stored = {r["symbol"]: r for r in w["list"] + w["rejected"]}
        rows = {}
        for sym in stored:
            if sym not in tokens:
                continue
            cache.setdefault(sym, watchlist.sessions(bars(tokens[sym])))
            rows[sym] = watchlist.assess(sym, upto_fast(cache[sym], [], day), upto_fast(watchlist.sessions(nifty), [], day), TIGHT, date.fromisoformat(day))
        mine = watchlist.select(list(rows.values()))
        diffs = []
        for sym, r in rows.items():
            s = stored[sym]
            same = all(abs((r.get(k) or 0) - (s.get(k) or 0)) < 0.011 for k in ("rvol", "stop_pct", "vs_nifty")) and r["side"] == s["side"]
            if not same:
                diffs.append(sym)
            elif r["passes"] != s["passes"]:
                mismatch.append({"day": day, "symbol": sym, "live_why": s["why_not"], "replay_why": r["why_not"], "replay_passes": r["passes"]})
        out[day] = {"live_assessed": len(stored), "recomputed": len(rows), "live_listed": [x["symbol"] for x in w["list"]],
                    "replay_listed": [x["symbol"] for x in mine], "value_mismatch_names": diffs}
    out["pass_flag_differences_values_equal"] = mismatch
    (ROOT / "research" / "orb15-validation-reconcile.json").write_text(json.dumps(out, indent=1))
    return out


COMMANDS = {"baseline": baseline, "reconcile": reconcile, "variants": variants}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        raise SystemExit(__doc__)
    print(json.dumps(COMMANDS[sys.argv[1]](), indent=1))
