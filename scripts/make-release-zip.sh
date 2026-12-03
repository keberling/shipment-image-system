#!/usr/bin/env bash
# Build a zip a Windows PC can use when it cannot sign in to Cursor Origin.
# The zip does not contain .git, the Python environment, or anyone's photos.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-"$ROOT/shipment-image-system.zip"}
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
python3 - "$ROOT" "$STAGE/shipment-image-system" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
skip = {".git", ".venv", "data", "backups", ".pytest_cache", "__pycache__"}
skip_names = {
    "shipment-image-system.zip",
    "dinov2-small.onnx",
    "u2netp.onnx",
    "mobilenetv3_small_full.onnx",
}
for path in src.rglob("*"):
    rel = path.relative_to(src)
    if any(part in skip for part in rel.parts) or path.suffix == ".pyc":
        continue
    if path.name in skip_names:
        continue
    target = dst / rel
    if path.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    elif path.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
PY
rm -f "$OUT"
python3 - "$STAGE" "$OUT" <<'PY'
import sys, zipfile
from pathlib import Path
stage, out = Path(sys.argv[1]), Path(sys.argv[2])
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for path in stage.rglob("*"):
        if path.is_file():
            zf.write(path, path.relative_to(stage).as_posix())
print(out)
PY
echo "Wrote $OUT"
