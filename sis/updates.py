"""Where an update comes from. No token. The public GitHub repo is the default."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from sis import __version__

DEFAULT_ZIP_URL = "https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip"
DEFAULT_VERSION_URL = "https://raw.githubusercontent.com/keberling/shipment-image-system/main/VERSION"
DEFAULT_COMMIT_URL = "https://api.github.com/repos/keberling/shipment-image-system/commits/main"

SOURCE_NAME = "update-source.json"


def default_source() -> dict:
    return {
        "mode": "github",
        "zip_url": DEFAULT_ZIP_URL,
        "version_url": DEFAULT_VERSION_URL,
        "local_zip": "",
    }


def normalize_source(raw: dict | None) -> dict:
    source = default_source()
    if not isinstance(raw, dict):
        return source
    mode = str(raw.get("mode") or "github")
    if mode not in ("github", "zip"):
        mode = "github"
    source["mode"] = mode
    zip_url = str(raw.get("zip_url") or "").strip()
    version_url = str(raw.get("version_url") or "").strip()
    local_zip = str(raw.get("local_zip") or "").strip()
    if zip_url:
        source["zip_url"] = zip_url
    if version_url:
        source["version_url"] = version_url
    source["local_zip"] = local_zip
    return source


def write_source_file(data_dir: Path, source: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    payload = normalize_source(source)
    (data_dir / SOURCE_NAME).write_text(json.dumps(payload, indent=2) + "\n", encoding="ascii")


def read_source_file(data_dir: Path) -> dict:
    path = data_dir / SOURCE_NAME
    if not path.is_file():
        return default_source()
    try:
        return normalize_source(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return default_source()


def _fetch_text(url: str, timeout: float, limit: int) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "shipment-image-system"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(limit).decode("utf-8", "replace")


def fetch_remote_version(version_url: str, timeout: float = 4.0) -> str | None:
    """A VERSION file is one short line. A bad page is ignored."""
    try:
        text = _fetch_text(version_url, timeout, 80)
    except Exception:
        return None
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    if not line or len(line) > 40:
        return None
    if any(ch in line for ch in " <>\"'{}\\"):
        return None
    return line


def fetch_commit_sha(timeout: float = 4.0) -> str | None:
    try:
        text = _fetch_text(DEFAULT_COMMIT_URL, timeout, 4000)
        payload = json.loads(text)
    except Exception:
        return None
    sha = str(payload.get("sha") or "")
    if len(sha) < 7:
        return None
    return sha[:7]


def check_update(source: dict, current: str | None = None, timeout: float = 4.0) -> dict:
    current = current or __version__
    source = normalize_source(source)
    latest = None
    error = ""
    if source["mode"] == "github":
        latest = fetch_remote_version(source["version_url"], timeout=timeout)
        if latest is None:
            sha = fetch_commit_sha(timeout=timeout)
            if sha:
                error = "VERSION file was not readable. Latest main commit is " + sha + "."
            else:
                error = "Could not reach the update server. The station keeps working offline."
    else:
        error = "Updates come from a zip on this PC. Nothing is checked online."
    available = bool(latest) and latest != current
    return {
        "current": current,
        "latest": latest or "",
        "available": available,
        "label": f"Update available: {current} -> {latest}" if available else "",
        "source": source,
        "error": error,
    }
