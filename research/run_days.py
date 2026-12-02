import json
import os
from datetime import date
from pathlib import Path
from paperdesk import replay, watchlist
root = Path(__file__).resolve().parent
db = Path(os.path.expanduser("~/Library/Application Support/PaperDesk/desk.db"))
st50, nifty = replay.load(db, json.loads((root / "tokens.json").read_text()))
stx, _ = replay.load(db, json.loads((root / "next50.json").read_text()), skip=("VEDL",))
idx = watchlist.sessions(nifty); days = sorted(idx)[10:]
for name, uni in (("nifty50", st50), ("next", stx), ("combined", {**st50, **stx})):
    by = {s: watchlist.sessions(b) for s, b in uni.items()}; n = 0; sizes = []
    for day in days:
        up = lambda b: [x for x in b if x["ts"][:10] < day or (x["ts"][:10] == day and x["ts"][11:16] == "09:15")]  # noqa: E731,B023
        nf = up(nifty)
        lst = watchlist.select([watchlist.assess(s, up(b), nf, replay.TIGHT, date.fromisoformat(day)) for s, b in uni.items() if by[s].get(day)])
        n += bool(lst); sizes.append(len(lst))
    print(name, "days", len(days), "days with a list", n, f"({n/len(days):.0%})", "avg size", round(sum(sizes) / len(sizes), 2))
