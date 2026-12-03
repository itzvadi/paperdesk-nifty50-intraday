"""Research only: pull daily candles (as far back as INDmoney goes, from 2010) for the Nifty 50 universe + NIFTY into
research/data/hist1d.db. Separate from the desk database. Read-only API use."""
import json
import sqlite3
import sys
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperdesk import indmoney  # noqa: E402
from paperdesk.cli import data_dir, token_manager  # noqa: E402
from paperdesk.engine import IST  # noqa: E402

OUT = ROOT / "research" / "data"
OUT.mkdir(exist_ok=True)
db = sqlite3.connect(OUT / "hist1d.db")
db.execute("CREATE TABLE IF NOT EXISTS candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, "
           "volume REAL, PRIMARY KEY(token, interval, ts))")
cfg = tomllib.loads((ROOT / "config.toml").read_text())
client = indmoney.Client(token_manager().token)
ids = client.ids(cfg["universe"]["equities"], data_dir())
(OUT / "tokens.json").write_text(json.dumps({**ids, "NIFTY 50": indmoney.INDEX_ID}))
end, start = datetime.now(IST), datetime(2010, 1, 1, tzinfo=IST)
items = list(ids.items())
for n in range(0, len(items), 5):
    chunk = items[n:n + 5]
    rows = client.history([i for _, i in chunk], "1day", start, end)
    with db:
        db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
    print(f"{n // 5 + 1}/{(len(items) + 4) // 5} {len(rows)} bars", flush=True)
rows = client.history([indmoney.INDEX_ID], "1day", start, end, index=True)
with db:
    db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
print(f"NIFTY {len(rows)} bars", flush=True)
print("done", flush=True)
