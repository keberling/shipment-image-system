#!/usr/bin/env bash
# Update the station. Safe for a non-developer: one command.
# Training photos, the database, and settings are copied first and are not deleted.
# If the new version does not answer a health check, the previous version and the
# backup are put back.
#
#   ./update.sh
#   ./update.sh --zip /path/to/shipment-image-system.zip
#   ./update.sh --source /path/to/unpacked
#   SIS_ZIP_URL=https://example/sis.zip ./update.sh
set -euo pipefail

if [[ -z "${SIS_UPDATE_REEXEC:-}" ]]; then
  ROOT=$(cd "$(dirname "$0")" && pwd)
  cp "$0" /tmp/sis-update-running.sh
  chmod +x /tmp/sis-update-running.sh
  export SIS_UPDATE_REEXEC=1
  export SIS_UPDATE_ROOT="$ROOT"
  exec bash /tmp/sis-update-running.sh "$@"
fi

ROOT=${SIS_UPDATE_ROOT:?}
cd "$ROOT"

PORT=""
SOURCE=""
ZIP=""
MODE=""
SIMULATE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT=${2:?}; shift 2 ;;
    --source) SOURCE=${2:?}; shift 2 ;;
    --zip) ZIP=${2:?}; shift 2 ;;
    --process) MODE=process; shift ;;
    --systemd) MODE=systemd; shift ;;
    --simulate-health-failure) SIMULATE=1; shift ;;
    -h|--help)
      echo "Usage: ./update.sh [--zip file.zip | --source folder] [--port 8741]"
      exit 0
      ;;
    *)
      echo "ERROR: Unknown option: $1"
      echo "Run ./update.sh with no options, or pass --zip with the new copy of the program."
      exit 1
      ;;
  esac
done

if [[ -z "$PORT" && -f "$ROOT/install.conf" ]]; then
  val=$(grep -E '^PORT=' "$ROOT/install.conf" | tail -1 | cut -d= -f2- || true)
  PORT=${val:-8741}
fi
PORT=${PORT:-8741}

# Public GitHub zip by default. A saved data/update-source.json can point at a local zip.
if [[ -z "$SOURCE" && -z "$ZIP" && -z "${SIS_ZIP_URL:-}" ]]; then
  if [[ -f "$ROOT/data/update-source.json" ]]; then
    eval "$("$ROOT/.venv/bin/python" - "$ROOT/data/update-source.json" <<'PY'
import json, shlex, sys
from pathlib import Path
raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
mode = raw.get("mode") or "github"
if mode == "zip" and raw.get("local_zip"):
    print("ZIP=" + shlex.quote(str(raw["local_zip"])))
else:
    url = raw.get("zip_url") or "https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip"
    print("SIS_ZIP_URL=" + shlex.quote(str(url)))
PY
)"
  fi
  if [[ -z "$SOURCE" && -z "$ZIP" && -z "${SIS_ZIP_URL:-}" ]]; then
    SIS_ZIP_URL="https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip"
  fi
fi

if [[ -z "$MODE" ]]; then
  if command -v systemctl >/dev/null 2>&1 && systemctl cat sis.service >/dev/null 2>&1; then
    MODE=systemd
  else
    MODE=process
  fi
fi

# Copy a project tree. Skips data, the Python environment, backups, and git.
# delete=1 removes files in the destination that are not in the source,
# but never touches data/, .venv/, or backups/.
copy_tree() {
  "$ROOT/.venv/bin/python" - "$@" <<'PY'
import shutil, sys
from pathlib import Path
src, dst, delete = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "1"
skip_dirs = {"data", ".venv", "backups", ".git", "__pycache__", ".pytest_cache"}
skip_files = {".sis.pid"}

def skipped(rel: Path) -> bool:
    return any(part in skip_dirs for part in rel.parts)

if delete and dst.exists():
    for path in sorted(dst.rglob("*"), reverse=True):
        rel = path.relative_to(dst)
        if skipped(rel) or path.name in skip_files:
            continue
        if not (src / rel).exists():
            if path.is_dir() and not path.is_symlink():
                try:
                    path.rmdir()
                except OSError:
                    pass
            elif path.is_file() or path.is_symlink():
                path.unlink()

for path in src.rglob("*"):
    rel = path.relative_to(src)
    if skipped(rel) or path.name in skip_files or path.suffix == ".pyc":
        continue
    target = dst / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
print("copied")
PY
}

read_version() {
  local file="$1/sis/__init__.py"
  if [[ ! -f "$file" ]]; then
    echo "unknown"
    return
  fi
  sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' "$file" | head -1
}

OLD=$(read_version "$ROOT")
echo "Shipment Image System update"
echo "Previous version: $OLD"
echo "Install folder: $ROOT"

stop_service() {
  if [[ "$MODE" == "systemd" ]]; then
    if ! systemctl stop sis; then
      echo "ERROR: Could not stop the sis service. Try: sudo systemctl stop sis"
      return 1
    fi
    return 0
  fi
  if [[ -f "$ROOT/.sis.pid" ]]; then
    local pid
    pid=$(cat "$ROOT/.sis.pid" || true)
    if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      local _
      for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.3
      done
      if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
      fi
    fi
    rm -f "$ROOT/.sis.pid"
  fi
}

start_service() {
  if [[ "$MODE" == "systemd" ]]; then
    systemctl start sis
    return
  fi
  mkdir -p "$ROOT/backups"
  SIS_HOST=127.0.0.1 SIS_PORT="$PORT" SIS_DATA="$ROOT/data" SIS_CAMERA="${SIS_CAMERA:-auto}" \
    nohup "$ROOT/.venv/bin/python" -m sis >>"$ROOT/backups/service.log" 2>&1 &
  echo $! > "$ROOT/.sis.pid"
}

health_ok() {
  local i body tries
  tries=${SIS_HEALTH_TRIES:-30}
  for i in $(seq 1 "$tries"); do
    body=$(curl -sf "http://127.0.0.1:${PORT}/api/health" || true)
    if [[ "$body" == *'"ok":true'* || "$body" == *'"ok": true'* ]]; then
      echo "$body"
      return 0
    fi
    sleep 1
  done
  return 1
}

BACKUP=""
DEPS_CHANGED=0
ROLLED_BACK=0
SUCCESS=0

rollback() {
  if [[ -z "$BACKUP" || ! -d "$BACKUP/tree" ]]; then
    echo "ERROR: There is no backup to restore. Nothing was deleted."
    exit 1
  fi
  if [[ "$ROLLED_BACK" == "1" ]]; then
    exit 1
  fi
  ROLLED_BACK=1
  echo "ERROR: The new version did not stay up. Putting version $OLD back."
  stop_service || true
  copy_tree "$BACKUP/tree" "$ROOT" 1
  rm -rf "$ROOT/data"
  if [[ -d "$BACKUP/data" ]]; then
    cp -a "$BACKUP/data" "$ROOT/data"
  else
    mkdir -p "$ROOT/data"
  fi
  if [[ "$DEPS_CHANGED" == "1" ]]; then
    echo "Reinstalling the previous Python packages."
    if ! "$ROOT/.venv/bin/python" -m pip install -r "$BACKUP/requirements.txt"; then
      echo "ERROR: Could not reinstall the previous Python packages. The backup is still at $BACKUP"
    fi
  fi
  if ! start_service; then
    echo "ERROR: Could not start the previous version. The backup is at $BACKUP — do not delete it."
    exit 1
  fi
  if health_ok >/dev/null; then
    echo "Rolled back to version $OLD."
    echo "Training data and settings were restored from $BACKUP"
  else
    echo "ERROR: The previous version was restored on disk, but it is not answering."
    echo "The backup is at $BACKUP — do not delete that folder."
  fi
  exit 1
}

on_exit() {
  local code=$?
  if [[ $code -ne 0 && "$SUCCESS" != "1" && "$ROLLED_BACK" != "1" && -n "$BACKUP" ]]; then
    echo "ERROR: The update stopped unexpectedly (exit $code)."
    rollback
  fi
}
trap on_exit EXIT

echo "Stopping the station."
stop_service
sleep 1

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP="$ROOT/backups/$STAMP"
mkdir -p "$BACKUP"
echo "Backing up the database, photos, and settings to $BACKUP"
if [[ -d "$ROOT/data" ]]; then
  cp -a "$ROOT/data" "$BACKUP/data"
else
  mkdir -p "$BACKUP/data"
fi
cp -a "$ROOT/requirements.txt" "$BACKUP/requirements.txt"
printf '%s\n' "$OLD" > "$BACKUP/VERSION"
copy_tree "$ROOT" "$BACKUP/tree" 0

STAGE=""
if [[ -n "$SOURCE" ]]; then
  if [[ ! -f "$SOURCE/requirements.txt" || ! -f "$SOURCE/sis/__init__.py" ]]; then
    echo "ERROR: $SOURCE does not look like a Shipment Image System folder (missing requirements.txt)."
    exit 1
  fi
  echo "Applying the folder $SOURCE"
  copy_tree "$SOURCE" "$ROOT" 1
elif [[ -n "$ZIP" || -n "${SIS_ZIP_URL:-}" ]]; then
  if [[ -z "$ZIP" ]]; then
    ZIP="$ROOT/backups/download-$STAMP.zip"
    echo "Downloading $SIS_ZIP_URL"
    if ! curl -fL --retry 2 -o "$ZIP" "$SIS_ZIP_URL"; then
      echo "ERROR: Could not download the update. Check the address and the internet connection."
      echo "Your current version was not changed. Backup of your data is at $BACKUP"
      exit 1
    fi
  fi
  if [[ ! -f "$ZIP" ]]; then
    echo "ERROR: Zip file not found: $ZIP"
    exit 1
  fi
  STAGE=$(mktemp -d /tmp/sis-unpack-XXXX)
  if ! "$ROOT/.venv/bin/python" - "$ZIP" "$STAGE" <<'PY'
import sys, zipfile
from pathlib import Path
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
print("unpacked")
PY
  then
    echo "ERROR: Could not open the zip file: $ZIP"
    exit 1
  fi
  SRC="$STAGE"
  if [[ ! -f "$SRC/requirements.txt" ]]; then
    found=$(find "$STAGE" -mindepth 1 -maxdepth 2 -name requirements.txt -printf '%h\n' | head -1)
    if [[ -z "$found" ]]; then
      echo "ERROR: The zip does not contain the program (no requirements.txt)."
      exit 1
    fi
    SRC=$found
  fi
  echo "Applying the zip (the data folder is not replaced)."
  copy_tree "$SRC" "$ROOT" 1
else
  echo "ERROR: No update source was selected."
  echo "The public copy is:"
  echo "  https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip"
  echo "Or run: ./update.sh --zip /path/to/shipment-image-system.zip"
  exit 1
fi

NEW=$(read_version "$ROOT")
echo "New version: $NEW"
if [[ "$NEW" == "unknown" ]]; then
  echo "ERROR: The new copy does not contain a version. Not starting it."
  exit 1
fi

OLD_HASH=$(sha256sum "$BACKUP/requirements.txt" | awk '{print $1}')
NEW_HASH=$(sha256sum "$ROOT/requirements.txt" | awk '{print $1}')
if [[ "$OLD_HASH" != "$NEW_HASH" ]]; then
  echo "Python packages changed. Installing them."
  DEPS_CHANGED=1
  if ! "$ROOT/.venv/bin/python" -m pip install -r "$ROOT/requirements.txt"; then
    echo "ERROR: The new Python packages did not install."
    exit 1
  fi
else
  echo "Python packages are unchanged. Skipping install."
fi

# shellcheck source=scripts/install-gpu-runtime.sh
source "$ROOT/scripts/install-gpu-runtime.sh"
install_gpu_runtime "$ROOT/.venv/bin/python" || true
echo "Checking recognition files (unchanged checksums are not downloaded)."
if ! SIS_SKIP_OPTIONAL="${SIS_SKIP_OPTIONAL:-}" "$ROOT/.venv/bin/python" "$ROOT/scripts/fetch_model.py" --ensure; then
  echo "ERROR: A required recognition file failed its checksum."
  exit 1
fi

echo "Checking the database."
if ! SIS_DATA="$ROOT/data" "$ROOT/.venv/bin/python" -m sis.migrate; then
  echo "ERROR: The database update failed."
  exit 1
fi

echo "Starting version $NEW."
if ! start_service; then
  echo "ERROR: The station did not start."
  exit 1
fi

if [[ "$SIMULATE" == "1" ]]; then
  echo "Simulated health-check failure (test mode)."
  rollback
fi

echo "Waiting for the station to answer."
if ! health_ok >/dev/null; then
  echo "ERROR: Version $NEW did not answer /api/health."
  rollback
fi

SUCCESS=1
echo "Update succeeded."
echo "Previous version: $OLD"
echo "Now running: $NEW"
echo "Backup kept at $BACKUP (your photos are still in data/ as well)."
trap - EXIT
exit 0
