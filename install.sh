#!/usr/bin/env bash
# Install the station on Ubuntu so it starts at boot and restarts if it crashes.
# Run from the folder that contains this file:
#   ./install.sh
#   ./install.sh --port 8741 --autologin
#   ./install.sh --no-kiosk
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
PORT=8741
NO_KIOSK=0
AUTOLOGIN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT=${2:?}; shift 2 ;;
    --no-kiosk) NO_KIOSK=1; shift ;;
    --autologin) AUTOLOGIN=1; shift ;;
    -h|--help)
      echo "Usage: ./install.sh [--port 8741] [--no-kiosk] [--autologin]"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown option: $1"
      exit 1
      ;;
  esac
done

if [[ ${EUID} -eq 0 ]]; then
  TARGET_USER=${SUDO_USER:-root}
else
  TARGET_USER=$USER
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 is not installed. On Ubuntu run: sudo apt-get install -y python3 python3-venv python3-pip"
  exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "ERROR: Python 3.11 or newer is required. This machine has: $(python3 --version 2>&1)"
  exit 1
fi

echo "Shipment Image System installer"
echo "Folder: $ROOT"
echo "Account: $TARGET_USER"
echo "Port: $PORT"

need_apt=0
for pkg in python3-venv python3-pip; do
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    need_apt=1
  fi
done
if [[ "$NO_KIOSK" == "0" ]]; then
  if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1 && ! command -v google-chrome >/dev/null 2>&1; then
    need_apt=1
  fi
fi
if [[ "$need_apt" == "1" ]]; then
  echo "Installing system packages (this can take a few minutes)."
  sudo apt-get update
  sudo apt-get install -y python3 python3-venv python3-pip ca-certificates curl rsync
  if [[ "$NO_KIOSK" == "0" ]]; then
    sudo apt-get install -y chromium-browser || sudo apt-get install -y chromium || \
      echo "WARNING: Chromium did not install. The station will still run. Install Chrome or Chromium later for full-screen mode."
  fi
fi

if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  echo "Creating the Python environment."
  if [[ "$(id -u)" -eq 0 && "$TARGET_USER" != "root" ]]; then
    sudo -u "$TARGET_USER" python3 -m venv "$ROOT/.venv"
  else
    python3 -m venv "$ROOT/.venv"
  fi
fi

echo "Installing Python packages."
if ! "$ROOT/.venv/bin/python" -m pip install --upgrade pip; then
  echo "ERROR: pip could not upgrade itself. Check the internet connection and run ./install.sh again."
  exit 1
fi
if ! "$ROOT/.venv/bin/python" -m pip install -r "$ROOT/requirements.txt"; then
  echo "ERROR: The Python packages did not install. Check the internet connection and run ./install.sh again."
  exit 1
fi

# shellcheck source=scripts/install-gpu-runtime.sh
source "$ROOT/scripts/install-gpu-runtime.sh"
install_gpu_runtime "$ROOT/.venv/bin/python"

echo "Checking recognition files (download only when the checksum does not match)."
if ! "$ROOT/.venv/bin/python" "$ROOT/scripts/fetch_model.py" --ensure; then
  echo "ERROR: A required recognition file is missing and could not be downloaded."
  exit 1
fi

mkdir -p "$ROOT/data" "$ROOT/backups"
if [[ "$(id -u)" -eq 0 && "$TARGET_USER" != "root" ]]; then
  chown -R "$TARGET_USER:" "$ROOT/data" "$ROOT/backups" "$ROOT/.venv" || true
fi
printf 'PORT=%s\n' "$PORT" > "$ROOT/install.conf"

if getent group video >/dev/null 2>&1; then
  sudo usermod -aG video "$TARGET_USER" || true
fi

UNIT=/etc/systemd/system/sis.service
echo "Installing the startup service."
sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Shipment Image System
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$TARGET_USER
Group=$TARGET_USER
SupplementaryGroups=video
WorkingDirectory=$ROOT
Environment=SIS_HOST=127.0.0.1
Environment=SIS_PORT=$PORT
Environment=SIS_CAMERA=auto
Environment=SIS_DATA=$ROOT/data
ExecStart=$ROOT/.venv/bin/python -m sis
Restart=always
RestartSec=3
KillMode=process

[Install]
WantedBy=multi-user.target
EOF

if [[ "$NO_KIOSK" == "0" ]]; then
  chmod +x "$ROOT/scripts/kiosk.sh"
  DESKTOP=/etc/xdg/autostart/sis-kiosk.desktop
  echo "Installing the full-screen browser autostart."
  sudo tee "$DESKTOP" >/dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Shipment Image System
Comment=Open the packing station full screen
Exec=$ROOT/scripts/kiosk.sh
X-GNOME-Autostart-enabled=true
Terminal=false
EOF
  if [[ "$TARGET_USER" != "root" ]]; then
    home=$(getent passwd "$TARGET_USER" | cut -d: -f6)
    if [[ -n "$home" && -d "$home" ]]; then
      sudo -u "$TARGET_USER" mkdir -p "$home/.config/autostart"
      sudo cp "$DESKTOP" "$home/.config/autostart/sis-kiosk.desktop"
      sudo chown "$TARGET_USER:" "$home/.config/autostart/sis-kiosk.desktop"
    fi
  fi
fi

if [[ "$AUTOLOGIN" == "1" && -f /etc/gdm3/custom.conf ]]; then
  echo "Turning on automatic sign-in for $TARGET_USER (no password is stored)."
  sudo python3 - "$TARGET_USER" <<'PY'
import sys
from pathlib import Path
user = sys.argv[1]
path = Path("/etc/gdm3/custom.conf")
text = path.read_text(encoding="utf-8", errors="replace")
lines = []
seen = False
for line in text.splitlines():
    if line.strip().startswith("AutomaticLoginEnable") or line.strip().startswith("AutomaticLogin="):
        continue
    lines.append(line)
    if line.strip() == "[daemon]":
        lines.append("AutomaticLoginEnable=True")
        lines.append(f"AutomaticLogin={user}")
        seen = True
if not seen:
    lines.insert(0, "[daemon]")
    lines.insert(1, "AutomaticLoginEnable=True")
    lines.insert(2, f"AutomaticLogin={user}")
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
fi

if ! systemctl show-environment >/dev/null 2>&1; then
  echo "ERROR: systemd is not running on this computer (systemctl cannot talk to it)."
  echo "The program files and Python environment are installed in $ROOT."
  echo "On a normal Ubuntu 24.04 desktop, systemd is running and ./install.sh starts the station at boot."
  echo "You can still start it by hand: cd \"$ROOT\" && .venv/bin/python -m sis"
  exit 1
fi
sudo systemctl daemon-reload
sudo systemctl enable sis
echo "Starting the station."
if ! sudo systemctl start sis; then
  echo "ERROR: systemd could not start the sis service."
  sudo systemctl status sis --no-pager || true
  echo "The files are installed. Look at: sudo journalctl -u sis -n 50 --no-pager"
  exit 1
fi

echo
echo "Installed. The station restarts itself if it crashes, and starts when the computer boots."
echo "Open http://127.0.0.1:${PORT}/"
if [[ "$NO_KIOSK" == "0" && "$AUTOLOGIN" == "0" ]]; then
  echo "To open full screen at boot without typing a password:"
  echo "  Settings → System → Users → unlock → Automatic Login"
  echo "Or run: sudo ./install.sh --autologin"
  echo "Then restart the computer."
fi
echo "Your photos and settings will be stored in: $ROOT/data"
echo "To update later, run: ./update.sh"
echo "To remove the startup entry, run: ./uninstall.sh"
