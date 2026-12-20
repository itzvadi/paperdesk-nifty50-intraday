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
31 9 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk history-sync --days 1
32-59 9 * * 1-5 cd /path/to/paperdesk && .venv/bin/paperdesk auto --approve-paper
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

## What blocks a day, and what to expect

* **100% coverage.** `config.toml [selection] min_coverage_pct = 100`: all 100 configured names (Nifty 50 + Next 50)
  need a fresh quote, today's 09:15 candle and enough history before a watchlist is frozen. Below that the build raises,
  stores no watchlist, and `auto` retries every minute. **One stale quote blocks the whole list** until it refreshes (or
  until you deliberately lower the policy, which is a rule change and needs your decision). The funnel's `coverage`
  block names each gap and its reason (`no_quote_or_token`, `no_candles`, `missing_today_candle`, `short_history`,
  `stale_quote`). If the list is still not built by 11:30 there is simply no watchlist, so no trade that day.
* **Two builds, both visible.** After the one permitted refresh at 10:30, `paperdesk funnel` shows `builds_detail`: the
  09:31 build's rejection reasons and the refresh's, side by side, so the first build's detail is not lost.
* **Holidays.** NSE holidays are listed in `config.toml [market] holidays`. The 2027 closures are tentative until the NSE
  circular confirms them, and lunar-calendar dates may shift by a day: check the circular before relying on them.
* **Status.** The `orb15` replay is negative (-0.12R per trade over one year) and the production gate has not passed.
  Everything here is paper only; nothing can place a real order.

## macOS (your Mac, INDmoney + Keychain)

This is the official-feed route: the collector runs on the Mac, INDmoney secrets stay in
the macOS Keychain, and the deterministic runner needs no model session.

```bash
git fetch origin
git checkout main && git pull --ff-only
make setup
make test
.venv/bin/paperdesk token                  # proves Keychain INDmoney secrets work; prints no secret
.venv/bin/paperdesk history-sync           # 15-minute history for the universe + NIFTY
mkdir -p logs
```

For one manual test day, keep the Mac awake and plugged in, then in two terminals:

```bash
caffeinate -dims                            # terminal 1: do not let the Mac sleep
.venv/bin/paperdesk collect --until 15:35   # terminal 2: live INDmoney collector
```

And every minute from 09:31 to 15:20 IST (or install the launchd jobs below):

```bash
.venv/bin/paperdesk auto --approve-paper
.venv/bin/paperdesk funnel                  # after the close: why it traded or did not
```

To make it weekday-automatic, install the five launchd templates in `docs/launchd/`
(history 09:00, collector 09:05, opening history-sync 09:31, auto every minute with a session-time gate, and the
after-close funnel at 15:40). Replace `__PAPERDESK_DIR__` with the absolute checkout path first:

```bash
for f in docs/launchd/com.paperdesk.*.plist; do
  sed "s#__PAPERDESK_DIR__#$PWD#g" "$f" > ~/Library/LaunchAgents/$(basename "$f")
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$(basename "$f")
done
launchctl list | grep paperdesk
```

**Funnel job.** `com.paperdesk.funnel` runs `scripts/paperdesk-funnel.sh` at 15:40 on weekdays and writes
`logs/funnel-YYYY-MM-DD.txt` (IST date) with the output of `paperdesk funnel`, so the day's answer is waiting after the
close. It only runs `paperdesk funnel`: no order, no approval, no decision (as always, that command first times out stale
pending tickets). It writes nothing at weekends. On an NSE holiday listed in `config.toml` it writes a one-line note
instead (no session, so no funnel; a missing watchlist would otherwise look like a failure). If the funnel command fails,
the file starts with `FUNNEL FAILED (exit N)` followed by the error and the job exits non-zero (also in `logs/launchd.err.log`).
launchd fires calendar jobs on the Mac's own clock, so keep the Mac's time zone on IST; the script itself dates the file by IST.
Nothing is installed by this repository: these are templates.

The Mac must still be awake and online for the session (`caffeinate -dims`, lid open or
clamshell on power). launchd cannot run jobs while the Mac is asleep; a slept-through
09:31 is an operations failure the funnel will show as missing history/stale quotes.

The 09:00 history sync cannot contain today's 09:15 candle, and the collector stores
1-minute bars only. Two safeguards cover the 09:31 watchlist build: a
`history-sync --days 1` run just after 09:30, and aggregation of the collector's
09:15-09:29 1-minute bars into the opening 15-minute candle. If today's candle is
still missing for most assessed names, the build refuses to freeze an empty list and
the next minute's cycle retries.

Only install the five `docs/launchd/` templates. The legacy
`ops/com.paperdesk.collector.plist` is deprecated and must not be installed, or two
collectors will run.

When the opening candle is built from collector 1-minute bars (fallback), the name is
flagged `fallback_1m` in the watchlist and funnel. Because collector volume can
under-count, its relative-volume bar is halved, but the traded-value floor still
applies in full, so an illiquid name cannot sneak onto the list through the fallback.
Compare fallback volume against history-sync volume on a past day before tightening
or loosening this further.

If a closed trade is waiting for `paperdesk review`, entries are refused and both
`paperdesk auto` and `paperdesk funnel` say so explicitly (`review_block`).
