# orb15 validation report (2026-12-21)

Research only. Pre-registration: `docs/research/orb15-validation-preregistration.md`, committed as 10c506a before any
variant ran. Harness: `research/orb15_validation.py` (`baseline`, `reconcile`, `variants`). Outputs:
`research/orb15-validation-{baseline,reconcile,variants}.json`. The live orb15 config was not touched.

## Verdicts

**1. Funnel counting: correct, no code change.** 750 = 11 stored sessions (2 Dec to 18 Dec) x assessed names (50 or 100). They
are the 10:30 builds only: a refresh overwrote the 09:31 build until the 21 Dec change, so first builds do not exist for these days.
Sequential survivors (order RVOL, value, ATR, spread, direction, stop), from the stored `rejected` + `list` rows:

| step | survivors | | individual filter | pass | fail |
|---|---|---|---|---|---|
| assessed | 750 | | RVOL >= 1.5 | 86 | 664 |
| RVOL | **86** | | traded value >= 15 cr | 514 | 236 |
| + value | 86 | | ATR >= 1.2% | 750 | 0 |
| + ATR | 86 | | spread (live book or "unknown") | 699 | 51 |
| + spread | 83 | | direction agrees with NIFTY | 632 | 118 |
| + direction | 71 | | stop 0.3-1.0% (748 evaluated) | 283 | 465 |
| + stop band | **5** | | all filters | 5 | 745 |

So 86 is the first sequential step (equal to RVOL's individual pass count) and 5 is the true intersection. The individual
fails sum to 1,534 because they overlap; `paperdesk funnel`'s `watchlist_rejection_reasons` is that overlapping count
(`paperdesk/runner.py:63-67`, one count per reason per name), so it must not be read as a sequence. The stop band removes
66 of the 71 names that survive everything else. Same sequential funnel in the 566-session replay (49 names, 27,684
name-days): 4,524 RVOL, 4,316 value, 4,260 ATR, 3,890 direction, 790 stop (2.9% of name-days vs 0.7% live).
RVOL vs stop distance, rank correlation: live 0.48, replay 0.42 (Pearson +0.51 live is outlier-driven; replay Pearson 0.00).

**2. Direction input: NIFTY candle required, no NIFTY level used.** The filter compares the stock's 09:15-09:30 candle
return with the NIFTY 09:15 candle return (`paperdesk/watchlist.py:97`, sign test at `:132-133`), taken from the stored NIFTY 15-minute
candles (`paperdesk/engine.py:308`, `config.toml` `index_token = 40000001`). If NIFTY's candle is missing the build refuses
(`engine.py:334-340`) and `assess` returns "not enough history" (`watchlist.py:84-85`). The Kite NIFTY level that was not pulled on
21 Dec is never read. Code agrees with `docs/stock-selection.md` ("direction of that candle and of relative strength"). No fix.

**3. ADANIENT 21 Dec: real volume, not a data bug.** The 09:15 candle has 58,352,820 shares (2300 open, 2170 low, 2273.9 close).
The quote's day volume (69,254,564) matches the sum of the day's 15-minute bars (67,358,405 to 10:30), so units, interval and
alignment agree; the baseline is 14 sessions of 69k-490k shares (`hist_volumes`), no split or bonus in the data
(18 Dec close 2399.0 against quote prev_close 2385.8). Gemini's web search reports a pre-open block deal of about 4.94 crore
shares (49.4M) near Rs 2,250, a ~6% discount to 2,385.8, with no corporate action (not checked against exchange filings; it fits our
range and volume). Nothing was excluded and nothing changed. Observation, not a fix: the RVOL rule has no cap and counts a
one-off block as "in play". That name failed the stop band anyway (6.35%), so no list was affected.

**4. Replay statistics, recomputed.** `research/results-orb15.json` (544 trades, -0.166R, t -3.64) was produced by `watchlist.py`
before commit 383523c, which made thresholds judge full-precision values instead of rounded ones. On the same data the current
code gives 530 trades, -0.171R, t -3.68, and the older code reproduces 544 / -0.166 / -3.64 exactly (old `assess` swapped in for
159dce6, 79f0152, 1755c55, 701427f). My harness matches `replay.run` exactly (530, -0.171). On the extended sample (to 21 Dec, 566 sessions):

| baseline | trades | avg R | 95% CI (day-clustered) | PF | max DD | trades/month |
|---|---|---|---|---|---|---|
| full | 534 | -0.170 | [-0.262, -0.077] (bootstrap identical) | 0.72 | 15.3% of capital (Rs 153k) | 19.5 |
| dev to 2025-12 | 353 | -0.199 | [-0.312, -0.086] | 0.68 | 10.8% | 22.5 |
| holdout 2026 | 181 | -0.113 | [-0.275, +0.050] | 0.79 | 4.9% | 15.6 |

Clustering: 326 trade days, 144 with 2+ trades, design effect 1.04 (same-day correlation is negligible: naive t -3.66, cluster t -3.58).
Regime: long -0.173R, short -0.165R; NIFTY first candle up -0.111R, down -0.224R; every half-year negative
(2024H2 -0.167, 2025H1 -0.210, 2025H2 -0.206, 2026H1 -0.143, 2026H2 -0.071, the last improving but not positive).
Concentration: best 10 trades +Rs 35.8k, worst 10 -Rs 23.0k against a Rs -131.8k total, so no handful of trades drives it. Exits: stop 207
trades at -1.22R, target 63 at +1.78R, square-off 264 at +0.19R; average round-trip cost 0.077R. Survivorship (today's list) still applies.

**5. Live vs replay: the filter code matches live; the gap is the window.** `reconcile` recomputed every stored live build from the same
candles with the current `assess`: the lists are identical on all 11 days (POWERGRID, COALINDIA, TORNTPHARM + LT, ZYDUSLIFE, no
list on the rest) and no pass/fail flag differs where values agree. 2 Dec values differ because that build used Kite candles, before
the 3 Dec INDmoney migration (79f0152). Live stored builds miss 7 Dec and 16 Dec (13 sessions, 11 builds); replay says 7 Dec would
have listed GRASIM. The replay on those 13 sessions lists 4 days (31%), the same as live 4 of 11. The long-run list rate
is 67.5% of days (57.6% with a trade; the "61%" and "53%" in `docs/stock-selection.md` are Kite-based one-year numbers), but it
moves a lot: Dec 2024 73%, Dec 2025 100%, Oct 2026 55%, Nov 2026 40%, Dec 2026 33%; 61 of 556 rolling 11-day windows have 4 or fewer
listed days. Funnel retention in the live window matches live: RVOL 10.2% replay vs 11.5% live; stop band 6.9% vs 7.0%.
So the live record is a low-opportunity stretch (and a thinner list than the year as a whole), not an implementation mismatch.
Universe differs (replay 49 Nifty names, live 50 then 100) and replay uses a tight book; neither explains the gap.

**6. Pre-registration: committed 10c506a (see that file).**

**7. Variants (one change each; dev = 2024-09-10 to 2025-12-31).** All failed the development gate, so no holdout was evaluated
for any of them (the baseline holdout above is reference only).

| variant | dev trades | dev avg R | dev 95% CI | dev PF | dev max DD | trades/mo | list rate | funnel RVOL to stop (all sessions) | gate |
|---|---|---|---|---|---|---|---|---|---|
| baseline | 353 | -0.199 | [-0.312, -0.086] | 0.68 | 10.8% | 22.5 | 73.6% | 4524 to 790 | fail |
| RVOL-A (>=1.2) | 560 | -0.205 | [-0.291, -0.118] | 0.66 | 17.2% | 35.7 | 86.5% | 6851 to 1385 | fail |
| RVOL-B (>=1.0) | 725 | -0.224 | [-0.303, -0.145] | 0.64 | 24.1% | 46.3 | 93.3% | 9257 to 2086 | fail |
| Stop-A (max 1.5%) | 628 | -0.111 | [-0.187, -0.034] | 0.81 | 14.3% | 40.1 | 93.3% | 4524 to 1984 | fail |
| Timing-L (entries from 10:30) | 267 | -0.179 | [-0.295, -0.063] | 0.61 | 8.1% | 17.0 | 73.6% | 4524 to 790 | fail |

Failed on G1 (expectancy and CI), G2 (PF), G3 (drawdown over 10% except Timing-L), G5 (blocks), Timing-L also G4. Stop-A is the least bad
and still has a 95% upper bound below zero. Loosening RVOL adds trades and losses: more trades is not more edge.
Timing-L (diagnostic) shows a late list loses little in expectation (-0.161R vs -0.170R over all sessions) and about 23% of trades.
**Deviation to disclose:** the harness also prints `full` and half-year `blocks` (which include 2026) for variants whose holdout was
meant to stay sealed. No gate used them, and every dev result is already decisive, so no decision depended on it.

**8. ZYDUSLIFE miss (broke after 09:31, listed 10:30): proposal only, not applied.** Evidence: the 09:31 and 10:30 funnels for
18 Dec (`logs/auto-2026-12-18.log` lines 19-26 and `logs/funnel-2026-12-18.txt`) have identical counts for relative volume (89), stop
(62), traded value (41), relative strength (31) and no direction (1); only `spread` moves, from 50 to 0. The candles did not change, so by elimination ZYDUSLIFE
(a Next-50 name) was refused at 09:31 by the list's "spread unknown: no bid/ask" (`watchlist.py:119-120`) and passed at 10:30 once a
quote existed. On 21 Dec both builds were identical for all 100 names (`paperdesk rvol`). The doc already says the spread is applied
at entry for names with no book (`docs/stock-selection.md:11`), the entry gate does it (`engine.py:470-476`), and the list contradicts it.
Proposed fix: `docs/research/orb15-spread-deferral-proposal.patch` (does not use future data; no signal rule or threshold changes): a missing,
stale, zero or book-less quote defers the spread judgement to the entry gate and records `spread_deferred` in the RVOL diagnostics. A quote
with a real wide book is still rejected at list time. Tested in an isolated worktree: 500 passed (496 existing + 4 new cases in 2 tests), ruff clean. The cause is inferred: the 18 Dec first-build detail was not stored, so ZYDUSLIFE's own 09:31 row cannot be shown.
It was **not** applied to `paperdesk/` because the skill forbids editing it during market hours; it applies cleanly (`git apply --check`).
Effect on the experiment: none (replay assumes a tight book). Effect live: the list may contain names whose book is wide; the entry gate still refuses them.

## Recommendation
**Promote none.** orb15 stays the control and a research object; no live loosening. Every pre-registered variant fails on development
data; the best (Stop-A) loses -0.11R with a CI below zero. Zero trades beats these. Both data periods are now seen, so any new idea needs a new
pre-registration and forward data. Config diff: none. Separately and optionally: apply the spread-deferral patch after 15:30 (an operational fix, not a variant).
