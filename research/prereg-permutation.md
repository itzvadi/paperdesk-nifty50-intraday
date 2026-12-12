# Pre-registration: permutation test on the swing trend_breakout result (written 2026-12-11, before any result was seen)

Idea (from an X post by @x_insider4, read 2026-12-11): a strategy that does as well on reshuffled price history as on the
real history has no edge. Purpose here: try the method on a result we already have, to decide whether it belongs in the
swing and long-term projects' standard checks.

Subject: research/run_daily.py trend_breakout (49 names, 2013-2026, slippage 0.05% a side). Real result already known:
1,559 trades, avg R +0.226, t 3.34; before 2026-06-01 +0.242; last 6 months -0.109 (72 trades); 2026 so far -0.226.
trend_breakout has no fitted parameters, so there is nothing to re-optimize on each shuffle and a walk-forward re-fit is
meaningless. Walk-forward is replaced by fixed 3-year blocks (reported, not gated).

Permutation: for each stock, keep the first bar and the dates and volumes; shuffle the per-day return structure
(overnight gap, open-to-high, open-to-low, open-to-close) as whole days, then rebuild open/high/low/close. This keeps each
stock's return distribution, drift and bar shapes (so survivorship drift is kept in the null) and destroys serial structure.
Stocks are shuffled independently. 200 permutations, seed 19. p = (1 + count(permuted avg R >= real avg R)) / (1 + 200).

Gates:
- G1: full-history p < 0.01 (so the real result must beat all 200 permutations).
- G2: the same p computed on trades entered 2024-01-01 or later (real avg R of those vs permuted trades of the same period)
  must be < 0.05.
Both must pass for the method to say the edge is more than luck. Failing G1 means the +0.226 R is explained by drift and
chance. Passing G1 and failing G2 means the edge existed in the past but is not visible recently.

What this cannot fix: survivorship (today's Nifty 50 members only), no taxes, daily bars. It says nothing about intraday.
Kill rule: no further permutation variants (block length, shuffle scheme) are tried after seeing the result.
