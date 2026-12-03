#!/usr/bin/env bash
# Stop the station from starting at boot. Does not delete photos or the database.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
echo "Removing the startup service. Photos and the database in $ROOT/data are kept."
if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl disable --now sis >/dev/null 2>&1 || true
  sudo rm -f /etc/systemd/system/sis.service
  sudo systemctl daemon-reload || true
fi
sudo rm -f /etc/xdg/autostart/sis-kiosk.desktop
if [[ -n "${SUDO_USER:-}" ]]; then
  home=$(getent passwd "$SUDO_USER" | cut -d: -f6 || true)
else
  home=$HOME
fi
if [[ -n "${home:-}" ]]; then
  rm -f "$home/.config/autostart/sis-kiosk.desktop"
fi
if [[ -f "$ROOT/.sis.pid" ]]; then
  pid=$(cat "$ROOT/.sis.pid" || true)
  if [[ -n "${pid:-}" ]]; then
    kill "$pid" 2>/dev/null || true
  fi
  rm -f "$ROOT/.sis.pid"
fi
echo "The station will not start on boot."
echo "Your training data is still in $ROOT/data"
echo "To delete it yourself: rm -rf \"$ROOT/data\""
