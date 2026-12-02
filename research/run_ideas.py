import json
import os
import sys
from pathlib import Path
from paperdesk import replay, watchlist
root = Path(__file__).resolve().parent
tokens = json.loads((root / "tokens.json").read_text())
stocks, nifty = replay.load(Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db")), tokens)
base = {"slip": 0.0005, "target_r": 2.0, "cutoff": "11:30", "capital": 1_000_000}
out = {}
for name, rvol, extra in [("base", 1.5, {}), ("rvol>=2", 2.0, {}), ("rvol>=3", 3.0, {}), ("rvol>=5", 5.0, {}),
                          ("confirmed_close", 1.5, {"confirm": True}), ("rvol>=3+confirmed", 3.0, {"confirm": True})]:
    watchlist.RULES["min_rvol"] = rvol
    out[name] = replay.run(stocks, nifty, {"slip_0.05": {**base, **extra}, "slip_0.10": {**base, **extra, "slip": 0.001}})["variants"]
json.dump(out, sys.stdout, indent=1)
