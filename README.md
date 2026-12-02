# SV Investments and Trading (package `paperdesk`)

Claude-assisted **paper** trading: Nifty 50 equity intraday only (MIS, no leverage). F&O is out of scope (switched off in `config.toml`). Claude decides on its own; a deterministic
engine enforces limits and simulates fills. No real orders can be placed from this project.

## Run it (market hours, weekdays)
```bash
make setup          # once
cd <this folder> && claude
```
Then in Claude Code: log in to Kite when asked, and start `/loop 10m /trade-loop`. After 15:30: `/eod`.
Keep the Mac awake (`caffeinate -dims` in another terminal). Stop new entries: `.venv/bin/paperdesk halt`.

## Price watcher
`.venv/bin/paperdesk watch` polls the free Yahoo feed every 10 seconds and prints alerts only (equity stop/target,
NIFTY levels, square-off, feed down). Run it under Claude Code's Monitor so alerts wake the session.

## Terminal summary
`.venv/bin/paperdesk summary --every 30` in your own terminal. Free: no model usage. Kite P&L is as of the last cycle;
`live est` (equity only) uses the Yahoo price.

## Dashboard
`.venv/bin/paperdesk web` then open http://127.0.0.1:8600. Read-only, this Mac only. Views: Overview (active and closed trades, fills, NIFTY chart), Technicals, History, Decisions, Gates, Pipeline. The NIFTY chart refreshes every 10 seconds from Yahoo
(unofficial, display only). Fills, stops and decisions use Kite prices fetched each cycle.

## How it works
Kite connector (free, read-only here) -> PostToolUse hook -> desk database -> 09:30 relative-volume watchlist ->
Claude's JSON proposal (setup `orb15` only) -> schema check -> risk rules and sizing -> simulated fill -> exits ->
mandatory review -> lessons. Selection rules and their evidence: `docs/stock-selection.md`.

- Allowed: cash equity intraday, long or short, every order with a stop and target.
- Limits: `config.toml`. Virtual capital Rs 10 lakh.
- State: `~/Library/Application Support/PaperDesk/desk.db`. Notes that are not code (`decisions/`, `backups/`,
  `journal/lessons.md`) are git-ignored.
- The engine still contains switched-off F&O code, to be removed before this folder is published.

## What paper results will not tell you
- Stops and targets are checked once per cycle (about 10 minutes), not tick by tick; real moves in between are missed.
- Fills assume the top of book can absorb the whole order. No queue, impact or rejects.
- Backup of the state before F&O was switched off: `backups/2026-12-01-with-fno/`, git tag `backup-with-fno-2026-12-01`.
- NSE holidays are not listed; stale trade timestamps are what block trading then.
- Charges are from zerodha.com/charges as read on 2026-12-01.
- Under 30 closed trades the report refuses to call an edge. Even then, paper flatters reality.
