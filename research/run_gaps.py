import json
import os
import sys
from pathlib import Path
from paperdesk import replay
root = Path(__file__).resolve().parent
stocks, nifty = replay.load(Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db")), json.loads((root / "tokens.json").read_text()))
out = {}
for mode in ("go", "fade"):
    for g in (0.5, 1.0, 2.0):
        for slip in (0.0005, 0.001):
            out[f"{mode} gap>={g}% slip {slip*100:.2f}%"] = replay.run_gaps(stocks, nifty, mode, g, slip)
json.dump(out, sys.stdout, indent=1)
