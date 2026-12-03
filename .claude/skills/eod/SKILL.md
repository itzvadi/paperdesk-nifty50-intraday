---
name: eod
description: End-of-day review of the equity intraday paper desk - results, mistakes, lessons. Use after 15:30 IST or when asked how paper trading went.
---

1. `.venv/bin/paperdesk mark`, then `state` and `report`. Review any unreviewed trade first.
2. Re-read today's `decisions/*.json`. Compare each view with what the market did.
3. Tell the user, numbers first: trades, net after charges, expectancy in R, drawdown, rejections, rules that
   blocked, and the `verdict` line from `report` verbatim. Under 30 trades, claim no edge either way.
4. Promote a lesson into `journal/playbook.md` only if 3 or more separate trades support it; cite their ids.
5. Say plainly if the evidence points to stopping.

**Tickets and collector.** Run `.venv/bin/paperdesk tickets`: count approved (filled), declined, expired, rejected
   and the average minutes from creation to decision. Read `collector.log` in the data directory for disconnects,
   regenerations and uptime, and say whether any exit was late because the feed was down.

**Live-feed watch.** Check today's exits and watched levels for anything the 10-minute gap cost (see
`journal/live-data-watch.md`); add a row only for a real case, then say how many rows there are so far.
