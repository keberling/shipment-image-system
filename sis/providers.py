"""ONNX Runtime sessions.

The packing PC is an HP Z2 with a Quadro P1000 (Pascal, compute 6.1, 4 GB).
CUDA 13 removed Pascal, so install.ps1 pins the CUDA 12 build of
onnxruntime-gpu and loads the pip CUDA/cuDNN wheels. This module asks for
CUDA first, then DirectML, then OpenVINO, then CPU. Each session's CUDA
arena is capped at 2.5 GB so a 4 GB card still has room for the 4K camera.

Nothing here can see a GPU on a machine without one. The label then stays CPU.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from sis.nvidia import cuda_block_reason
from sis.procutil import no_window

try:
    import onnxruntime as ort
except ImportError:  # pragma: no cover
    ort = None

if ort is not None:
    _preload = getattr(ort, "preload_dlls", None)
    if _preload is not None:
        try:
            _preload(cuda=True, cudnn=True, msvc=True, directory="")
        except Exception:
            pass


VRAM_LIMIT_BYTES = 2_500_000_000
_PRELOADED = False
_PROBE: dict[str, bool] = {}
_PROBE_ERROR: dict[str, str] = {}
_CUDA_SKIP = ""
log = logging.getLogger("sis.providers")

# A bad CUDA/DirectML DLL can abort the process instead of raising.
# The probe runs in a child. If that child dies, this process still starts on CPU.
_PROBE_CODE = """
import sys
import onnxruntime as ort
path, provider = sys.argv[1], sys.argv[2]
preload = getattr(ort, "preload_dlls", None)
if preload is not None and provider == "CUDAExecutionProvider":
    try:
        preload(cuda=True, cudnn=True, msvc=True, directory="")
    except Exception:
        pass
options = ort.SessionOptions()
options.intra_op_num_threads = 1
options.inter_op_num_threads = 1
session = ort.InferenceSession(path, options, providers=[provider, "CPUExecutionProvider"])
if session.get_providers()[0] != provider:
    sys.exit(2)
meta = session.get_inputs()[0]
shape = []
for dim in meta.shape:
    if isinstance(dim, int) and dim > 0:
        shape.append(int(dim))
    elif dim in ("height", "width"):
        shape.append(224)
    elif dim in ("num_channels", "channels"):
        shape.append(3)
    else:
        shape.append(1)
import numpy as np
session.run(None, {meta.name: np.zeros(shape, dtype=np.float32)})
sys.exit(0)
"""


def reset_provider_cache() -> None:
    _PROBE.clear()
    _PROBE_ERROR.clear()


def cuda_skip_reason() -> str:
    """Why this process is not using CUDA. Empty when CUDA was selected."""
    return _CUDA_SKIP


def probe_provider(name: str, model: Path, timeout: float = 45.0) -> bool:
    """True only if a child process can run one inference on this provider."""
    if os.environ.get("SIS_ORT_CPU") == "1":
        return False
    if name in _PROBE:
        return _PROBE[name]
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _PROBE_CODE, str(model), name],
            timeout=timeout,
            capture_output=True,
            check=False,
            **no_window(),
        )
        ok = proc.returncode == 0
        detail = ((proc.stderr or b"") + b"\n" + (proc.stdout or b"")).decode("utf-8", "replace").strip()
        _PROBE_ERROR[name] = "" if ok else detail[-800:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("provider %s probe failed: %s", name, exc)
        _PROBE_ERROR[name] = str(exc)
        ok = False
    if not ok:
        log.warning(
            "provider %s probe failed: %s",
            name,
            _PROBE_ERROR.get(name) or "no output",
        )
    _PROBE[name] = ok
    return ok


def preload_cuda_dlls() -> None:
    """Load pip-installed CUDA/cuDNN DLLs. No-op on the CPU package."""
    global _PRELOADED
    if _PRELOADED or ort is None:
        return
    _PRELOADED = True
    preload = getattr(ort, "preload_dlls", None)
    if preload is None:
        return
    try:
        preload(cuda=True, cudnn=True, msvc=True, directory="")
    except Exception:
        return


def _dummy(input_meta) -> np.ndarray:
    shape = []
    for dim in input_meta.shape:
        if isinstance(dim, int) and dim > 0:
            shape.append(int(dim))
        elif dim in ("height", "width"):
            shape.append(224)
        elif dim in ("num_channels", "channels"):
            shape.append(3)
        else:
            shape.append(1)
    if not shape:
        shape = [1]
    return np.zeros(shape, dtype=np.float32)


def _pretty(provider: str) -> str:
    if provider == "CUDAExecutionProvider":
        return "CUDA"
    if provider == "DmlExecutionProvider":
        return "DirectML"
    if provider == "OpenVINOExecutionProvider":
        return "OpenVINO"
    if provider == "CPUExecutionProvider":
        return "CPU"
    return provider or "CPU"


def _note_cuda_skip(reason: str) -> None:
    global _CUDA_SKIP
    _CUDA_SKIP = reason
    log.warning("CUDA skipped: %s", reason)


def _attempts(model: Path) -> list[tuple[list, str]]:
    if ort is None:
        return []
    available = set(ort.get_available_providers())
    plan: list[tuple[list, str]] = []
    block = cuda_block_reason()
    cuda_ok = False
    if "CUDAExecutionProvider" not in available:
        _note_cuda_skip(block or "CUDA provider is not installed")
    elif block:
        _note_cuda_skip(block)
    elif not probe_provider("CUDAExecutionProvider", model):
        detail = _PROBE_ERROR.get("CUDAExecutionProvider") or "no output"
        _note_cuda_skip("CUDA probe failed: " + detail)
    else:
        cuda_ok = True
    dml_ok = "DmlExecutionProvider" in available and probe_provider("DmlExecutionProvider", model)
    ov_ok = "OpenVINOExecutionProvider" in available and probe_provider("OpenVINOExecutionProvider", model)
    if cuda_ok:
        cuda = {
            "device_id": 0,
            "arena_extend_strategy": "kSameAsRequested",
            "gpu_mem_limit": VRAM_LIMIT_BYTES,
            "cudnn_conv_algo_search": "HEURISTIC",
        }
        plan.append(([("CUDAExecutionProvider", cuda), "CPUExecutionProvider"], "CUDA"))
        plan.append((["CUDAExecutionProvider", "CPUExecutionProvider"], "CUDA"))
    if dml_ok:
        plan.append((["DmlExecutionProvider", "CPUExecutionProvider"], "DirectML"))
    if ov_ok:
        plan.append(
            (
                [("OpenVINOExecutionProvider", {"device_type": "GPU"}), "CPUExecutionProvider"],
                "OpenVINO",
            )
        )
    plan.append((["CPUExecutionProvider"], "CPU"))
    return plan


def open_session(path: Path, threads: int = 2):
    """Return (session, provider label, note). Falls back until one session runs."""
    if ort is None:
        raise RuntimeError("onnxruntime is not installed")
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, int(threads))
    options.inter_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    errors: list[str] = []
    attempts = _attempts(Path(path))
    if any(label == "CUDA" for _providers, label in attempts):
        preload_cuda_dlls()
    for providers, label in attempts:
        try:
            session = ort.InferenceSession(str(path), options, providers=providers)
            meta = session.get_inputs()[0]
            session.run(None, {meta.name: _dummy(meta)})
            first = session.get_providers()[0]
            used = _pretty(first)
            note = ""
            if label == "CUDA" and first != "CUDAExecutionProvider":
                used = "CPU"
                note = "CPU fallback (the session did not stay on CUDAExecutionProvider)"
            elif label != "CPU" and used == "CPU":
                note = f"CPU fallback ({label} was requested but the session is on CPU)"
            return session, used, note
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    detail = "; ".join(errors) if errors else "no providers"
    raise RuntimeError(f"Could not open {path.name} ({detail})")
