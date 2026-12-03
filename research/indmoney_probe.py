"""Read-only INDmoney probe: `ws --minutes N` records raw quote messages; `depth` finds how far history reaches.

The token comes from the token manager (cache first). It is never printed. No order endpoint is touched.
"""
import argparse
import asyncio
import csv
import io
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paperdesk.cli import data_dir, token_manager  # noqa: E402
from paperdesk.engine import IST  # noqa: E402

REST = "https://api.indstocks.com"
WS = "wss://ws-prices.indstocks.com/api/v1/ws/prices"
NAMES = ["RELIANCE", "INFY", "HDFCBANK", "SBIN", "TCS"]
OUT = Path(__file__).resolve().parent / "indmoney-ws-2026-12-03.jsonl"


def get(path: str, token: str):
    req = urllib.request.Request(REST + path, headers={"Authorization": token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def ids(token: str, names: list[str]) -> dict[str, int]:
    status, body = get("/market/instruments?source=equity", token)
    if status != 200:
        raise SystemExit(f"instruments failed: HTTP {status}")
    out = {}
    for row in csv.DictReader(io.StringIO(body)):
        if row["EXCH"] == "NSE" and row["SERIES"] == "EQ" and row["TRADING_SYMBOL"] in names:
            out[row["TRADING_SYMBOL"]] = int(row["SECURITY_ID"])
    return out


async def record(minutes: float) -> None:
    token = token_manager().token()
    mapping = ids(token, NAMES)
    instruments = [f"NSE:{i}" for i in mapping.values()] + ["NIDX:40000001"]
    print(f"instruments: {mapping}", flush=True)
    end, n = time.time() + minutes * 60, 0
    async with websockets.connect(WS, additional_headers={"Authorization": token}) as ws:
        await ws.send(json.dumps({"action": "subscribe", "mode": "quote", "instruments": instruments}))
        with OUT.open("a") as f:
            while time.time() < end:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
                except asyncio.TimeoutError:
                    break
                try:
                    msg = json.loads(raw)
                    if isinstance(msg, str):
                        msg = json.loads(msg)
                except ValueError:
                    msg = {"raw": str(raw)[:500]}
                f.write(json.dumps({"received": datetime.now(IST).isoformat(), "msg": msg}) + "\n")
                n += 1
    print(f"recorded {n} messages to {OUT.name}", flush=True)


def oldest(token: str, code: str, interval: str, years: int = 3) -> tuple[str | None, int]:
    """Walk 7-day windows back until one returns nothing. Returns (oldest candle date, windows with data)."""
    end, floor, found, windows = datetime.now(IST), datetime.now(IST) - timedelta(days=365 * years), None, 0
    while end > floor:
        start = end - timedelta(days=7)
        q = f"/market/historical/{interval}?scrip-codes={code}&start_time={int(start.timestamp() * 1000)}&end_time={int(end.timestamp() * 1000)}"
        status, body = get(q, token)
        if status == 429:
            time.sleep(2)
            continue
        if status != 200:
            print(f"  {interval}: HTTP {status} at {start.date()} {body[:120]}")
            break
        candles = (json.loads(body).get("data", {}).get(code) or {}).get("candles") or []
        if not candles:
            break
        windows += 1
        found = datetime.fromtimestamp(min(c["ts"] for c in candles), IST).date().isoformat()
        end = start
        time.sleep(0.25)
    return found, windows


def depth() -> None:
    token = token_manager().token()
    code = f"NSE_{ids(token, ['RELIANCE'])['RELIANCE']}"
    for interval in ("15minute", "1minute"):
        d, w = oldest(token, code, interval)
        print(f"{interval}: oldest candle {d} ({w} seven-day windows with data)", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ws").add_argument("--minutes", type=float, default=10)
    sub.add_parser("depth")
    a = ap.parse_args()
    asyncio.run(record(a.minutes)) if a.cmd == "ws" else depth()
