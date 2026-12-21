# orb15 validation experiment: pre-registration (written 2026-12-21, before any variant was run)

Research only. Paper only. No broker or order code. The live orb15 configuration (`config.toml`, `watchlist.RULES`,
sizing, entry, exit, square-off) is the **frozen control** and is not changed by anything in this document.
Variants exist only inside `research/orb15_validation.py`, are named, and are never defaults. The harness patches
`watchlist.RULES` for one replay inside `mock.patch.dict` and restores it; it writes nothing to the desk database.
The script refuses to run `variants` unless this file is committed and records the commit hash in its output.

## 1. Data, universe, known limits
- Candles: `research/data/hist15.db` (INDmoney 15-minute, 2024-08-27 to 2026-12-02) extended with `desk.db` 15-minute
  candles for the same tokens (2026-12-03 to 2026-12-21; they agree with hist15 on the overlap). First evaluated session
  2024-09-10 (10 earlier sessions are needed). 566 sessions.
- Universe: the 49 names in `research/data/tokens.json` (today's Nifty 50 list, TMPV excluded for its price discontinuity).
- **Survivorship bias is present and cannot be removed here.** No point-in-time constituent history exists in this repo,
  and none is invented. Today's members are tested on past dates. The bias flatters long-side strength. Consequence for the
  gate: a variant that fails is a robust fail; a variant that passes is provisional (section 6) until point-in-time
  membership is available.
- No historical spread: the replay assumes a tight book (`TIGHT`), as the original replay did.
- Costs on every trade: Zerodha equity-intraday charges (`paperdesk/costs.py`) at the engine's sizing (1% risk, 20%
  notional cap, Rs 10 lakh) plus 0.05% slippage per side. Slippage stress is not part of the gate.
- Timestamping: a name is assessed only from candles up to and including that day's 09:15 candle (closed at 09:30);
  nothing later is visible to the list. Entries use only bars from the entry-start time onward.
- Disclosure of what has been seen: the frozen baseline's results by year and half-year were seen before this document
  was written (all negative). The variants' own results have not been seen. The live stop-distance distribution (not
  outcomes) was seen when choosing Stop-A.

## 2. Baseline (control)
Frozen orb15: RVOL15 >= 1.5, ATR14 >= 1.2%, traded value >= 15 cr, stop 0.3-1.0% of the break, direction agreeing with
the first candle and strength against NIFTY, top 6 by RVOL, at most 3 entries a day, entries 09:30-11:30, 2R target,
stop wins a shared bar, square-off 15:15. Current code on the same data gives 530 trades, -0.171R, t -3.68 (the earlier
-0.166R / 544 trades came from `watchlist.py` before commit 383523c, which made thresholds judge full-precision values).

## 3. Variants (one change each, replay only, never combined)
| name | single change | rationale (stated before running) |
|---|---|---|
| RVOL-A | `min_rvol` 1.5 -> **1.2** | live audit: 86 of 750 name-days pass RVOL; a lower bar tests whether the 1.5 cut-off is what starves the list |
| RVOL-B | `min_rvol` 1.5 -> **1.0** | same question at the extreme: RVOL is no longer a filter beyond "not quiet" |
| Stop-A | `max_stop_pct` 1.0 -> **1.5** | 66 of the 71 live name-days that passed RVOL, value, ATR, spread and direction failed only the stop band; 1.5 is a round value that admits roughly 25 of the 86 RVOL passers. Risk per trade stays 1% of capital, so a wider stop only means fewer shares |
| Timing-L | entries allowed only from **10:30** (list known only at the refresh) | diagnostic, **not promotable**: measures what a 09:31 -> 10:30 listing delay costs, with the signal rules unchanged |

No other values (for example 1.25 or 2.0) will be tried on this data. RVOL and stop are never combined.
The "earlier candidate capture" idea has no replay form: the 09:15 candle closes at 09:30 in every source, so the
replay already lists at the earliest possible time. The 09:31 miss is an operational question (section 8 of the report),
not a signal variant.

## 4. Splits
- **Development**: 2024-09-10 to 2025-12-31. **Holdout**: 2026-01-01 to 2026-12-21.
- Walk-forward blocks (half-years): dev 2024H2, 2025H1, 2025H2; holdout 2026H1, 2026H2.
- The harness evaluates the holdout for a variant **only if the variant passed the development gate**; otherwise the
  holdout is never computed for it. The baseline's holdout is shown for reference only.
- After this run both periods have been seen. Any further variant on this data needs a new pre-registration and new,
  forward data.

## 5. Pass gate (all must hold; day-clustered statistics, because same-day trades share the market's move)
Development: G1 net expectancy > 0 and its 95% cluster CI lower bound > 0; G2 profit factor (net rupees) > 1;
G3 max drawdown of cumulative net rupees <= 10% of capital (Rs 100,000) and worst calendar week >= -6% of capital;
G4 at least **300** trades; G5 positive average R in at least 2 of the 3 dev blocks.
Holdout: H1 net expectancy > 0, 95% cluster CI lower bound > 0, and the 99% lower bound > 0 (Bonferroni allowance for
the three promotable candidates); H2 profit factor > 1; H3 drawdown as G3; H4 at least **100** trades;
H5 positive average R in both holdout half-years.
Trade count is not a success metric: it only gates statistical power. More trades never rank a variant higher; ranking
is by the cluster-CI lower bound of net expectancy, and zero trades beats negative-expectancy trades.
Reported for every variant: trades, expectancy R, naive and cluster SE, 95% cluster and bootstrap CI, profit factor,
max drawdown (rupees, % of capital, R), worst week, trades per month, list rate (days with at least one listed name),
sequential funnel (name-days surviving RVOL, value, ATR, direction, stop), and half-year blocks.

## 6. Kill criteria and what a pass would mean
- If no promotable variant passes development and holdout, orb15 stays the control and a research object; **no live
  loosening**, no threshold change, no further variants on this data.
- A variant that passes is not a live candidate. It may at most become a separately named, paper-only trial next to
  the control, with an exact config diff, and still needs (a) point-in-time constituents, (b) 60 forward paper
  sessions inside one standard error of the replay, and (c) the existing production gate in `docs/stock-selection.md`
  (>= 500 trades, >= +0.10R, t >= 2, positive each year, positive at 2x slippage).
