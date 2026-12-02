# Playbook (read before every decision)

Standing process rules. Per-trade lessons are appended to `lessons.md` and returned by `paperdesk state`.
Add a rule here only after the same lesson has shown up in at least 3 separate trades.

## Starting rules (carried over from the old desk, 5 Nov 2026, not yet re-validated)
1. Price every proposal off a quote fetched in this cycle, never off the previous close or an earlier scan.
2. State how old the signal is. If price has already moved more than 0.25R past the idea, skip it.
3. One trade gives a hypothesis, not a rule.
4. Doing nothing is a valid decision and is usually the right one.

## Hypotheses under test
- (2026-12-01, user challenge on trade #1 BSE) Do not buy or short inside a range. Wait for a 5 or 15 minute close
  outside it, with volume above the recent bars. Strength earlier in the day is a reason to watch, not to enter.
- (2026-12-01, trade #2 RELIANCE short) Short a breakdown only while NIFTY is also making new lows; if there is no new
  low within 15 minutes, treat the breakdown as failing. One trade: a hypothesis only.
- (2026-12-01, trade #1 BSE) When closing before stop, target or invalidation, record why. One trade: a hypothesis only.
- The 2026-12-01 book (F&O tests, two equity trades) was archived on 2026-12-02 and the paper book restarted from zero;
  the backup is `backups/2026-12-02-before-fresh-start-desk.db`. Those trades do not count toward the evidence gate.
