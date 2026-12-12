"""Research only: three pre-registered intraday candidates. Spec and pass mark: research/prereg-intraday3.md.

    python research/run_intraday3.py

Reads research/data/hist15.db, writes research/results-intraday3.json.
"""
import json
import sqlite3

from run_gapdown import DATA, NOTIONAL, gate, summarise
from run_setups import IDX, ROOT

from paperdesk.costs import leg_cost

STOP = 0.01


def _at(day: list[dict], hhmm: str) -> dict | None:
    return next((b for b in day if b["ts"][11:16] == hhmm), None)


def first_half_hour(day: list[dict], prev_close: float) -> float | None:
    b = _at(day, "09:30")
    return b["close"] / prev_close - 1 if b and prev_close else None


def relative_strength(day: list[dict], index: list[dict]) -> float | None:
    a, b, x, y = _at(day, "09:15"), _at(day, "11:00"), _at(index, "09:15"), _at(index, "11:00")
    return (b["close"] / a["open"] - 1) - (y["close"] / x["open"] - 1) if a and b and x and y else None


def prices(day: list[dict], entry_at: str, sign: int) -> tuple[float, float] | None:
    """(entry, exit) before slippage: the open of `entry_at`, then the 1% stop or the 15:15 open."""
    first, last = _at(day, entry_at), _at(day, "15:15")
    if not first or not last:
        return None
    entry = first["open"]
    stop = entry * (1 - sign * STOP)
    for b in day:
        if entry_at <= b["ts"][11:16] < "15:15" and (b["low"] <= stop if sign > 0 else b["high"] >= stop):
            return entry, min(stop, b["open"]) if sign > 0 else max(stop, b["open"])
    return entry, last["open"]


def net_return(entry: float, out: float, sign: int, slip: float) -> float:
    paid, got = entry * (1 + sign * slip), out * (1 - sign * slip)
    qty = max(1, int(NOTIONAL / paid))
    sides = ("BUY", "SELL") if sign > 0 else ("SELL", "BUY")
    costs = leg_cost("EQ", sides[0], qty, paid) + leg_cost("EQ", sides[1], qty, got)
    return (sign * (got - paid) * qty - costs) / (paid * qty)


def top(rows: list[dict], n: int) -> list[dict]:
    days: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["day"], -abs(r["strength"]))):
        days.setdefault(r["day"], []).append(r)
    return [r for d in days.values() for r in d[:n]]


def load():
    tokens = json.loads((DATA / "tokens.json").read_text())
    db = sqlite3.connect(f"file:{DATA / 'hist15.db'}?mode=ro", uri=True)

    def days(token):
        out: dict[str, list[dict]] = {}
        for ts, o, h, low, c in db.execute("SELECT ts, open, high, low, close FROM candles WHERE token=? AND "
                                           "interval='15minute' ORDER BY ts", (token,)):
            out.setdefault(ts[:10], []).append({"ts": ts, "open": o, "high": h, "low": low, "close": c})
        return out
    return {n: days(t) for n, t in tokens.items() if n not in ("NIFTY 50", "TMPV")}, days(IDX)


CANDIDATES = {"C1 last half hour": ("14:45", 0.01, 1), "C2 midday strength": ("11:15", 0.015, 1),
              "C3 midday reversal": ("11:15", 0.015, -1)}


def trades(stocks, index, name: str, slip: float) -> list[dict]:
    entry_at, threshold, direction = CANDIDATES[name]
    signals = []
    for symbol, days in stocks.items():
        ordered = sorted(days)
        for before, day in zip(ordered, ordered[1:]):
            s = (first_half_hour(days[day], days[before][-1]["close"]) if name.startswith("C1")
                 else relative_strength(days[day], index.get(day, [])))
            if s is not None and abs(s) >= threshold:
                signals.append({"day": day, "symbol": symbol, "strength": s})
    out = []
    for r in top(signals, 3):
        sign = direction * (1 if r["strength"] > 0 else -1)
        got = prices(stocks[r["symbol"]][r["day"]], entry_at, sign)
        if got:
            out.append({**r, "ret": net_return(*got, sign, slip)})
    return out


def main():
    stocks, index = load()
    out = {}
    for name in CANDIDATES:
        base, stress = (summarise(trades(stocks, index, name, slip)) for slip in (0.0005, 0.001))
        out[name] = {"0.05%": base, "0.10%": stress, "gross (no slippage)": summarise(trades(stocks, index, name, 0.0)),
                     "gate": gate(base, stress)}
        print(name, json.dumps(out[name]), flush=True)
    (ROOT / "research" / "results-intraday3.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
