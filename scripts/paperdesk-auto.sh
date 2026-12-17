#!/bin/zsh
# One deterministic paper cycle a minute, only in the IST session window.
# launchd fires this every 60 seconds; the gate keeps nights/weekends quiet.
set -eu
cd "${PAPERDESK_DIR:?set PAPERDESK_DIR to the PaperDesk checkout}"
day=$(TZ=Asia/Kolkata date +%u)          # 1=Mon .. 7=Sun
now=$(TZ=Asia/Kolkata date +%H%M)
[ "$day" -le 5 ] || exit 0
[ "$now" -ge 0931 ] && [ "$now" -le 1520 ] || exit 0
exec .venv/bin/paperdesk auto --approve-paper
