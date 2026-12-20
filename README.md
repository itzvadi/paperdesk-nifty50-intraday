# paperdesk: Nifty 50 + Next 50 intraday paper-trading desk, driven by Claude

## Goal (set 2026-12-12)

Make the intraday setup work, follow it closely, and test it with paper trading until it is good enough for real money.

**Status on 2026-12-12: not met.** No setup has passed replay.

- **Daily:** paper trade with the Mac plugged in and the lid open, then run the end-of-day review.
- **Fridays:** review the week's results after costs, and any missed or late exits.
- **New ideas:** one at a time, with the pass mark written before any result (`research/prereg-*.md`).
- **Real money:** only after the gate in `docs/stock-selection.md` is met. The gate is not loosened to reach the goal.

A paper-only trading desk for **Indian cash-equity intraday (MIS) trades on the Nifty 50 and Next 50**. Claude Code reads
market data from the Zerodha Kite connector, proposes trades as JSON, and a deterministic engine sizes them,
applies risk limits, simulates fills with real Zerodha charges, and records every decision and lesson.

> **No real orders, ever.** There is no broker client and no order code in this repository. The project settings deny
> the Kite order, GTT, alert, portfolio and mutual-fund tools. Every rupee is virtual (Rs 10 lakh by default).
> **Equity intraday only.** Futures and options are not supported and cannot be proposed.
> Nothing here is investment advice. Paper results flatter reality; see [Limits](#what-paper-results-will-not-tell-you).

## Contents
1. [How it works](#how-it-works)
2. [Requirements](#requirements)
3. [Setup](#setup)
4. [A trading day, step by step](#a-trading-day-step-by-step)
5. [Command reference](#command-reference)
6. [The strategy: `orb15`](#the-strategy-orb15)
7. [Risk limits](#risk-limits)
8. [Dashboard, watcher and terminal summary](#dashboard-watcher-and-terminal-summary)
9. [Decision file format](#decision-file-format)
10. [Research and backtests](#research-and-backtests)
11. [Project layout](#project-layout)
12. [Development](#development)
13. [What paper results will not tell you](#what-paper-results-will-not-tell-you)

## How it works

```
Kite connector (read-only market data)
   -> PostToolUse hook (.claude/hooks/capture_market.py) copies every reply into the desk database
   -> 09:31 relative-volume watchlist (frozen, one optional refresh after 10:30)
   -> Claude's JSON proposal (setup "orb15" only)
   -> schema check -> risk rules and sizing -> simulated fill (bid/ask + 0.05% slippage a side + charges)
   -> exits (stop, target, 15:15 square-off) -> mandatory review -> lessons
```

- **Prices reach the desk only through the capture hook.** A model never types a price into the database.
- **Claude proposes; the engine decides.** Claude never chooses quantity. If a rule blocks a trade, the trade is
  recorded as rejected; limits are never edited to get a trade through.
- **Lessons are enforced.** A closed trade must be reviewed before the next entry, and every new entry must cite
  the lessons on its setup plus the three newest.
- Architecture diagram: [`docs/architecture.md`](docs/architecture.md). Selection rules and evidence:
  [`docs/stock-selection.md`](docs/stock-selection.md).

## Requirements
- macOS or Linux, Python 3.12+ (developed on 3.13), [`uv`](https://docs.astral.sh/uv/) for `make setup`.
- [Claude Code](https://claude.com/claude-code) with the **Zerodha Kite connector** (market data only) signed in.
- Internet for the free Yahoo feed (display and alerts only; never used for fills).
- A Zerodha account is needed only for the Kite connector's read-only data. No order permission is used.

## Setup
```bash
git clone <this repo> && cd <this repo>
make setup          # creates .venv and installs the package with pytest and ruff
make test           # pytest + ruff, should be green
claude              # start Claude Code in this folder; sign in to Kite when asked
```
State lives outside the repo, in `~/Library/Application Support/PaperDesk/desk.db` (override with the
`PAPERDESK_DATA` environment variable). It is a SQLite file: candles, quotes, decisions, positions, reviews,
lessons and watchlists. Delete the folder to restart the paper book from zero.

## A trading day, step by step
Times are IST. The market is open 09:15 to 15:30; the desk takes entries only until 11:30.

| Time | What happens | Who |
|---|---|---|
| Before 09:15 | Keep the machine awake (`caffeinate -dims`). Start Claude Code in this folder. | You |
| 09:15 to 09:30 | The opening range forms. Nothing to do. | |
| 09:31 | Quote all 50 stocks, load their 15-minute history, run `paperdesk watchlist`. The list is frozen. An empty list is a valid result. | Claude |
| 09:31 to 11:30 | Every 10 minutes: quote, `mark`, review closed trades, decide, `submit`. Enter only listed names after the opening range breaks. | Claude |
| After 10:30 | One optional watchlist refresh. | Claude |
| After 11:30 | No new entries. Open trades are managed until they hit stop, target, or square-off. | Engine |
| 15:15 | Every open position is squared off. Nothing is held overnight. | Engine |
| After 15:30 | End-of-day review: results, mistakes, lessons. | `/eod` |

Start the cycle inside Claude Code:
```
/loop 10m /trade-loop      # one cycle every 10 minutes (the loop is session-only)
/eod                       # after 15:30
```
A day with no trade is normal and fine. Never loosen a filter to force one.

**Stop everything:** `.venv/bin/paperdesk halt "reason"` blocks new entries (closes still work);
`.venv/bin/paperdesk resume` lifts it.

## Command reference
Every command is `.venv/bin/paperdesk <command>` and prints JSON unless noted.

| Command | Purpose |
|---|---|
| `state` | Open positions, day and week P&L, lessons, unreviewed trades, quotes still needed. |
| `screen` | Fresh, liquid stocks from the last bulk quote, strongest first. Numbers only. |
| `watchlist` / `watchlist --show` | Build and freeze today's relative-volume list, or print it again. |
| `history-needed` | Stocks whose 15-minute history for today is not stored yet. |
| `load-history FILE --token T --interval 15minute` | Store candles from a saved Kite historical reply (for large replies). |
| `mark` | Apply stops, targets and square-off using the freshest quotes. Never invents a fill without a fresh quote. |
| `submit FILE` | Validate and process a decision file (see below). Use `-` to read stdin. |
| `review ID --outcome "..." --lesson "..."` | Record the lesson on a closed trade. Required before the next entry. |
| `lesson ID "text"` / `lessons` | Log or list lessons, on open or closed trades. |
| `report` | Trades, net after charges, win rate, expectancy in R, drawdown, and a verdict. Under 30 trades it claims no edge. |
| `technicals TOKEN` | Factors and pivots from stored candles. |
| `watch [--seconds N]` | Price watcher: prints an alert line when a stop or target is touched, a NIFTY level crosses, square-off arrives or the feed dies. |
| `summary [--every N]` | Plain-text status for your own terminal. Costs no model usage. |
| `web [--port 8600]` | Read-only dashboard on 127.0.0.1. |
| `token` | Make sure a valid INDmoney token is cached (TOTP from the Keychain, one generation at a time). Never prints the token. |
| `history-sync [--days 25]` | Store INDmoney 15-minute history for the 50 names and NIFTY 50. |
| `collect [--until 15:35]` | The live-price collector: one INDmoney WebSocket, quotes and 1-minute candles into the desk, tick-driven exits. Runs without Claude. |
| `xcheck` | Compare Kite and INDmoney prices; a gap over 0.5% halts entries. |
| `tickets` / `approve N` / `decline N "why"` | Entry tickets: every entry waits for your approval, and the engine re-checks every rule at the price when you approve. |
| `auto [--approve-paper]` | One deterministic `orb15` paper cycle: build the watchlist when due, mark exits, submit a listed break. Safe every minute; see [`docs/unattended-paper.md`](docs/unattended-paper.md). |
| `funnel` | Count today's watchlist and entry rejection reasons, so a no-trade day says which gate stopped it. Also shows universe `coverage` and `signals` (valid quotes, breakout observations vs unique breakouts, feed problems, execution blocks). See `docs/stock-selection.md`. |
| `rvol [--symbol X]` | Read-only: how each symbol's relative volume was calculated at the 09:31 build and the 10:30 refresh, and how the two differ. |
| `halt [reason]` / `resume` | Block or allow new entries. |
| `ingest` | Read a Kite reply from stdin into the desk (the hook does this automatically). |

## The strategy: `orb15`
Opening-range breakout on a relative-volume watchlist. It is the only setup the engine accepts, so results stay
comparable.

- **Universe:** Nifty 50 and Next 50 (see `config.toml`).
- **Watchlist (09:31):** relative volume of the first 15 minutes at least 1.5x its 14-session average, ATR(14) at
  least 1.2% of price, stop distance 0.3% to 1.0%, bid/ask spread at most 0.05%, traded value at least Rs 15 crore.
  Keep the top six. Frozen after 09:31; one refresh allowed after 10:30.
- **Entry:** a listed name, in the listed direction, after the 09:15 to 09:30 range breaks. Before 11:30. At most 3 entries a day.
- **Stop and target:** stop at the far side of the range (or 0.25 ATR from entry if wider); target 2R. The engine also
  requires reward:risk of at least 1.5 after charges.
- **Exit:** stop, target, or the 15:15 square-off.

### Honest status
A one-year replay on the Nifty 50 (152 trades, real Zerodha charges, 0.05% slippage per side; paper fills use the same 0.05%, `[fills] slippage_pct_equity`) averaged
**-0.12R per trade**; at 0.10% slippage it averaged -0.25R. The idea has **not** passed its production gate
(at least +0.10R after costs, t of at least 2, at least 500 trades, positive in every year, positive at 2x slippage,
then 60 forward paper sessions, then three months at the smallest real size). The paper run is a workflow and
evidence test, not a proven strategy. See `docs/stock-selection.md` and `research/`.

## Risk limits
All in [`config.toml`](config.toml); the engine enforces them and Claude may not edit them (the permission file asks
before any edit).

| Limit | Default |
|---|---|
| Virtual capital | Rs 10,00,000 |
| Risk per trade (incl. estimated charges) | 1.0% of capital |
| Max open risk | 8.0% |
| Max open positions / entries per day | 3 / 3 |
| Max position size, no leverage | 20% of capital |
| Daily loss limit (realised + open) | 3.0%, blocks new entries |
| Weekly loss limit | 6.0%, blocks new entries |
| Entries allowed | 09:15 to 14:45 market gate; `orb15` itself stops at 11:30 |
| Square-off | 15:15 |
| Quote freshness | 180 seconds; a stale quote fails closed |
| Round-trip charges vs planned risk | at most 25% |

## Dashboard, watcher and terminal summary
- **Dashboard:** `.venv/bin/paperdesk web`, then open <http://127.0.0.1:8600>. Read-only and bound to this machine.
  Overview (active and closed trades, fills, NIFTY chart), Technicals, History, Decisions, Gates, Pipeline,
  today's watchlist with each filter value. The NIFTY chart uses Yahoo (unofficial, display only); fills, stops
  and decisions use the Kite prices fetched each cycle.
- **Watcher:** run `.venv/bin/paperdesk watch` under Claude Code's Monitor tool so an alert wakes the session. An alert
  only means "look now": run a cycle and let `mark` decide the exit.
- **Terminal summary:** `.venv/bin/paperdesk summary --every 30` in your own terminal. `live est` uses the Yahoo price.

## Decision file format
`decisions/<YYYYMMDD-HHMM>.json`, submitted with `paperdesk submit`. Submit even when doing nothing so the view is logged.
A cycle id can be submitted once.

```json
{"cycle_id": "20261202-1005",
 "market_view": "index trend, levels, VIX, what you expect and why",
 "levels": [{"price": 25850, "label": "15m close below: market turning down"}],
 "equity": "TRADE: INFY short, opening range broke with volume",
 "decisions": [
  {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": "SELL", "stop": 1180, "target": 1140,
   "setup": "orb15", "rationale": "...", "invalidation": "...", "lessons_applied": ["L3: ..."]},
  {"action": "close", "position_id": 2, "reason": "invalidation hit: ..."}
 ]}
```
`equity` is required every cycle (verdict first: TRADE, HOLD or NO TRADE, then the reason). Unknown fields are
rejected. Futures, options and spreads are rejected by the schema.

## Research and backtests
`research/` holds one-off analysis scripts and their results (excluded from linting): the replay harness runs
`paperdesk/replay.py` over stored 15-minute candles with point-in-time watchlists, real Zerodha charges and
slippage. Examples: `research/run_replay.py` (the strategy), `run_ideas.py`, `run_gaps.py` (gap-and-go / gap-fade,
no edge), `run_capital.py` (Rs 30,000 sizing), `run_next50.py` (the next tier of stocks: more trade days but a weaker
edge; the desk has nevertheless traded both since 2026-12-11). They read the desk database, so load history first
(`load-history`).

## Project layout
```
paperdesk/        engine, models, costs, watchlist, replay, feed, watcher, dashboard, CLI
.claude/          settings (permissions, hook), hook script, skills: trade-loop and eod
config.toml       limits and the universe
docs/             architecture and stock-selection rules with evidence
journal/          playbook (process rules) and the paper clock
research/         replay scripts and results
tests/            pytest suite
decisions/        daily decision files (git-ignored apart from a placeholder)
```

## Development
```bash
make test                      # pytest -q and ruff check
.venv/bin/pytest -q            # tests only
.venv/bin/ruff check .         # lint
```
Tests come first for any code change. The suite includes a scope guard (`tests/test_scope.py`) that fails if
futures, options or spread code is reintroduced.

## What paper results will not tell you
- Stops and targets are checked once per cycle (about 10 minutes) and by the watcher's alerts, not tick by tick; real
  moves in between are missed, and a real stop at the broker would trigger instantly.
- Fills assume the top of the book can absorb the whole order. No queue, market impact or rejections.
- NSE holidays are not listed; stale quote timestamps are what block trading then.
- Charges are from zerodha.com/charges as read on 2026-12-01.
- Under 30 closed trades the report refuses to call an edge. Even beyond that, paper flatters reality.
