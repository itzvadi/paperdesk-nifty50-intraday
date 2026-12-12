# Pre-registration: buy the gap down (written 2026-12-12, before any result was seen)

Question: does buying a Nifty 50 stock that opens well below yesterday's close, and selling the same day, make money
after costs at prices this desk could actually get? Source: github.com/abhishinde24/intraday-research
(docs/evidence/gapfade_validation.md: PF 1.35, 14,570 trades; it buys at the exact open, has no stop, and uses only
companies still listed). The author's figures are unverified.

## Gate variant (the only one that can pass)
- Data: research/data/hist15.db (15-minute, 2024-08-27 to 2026-12-02); previous close from hist1d.db. TMPV excluded.
- Signal: the 09:15 open is 1% or more below the previous session's close.
- Data guard: skip the stock that day if the daily and 15-minute opens differ by more than 1%, or the gap is beyond
  -15% (likely a corporate action).
- At most 3 a day, largest gaps first.
- Buy at the open of the 09:30 candle. Sell at the open of the 15:15 candle. No stop (as in the source).
- Position Rs 2,00,000 each (the replay's 20% cap on Rs 10 lakh). Real Zerodha intraday charges. Slippage 0.05% a side.

## Pass mark (all required)
1. At least 500 trades.
2. Average net return of +0.10% a trade or more.
3. t >= 2, computed on the average return of each day (gap-downs cluster on the same days, so trades are not independent).
4. Positive average in every calendar year (2024, 2025, 2026).
5. The last 6 months (from 2026-06-01) positive.
6. Still positive at 0.10% slippage a side.

A pass only earns a paper trial. Today's index members are used for past years, which flatters a buy-the-dip rule, so
a pass would also need re-testing on past membership before any money.

## Informational only, never gate-eligible
- Buy at the 09:15 open instead (the source's assumption).
- All signals instead of 3 a day.
- A stop 1% below the entry (a candle that touches it exits there, or at its open if it opened below).
- The source's own rule (open to close, all signals) on the daily data from 2013.

## Kill rule
If the gate variant fails any line, stop. No other gap size, entry time, exit time or stop is tried as a new candidate.
