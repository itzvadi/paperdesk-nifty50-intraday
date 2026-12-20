#!/bin/zsh
# After-close funnel report: why today did or did not produce a paper trade -> logs/funnel-YYYY-MM-DD.txt (IST date).
# launchd fires this at 15:40 IST on weekdays. It runs `paperdesk funnel` only: no order, no approval, no decision.
# (As always, `paperdesk funnel` times out stale pending tickets before it counts.)
set -eu
cd "${PAPERDESK_DIR:?set PAPERDESK_DIR to the PaperDesk checkout}"
export TZ=Asia/Kolkata
day=$(date +%Y-%m-%d)
[ "$(date +%u)" -le 5 ] || exit 0                       # 1=Mon .. 7=Sun: no session at the weekend
mkdir -p logs
out="logs/funnel-$day.txt"

# An NSE holiday has no session, so a funnel would only report a missing watchlist that looks like a failure.
if .venv/bin/python -c 'import sys, tomllib; c = tomllib.load(open("config.toml", "rb")); sys.exit(0 if sys.argv[1] in c["market"].get("holidays", []) else 1)' "$day"; then
  echo "$day is an NSE holiday (config.toml [market] holidays): no session, no funnel." > "$out"
  exit 0
fi

tmp=$(mktemp "logs/.funnel.XXXXXX")
trap 'rm -f "$tmp"' EXIT
if .venv/bin/paperdesk funnel > "$tmp" 2>&1; then
  mv "$tmp" "$out"
else
  rc=$?   # not `status`: that is a read-only special variable in zsh
  { echo "FUNNEL FAILED (exit $rc) at $(date +%Y-%m-%dT%H:%M:%S%z)"; cat "$tmp"; } > "$out"
  exit "$rc"
fi
