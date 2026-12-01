# paperdesk: F&O paper trading, Claude-driven

Paper only. There is no real-order code and none may be added without the user's explicit request.
- Trading cycle: skill `trade-loop`. End of day: skill `eod`.
- Claude proposes; `paperdesk/engine.py` sizes, rejects and fills. Never edit limits or code to get a trade through.
- Prices reach the desk only through the capture hook. Never type a price into the database or `ingest`.
- Before deciding, read `journal/playbook.md` and the lessons in `paperdesk state`.
- Code changes: tests first (`.venv/bin/pytest -q`, `.venv/bin/ruff check .`).
