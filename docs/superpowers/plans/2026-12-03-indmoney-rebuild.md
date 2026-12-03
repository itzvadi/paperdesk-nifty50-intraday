# INDmoney Live-Feed Rebuild Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Claude-polled Kite prices with a live INDmoney WebSocket feed that runs without a Claude session, fills paper exits within seconds, and puts every paper entry through the user-approval step production will use.

**Architecture:** A TOTP token manager is the only thing that creates INDmoney tokens. A collector process holds one price WebSocket and writes normalised quotes and 1-minute candles into the existing `desk.db`. It calls `Desk.mark()` every second while positions are open. The engine stays the only thing that fills. Kite becomes a cross-check source written to its own table. Claude cycles still decide, but each entry becomes a ticket the user approves or declines.

**Tech Stack:** Python 3.12+, sqlite3 (WAL), `websockets` (new dependency), stdlib `urllib`/`hmac`, macOS `security` CLI for the Keychain, launchd for scheduling, pytest and ruff.

**Spec:** `docs/rebuild-plan.md` (reviewed 2026-12-03). Read it first. Also read `CLAUDE.md`, `docs/stock-selection.md` and `paperdesk/engine.py`.

## Global Constraints

- Paper only. No code may place, modify or cancel a real order or GTT. Kite `orders`/`gtt`/`alerts`/`portfolio`/`mutual_funds` stay denied in `.claude/settings.json`. The INDmoney Static IP stays empty.
- Equity intraday, Nifty 50 universe from `config.toml`. No F&O (`tests/test_scope.py` must stay green).
- Secrets live only in the macOS Keychain, account `$USER`, services `paperdesk-indmoney-client-id`, `paperdesk-indmoney-mpin`, `paperdesk-indmoney-totp`. The token cache is `paperdesk-indmoney-token`. Never print, log, commit or put in a URL any secret or token. Test fakes use obvious dummy values.
- Token endpoint: `POST https://api.indmoney.com/generate/token`, header `x-api-key: <client id>`, JSON body `{"mpin": ..., "totp": ...}`. The token is in response field `token`, and the response also carries `expires_in`.
- Token rules (INDmoney): one live token at a time, and a new one kills the old one. At most 1 generation per 60 s. 5 wrong TOTP codes cause a 15-minute lockout. A token expires at 07:00 IST the next day.
- REST base: `https://api.indstocks.com`. Header `Authorization: <token>` (raw, no "Bearer"). Scrip codes are `NSE_<security_id>`. NIFTY 50 is `NIDX_40000001`. History allows at most 5 codes per call; `start_time`/`end_time` are epoch milliseconds, and candle `ts` is epoch seconds.
- WebSocket: `wss://ws-prices.indstocks.com/api/v1/ws/prices`, same `Authorization` header. Subscribe message `{"action":"subscribe","mode":"quote","instruments":["NSE:<id>", ..., "NIDX:40000001"]}`. At most 100 instruments per connection.
- The engine's quote dict shape is fixed: `{"volume","vwap","prev_close","high","low","ts","traded","last","bid","ask","token"}`. `ts` is an ISO datetime with +05:30, `traded` is an ISO datetime or null, and `token` is an int (INDmoney security id).
- Index token in candles and quotes: `40000001` (config `[market] index_token`). Times are IST (`paperdesk.engine.IST`).
- Verify with `.venv/bin/pytest -q` and `.venv/bin/ruff check .` (line length 130). Commit on branch `rebuild-indmoney`, never on `main`. End each commit message with the attribution lines the session gives.
- Model routing: build in the main session. Installing the launchd job (Task 8) goes to the `deployer` subagent. Never pass a model to the Agent tool.

## Review Focus

1. Ticks stop arriving while the socket stays open. Quotes must go stale and entries must be refused, and the heartbeat must show the feed as stale. Test in Task 5.
2. The token expires or is revoked mid-session (the socket closes, or REST returns 403). There must be exactly one regeneration attempt, then the collector stops cleanly, with no loop toward the lockout. Test in Task 5.
3. The laptop sleeps or the network drops while a position is open. On reconnect, 1-minute bars for the gap are backfilled from REST and a stop touched in the gap is applied. Test in Task 5.
4. The collector and a Claude cycle close the same position at once. Exactly one close is booked. Test in Task 4.
5. The Kite capture hook still runs (cross-check calls). Kite quotes must never overwrite collector quotes or candles. Test in Task 4.

---

### Task 0: Start the branch with today's fixes

**Files:**
- Modify: none. The working tree already holds the reviewed engine fixes (`paperdesk/engine.py`, `paperdesk/watchlist.py`, `tests/test_hardening.py`, `tests/test_watchlist.py`, `.claude/settings.json`) plus `docs/rebuild-plan.md` and this plan.

- [ ] **Step 1: Stop today's old-style cycles.** Run CronList and CronDelete every trade-loop job: they would poll Kite while the build is in progress. Today's trading restarts in Task 9.
- [ ] **Step 2: Verify.** Run `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: `149 passed`, `All checks passed!`
- [ ] **Step 3: Branch and commit.**

```bash
git switch -c rebuild-indmoney
git add paperdesk tests .claude/settings.json docs
git commit -m "Enforce replayed orb15 rules, intrabar stops, missed square-off handling; INDmoney rebuild plan"
```

### Task 1: INDmoney facts (09:15 recording and history depth)

Run this task first, at or just after 09:15 IST. It is read-only.

**Files:**
- Create: `research/indmoney_probe.py` (lint-excluded), `research/indmoney-ws-2026-12-03.jsonl`, `docs/indmoney-feed.md`
- Create: `tests/fixtures/indmoney_ws_sample.jsonl` (the first 30 lines of the recording)

**Interfaces:**
- Produces: `docs/indmoney-feed.md`, which documents the exact quote-message field names (price, bid/ask, volume, average price if any, timestamp if any, instrument key) and the per-interval history range cap. Tasks 3 and 5 use it.

- [ ] **Step 1: Write the probe script.** Subcommand `ws --minutes 10` subscribes in quote mode to 5 names (RELIANCE, INFY, HDFCBANK, SBIN, TCS) plus `NIDX:40000001`. It writes each raw message as one JSON line with `received` (ISO IST) added. Subcommand `depth` finds the oldest 15minute and 1minute candle INDmoney returns for RELIANCE: request 5-day windows going back until a window returns no candles (stop at 3 years), then print the oldest date found per interval and the largest window that returns full data. The token comes from the dashboard-free path: run the Task 2 token helper if it exists, otherwise generate one inline once with the same rules (one attempt, no retry). Never print the token.
- [ ] **Step 2: Run** `.venv/bin/python research/indmoney_probe.py ws --minutes 10` and `... depth`. Expected: a non-empty JSONL file, and two oldest dates.
- [ ] **Step 3: Write `docs/indmoney-feed.md`.** Include the field mapping table to the engine quote dict, the tick rate per name, whether NIFTY streams, the history depth per interval, and the per-call range cap. If 15minute history reaches back less than 2 years, write "BACKTEST GATE NOT REACHABLE FROM INDMONEY" at the top. This does not block Tasks 2-9; it blocks go-live.
- [ ] **Step 4: Copy 30 lines** into `tests/fixtures/indmoney_ws_sample.jsonl`. Check that it holds no token: `grep -c eyJ tests/fixtures/indmoney_ws_sample.jsonl` should print 0.
- [ ] **Step 5: Commit** these files with the message `INDmoney feed facts: field mapping and history depth`.

### Task 2: Token manager

**Files:**
- Create: `paperdesk/secrets.py`, `paperdesk/indmoney_auth.py`, `tests/test_indmoney_auth.py`
- Modify: `paperdesk/cli.py` (add `token` subcommand), `.claude/settings.json` (allow `Bash(.venv/bin/paperdesk token)`)

**Interfaces:**
- Produces:
  - `secrets.Keychain().get(service: str) -> str | None` and `.set(service: str, value: str) -> None`, using `security find-generic-password -a $USER -s <service> -w` and `security add-generic-password -U -a $USER -s <service> -w <value>`.
  - `indmoney_auth.totp(secret_b32: str, at: float) -> str` gives the 6-digit RFC 6238 code (SHA-1, 30 s step).
  - `indmoney_auth.next_expiry(now: datetime) -> datetime` gives the next 07:00 IST strictly after `now`.
  - `indmoney_auth.TokenError(Exception)`: its message never contains secrets.
  - `indmoney_auth.TokenManager(secrets, post, state_dir: Path, now: Callable[[], datetime])` with `.token() -> str` and `.status() -> dict`. `post(url, headers, body) -> tuple[int, dict | str]`.

- [ ] **Step 1: Write failing tests** with a dict-backed fake secrets object, a recording fake `post`, and a settable clock:
  - `test_totp_matches_rfc6238_vector`: `totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59) == "287082"`
  - `test_expiry_is_next_0700_ist`: 06:59 on day D gives 07:00 on D; 07:00 on D gives 07:00 on D+1.
  - `test_cached_token_is_reused_without_a_call`: cache `{"token":"T","expires":<future>}` returns `"T"` with 0 posts.
  - `test_missing_cache_generates_once_and_stores`: 1 post with header `x-api-key` and body keys `mpin` and `totp`. The cache holds `token` and `expires = min(next_expiry(now), now + expires_in)`.
  - `test_cache_expired_at_0700_generates_again`
  - `test_rejected_code_is_not_retried_and_blocks_15_minutes`: a 4xx raises TokenError after 1 post. A second `.token()` 5 minutes later raises without posting. At 16 minutes it posts again.
  - `test_refuses_a_second_generation_within_60_seconds`: success, the cache is deleted externally, then `.token()` 30 s later raises without posting.
  - `test_reply_without_token_field_stores_nothing`
  - `test_token_never_in_cli_output`: `cli.main(["token"])` with a patched manager prints JSON `{"ok":true,"source":...,"expires":...}`, and the token string does not appear in stdout.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_indmoney_auth.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** State file `<state_dir>/token-state.json` holds `{"last_attempt": iso, "last_failure": iso|null}` and nothing secret. Take a cross-process lock with `fcntl.flock` on `<state_dir>/token.lock` around check-then-generate, and re-read the cache after getting the lock. If `now % 30 > 27`, sleep until the next step before computing the code. `status()` reports `{"cached": bool, "expires": iso|null, "last_failure": iso|null}`.
- [ ] **Step 4: Run** the full suite and ruff. Expected: PASS.
- [ ] **Step 5: Real check (once).** Run `.venv/bin/paperdesk token`. Expected: `"ok": true`. Running it again prints `"source": "cache"`.
- [ ] **Step 6: Commit** with the message `TOTP token manager: sole token generator, cached until 07:00 IST`.

### Task 3: INDmoney REST client and history sync

**Files:**
- Create: `paperdesk/indmoney.py`, `tests/test_indmoney.py`
- Modify: `paperdesk/cli.py` (add `history-sync`), `.claude/settings.json` (allow `Bash(.venv/bin/paperdesk history-sync)`)

**Interfaces:**
- Consumes: `TokenManager.token()` (Task 2).
- Produces:
  - `indmoney.INDEX_ID = 40000001`
  - `indmoney.Client(token: Callable[[], str], get: Callable[[str, dict], tuple[int, object]])`
  - `Client.ids(names: list[str], cache_dir: Path) -> dict[str, int]`: from the `/market/instruments?source=equity` CSV, rows with `EXCH == "NSE"`, `SERIES == "EQ"`, `TRADING_SYMBOL` in names. Cached per day in `cache_dir/instruments-YYYY-MM-DD.json`. Raises ValueError listing any names it can't map.
  - `Client.history(ids: list[int], interval: str, start: datetime, end: datetime, index: bool = False) -> list[tuple]`: rows `(token, interval, ts_iso_ist, o, h, l, c, v)`. Batches 5 codes per call, pages windows by the range cap from `docs/indmoney-feed.md`, removes duplicate timestamps, and keeps at most 5 requests per second.
  - On 403 it raises `TokenError("token rejected")`, with no retry. It retries once on 5xx or a timeout.
- [ ] **Step 1: Write failing tests** with a fake `get`:
  - `test_ids_map_all_fifty_and_report_missing`
  - `test_history_batches_five_codes_and_pages_windows`: 12 ids give 3 batches, and windows follow the cap.
  - `test_history_converts_epoch_seconds_to_ist_iso_and_dedupes`: candle `ts` 1796204700 becomes `"2026-12-02T15:15:00+05:30"`.
  - `test_index_uses_nidx_prefix`
  - `test_403_raises_token_error_without_retry`
- [ ] **Step 2: Run, and expect it to fail.**
- [ ] **Step 3: Implement** the client, plus `paperdesk history-sync [--days 25] [--interval 15minute]`. It stores 15minute candles for every universe name and NIFTY (token 40000001) through `Desk.put_candles` (Task 4).
- [ ] **Step 4: Run** the suite and ruff. Expected: PASS.
- [ ] **Step 5: Commit** with the message `INDmoney REST client: instrument ids, paged history sync`.

Tasks 3 and 4 touch different files. Commit Task 4 before running `history-sync` for real.

### Task 4: Engine data-source switch, Kite isolation, concurrency

**Files:**
- Modify: `config.toml` (add `[data] source = "indmoney"`; under `[market]` add `index_token = 40000001` and `holidays = ["2026-12-25"]`), `paperdesk/engine.py`, `paperdesk/web.py:13`, `paperdesk/cli.py` (add `xcheck`), `.claude/settings.json` (allow `Bash(.venv/bin/paperdesk xcheck)`)
- Test: `tests/test_datasource.py`

**Interfaces:**
- Produces:
  - `Desk.put_quotes(quotes: dict[str, dict]) -> int`: rows keyed `"NSE:<NAME>"` and `"NSE:NIFTY 50"`, in the engine quote shape.
  - `Desk.put_candles(rows: list[tuple]) -> int`
  - `Desk.xcheck(max_pct: float = 0.5) -> dict`: compares the fresh `kite_quotes.last` against fresh `quotes.last` for shared symbols. It returns `{"checked": n, "worst_pct": x, "halted": bool}` and calls `halt()` when a difference exceeds `max_pct`.
  - `Desk.lock()`: a context manager that takes a `fcntl.flock` on `<data_dir>/desk.lock`. `submit()` and `mark()` run inside it.
  - When `cfg["data"]["source"] == "indmoney"`, `Desk.ingest()` (the Kite hook path) writes quotes into a new table `kite_quotes(symbol PRIMARY KEY, data)` and stores no Kite candles.
  - `build_watchlist` uses `cfg["market"]["index_token"]` (default 256265 when absent), and so does `web.py` (`NIFTY_TOKEN` comes from config).
  - `_book` returns a close only when the `UPDATE ... WHERE status='open'` changed a row. Otherwise it raises `Reject("already closed")`, which `mark()` skips.
- [ ] **Step 1: Write failing tests:**
  - `test_kite_hook_quotes_go_to_kite_table_when_source_is_indmoney`: after `put_quotes` with `last` 100, Kite ingest with `last` 105 leaves `quotes` at 100. The `kite_quotes` row is 105. The candle count is unchanged.
  - `test_xcheck_halts_on_large_mismatch_and_passes_small_ones`: 0.2% passes, and 1% sets HALT.
  - `test_watchlist_uses_configured_index_token`
  - `test_same_position_closed_twice_books_once`: two `Desk` objects on one directory, both holding the open row. The first `_book` closes it, and the second raises Reject. The DB shows one close.
  - `test_holiday_blocks_entries`: this one already exists in `test_hardening.py`; keep it green with the new config.
- [ ] **Step 2: Run, and expect it to fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the suite and ruff. Expected: PASS. Existing tests use the conftest config, so set `c.setdefault("data", {"source": "kite"})` in `tests/conftest.py` to keep the old behaviour there.
- [ ] **Step 5: Commit** with the message `INDmoney as primary source; Kite quotes isolated for cross-check; single close under concurrency`. Then run `.venv/bin/paperdesk history-sync` for real. Expected: 15minute candles for 50 names and NIFTY.

### Task 5: Collector

**Files:**
- Create: `paperdesk/collector.py`, `tests/test_collector.py`
- Modify: `pyproject.toml` (add `websockets>=13` to dependencies, then `.venv/bin/pip install -e .`), `paperdesk/cli.py` (add `collect`), `.claude/settings.json` (allow `Bash(.venv/bin/paperdesk collect:*)`)

**Interfaces:**
- Consumes: `TokenManager.token()`, `Client.ids/history`, `Desk.put_quotes/put_candles/mark/_open_rows`, `docs/indmoney-feed.md`.
- Produces:
  - `collector.normalize(msg: dict, received: datetime, names_by_id: dict[int, str]) -> tuple[str, dict] | None`: returns `("NSE:INFY", quote)` or `("NSE:NIFTY 50", quote)`. Use the field mapping from `docs/indmoney-feed.md`. If the message has no exchange timestamp, `ts` is `received`. `traded` is `ts`.
  - `collector.MinuteBars().add(token: int, ts: datetime, price: float, cum_volume: float) -> list[tuple]`: returns the bars that closed, as candle rows with interval `"1minute"`.
  - `collector.Vwap().add(token, price, cum_volume) -> float`: a running Σ(price×Δvolume)/ΣΔvolume. Use it when the feed has no average price. Seed it from the REST 1minute candles (typical price × v) when starting after 09:15.
  - `collector.Collector(desk, client, token_fn, connect, now, until: time = time(15, 35))` with `async run() -> int`. The exit code is 0 at `until` and 2 on a token failure.
  - Heartbeat `<data_dir>/collector.json`: `{"ts": iso, "connected": bool, "ticks": n, "last_tick": iso|null}`.
- Behaviour to pin:
  - One connection and one subscribe message for 50 names plus the index.
  - Quotes are flushed to the DB at most once a second, batched.
  - `mark()` runs once a second while any position is open, and also at 15:15:00.
  - Reconnect backoff is 1, 2, 4, 8, 16, 30 s, capped at 30.
  - After any reconnect, REST 1minute history from the last stored bar to now is backfilled for tokens with open positions, then `mark()` runs.
  - On an auth failure (a 403 handshake, or a close with an auth reason), `token_fn()` is called once. If it raises or the reconnect fails again, log and return 2.
  - HALT never stops the collector.
  - The log goes to `<data_dir>/collector.log` and never contains the token.
- [ ] **Step 1: Write failing tests** with a fake `connect` that yields scripted messages from `tests/fixtures/indmoney_ws_sample.jsonl`, and a settable clock:
  - `test_normalize_fixture_lines_into_engine_quotes`: every fixture price message gives the engine shape with bid < ask, and the index maps to `"NSE:NIFTY 50"`.
  - `test_minute_bars_close_on_minute_change_with_volume_deltas`
  - `test_vwap_from_volume_deltas`
  - `test_collector_quotes_let_a_paper_entry_fill`: after the collector writes, `desk.submit` of a valid trade is `filled`.
  - `test_silent_feed_makes_quotes_stale_and_entries_refused` (Review Focus 1): with no messages for 200 s, submit is rejected as stale and the heartbeat `last_tick` is older than 180 s.
  - `test_stop_hit_by_tick_closes_within_a_second`
  - `test_reconnect_backfills_gap_and_applies_stop` (Review Focus 3): the connection drops, the backfill returns a bar with low < stop, and the position closes with reason `stop`.
  - `test_auth_failure_regenerates_once_then_exits_2` (Review Focus 2): `token_fn` is called exactly once.
  - `test_log_never_contains_token`
- [ ] **Step 2: Run, and expect it to fail.**
- [ ] **Step 3: Implement** the collector and `paperdesk collect [--until HH:MM]`.
- [ ] **Step 4: Run** the suite and ruff. Expected: PASS.
- [ ] **Step 5: Live smoke test (market hours).** Run `.venv/bin/paperdesk collect --until <now+5min>` in the background. Then run `.venv/bin/paperdesk state` and `paperdesk screen`. Expected: fresh quotes for 50 names, heartbeat `connected: true`, and 1minute candles growing.
- [ ] **Step 6: Commit** with the message `INDmoney collector: live quotes, minute bars, tick-driven exits, gap backfill`.

### Task 5b: Live dashboard on collector data

Today the NIFTY chart reads Kite 5minute candles under token 256265 (`paperdesk/web.py:158`). Live prices and technicals come from the unofficial Yahoo feed (`paperdesk/feed.py`), and the page polls every 30 s (`paperdesk/dashboard.html:324`). Once the collector is the source, the chart would be empty. This task moves the dashboard onto collector data.

**Files:**
- Modify: `paperdesk/web.py`, `paperdesk/dashboard.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `candles` rows with interval `"1minute"` written by the collector (Task 5); `cfg["market"]["index_token"]` (Task 4); `<data_dir>/collector.json`.
- Produces:
  - `web.bars(desk, token: int, minutes: int, day: str) -> list[dict]` aggregates the day's 1minute candles into `minutes`-minute bars: open of the first, max high, min low, close of the last, sum of volume. Bars are aligned to 09:15.
  - `/api` charts NIFTY from `bars(desk, index_token, 5, today)`.
  - `/live?symbol=X` returns `{"price", "ts", "candles"}` from collector quotes and 1minute candles. It falls back to the Yahoo feed only when `cfg["data"]["source"] != "indmoney"`.
  - `/technicals` uses collector 5minute bars (aggregated) plus INDmoney day candles from `history-sync`.
  - `/api` includes `"feed": {"connected", "last_tick", "age_seconds"}` from `collector.json`.
  - The page polls `/api` every 5 s while visible (it stays at 30 s when hidden). It shows a red "FEED STALE" banner when `age_seconds > 30`.

- [ ] **Step 1: Write failing tests:**
  - `test_one_minute_bars_aggregate_to_five_minute_bars_aligned_to_0915`: 10 one-minute bars from 09:15 give 2 bars with the right OHLCV.
  - `test_api_charts_nifty_from_collector_candles`: the index-token 1minute rows appear as 5minute bars in `/api` `candles`.
  - `test_live_uses_collector_quotes_when_source_is_indmoney`: the response price equals the stored quote `last`, and Yahoo is not called (the fake feed raises if it is).
  - `test_api_reports_stale_feed`: a `collector.json` `last_tick` 60 s old gives `feed.age_seconds >= 60`.
- [ ] **Step 2: Run, and expect it to fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the suite and ruff. Expected: PASS. Then run `.venv/bin/paperdesk web` with the collector running. Expected: the NIFTY chart moves every 5 s with no Kite calls.
- [ ] **Step 5: Commit** with the message `Dashboard on collector data: 1m to 5m bars, live prices, feed-stale banner`.

### Task 6: Paper approval flow

**Files:**
- Modify: `paperdesk/engine.py`, `paperdesk/cli.py` (add `approve`, `decline`, `tickets`), `config.toml` (add `[approval] required = true` and `timeout_minutes = 5`), `.claude/settings.json` (allow `approve`, `decline`, `tickets`)
- Test: `tests/test_approval.py`

**Interfaces:**
- Produces:
  - Table `tickets(id INTEGER PRIMARY KEY, created TEXT, cycle_id TEXT, decision TEXT, status TEXT, decided TEXT, result TEXT)`. Status is one of `pending`, `filled`, `rejected`, `declined`, `expired`.
  - When `approval.required`, each open decision in `Desk.submit` runs every check now (dry run, no insert). If it would fill, it returns `{"status": "pending", "ticket": id, "preview": {"qty", "entry", "stop", "target", "risk"}}`. If not, it is rejected as before. Closes are never ticketed.
  - `Desk.approve(ticket: int) -> dict` re-runs every rule against the quote at approval time, then fills or rejects. If the ticket is older than `timeout_minutes`, it becomes `expired`.
  - `Desk.decline(ticket: int, reason: str) -> dict`
- [ ] **Step 1: Write failing tests:**
  - `test_entry_becomes_a_pending_ticket_not_a_fill`
  - `test_approve_fills_at_the_price_at_approval_time`
  - `test_approve_rechecks_rules`: after 11:30, an orb15 ticket is rejected on approval.
  - `test_ticket_expires_after_timeout`
  - `test_decline_records_reason_and_never_fills`
  - `test_closes_are_not_ticketed`
- [ ] **Step 2: Run, and expect it to fail.**
- [ ] **Step 3: Implement.** Split `_open` so the checks and plan can run without the insert.
- [ ] **Step 4: Run** the suite and ruff. Expected: PASS.
- [ ] **Step 5: Commit** with the message `Paper approval flow: tickets approved or declined by the user, re-checked at approval`.

### Task 7: Skills, rules and the paper-only guard

**Files:**
- Modify: `.claude/skills/trade-loop/SKILL.md`, `.claude/skills/eod/SKILL.md`, `CLAUDE.md`, `tests/test_scope.py`, `docs/architecture.md`, `README.md` (usage section)
- Create: `docs/go-live.md` (the checklist from `docs/rebuild-plan.md`, verbatim)

- [ ] **Step 1: Write failing tests** in `tests/test_scope.py`:
  - `test_no_order_endpoints_in_code`: across `paperdesk/*.py` and `.claude/hooks/*.py`, nothing matches `(?i)/orders?\b|place_?order|smart_orders|/gtt|ws-order-updates|modify_?order|cancel_?order`.
  - `test_token_endpoint_only_in_auth_module`: `generate/token` appears only in `paperdesk/indmoney_auth.py`.
  - `test_kite_order_tools_stay_denied`: the `settings.json` deny list contains `mcp__claude_ai_Kite_Zerodha__orders` and `mcp__claude_ai_Kite_Zerodha__gtt`.
  - `test_every_command_the_skills_run_is_allowed_without_a_prompt` already exists in `tests/test_hardening.py` and must stay green after the skill edits.
- [ ] **Step 2: Rewrite trade-loop step 3 (data).**
  - Before deciding, read `<data_dir>/collector.json`. If `last_tick` is more than 30 s old in market hours, stop and tell the user (run `paperdesk collect` if it is not running).
  - The watchlist inputs come from `paperdesk history-sync` (09:31) and collector quotes, not Kite.
  - Kite is used only for `mode=quote` on NIFTY 50 and two open or watchlist names, followed by `paperdesk xcheck`.
- [ ] **Step 3: Rewrite trade-loop step 6 (decide).** `submit` now returns pending tickets. Show the user each preview in one line: symbol, side, qty, entry, stop, target, risk in Rs, and the reason. Ask "approve or decline?". Run `paperdesk approve N` or `paperdesk decline N "<user's reason>"` only on the user's word in chat. No answer within 5 minutes means it expires. Note that in production the user places the order in Kite and Claude never does.
- [ ] **Step 4: Update eod.** Add ticket stats (approved, declined, expired, average approval time) and collector uptime from `collector.log`.
- [ ] **Step 5: Change CLAUDE.md.** "Prices reach the desk only through the capture hook or the INDmoney collector. Never type a price into the database or `ingest`." Add: "Claude never places, modifies or cancels a real order or GTT, even with the user's approval; the user places orders in Kite."
- [ ] **Step 6: Run** the suite and ruff. Expected: PASS.
- [ ] **Step 7: Commit** with the message `Trade loop on the INDmoney collector with user approval; paper-only guard tests; go-live checklist`.

### Task 8: Deploy the collector under launchd (deployer agent)

**Files:**
- Create: `ops/com.paperdesk.collector.plist`, `ops/README.md` (install, check and uninstall commands)

- [ ] **Step 1: Write the plist.**
  - Label `com.paperdesk.collector`.
  - ProgramArguments: `/usr/bin/caffeinate -i <repo>/.venv/bin/paperdesk collect`.
  - WorkingDirectory: the repo.
  - StartCalendarInterval: Weekday 1-5, Hour 9, Minute 0.
  - StandardOutPath and StandardErrorPath under `~/Library/Application Support/PaperDesk/`.
  - No secrets in the plist.
- [ ] **Step 2: Hand to the `deployer` subagent** (no model override) with this brief:
  - Copy the plist to `~/Library/LaunchAgents/`.
  - Run `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.paperdesk.collector.plist`.
  - Verify with `launchctl print gui/$(id -u)/com.paperdesk.collector`, and report the state and next run.
- [ ] **Step 3: Today's run.** If it is after 09:00, start it once now with `launchctl kickstart gui/$(id -u)/com.paperdesk.collector`. Confirm `collector.json` updates every second.
- [ ] **Step 4: Keychain check.** If `collector.log` shows the secret could not be read, ask the user to run `.venv/bin/paperdesk token` once in Terminal and click "Always Allow".
- [ ] **Step 5: Commit** with the message `launchd job for the INDmoney collector (09:00 weekdays, caffeinate)`.

### Task 9: Start trading on the new setup

- [ ] **Step 1: Run** `.venv/bin/pytest -q && .venv/bin/ruff check .`. Expected: all pass.
- [ ] **Step 2: Run** `paperdesk token` and `paperdesk state`, and read `collector.json`. Expected: the token is cached, quotes are fresh, and the collector is connected.
- [ ] **Step 3: Schedule trade-loop cycles** with CronCreate at the same times as before: `33,48 9`, `3,18,33,48 10-14`, `3,18 15` on weekdays. The prompt runs the trade-loop skill with approval. The collector handles exits between cycles.
- [ ] **Step 4: Log the start.** Add a line to `journal/` saying that the 2-week paper clock (10 sessions) starts today on the new setup.
- [ ] **Step 5: Tell the user** the branch is `rebuild-indmoney`, and offer to merge into `main` after the first full session.

## Not in this plan (follow-up plan after the first clean sessions)

- The 2+ year backtest at the `docs/stock-selection.md` gate (it depends on the Task 1 history depth).
- A shared rules module for replay and live, with a parity test.
- Pricing Kite Connect as the production-broker data source.
- Production order tickets for Kite. These need the user's explicit request, and the user places every order.
