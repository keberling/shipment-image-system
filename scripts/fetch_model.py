"""Download recognition files that are missing or fail their checksum.

Bundled files (the small MobileNet embedder and the palm detector) are already
in the repo. DINOv2-small and U2-Netp are optional and larger, so they are
fetched once and skipped when the checksum matches.

    python scripts/fetch_model.py --ensure
    python scripts/fetch_model.py            # rebuild embedder.onnx from the full ONNX

SIS_SKIP_OPTIONAL=1 skips the optional downloads (used by the rollback test).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKSUMS = ROOT / "models" / "checksums.json"
FULL = ROOT / "models" / "mobilenetv3_small_full.onnx"
FULL_URL = (
    "https://github.com/onnx/models/raw/main/Computer_Vision/"
    "tf_mobilenetv3_small_minimal_100_Opset17_timm/"
    "tf_mobilenetv3_small_minimal_100_Opset17.onnx"
)
POOL = "/flatten/Flatten_output_0"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    last_error = None
    for attempt in range(1, 4):
        try:
            print(f"downloading {url} (try {attempt})")
            request = urllib.request.Request(url, headers={"User-Agent": "shipment-image-system"})
            with urllib.request.urlopen(request, timeout=120) as response, tmp.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
            tmp.replace(dest)
            return
        except Exception as exc:
            last_error = exc
            print(f"download failed: {exc}")
    raise RuntimeError(last_error)


def ensure(optional: bool = True) -> int:
    spec = json.loads(CHECKSUMS.read_text(encoding="utf-8"))
    failed = 0
    for name, meta in spec.items():
        path = ROOT / "models" / name
        expected = str(meta["sha256"])
        is_optional = bool(meta.get("optional"))
        if is_optional and not optional:
            continue
        if path.is_file() and sha256(path) == expected:
            print(f"{name} checksum matches. Not downloading it.")
            continue
        url = str(meta.get("url") or "")
        if not url:
            if path.is_file():
                print(f"WARNING: {name} is present but its checksum does not match and it has no download URL.")
                if not is_optional:
                    failed += 1
            else:
                print(f"ERROR: {name} is missing and has no download URL.")
                if not is_optional:
                    failed += 1
            continue
        try:
            download(url, path)
        except Exception as exc:
            print(f"WARNING: could not download {name}: {exc}")
            if not is_optional:
                failed += 1
            continue
        actual = sha256(path) if path.is_file() else ""
        if actual != expected:
            print(f"ERROR: {name} checksum {actual} != {expected}")
            if not is_optional:
                failed += 1
            else:
                path.unlink(missing_ok=True)
        else:
            print(f"{name} downloaded and checksum matches.")
    return failed


def rebuild_embedder() -> None:
    if not FULL.exists():
        download(FULL_URL, FULL)
    import onnx
    from onnx.utils import extract_model

    out = ROOT / "models" / "embedder.onnx"
    extract_model(str(FULL), str(out), ["x"], [POOL])
    print(f"wrote {out} ({out.stat().st_size} bytes)")


def main() -> int:
    if "--ensure" in sys.argv:
        optional = os.environ.get("SIS_SKIP_OPTIONAL") != "1"
        return 1 if ensure(optional=optional) else 0
    rebuild_embedder()
    return 0


if __name__ == "__main__":
    sys.exit(main())
