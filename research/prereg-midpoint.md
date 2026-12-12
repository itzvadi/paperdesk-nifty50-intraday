# Pre-registration: midpoint-stop orb15 (written 2026-12-10, before any result was seen)

Question: does the India-day-trader-skill stop rule (stop at the opening-range midpoint, 1R target) make orb15 pass the gate?
Source of the idea: github.com/niftytrader36/india-day-trader-skill (README, india-scanner and india-exit); its own
replay showed -0.08R net, so no edge is assumed.

Fixed variants (no tuning, no additions after seeing results):
- M1: stop = range midpoint, so distance = (or_high - or_low) / 2; target 1R.
- M2: stop = range midpoint; target 2R.
- Control: current orb15 (stop distance = max(range, 0.25 x ATR), target 2R), re-run in the same script. It must match
  results-orb15.json (544 trades, -0.166R at 0.05%); if it does not, the script is wrong and nothing is reported.

Everything else is unchanged from replay.run: point-in-time watchlist (rvol, ATR, 15 cr value, NIFTY agreement), entry on the
break of the 09:15-09:30 range, cutoff 11:30, at most 3 a day, stop wins a shared bar, 15:15 square-off, real Zerodha
charges, 1% risk / 20% notional cap on Rs 10 lakh. The 0.3-1.0% stop-distance band is applied to the NEW distance.
The engine's 100 cr value rule is not applied (as in the original replay).

Gate (docs/stock-selection.md), judged at 0.05% slippage a side: at least 500 trades, average R >= +0.10, t >= 2, then the
last 6 months (from 2026-06-01) must agree in sign. 0.10% slippage is the stress case and must stay above zero.
Informational only, not gate-eligible: the same variants with the band's lower limit removed.

Kill rule: if neither M1 nor M2 passes the gate, stop. No further stop or target variants. Fewer than 500 trades counts as
"inconclusive", not a pass, and is reported as such.
Not tested: 5-minute confirmation (needs 5-minute history; depth unverified).
