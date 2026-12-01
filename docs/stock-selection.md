# Stock selection by relative volume (approved 2026-12-01, build after that day's close)

Sources: Opus advisor review (2026-12-01); Zarattini, Barbon, Aziz, SSRN 4729284 (US stocks, up to 4x leverage,
commission only, 5-minute range). Whether it works on NSE large caps is unknown. Start from "no edge".

## Rules
- Universe: Nifty 50 (history for Nifty 200 is too heavy for the free connector).
- Watchlist built once at 09:30 and frozen; one optional refresh at 10:30 with the same formula.
- RVOL15 = volume 09:15-09:30 today / average of the same window over the previous 14 sessions. Require >= 1.5.
- Filters: spread <= 0.05%, ATR14 >= 1.2% of price, stop distance 0.3%-1.0% of price, enough traded value (>= 15 cr).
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
`python -m paperdesk.research`.

Yahoo 5-minute bars, 2026-09-17 to 2026-12-01 (50 days), 40 trades: average -0.08R (standard error 0.19) with 0.03%
slippage a side, -0.16R with 0.06%. Negative in both halves. Too few trades to accept or reject; no sign of an edge.
The check flatters: stops inside the entry bar are ignored, spread filter assumed passed, today's index members used.
