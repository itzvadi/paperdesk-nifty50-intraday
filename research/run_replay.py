import json
import os
import sys
from pathlib import Path
from paperdesk import replay
root = Path(__file__).resolve().parent
tokens = json.loads((root / "tokens.json").read_text())
db = Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db"))
stocks, nifty = replay.load(db, tokens)
base = {"slip": 0.0005, "target_r": 2.0, "cutoff": "11:30", "capital": 1_000_000, "regime": False}
variants = {"base": base, "stress_slip_0.10%": {**base, "slip": 0.001}, "no_slip": {**base, "slip": 0.0},
            "hold_to_close": {**base, "target_r": None}, "nifty_regime": {**base, "regime": True},
            "cutoff_10:00": {**base, "cutoff": "10:00"}, "capital_1_lakh": {**base, "capital": 100_000}}
json.dump(replay.run(stocks, nifty, variants), sys.stdout, indent=1)
