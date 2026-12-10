#!/bin/bash
# One-time setup for mobile data. Run with sudo from your own account:
#
#   sudo ./install-ppp-helper.sh             install
#   sudo ./install-ppp-helper.sh --uninstall remove
#
# Installs the PPP helper root-owned in /Library/PrivilegedHelperTools and a sudoers rule that lets only
# your account run that one helper without a password. The service needs it because pppd must run as root.
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "Run this with sudo: sudo $0" >&2; exit 1; }
USER_NAME="${SUDO_USER:-}"
[[ -n "$USER_NAME" && "$USER_NAME" != root && "$USER_NAME" =~ ^[A-Za-z0-9._-]+$ ]] \
  || { echo "Run it with sudo from your own (non-root) account." >&2; exit 1; }

SRC="$(cd "$(dirname "$0")" && pwd)/ppp-helper/zte-modem-ppp-helper"
DIR=/Library/PrivilegedHelperTools
DEST="$DIR/zte-modem-ppp-helper"
SUDOERS=/etc/sudoers.d/zte-modem

if [ "${1:-}" = "--uninstall" ]; then
  [ -x "$DEST" ] && "$DEST" down || true
  rm -f "$DEST" "$SUDOERS"
  echo "Removed $DEST and $SUDOERS"
  exit 0
fi

[ -f "$SRC" ] || { echo "Missing $SRC" >&2; exit 1; }
install -d -o root -g wheel -m 755 "$DIR"
install -o root -g wheel -m 755 "$SRC" "$DEST"

# pppd refuses to start without its global options file; an empty one is fine.
install -d -o root -g wheel -m 755 /etc/ppp
[ -e /etc/ppp/options ] || { : > /etc/ppp/options; chown root:wheel /etc/ppp/options; chmod 644 /etc/ppp/options; }

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
echo "$USER_NAME ALL=(root) NOPASSWD: $DEST" > "$tmp"
visudo -cf "$tmp" >/dev/null
install -o root -g wheel -m 440 "$tmp" "$SUDOERS"

if sudo -l -U "$USER_NAME" 2>/dev/null | grep -q "$DEST"; then
  echo "Installed. $USER_NAME may now run $DEST as root without a password (nothing else)."
else
  echo "Installed $SUDOERS, but sudo doesn't list it: check that /etc/sudoers includes /etc/sudoers.d." >&2
  exit 1
fi
