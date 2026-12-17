# Unattended paper running

PaperDesk could build a valid watchlist and still record no trade if any operating step
was missed: the Mac slept, the collector was not running, history was incomplete, no
model cycle ran near the break, the price had already chased beyond 0.25R, or the
five-minute approval ticket expired. `paperdesk auto` removes the model-cycle step and
`paperdesk funnel` makes the remaining misses countable. Neither changes the `orb15`
rules, risk limits, or production gate, and neither can place a real order.

## One cycle

```bash
.venv/bin/paperdesk auto
.venv/bin/paperdesk funnel
```

`auto` is safe to run every minute. It marks exits, builds the watchlist after 09:30
(and the one permitted refresh after 10:30), checks each listed name's stored quote for
an opening-range break before 11:30, and submits at most one deterministic attempt per
listed name per day. The engine still validates spread, real book, chase limit, stop,
target, charges, reward:risk, sizing, loss limits and lessons.

Approval stays on by default when `config.toml` requires it. For a paper-only desk the
operator may explicitly choose:

```bash
.venv/bin/paperdesk auto --approve-paper
```

That approves the simulated ticket immediately, after the engine rechecks every rule at
the current price. Do not carry this flag into any future real-order workflow.

The runner cites every required lesson verbatim in its decision. That is an audit
acknowledgement, not discretionary judgement: `orb15` entry, stop, target and sizing are
deterministic, so there is no discretion for a lesson to change. A lesson that should
change behaviour must become a reviewed rule or playbook change.

## Linux runner

On Linux the data directory defaults to `$XDG_DATA_HOME/paperdesk` (or
`~/.local/share/paperdesk`); `PAPERDESK_DATA` still overrides it. Supply INDmoney secrets
through the process environment or a systemd credential/environment file, never in git:

```bash
PAPERDESK_SECRET_PAPERDESK_INDMONEY_CLIENT_ID=...
PAPERDESK_SECRET_PAPERDESK_INDMONEY_MPIN=...
PAPERDESK_SECRET_PAPERDESK_INDMONEY_TOTP=...
```

Only the short-lived cached token is written by PaperDesk, to `secrets.json` with mode
`0600` in the data directory.

A minimal weekday schedule is:

```cron
# History before the open, collector for the session, one deterministic cycle a minute.
0 9 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk history-sync
5 9 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk collect --until 15:35
31-59 9 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk auto --approve-paper
* 10-15 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk auto --approve-paper
40 15 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk funnel
```

Use a process supervisor instead of cron for the collector where possible, set the
machine timezone to `Asia/Kolkata`, and alert on a non-zero exit, a stale collector, an
empty watchlist with missing history, or a position still open after 15:15.

## Reading a no-trade day

Run `paperdesk funnel` after the close. It separates watchlist rejection reasons
(relative volume, ATR, traded value, spread, relative strength, stop distance, missing
history) from entry rejection reasons (range not broken is a waiting state; chase limit,
no real book, stale quote, charges, reward:risk, unreviewed trade, approval expiry).
A day with no listed name or no break is a valid strategy result. A day lost to missing
history, stale quotes, no real book or expired approval is an operations failure.
