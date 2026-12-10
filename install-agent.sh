#!/bin/zsh
# Install (or remove with --uninstall) a LaunchAgent that keeps the service running while you're logged in.
# Extra arguments are passed to the service, e.g.: ./install-agent.sh --webhook https://example.com/hook
set -e
LABEL="local.zte-modem"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIR="${0:A:h}"
LOG="$HOME/Library/Logs/zte-modem.log"

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
if [[ "$1" == "--uninstall" ]]; then
  rm -f "$PLIST"
  echo "Removed $LABEL"
  exit 0
fi

args="<string>$DIR/run.sh</string>"
for a in "$@"; do
  a="${a//&/&amp;}"; a="${a//</&lt;}"; a="${a//>/&gt;}"
  args+="<string>$a</string>"
done

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>$args</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
launchctl bootstrap "gui/$UID" "$PLIST"
echo "Installed $LABEL — UI at http://localhost:8765, log at $LOG"
