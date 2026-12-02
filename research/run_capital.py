import json, os, statistics as st
from pathlib import Path
from paperdesk import replay
root = Path(__file__).resolve().parent
stocks, nifty = replay.load(Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db")), json.loads((root / "tokens.json").read_text()))
orig = replay._close
for frac in (0.20, 0.50, 1.00):
    def close(sign, entry, distance, price, why, slip, at, capital, frac=frac):
        qty = max(1, int(min(capital * 0.01 / distance, capital * frac / entry)))
        out = price * (1 - sign * slip)
        sides = ("BUY", "SELL") if sign > 0 else ("SELL", "BUY")
        costs = replay.leg_cost("EQ", sides[0], qty, entry) + replay.leg_cost("EQ", sides[1], qty, out)
        net = sign * (out - entry) * qty - costs
        return {"why": why, "qty": qty, "net": net, "r": net / (qty * distance), "at": at, "costs": costs}
    replay._close = close
    for slip in (0.0005, 0.0):
        v = {"x": {"slip": slip, "target_r": 2.0, "cutoff": "11:30", "capital": 30_000}}
        # collect trades by running through run() internals
        import types
        res = replay.run(stocks, nifty, v)
        by = res["variants"]["x"]
        print(frac, slip, {k: by[k] for k in ("trades", "avg_r", "t", "win_pct", "net_rs")})
replay._close = orig
