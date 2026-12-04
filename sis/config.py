"""Runtime settings. Environment variables override the defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _install_port(default: int) -> int:
    """install.conf is written by install.ps1. pythonw does not read that file itself."""
    if os.environ.get("SIS_PORT"):
        return _env_int("SIS_PORT", default)
    conf = ROOT / "install.conf"
    if conf.is_file():
        for line in conf.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("PORT="):
                raw = line.split("=", 1)[1].strip()
                if raw.isdigit():
                    return int(raw)
    return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


@dataclass
class Settings:
    root: Path = ROOT
    data_dir: Path = ROOT / "data"
    model_path: Path = ROOT / "models" / "embedder.onnx"
    host: str = "127.0.0.1"
    port: int = 8741
    # auto | synthetic | webcam | folder | video
    camera: str = "auto"
    camera_path: str | None = None
    camera_index: int = 0
    # True only when the operator set these in the environment. "auto" does
    # not count, so a camera picked in the setup screen is remembered.
    camera_from_env: bool = False
    index_from_env: bool = False
    # Share of the fused cosine that comes from the color/HOG descriptor.
    # The rest is MobileNetV3-Small. See README.
    classic_weight: float = 0.65
    # Centered-catalog cosine. Unknowns landed near 0.3–0.45 and true
    # matches near 0.80+ on the sample products, so 0.70 sits in the gap.
    unknown_threshold: float = 0.70
    # Used when only one product is enrolled (centering needs two).
    unknown_threshold_raw: float = 0.90
    low_score: float = 0.78
    low_margin: float = 0.12
    ort_threads: int = 4
    palm_path: Path = ROOT / "models" / "palm.onnx"
    accurate_path: Path = ROOT / "models" / "dinov2-small.onnx"
    dinov3_path: Path = ROOT / "models" / "dinov3-vits16.onnx"
    segment_path: Path = ROOT / "models" / "u2netp.onnx"
    settle_frames: int = 3
    loop_fps: float = 20.0
    min_shots: int = 8
    recommend_shots: int = 24
    max_shots: int = 48

    @classmethod
    def from_env(cls) -> Settings:
        data = Path(os.environ.get("SIS_DATA", ROOT / "data")).expanduser()
        model = Path(os.environ.get("SIS_MODEL", ROOT / "models" / "embedder.onnx")).expanduser()
        path = os.environ.get("SIS_CAMERA_PATH")
        camera_env = os.environ.get("SIS_CAMERA", "auto")
        return cls(
            data_dir=data,
            model_path=model,
            host=os.environ.get("SIS_HOST", "127.0.0.1"),
            port=_install_port(8741),
            camera=camera_env,
            camera_path=path or None,
            camera_index=_env_int("SIS_CAMERA_INDEX", 0),
            camera_from_env=camera_env not in ("", "auto"),
            index_from_env="SIS_CAMERA_INDEX" in os.environ,
            classic_weight=_env_float("SIS_CLASSIC_WEIGHT", 0.65),
            unknown_threshold=_env_float("SIS_UNKNOWN", 0.70),
            unknown_threshold_raw=_env_float("SIS_UNKNOWN_RAW", 0.90),
            low_score=_env_float("SIS_LOW_SCORE", 0.78),
            low_margin=_env_float("SIS_LOW_MARGIN", 0.12),
            ort_threads=_env_int("SIS_THREADS", max(1, min(4, os.cpu_count() or 2))),
            palm_path=Path(os.environ.get("SIS_PALM", ROOT / "models" / "palm.onnx")),
            accurate_path=Path(os.environ.get("SIS_DINO", ROOT / "models" / "dinov2-small.onnx")),
            dinov3_path=Path(os.environ.get("SIS_DINOV3", ROOT / "models" / "dinov3-vits16.onnx")),
            segment_path=Path(os.environ.get("SIS_SEGMENT", ROOT / "models" / "u2netp.onnx")),
            settle_frames=_env_int("SIS_SETTLE_FRAMES", 3),
            loop_fps=_env_float("SIS_FPS", 20.0),
        )

    @classmethod
    def for_test(cls, data_dir: Path, model_path: Path | None = None) -> Settings:
        return cls(
            data_dir=data_dir,
            model_path=model_path if model_path is not None else ROOT / "models" / "embedder.onnx",
            camera="synthetic",
            loop_fps=60.0,
        )
