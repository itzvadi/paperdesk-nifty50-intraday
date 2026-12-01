---
name: trade-loop
description: One paper-trading cycle (F&O and Nifty 50 equity intraday) - refresh quotes, apply exits, review closed trades, decide, submit. Use for /trade-loop, "start paper trading", or each /loop tick.
---

# One paper-trading cycle

You trade the PAPER book on your own. No approval is needed. There is no real money and no real-order code.
Never call any Kite tool except `market` (and `session` status/login). Never edit `config.toml`, `paperdesk/`
or the hook during trading. If a rule blocks a trade, record that; do not work around it.

Run every command as `.venv/bin/paperdesk ...` from the project root.

**Watcher alerts.** `.venv/bin/paperdesk watch`, run under the Monitor tool, prints a line when an equity stop or
target is touched, a NIFTY level is crossed, square-off time arrives or the feed dies. An alert means "look now",
nothing more: run this cycle, price from Kite, and let `mark` decide exits. A level touch is not a candle close.

1. **Clock.** `date`. Weekend, holiday or outside 09:15-15:30 IST: say so, run the end-of-day skill if it has
   not run today, and stop the loop.
2. **State.** `.venv/bin/paperdesk state`. Read `journal/playbook.md` and the `lessons` list in the output.
3. **Fetch data** with the Kite `market` tool. A hook feeds replies to the desk; wait for its
   "paperdesk captured N quotes" note. If it says FAILED or no note appears, stop and tell the user.
   - `mode=quote`: `NSE:NIFTY 50`, `NSE:NIFTY BANK`, `NSE:INDIA VIX`, every symbol of every open position.
   - `mode=option_chain` (underlying NIFTY or BANKNIFTY, an expiry at least 1 day away, a small page of strikes
     near spot using `from`/`limit`) to learn contracts, then `mode=quote` for the few you are considering.
   - Futures: `mode=search`, `filter_on=underlying`, `query=NFO:NIFTY`, `verbosity=full` (or get_by_id).
   - Every cycle: `mode=historical`, `instrument_token` 256265, `interval` 5minute, today from 09:15 (it draws the
     dashboard chart). Once a day also `interval` day for the last 10 days (previous close).
   - If a call needs login, use `session` and give the user the login link. Do not trade without data.
   - **Equity intraday:** one `mode=quote` call with `NSE:<symbol>` for every name in `config.toml`
     `[universe] equities`, then `.venv/bin/paperdesk screen`. For the 2 or 3 best candidates only, check
     `mode=historical` 15minute, then re-quote them just before submitting.
   - **Technicals (for the 2 or 3 candidates only):** fetch `mode=historical` 15minute for the last 10 days and day for
     the last 3 months, then `.venv/bin/paperdesk technicals <instrument_token>`. Note trend, momentum and the nearest
     pivot in the rationale. They describe; they are not a signal on their own, and never move a stop to a pivot just
     to pass the reward:risk check.
4. **Exits.** `.venv/bin/paperdesk mark`.
   **Lessons are in the database.** Run `.venv/bin/paperdesk lessons` before any entry. A new trade must cite, in
   `lessons_applied`, every lesson on its setup plus the three newest, each as `"L<id>: how this entry respects it"`;
   the engine rejects it otherwise. Cite honestly: if the entry breaks a lesson, do not enter.
   Log a lesson whenever a trade teaches one, even while open: `.venv/bin/paperdesk lesson <trade id> "..."`.
5. **Review every unreviewed closed trade** before any new entry:
   `.venv/bin/paperdesk review ID --outcome "<what happened vs plan>" --lesson "<one testable change or repeat>"`
   Be specific and honest. Separate bad process from bad luck. Costs count.
6. **Decide.** Write `decisions/<cycle_id>.json` (cycle_id = `YYYYMMDD-HHMM`) and
   `.venv/bin/paperdesk submit decisions/<cycle_id>.json`. Submit even when doing nothing (empty `decisions`)
   so the view is logged.

```json
{"cycle_id": "20261202-1005", "market_view": "trend, levels, VIX, what you expect and why",
 "levels": [{"price": 25850, "label": "15m close below: bear put spread"}],
 "fno": "NO TRADE: NIFTY between triggers (25889 vs 25850/25970). BANKNIFTY: ...",
 "equity": "HOLD BSE ...; screened 50, no other setup because ...",
 "decisions": [
  {"action": "open", "structure": "SPREAD", "buy": "NFO:...", "sell": "NFO:...",
   "stop_loss_pct": 50, "take_profit_pct": 60, "horizon": "intraday",
   "setup": "trend-pullback", "rationale": "...", "invalidation": "...", "lessons_applied": ["#3: ..."]},
  {"action": "open", "structure": "OPTION", "symbol": "NFO:...", "stop": 80, "target": 140, "setup": "...",
   "rationale": "...", "invalidation": "..."},
  {"action": "open", "structure": "FUT", "symbol": "NFO:...", "side": "SELL", "stop": 26100, "target": 25850,
   "setup": "...", "rationale": "...", "invalidation": "..."},
  {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": "SELL", "stop": 1180, "target": 1140,
   "setup": "vwap-rejection", "rationale": "...", "invalidation": "..."},
  {"action": "close", "position_id": 2, "reason": "invalidation hit: ..."}
 ]}
```

   - `fno` and `equity` are required every cycle: verdict first (TRADE / HOLD / NO TRADE), then the reason.
     F&O covers BOTH NIFTY and BANKNIFTY: check each one's candles, do not just quote the level.
   - `levels`: the NIFTY prices you are waiting for now (max 4, short labels). Restate them every cycle.
   - Equity setups, long or short: trend with price on the same side of VWAP, opening-range break and retest, or a
     rejection at VWAP. Prefer names moving with or clearly against the index. Skip names already near target
     distance from their day extreme. Square-off is automatic at 15:15; never plan to hold overnight.
   - The engine picks the quantity. Option stop/target are premiums. Spread percentages are of max loss / max profit.
   - A trade taken only to exercise the system uses `setup: "system-test"`, says so in the rationale and in the
     lesson citation, and is excluded from the edge verdict. Never disguise a forced trade as a strategy setup.
   - Reuse the same short `setup` tags so results can be compared.
   - Name an `invalidation` you can check next cycle, and close when it happens.
   - Do not trade to be busy. No clear setup means no trade. Never chase after a loss.
7. **Report** in at most 6 lines: view, what was filled or rejected (with the reason), open P&L, lesson applied.
