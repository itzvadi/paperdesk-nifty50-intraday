# paperdesk rebuild: platform comparison and plan (reviewed, 2026-12-03)

Status: reviewed by Claude (Opus 5.5) on 2026-12-03; Fable 5.2 was not available. Nothing here is built yet.
Scope is unchanged: Nifty 50 equity intraday, paper only, no real-order code, F&O out of scope.

**Goal (user, 2026-12-03):** paper trading tests the setup. Production (real money, Zerodha) follows once the setup
is final, backtested, and paper trading has run cleanly for more than 2 weeks.

**Production execution model (user, 2026-12-03):** Claude proposes, the user decides and places. For each trade
Claude prepares an order ticket (symbol, side, quantity, entry, stop, target, reasons, lessons cited) and asks for
approval. On approval **the user places the order in Kite**. Claude never places, modifies or cancels a real order or
GTT, even with approval: the Kite `orders`/`gtt` tools stay denied in `.claude/settings.json`. The user places the
protective stop in Kite at entry, so the position is protected even if Claude, the laptop or the feed is down.

## Why rebuild

- Prices arrive only when a Claude cycle polls Kite (every ~15 min). Stops touched between cycles were missed
  (patched today with candle checks; polling is still the root cause).
- Marking and square-off depend on a live Claude session. If it dies, positions sit open.
- The live engine did not enforce the replayed rules (fixed today: list stop/target, chase limit, charges at final
  size, missed square-off excluded from stats, lesson duplication and cap). 149 tests pass, ruff clean, uncommitted.
- The strategy has no edge after costs so far (152 replayed trades, -0.12R). No platform fixes that.

## INDmoney API: tested 2026-12-03, pre-market

| Item | Result |
|---|---|
| TOTP token generation (`POST api.indmoney.com/generate/token`) | Works. Keychain holds Client ID, MPIN, TOTP secret only |
| REST quotes, 50-name universe | All 50 map to INDmoney security IDs; batch LTP works |
| NIFTY 50 index | `NIDX_40000001` works (docs' `26000` does not) |
| Full quote fields | open/high/low/prev close, 5-level depth, volume. No VWAP, no timestamp seen |
| Historical candles | 1/5/15 minute work, 5 names per call, ~0.2 s. Range per call is capped (25 days of 15m returned 5 sessions): page by date. **How far back it goes is unknown** |
| Price WebSocket | Connects and authenticates. No ticks pre-market: fields, rate and index streaming untested |
| Static IP | Deliberately empty: the API cannot place orders from this machine |

## Options compared

| Option | What it is | Fit for us |
|---|---|---|
| **Keep paperdesk, add direct INDmoney feed** | Our engine, risk rules, lessons, Claude decides; new collector + token helper | **Chosen.** Smallest change; keeps the paper-only guarantee and every tested rule |
| Kite Connect API (Zerodha) | Paid API from the broker the user will trade on: ticks, long intraday history | Worth pricing: data from the execution broker removes a source mismatch in production. Not needed for the first build |
| OpenAlgo | Self-hosted (Flask, AGPL) unified broker API, IndMoney adapter, WebSocket proxy, sandbox with auto square-off | Live-order path one toggle away; sandbox is "not an exchange emulator"; adds a server, DB and UI to run. Reuse ideas only |
| NautilusTrader | Open-source event-driven engine, same code in backtest and live | Right idea (parity), wrong cost: custom INDmoney adapter and a steep learning curve |
| Tradetron | Hosted no-code platform with paper trading | Strategy lives in their builder; Claude cannot drive it as code; our engine and lessons would be lost |
| AlgoTest / Streak | No-code; options-first / Zerodha alerts | Out of scope or too limited |

## Review findings (2026-12-03)

Must fix in the plan:
1. **Evidence before plumbing.** Production depends on the backtest gate (>= 500 trades over 2+ years). If INDmoney
   history does not reach back 2 years at 15-minute resolution, that gate cannot be met from this source and the
   source decision changes. Probing history depth is one hour of work and must come first.
2. **WebSocket fields are unverified.** The engine needs bid/ask (spread filter), volume x average price (traded
   value) and a timestamp (staleness). The REST quote has no VWAP or timestamp. The collector design is fixed only
   after a recorded live session at 09:15 shows what the quote mode sends.
3. **Double booking.** `Desk._book` updates `WHERE status='open'` but does not check the row count, so a collector
   and a Claude cycle closing the same position would both report a close. Check `rowcount`; take
   `BEGIN IMMEDIATE` around gate-and-insert and close.
4. **The laptop sleeps.** launchd jobs do not run while asleep and the WebSocket drops. Keep the machine awake in
   market hours (`caffeinate` under the job, on power), detect gaps on wake, and backfill 1-minute candles from
   INDmoney REST for open positions so stops touched during the gap are still applied.
5. **Keychain from a background job.** A launchd process reading the MPIN/TOTP may hit a Keychain "allow access"
   dialog and hang. Grant access once interactively, run the job in the user's login session, and fail closed with
   a log line if the secret cannot be read.
6. **One token owner.** Only `paperdesk token` may call `/generate/token`; every other process reads the cached
   token. Any other generation (a test script, a second process) silently kills the collector's token.
7. **Paper must model the production workflow.** In production the user places the entry after approval, minutes
   later, and the exit is an exchange stop. Paper entries should fill at the price when the user approves, not when
   Claude proposed; approvals that time out are recorded as missed. Otherwise the 2-week run tests a workflow that
   will not exist.
8. **Zerodha specifics to verify before go-live:** whether GTT supports MIS intraday (if not, the protective stop is
   an SL-M order with MIS product); Zerodha's own MIS auto square-off time and charge (paper square-off at 15:15 must
   stay before it); SEBI retail-algo rules, which apply to API orders but not to orders the user places by hand.

Nice to have: Kite cross-check of prices (keep it, but cheap); store 1-minute bars built from ticks, not every tick;
a recorded tick session as a test fixture; push a notification to the user's phone when an approval is waiting.

Cut for now: OpenAlgo, NautilusTrader, dashboards beyond the existing one.

## Plan (in order)

| # | Step | Done when |
|---|---|---|
| 0 | **Land today's fixes** on a branch (commit when the user asks) | 149 tests green, committed |
| 1 | **History depth probe** (read-only script): oldest 15m and 1m candle INDmoney returns for 2-3 names | We know whether 2 years of 15m history exists |
| 2 | **Live field check at 09:15** (read-only script): record 10 minutes of WebSocket quote ticks for 5 names + NIFTY | Fields, timestamps, tick rate and index support documented |
| 3 | **Token helper** `paperdesk token`: sole generator; TOTP from Keychain; never retries a rejected code; refuses within 60 s and for 15 min after a rejection; caches token + expiry (07:00 IST) in one Keychain item; file lock; never prints the token | Tests with a fake server; one real generation works |
| 4 | **Collector** `paperdesk collect`: one WebSocket for the 50 names + NIFTY; normalises into `quotes` and 1-minute `candles`; reconnect with backoff; heartbeat; quotes go stale when ticks stop (fail closed); gap backfill from REST after reconnect or wake | Tests with a fake WebSocket and the recorded session; runs a full session |
| 5 | **Concurrency fix** (finding 3) | A test closes one position from two connections: one close, one rejection |
| 6 | **Tick-driven exits**: the collector runs `mark` (throttled to once a second) for symbols with open positions; HALT blocks entries, never exits | Stop/target/square-off within seconds with no Claude cycle |
| 7 | **History and backtest**: paged INDmoney history (as far back as step 1 found); replay orb15 at the gate | Gate result recorded in `journal/` |
| 8 | **Replay/live parity**: one rules module for `replay.py` and the engine; a stored day replayed through the live engine gives the same trades | Parity test green |
| 9 | **Approval flow on paper**: ticket, user approves/declines in chat, fill at approval-time price, timeout = missed | 2-week paper clock starts here |
| 10 | **launchd job** 09:00-15:35 with `caffeinate`, installed by the `deployer` agent | Survives a closed Claude session for a full day |
| 11 | **Go-live checklist** `docs/go-live.md` (below) | User signs off |

If step 1 shows less than 2 years of history, stop after step 2 and decide the data source (Kite Connect or
another history source) before building steps 3-4.

Go-live checklist (all must hold before any real order):
- Backtest gate from `docs/stock-selection.md`: >= 500 trades over 2+ years, positive expectancy after costs and
  realistic slippage, rules identical to live (step 8).
- Paper: >= 10 sessions on the new setup with the approval flow; zero missed square-offs, zero unpriced exits,
  feed uptime logged; paper results inside the backtest's range.
- Start size: fixed small capital and per-trade risk chosen by the user; a daily loss stop that halts proposals.
- Every order placed by the user in Kite, with the protective stop placed at entry.
- Zerodha specifics in finding 8 verified.

## Decisions needed from the user

- CLAUDE.md says prices reach the desk only through the capture hook. Approve changing it to "the capture hook or
  the INDmoney collector".
- Approve a background launchd job with `caffeinate` during market hours.
- Approve the order above (history probe and live field check before the token helper and collector).

## Safety rules carried into the rebuild

- No order, GTT, modify or cancel endpoint anywhere in the code; `tests/test_scope.py` extended to fail on them.
- Static IP stays empty until the user explicitly decides otherwise.
- Secrets only in the Keychain; never printed, logged, or committed.
- Kite `orders`/`gtt` tools stay denied; Claude never places real orders.
