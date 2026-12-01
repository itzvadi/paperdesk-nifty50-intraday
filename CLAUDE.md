# paperdesk: equity intraday paper trading, Claude-driven

**Equity intraday only. F&O is out of scope** (user, 2026-12-01: they are not familiar with it and do not want to lose
money quickly). `config.toml` `[scope] fno = false`; do not switch it on without the user's explicit request.

Paper only. There is no real-order code and none may be added without the user's explicit request.
- Trading cycle: skill `trade-loop`. End of day: skill `eod`.
- Claude proposes; `paperdesk/engine.py` sizes, rejects and fills. Never edit limits or code to get a trade through.
- Prices reach the desk only through the capture hook. Never type a price into the database or `ingest`.
- Before deciding, read `journal/playbook.md` and the lessons in `paperdesk state`.
- Code changes: tests first (`.venv/bin/pytest -q`, `.venv/bin/ruff check .`).
