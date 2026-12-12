# paperdesk: equity intraday paper trading, Claude-driven

**Equity intraday only. F&O is out of scope and its code was removed** (user, 2026-12-01: they are not familiar with it
and do not want to lose money quickly; removed 2026-12-02). Do not add futures, options or spreads back without the
user's explicit request; `tests/test_scope.py` fails if they return.

Paper only. There is no real-order code and none may be added without the user's explicit request.
- Trading cycle: skill `trade-loop`. End of day: skill `eod`.
- Claude proposes; `paperdesk/engine.py` sizes, rejects and fills. Never edit limits or code to get a trade through.
- Prices reach the desk only through the capture hook or the INDmoney collector. Never type a price into the database or `ingest`.
- Claude never places, modifies or cancels a real order or GTT, even with the user's approval; the user places orders in Kite.
- Before deciding, read `journal/playbook.md` and the lessons in `paperdesk state`.
- Code changes: tests first (`.venv/bin/pytest -q`, `.venv/bin/ruff check .`).
- Pull requests: run `python3 ops/pr_review.py` (Gemini review of the diff), act on the findings, then `gh pr create`.
  A hook blocks the PR if the current commit has no review.
