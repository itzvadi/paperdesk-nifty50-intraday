# Stock selection by relative volume (approved 2026-12-01, build after that day's close)

Sources: Opus advisor review (2026-12-01); Zarattini, Barbon, Aziz, SSRN 4729284 (US stocks, up to 4x leverage,
commission only, 5-minute range). Whether it works on NSE large caps is unknown. Start from "no edge".

## Rules
- Universe: Nifty 50, plus Nifty Next 50 from 2026-12-11 (user request). The replay found the next tier adds days with a list but a worse edge.
- Watchlist built once at 09:30 and frozen; one optional refresh at 10:30 with the same formula.
- RVOL15 = volume 09:15-09:30 today / average of the same window over the previous 14 sessions. Require >= 1.5.
- Filters: spread <= 0.05%, ATR14 >= 1.2% of price, stop distance 0.3%-1.0% of price, enough traded value (>= 15 cr).
- Spread: untracked names have no order book when the list is built, so the 0.05% limit is applied at entry.
- Keep the top 5-6 by RVOL15; tie-break on relative strength against NIFTY.
- Setup: break of the 09:15-09:30 range, in the direction of that candle and of relative strength.
- Stop: far side of the range, or 0.25 x ATR14 from entry if that is wider.
- Target: kept (the user did not approve dropping it): 2 x risk. The 1.5 reward:risk-after-charges rule stays.
- No new entry after 11:30. At most 3 a day. No other setup until this one has data.
- No change to filters after single trades.

## Build (tests first)
1. Hook: compact bulk historical replies so 50 histories do not flood the session.
2. `paperdesk watchlist`: RVOL15, ATR14, opening range, stop distance, rank, store the day's list.
3. Engine: for setup `orb15`, reject symbols not on the day's list, and entries after 11:30 or beyond 3 a day.
4. Dashboard: show today's watchlist with each filter value. Trade-loop skill: build at 09:30, then use only the list.
5. Rough check on about 60 days of 5-minute candles (Yahoo, research only), charges plus 0.03-0.05% slippage per
   side. It can only reject an obviously bad idea; 700-1000 trades are needed to show a small edge.

Not included yet: resting stop-entry orders filled from 1-minute candles (needs a separate approval).

## Built 2026-12-01, and the first historical check
`paperdesk/watchlist.py`, engine rules for `orb15`, `paperdesk watchlist` / `history-needed`, dashboard Watchlist tab,
a Yahoo script since removed (replaced by the replay below).

Yahoo 5-minute bars, 2026-09-17 to 2026-12-01 (50 days), 40 trades: average -0.08R (standard error 0.19) with 0.03%
slippage a side, -0.16R with 0.06%. Negative in both halves. Too few trades to accept or reject; no sign of an edge.
The check flatters: stops inside the entry bar are ignored, spread filter assumed passed, today's index members used.

## Review 2026-12-02 (research + Opus advisor) - outcome
Research: popular Indian setups (15-min ORB, VWAP pullback) have no independent net-of-cost test on NSE; the only strong
evidence is the US "stocks in play" paper (commissions only). SEBI: ~71% of individual intraday cash traders lose.
Nothing in public GitHub repos (claude trading skills, fenix, OpenAlgo) carries verified results; none adopted.

Decisions (rules unchanged until the harness says otherwise):
- Biggest weakness is measurement, not parameters: Nifty 50 gives about 0-2 qualifying names a day, so live paper alone
  needs years for 500 trades. **Next build: a replay harness** over multi-year Kite history (5/15-minute, Nifty 100 if
  possible), stop wins inside a bar, real charges at intended size, 0.05% slippage a side (0.10% stress).
- Pre-registered comparisons in the harness (decide once, not per trade): 2R target vs hold to 15:15; NIFTY regime
  filter on/off (longs only while NIFTY is above its opening-range midpoint, shorts the reverse); share of the edge from
  10:00-11:30 breaks (decides the 10:00 cutoff).
- Rejected for now: VWAP pullback as a second setup, partial exits, Supertrend, gap filter, third-party skill/agent repos,
  any code that places real orders.
- Paper should simulate the intended real size and costs. At Rs 1 lakh unlevered, round-trip costs are about 0.35R, which
  likely erases a small edge; going live needs a bigger notional (the user's explicit decision) or not at all.
- Gate to production, all required: harness >= 500 trades over 2+ years, net expectancy >= +0.10R after real-size costs,
  t >= 2, positive each year, positive at 2x slippage; then 60 forward paper sessions within 1 SE; then smallest real
  size for 3 months with a stop rule set in advance.
- Config limits (max_entries_per_day 20, max_positions 10, max_open_risk 8%) do not bind; matching them to the strategy
  (3 and 3) is the user's call.
- Dashboard rebuilt as three clock-driven modes (pre-open, live, review) plus a trades list.

## Replay on one year of Kite 15-minute history (2026-12-02)
`paperdesk/replay.py`, run with `research/run_replay.py`; results in `research/replay-2026-12-02.json`.
238 sessions (2025-12-15 to 2026-12-01), TMPV excluded (price discontinuity), point-in-time watchlist, stop wins inside a bar,
real charges, 15-minute bars only (entry-bar target skipped, so slightly pessimistic).
| variant | trades | avg R | t |
|---|---|---|---|
| base (2R, 11:30, 0.05%/side, Rs 10 lakh) | 152 | -0.12 | -1.35 |
| 0.10%/side slippage | 152 | -0.25 | -2.75 |
| zero slippage | 152 | +0.00 | 0.05 |
| hold to 15:15 | 152 | -0.14 | -1.54 |
| NIFTY regime filter | 79 | -0.18 | -1.44 |
| entry cutoff 10:00 | 120 | -0.13 | -1.27 |
| Rs 1 lakh capital | 152 | -0.18 | -2.01 |
Reading: before slippage the setup is flat; after realistic costs it is negative. No pre-registered variant helps. It fails the production gate.

## Gap ideas on the same year (2026-12-02): `research/run_gaps.py`, `research/gaps-2026-12-02.json`
Top 3 gaps a day; "go" = trade the break of the first candle with the gap (2R, until 11:30); "fade" = enter at 09:30 open toward the previous close
after the first candle turned against the gap (stop = its extreme, target = previous close). 12 variants run, so one lucky cell is expected.
Best: go with gap >= 2%: 61 trades, +0.06R (t 0.7), +0.02R at 0.10% slippage. Fade: -0.19 to -0.53R in every cell; gaps tend to continue.
Neither passes the gate (>= +0.10R net, t >= 2, >= 500 trades).

## Next 50 research replay (2026-12-02, research only, no paper trading on it)
`research/run_next50.py`, `research/run_days.py`, `research/next50-2026-12-02.json`. 34 liquid names from the tier after the Nifty 50 (approximate list, not the
official constituents; VEDL excluded for a 21% overnight break). Same rules, same costs, tight-spread assumption (optimistic for these names).
| Universe | Trades | Avg R @0.05% | Avg R @0.10% | Days with a list |
|---|---|---|---|---|
| Nifty 50 | 152 | -0.12 | -0.25 | 53% |
| Next names only | 50 | -0.19 | -0.32 | 22% |
| Combined | 197 | -0.14 | -0.26 | 61% |
Reading: adding the next tier gives a few more days with a list but a worse edge. Desk stayed Nifty 50 only (user, 2026-12-02) until the next tier was added at the user's request on 2026-12-11.

## RVOL diagnostics (diagnostics only; no rule or threshold changed)
Every watchlist build stores, per assessed symbol, how RVOL was formed: candle source (`15minute` or `1minute_fallback`), candle timestamp,
opening volume, the (up to) 14 historical opening volumes and dates, their average, RVOL, the threshold applied, whether a fallback candle was
partial (fewer than 15 one-minute bars), sessions skipped (no 09:15 candle, or zero volume; never counted as zero) and the pass/fail reasons.
It lives inside the day's watchlist record (`rvol`). The 10:30 refresh keeps the 09:31 build's record as `rvol_first` instead of overwriting it.
`paperdesk rvol` compares the two builds per symbol: pass/fail change, and the cause as `source_change`, `missing_data`, `data_update` or `none`.

    .venv/bin/paperdesk rvol
    .venv/bin/paperdesk rvol --symbol INFY

Builds made before this was stored have no `rvol` record, and a day refreshed before this change has already lost its first build, so neither
can be reconstructed; the command says so rather than guessing.
