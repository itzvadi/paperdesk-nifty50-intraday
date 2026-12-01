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
