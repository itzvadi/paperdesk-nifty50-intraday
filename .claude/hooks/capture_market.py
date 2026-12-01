#!/usr/bin/env python3
"""PostToolUse hook: copy Kite market replies straight into the desk, so no price is ever retyped by a model."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from paperdesk.cli import open_desk  # noqa: E402

try:
    event = json.load(sys.stdin)
    done = open_desk().ingest(event.get("tool_response"), event.get("tool_input"))
    msg = f"paperdesk captured {done['quotes']} quotes, {done['instruments']} instruments, {done['candles']} candles"
except Exception as e:  # noqa: BLE001 - the desk then has no fresh data and refuses to trade
    msg = f"paperdesk capture FAILED ({type(e).__name__}: {e}); do not trade"
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
