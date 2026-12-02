import json
import os
import sys
from pathlib import Path
from paperdesk import replay, watchlist
root = Path(__file__).resolve().parent
db = Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db"))
n50 = json.loads((root / "tokens.json").read_text()); nx = json.loads((root / "next50.json").read_text())
st50, nifty = replay.load(db, n50)
stx, _ = replay.load(db, nx, skip=())
# discontinuity check: largest overnight move between sessions
bad = {}
for s, bars in list(st50.items()) + list(stx.items()):
    days = watchlist.sessions(bars); ks = sorted(days)
    worst = max((abs(days[b][0]["open"] / days[a][-1]["close"] - 1), b) for a, b in zip(ks, ks[1:]))
    if worst[0] > 0.15: bad[s] = (round(worst[0] * 100, 1), worst[1])
print("overnight moves >15%:", bad, file=sys.stderr)
stx = {s: b for s, b in stx.items() if s not in bad}
base = {"slip": 0.0005, "target_r": 2.0, "cutoff": "11:30", "capital": 1_000_000}
out = {"excluded": bad, "next_count": len(stx)}
for name, uni in (("nifty50", st50), ("next_only", stx), ("combined", {**st50, **stx})):
    r = replay.run(uni, nifty, {"slip_0.05": base, "slip_0.10": {**base, "slip": 0.001}})
    out[name] = r["variants"]
json.dump(out, sys.stdout, indent=1)
