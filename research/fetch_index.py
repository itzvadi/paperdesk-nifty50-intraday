"""Research only: daily candles for NSE indices that exist as ETFs/index funds -> research/data/hist_idx.db (price indices)."""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from paperdesk import indmoney  # noqa: E402
from paperdesk.cli import token_manager  # noqa: E402
from paperdesk.engine import IST  # noqa: E402

INDICES = {"NIFTY 50": 40000001, "Nifty Next 50": 40000040, "BANK NIFTY": 40000003, "NIFTY IT": 40000004,
           "NIFTY PHARMA": 40000005, "Nifty FMCG": 40000024, "Nifty Auto": 40000034, "Nifty Metal": 40000036,
           "Nifty Midcap 150": 40000062, "Nifty Smallcap 250": 40000095, "Nifty Financial": 40000100,
           "Nifty PSU Bank": 40000101, "Nifty Private Bank": 40000085, "Nifty Energy": 40000009,
           "Nifty Healthcare": 40000022, "Nifty Realty": 40000118, "Nifty Infra": 40000037,
           "Nifty India Consumption": 40000124, "Nifty LargeMidcap 250": 40000081}
OUT = ROOT / "research" / "data"
db = sqlite3.connect(OUT / "hist_idx.db")
db.execute("CREATE TABLE IF NOT EXISTS candles(token INTEGER, interval TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, "
           "volume REAL, PRIMARY KEY(token, interval, ts))")
(OUT / "idx_tokens.json").write_text(json.dumps(INDICES))
client = indmoney.Client(token_manager().token)
end, start = datetime.now(IST), datetime(2010, 1, 1, tzinfo=IST)
for name, i in INDICES.items():
    rows = client.history([i], "1day", start, end, index=True)
    with db:
        db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
    print(name, len(rows), rows[0][2][:10] if rows else None, flush=True)
print("done", flush=True)
