#!/usr/bin/env python3
"""PostToolUse hook: copy Kite market replies straight into the desk, so no price is ever retyped by a model."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from paperdesk.cli import open_desk  # noqa: E402

compact = None
try:
    event = json.load(sys.stdin)
    done = open_desk().ingest(event.get("tool_response"), event.get("tool_input"))
    msg = f"paperdesk captured {done['quotes']} quotes, {done['instruments']} instruments, {done['candles']} candles"
    if done["quotes"] > 10:  # keep bulk replies out of the model's context; `paperdesk screen` summarises them
        compact = [{"type": "text", "text": f"{msg}. Read them with: .venv/bin/paperdesk screen"}]
    elif done["candles"] > 90:  # long histories are for the code (watchlist, technicals), not for reading
        compact = [{"type": "text", "text": f"{msg}. Stored for `paperdesk watchlist` and `paperdesk technicals`."}]
except Exception as e:  # noqa: BLE001 - the desk then has no fresh data and refuses to trade
    msg = f"paperdesk capture FAILED ({type(e).__name__}: {e}); do not trade"
out = {"hookEventName": "PostToolUse", "additionalContext": msg}
if compact:
    out["updatedMCPToolOutput"] = compact
print(json.dumps({"hookSpecificOutput": out}))
