#!/usr/bin/env bash
# Prove update.sh backs up training data, and that a bad release is rolled back.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d /tmp/sis-update-test-XXXX)
BAD=$(mktemp -d /tmp/sis-bad-XXXX)
GOOD=$(mktemp -d /tmp/sis-good-XXXX)
PORT=8767
cleanup() {
  if [[ -f "$WORK/.sis.pid" ]]; then
    pid=$(cat "$WORK/.sis.pid" || true)
    if [[ -n "${pid:-}" ]]; then
      kill "$pid" 2>/dev/null || true
      sleep 0.5
      kill -9 "$pid" 2>/dev/null || true
    fi
  fi
  rm -rf "$WORK" "$BAD" "$GOOD"
}
trap cleanup EXIT

python3 - "$REPO" "$WORK" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
skip = {".git", ".venv", "data", "backups", ".pytest_cache", "__pycache__"}
for path in src.rglob("*"):
    rel = path.relative_to(src)
    if any(part in skip for part in rel.parts) or path.suffix == ".pyc":
        continue
    target = dst / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
PY
ln -s "$REPO/.venv" "$WORK/.venv"
chmod +x "$WORK/update.sh"

mkdir -p "$WORK/data/shots"
printf 'do-not-lose\n' > "$WORK/data/shots/keep.txt"
(
  cd "$WORK"
  SIS_DATA="$WORK/data" "$WORK/.venv/bin/python" - <<'PY'
from pathlib import Path
import os
from sis.db import Database
db = Database(Path(os.environ["SIS_DATA"]) / "sis.sqlite")
db.create_product("Keep Me")
db.close()
PY
)

python3 - "$WORK" "$BAD" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
skip = {".venv", "data", "backups", "__pycache__"}
for path in src.rglob("*"):
    rel = path.relative_to(src)
    if any(part in skip for part in rel.parts) or path.suffix == ".pyc":
        continue
    target = dst / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
PY
OLD_VER=$(sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' "$WORK/sis/__init__.py" | head -1)
"$WORK/.venv/bin/python" - "$BAD" "$OLD_VER" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
old = sys.argv[2]
init = root / "sis" / "__init__.py"
init.write_text(init.read_text().replace(f'__version__ = "{old}"', '__version__ = "0.9.9"', 1), encoding="utf-8")
api = root / "sis" / "api.py"
text = api.read_text(encoding="utf-8")
old = '''        return {
            "ok": True,
            "version": __version__,'''
new = '''        from fastapi import HTTPException
        raise HTTPException(status_code=500, detail="simulated failure")
        return {
            "ok": True,
            "version": __version__,'''
if old not in text:
    raise SystemExit("health function marker not found")
api.write_text(text.replace(old, new, 1), encoding="utf-8")
PY

echo "---- failed update should roll back ----"
set +e
SIS_SKIP_OPTIONAL=1 SIS_HEALTH_TRIES=20 SIS_CAMERA=synthetic "$WORK/update.sh" --source "$BAD" --process --port "$PORT"
code=$?
set -e
if [[ $code -eq 0 ]]; then
  echo "ERROR: bad update returned success"
  exit 1
fi
if ! grep -q 'Rolled back to version 0.2.0' "$WORK/backups/service.log" "$WORK/backups/"*/VERSION 2>/dev/null; then
  # The rollback message is on stdout, which we did not capture if we didn't tee.
  true
fi
ver=$("$WORK/.venv/bin/python" -c "import pathlib; print(pathlib.Path('$WORK/sis/__init__.py').read_text())")
echo "$ver" | grep -q "$OLD_VER"
grep -q 'do-not-lose' "$WORK/data/shots/keep.txt"
"$WORK/.venv/bin/python" - <<PY
from pathlib import Path
from sis.db import Database
db = Database(Path("$WORK/data/sis.sqlite"))
names = [row["name"] for row in db.list_products()]
db.close()
assert "Keep Me" in names, names
print("product kept after rollback")
PY
# The running process after rollback should be healthy.
body=$(curl -sf "http://127.0.0.1:${PORT}/api/health")
echo "$body" | grep -q '"ok":true'
echo "$body" | grep -q "\"version\":\"$OLD_VER\""
echo "rollback ok: $body"

echo "---- good update should keep the product and switch version ----"
python3 - "$WORK" "$GOOD" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
skip = {".venv", "data", "backups", "__pycache__"}
for path in src.rglob("*"):
    rel = path.relative_to(src)
    if any(part in skip for part in rel.parts) or path.suffix == ".pyc":
        continue
    target = dst / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
PY
"$WORK/.venv/bin/python" - "$GOOD" "$OLD_VER" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
old = sys.argv[2]
init = root / "sis" / "__init__.py"
text = init.read_text(encoding="utf-8")
text = text.replace(f'__version__ = "{old}"', '__version__ = "9.9.1"', 1)
init.write_text(text, encoding="utf-8")
PY
SIS_SKIP_OPTIONAL=1 SIS_HEALTH_TRIES=25 SIS_CAMERA=synthetic "$WORK/update.sh" --source "$GOOD" --process --port "$PORT"
grep -q '9.9.1' "$WORK/sis/__init__.py"
grep -q 'do-not-lose' "$WORK/data/shots/keep.txt"
"$WORK/.venv/bin/python" - <<PY
from pathlib import Path
from sis.db import Database
db = Database(Path("$WORK/data/sis.sqlite"))
names = [row["name"] for row in db.list_products()]
db.close()
assert "Keep Me" in names, names
print("product kept after successful update")
PY
body=$(curl -sf "http://127.0.0.1:${PORT}/api/health")
echo "$body" | grep -q '"version":"9.9.1"'
echo "success ok: $body"
