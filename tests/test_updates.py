"""Public update source and the version file."""

from pathlib import Path

from sis import __version__
from sis.updates import check_update, default_source, normalize_source, write_source_file


def test_version_file_matches_package():
    text = Path("VERSION").read_text(encoding="utf-8").strip()
    assert text == __version__
    assert text == "0.4.1"


def test_default_source_is_the_public_github_zip():
    source = default_source()
    assert source["mode"] == "github"
    assert source["zip_url"].endswith("/keberling/shipment-image-system/archive/refs/heads/main.zip")
    assert "token" not in source["zip_url"]


def test_local_zip_mode_round_trip(tmp_path: Path):
    saved = normalize_source({"mode": "zip", "local_zip": "C:\\sis\\shipment-image-system.zip"})
    write_source_file(tmp_path, saved)
    text = (tmp_path / "update-source.json").read_text(encoding="ascii")
    assert "shipment-image-system.zip" in text
    report = check_update(saved, current="0.3.0")
    assert report["available"] is False
    assert "zip" in report["error"]


def test_checksum_file_lists_the_bundled_models():
    import hashlib
    import json
    spec = json.loads(Path("models/checksums.json").read_text(encoding="utf-8"))
    for name in ("embedder.onnx", "palm.onnx"):
        path = Path("models", name)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == spec[name]["sha256"]
