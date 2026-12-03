#!/usr/bin/env bash
# Wait until the station answers, then open it full screen.
# If the browser is closed, it is opened again. To stop that, create data/kiosk.off
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PORT=8741
if [[ -f "$ROOT/install.conf" ]]; then
  val=$(grep -E '^PORT=' "$ROOT/install.conf" | tail -1 | cut -d= -f2- || true)
  PORT=${val:-8741}
fi
URL="http://127.0.0.1:${PORT}/"

for _ in $(seq 1 60); do
  if [[ -f "$ROOT/data/kiosk.off" ]]; then
    echo "data/kiosk.off is present, so the full-screen browser will not open."
    exit 0
  fi
  if curl -sf "$URL/api/health" >/dev/null; then
    break
  fi
  sleep 1
done

browser=""
for candidate in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge; do
  if command -v "$candidate" >/dev/null 2>&1; then
    browser=$(command -v "$candidate")
    break
  fi
done
if [[ -z "$browser" ]]; then
  echo "ERROR: No Chrome, Chromium, or Edge browser is installed, so kiosk mode cannot open."
  echo "Install one, then sign out and back in. The page is $URL"
  exit 1
fi

while true; do
  if [[ -f "$ROOT/data/kiosk.off" ]]; then
    exit 0
  fi
  "$browser" --kiosk --app="$URL" --no-first-run --disable-infobars --disable-session-crashed-bubble --noerrdialogs || true
  sleep 2
done
