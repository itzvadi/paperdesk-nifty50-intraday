# Running the collector under launchd

> **Deprecated:** `ops/com.paperdesk.collector.plist` must not be installed; it would
> run a second collector. Install only the four templates in `docs/launchd/`
> (see `docs/unattended-paper.md`). The instructions below are kept for uninstalling
> the legacy job.

The collector (`paperdesk collect`) holds the INDmoney price WebSocket and runs without a Claude session.
The job starts Monday to Friday at 09:00 under `caffeinate -i` (keeps the Mac awake while it runs) and the collector
exits itself at 15:35. No secret is in the plist: the token manager reads the Keychain.

Install:

    cp ops/com.paperdesk.collector.plist ~/Library/LaunchAgents/
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.paperdesk.collector.plist

Check:

    launchctl print gui/$(id -u)/com.paperdesk.collector
    cat "$HOME/Library/Application Support/PaperDesk/collector.json"
    tail "$HOME/Library/Application Support/PaperDesk/collector.log"

Run now (after 09:00): `launchctl kickstart gui/$(id -u)/com.paperdesk.collector`

Uninstall:

    launchctl bootout gui/$(id -u)/com.paperdesk.collector
    rm ~/Library/LaunchAgents/com.paperdesk.collector.plist

If `collector.log` says the secret could not be read, run `.venv/bin/paperdesk token` once in Terminal and click
"Always Allow" on the Keychain prompt. Keep the Mac on power during market hours.
