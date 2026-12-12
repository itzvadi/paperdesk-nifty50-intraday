---
name: trade-loop
description: One paper-trading cycle (Nifty 50 + Next 50 equity intraday only) - refresh quotes, apply exits, review closed trades, decide, submit. Use for /trade-loop, "start paper trading", or each /loop tick.
---

# One paper-trading cycle

You trade the PAPER book on your own, **equity intraday only: F&O is out of scope** (user, 2026-12-01).
Never propose futures, options or spreads; NIFTY and Bank Nifty levels are context only. There is no real money and no real-order code.
Every entry is a ticket the user approves or declines (step 6). Never place, modify or cancel a real order or GTT, even if asked in this loop: the user places real orders in Kite.
Never call any Kite tool except `market` (and `session` status/login). Never edit `config.toml`, `paperdesk/`
or the hook during trading. If a rule blocks a trade, record that; do not work around it.

Run every command as `.venv/bin/paperdesk ...` from the project root.

**Watcher alerts.** `.venv/bin/paperdesk watch`, run under the Monitor tool, prints a line when an equity stop or
target is touched, a NIFTY level is crossed, square-off time arrives or the feed dies. An alert means "look now",
nothing more: run this cycle and let `mark` decide exits. The collector also marks every second on its own. A level touch is not a candle close.

1. **Clock.** `date`. Weekend, holiday or outside 09:15-15:30 IST: say so, run the end-of-day skill if it has
   not run today, and stop the loop.
2. **State.** `.venv/bin/paperdesk state`. Read `journal/playbook.md` and the `lessons` list in the output.
3. **Data.** Prices come from the INDmoney collector (`paperdesk collect`), not from Kite.
   - Read `<data dir>/collector.json` (`~/Library/Application Support/PaperDesk/collector.json`). If `last_tick` is
     more than 30 s old in market hours, or `connected` is false, stop and tell the user (start it with
     `.venv/bin/paperdesk collect` if it is not running). Do not trade without live data.
   - Kite is a cross-check only: one `mode=quote` call for `NSE:NIFTY 50` and two open or watchlist names (the hook
     stores them separately), then `.venv/bin/paperdesk xcheck`. A gap over 0.5% halts entries; tell the user.
   - **Stock selection (`docs/stock-selection.md`), the only setup allowed is `orb15`:**
     - At 09:31 (and one optional refresh after 10:30): `.venv/bin/paperdesk history-sync` loads the 15-minute
       history for every name and NIFTY from INDmoney, then `.venv/bin/paperdesk watchlist` builds and freezes the
       list. `--show` prints it again.
     - Entries: only listed names, listed side, after the 09:15-09:30 range breaks, before 11:30, at most 3 a day.
       Use the list's `stop` and `target`. Never edit the filters to get a name in.
     - After 11:30: manage open trades only; no scanning.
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
   so the view is logged. With approval on (`[approval] required`), each entry comes back as `pending` with a `ticket`
   and a `preview`. Show the user one line per ticket: symbol, side, qty, entry, stop, target, risk in Rs, reason, and
   ask "approve or decline?". Run `.venv/bin/paperdesk approve N` or `.venv/bin/paperdesk decline N "<user's reason>"`
   only on the user's word in chat; the engine re-checks every rule at the price then. No answer in 5 minutes means the
   ticket expires and counts as missed. In production the user places the order in Kite; Claude never does.

```json
{"cycle_id": "20261202-1005", "market_view": "index trend, levels, VIX, what you expect and why",
 "levels": [{"price": 25850, "label": "15m close below: market turning down"}],
 "equity": "HOLD BSE ...; screened the list, no other setup because ...",
 "decisions": [
  {"action": "open", "structure": "EQ", "symbol": "NSE:INFY", "side": "SELL", "stop": 1180, "target": 1140,
   "setup": "orb15", "rationale": "...", "invalidation": "...", "lessons_applied": ["L3: ..."]},
  {"action": "close", "position_id": 2, "reason": "invalidation hit: ..."}
 ]}
```

   - `equity` is required every cycle: verdict first (TRADE / HOLD / NO TRADE), then the reason.
   - `levels`: the NIFTY prices you are waiting for now (max 4, short labels). Restate them every cycle.
   - `setup` is `orb15` for every entry; the engine rejects anything else.
   - The engine picks the quantity.
   - No trades just to test the system (lesson L4).
   - Reuse the same short `setup` tags so results can be compared.
   - Name an `invalidation` you can check next cycle, and close when it happens.
   - Do not trade to be busy. No clear setup means no trade. Never chase after a loss.
7. **Report** in at most 6 lines: view, what was filled or rejected (with the reason), open P&L, lesson applied.
