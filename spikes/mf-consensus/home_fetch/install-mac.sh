#!/usr/bin/env bash
# Run amc_fetch.py every morning from the 8th to the 20th of the month, on this Mac.
#   ./install-mac.sh             install, or update after a git pull
#   ./install-mac.sh uninstall   remove the schedule (the logs stay)
set -euo pipefail

label="com.alphapulse.amc-fetch"
plist="$HOME/Library/LaunchAgents/$label.plist"
logs="$HOME/Library/Logs/alphapulse-amc-fetch"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
domain="gui/$(id -u)"
# Before the VPS's monthly run at 09:30 IST on the 11th, so files saved that morning join it.
# launchd starts a run missed in sleep when the Mac wakes; amc_fetch.py --scheduled then opens
# nothing unless it is between 07:00 and 11:00.
hour=8
minute=30

if [ "$(uname)" != "Darwin" ]; then
    echo "This installs a macOS LaunchAgent; run it on the Mac." >&2
    exit 1
fi

if [ "${1:-install}" = "uninstall" ]; then
    launchctl bootout "$domain/$label" 2>/dev/null || true
    rm -f "$plist"
    echo "Removed $label. Logs stay in $logs."
    exit 0
fi

uv="$(command -v uv || true)"
if [ -z "$uv" ]; then
    echo "uv is not installed. Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
fi
if [ ! -d "/Applications/Google Chrome.app" ] && [ ! -d "$HOME/Applications/Google Chrome.app" ]; then
    echo "Google Chrome is not installed. The fetcher drives the installed Chrome; install it from google.com/chrome." >&2
    exit 1
fi
if ! ssh -o BatchMode=yes -o ConnectTimeout=20 kushagra-vps true; then
    echo "ssh kushagra-vps failed. Start Tailscale and check the host alias, then run this again." >&2
    exit 1
fi

mkdir -p "$logs" "$(dirname "$plist")"
# Fetches Python and Playwright once now, so the first scheduled run does not.
"$uv" run --quiet "$here/amc_fetch.py" --help >/dev/null

days=""
for day in $(seq 8 20); do
    days="$days
        <dict><key>Day</key><integer>$day</integer><key>Hour</key><integer>$hour</integer><key>Minute</key><integer>$minute</integer></dict>"
done

cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$label</string>
    <key>ProgramArguments</key>
    <array>
        <string>$uv</string><string>run</string><string>--quiet</string><string>$here/amc_fetch.py</string><string>--scheduled</string>
    </array>
    <key>WorkingDirectory</key><string>$here</string>
    <key>EnvironmentVariables</key>
    <dict><key>PATH</key><string>$(dirname "$uv"):/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
    <key>StartCalendarInterval</key>
    <array>$days
    </array>
    <key>StandardOutPath</key><string>$logs/launchd.log</string>
    <key>StandardErrorPath</key><string>$logs/launchd.log</string>
</dict>
</plist>
EOF
plutil -lint "$plist" >/dev/null

launchctl bootout "$domain/$label" 2>/dev/null || true
launchctl bootstrap "$domain" "$plist"
echo "Installed $label: every day from the 8th to the 20th at $(printf '%02d:%02d' "$hour" "$minute"), for the month just ended."
echo "A run that starts after a wake outside 07:00 to 11:00 opens nothing; the next morning's run does."
echo "Reports and screenshots: $logs"
echo "Try it once without downloading:  cd \"$here\" && uv run amc_fetch.py --check"
