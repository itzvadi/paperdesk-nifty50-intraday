# Pre-registration: three new intraday candidates (written 2026-12-12, before any result of these)

Follows research/prereg-highwin.md. Change, stated openly: the 60% win-rate line is dropped (win rate is reported only),
because step 0 showed a high win rate is bought with a worse average. Everything else is as strict or stricter.

Data: research/data/hist15.db, Nifty 50 stocks (TMPV excluded) and NIFTY, 2024-08-27 to 2026-12-02.
Rs 2,00,000 a position, real Zerodha charges, slippage 0.05% a side, at most 3 trades a day (strongest signals first),
a 1% protective stop (a candle touching it exits there, or at its open if it opened beyond), square-off at the 15:15 open.

- C1 last-half-hour momentum: signal = previous session's last close to the 09:30 candle's close (first 30 minutes).
  If |signal| >= 1%, enter in its direction at the 14:45 open.
- C2 midday relative strength: signal = (stock 09:15 open to 11:00 candle close) minus the same for NIFTY.
  If |signal| >= 1.5%, enter in its direction at the 11:15 open.
- C3 midday reversal: the same signal as C2, traded against it.

## Pass mark (all required)
At least 500 trades; average net +0.10% a trade or more; t >= 2 on daily averages; positive in every calendar year;
positive since 2026-06-01; positive at 0.10% slippage.

## Kill rule
No re-tuning of times, thresholds, stops or targets. A fail is recorded and left. A pass earns paper sessions only.
These are attempts 2 to 4 of this search after the gap-down test; treat a lone narrow pass with suspicion.
