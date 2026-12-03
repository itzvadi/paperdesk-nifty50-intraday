"""Research only: pull ~2.3 years of INDmoney 15-minute candles for the Nifty 50 universe + NIFTY into research/data/hist15.db.

Separate database (same candles schema as the desk) so the live collector's desk.db is never touched. Read-only API use.
Resumable: names already stored are skipped.
"""
import json
import sqlite3
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperdesk import indmoney  # noqa: E402
from paperdesk.cli import data_dir, token_manager  # noqa: E402
from paperdesk.engine import IST  # noqa: E402

OUT = ROOT / "research" / "data"
OUT.mkdir(exist_ok=True)
db = sqlite3.connect(OUT / "hist15.db")
db.execute("CREATE TABLE IF NOT EXISTS candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, "
           "volume REAL, PRIMARY KEY(token, interval, ts))")
cfg = tomllib.loads((ROOT / "config.toml").read_text())
client = indmoney.Client(token_manager().token)
ids = client.ids(cfg["universe"]["equities"], data_dir())
(OUT / "tokens.json").write_text(json.dumps({**ids, "NIFTY 50": indmoney.INDEX_ID}))
end = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
start = datetime(2024, 8, 27, tzinfo=IST)
have = {r[0] for r in db.execute("SELECT DISTINCT token FROM candles")}
todo = [(n, i) for n, i in ids.items() if i not in have]
chunks = [todo[k:k + 5] for k in range(0, len(todo), 5)]
for n, chunk in enumerate(chunks, 1):
    rows = client.history([i for _, i in chunk], "15minute", start, end)
    with db:
        db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
    print(f"{n}/{len(chunks)} {[x for x, _ in chunk]} {len(rows)} bars", flush=True)
if indmoney.INDEX_ID not in have:
    rows = client.history([indmoney.INDEX_ID], "15minute", start, end, index=True)
    with db:
        db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
    print(f"NIFTY 50 {len(rows)} bars", flush=True)
print("done", flush=True)
