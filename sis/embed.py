"""Product embeddings.

Two cheap descriptors are fused into one vector:

* a lighting-normalized color layout plus a coarse HOG, which is strong on
  printed packaging under a fixed camera
* the 1024-d penultimate layer of MobileNetV3-Small (ONNX Runtime, CPU)

No weights are updated at training time. A new product is a handful of these
vectors. With two or more products the matcher mean-centers the catalog so the
shared "this is a package" component drops out.
"""

from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np

from sis.providers import open_session

try:
    import onnxruntime as ort
except ImportError:  # pragma: no cover - exercised only when the extra is missing
    ort = None


IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def l2(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vector))
    if norm < 1e-8:
        return np.zeros_like(vector)
    return vector / norm


def as_bgr(frame: np.ndarray) -> np.ndarray:
    if frame.ndim == 2:
        return cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    if frame.shape[2] == 4:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    return frame


def classic_embed(bgr: np.ndarray) -> np.ndarray:
    """Spatial color + coarse gradient histogram. Typically 1–3 ms."""
    image = cv2.resize(as_bgr(bgr), (96, 96), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    # Keep spatial lightness contrast, drop the global level.
    lightness = lab[:, :, 0]
    lab = lab.copy()
    lab[:, :, 0] = np.clip(lightness - float(lightness.mean()) + 128.0, 0, 255)

    cell = 24
    view = lab.reshape(4, cell, 4, cell, 3)
    means = view.mean(axis=(1, 3)).reshape(-1)

    hists: list[np.ndarray] = []
    for gy in range(4):
        for gx in range(4):
            patch = lab[gy * cell : (gy + 1) * cell, gx * cell : (gx + 1) * cell]
            for channel, bins in ((0, 4), (1, 6), (2, 6)):
                hist, _ = np.histogram(patch[:, :, channel], bins=bins, range=(0, 256))
                hists.append(hist.astype(np.float32))

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    grad_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude, angle = cv2.cartToPolar(grad_x, grad_y, angleInDegrees=True)
    angle = angle % 180.0
    hog: list[np.ndarray] = []
    for gy in range(4):
        for gx in range(4):
            mag = magnitude[gy * cell : (gy + 1) * cell, gx * cell : (gx + 1) * cell]
            ang = angle[gy * cell : (gy + 1) * cell, gx * cell : (gx + 1) * cell]
            hist, _ = np.histogram(ang, bins=8, range=(0.0, 180.0), weights=mag)
            hog.append(hist.astype(np.float32))

    fused = np.concatenate(
        [
            l2(means) * np.sqrt(0.55),
            l2(np.concatenate(hists)) * np.sqrt(0.25),
            l2(np.concatenate(hog)) * np.sqrt(0.20),
        ]
    )
    return l2(fused)


class Embedder:
    def __init__(
        self,
        model_path: Path | None,
        classic_weight: float = 0.65,
        threads: int = 2,
        accurate_path: Path | None = None,
        dinov3_path: Path | None = None,
    ) -> None:
        self.classic_weight = float(classic_weight)
        self.threads = max(1, int(threads))
        self.fast_session = None
        self.fast_input = "x"
        self.input_size = 224
        self.fast_provider = "CPU"
        self.fast_note = ""
        self.accurate_session = None
        self.accurate_input = "pixel_values"
        self.accurate_provider = "CPU"
        self.accurate_note = ""
        self.profile = "auto"
        self.engine = "fast"
        self.backend_id = "mobilenet"
        self.note = ""
        self.text_session = None
        self.text_input = ""
        self._vocab: list[str] | None = None
        if model_path and Path(model_path).is_file() and ort is not None and self.classic_weight < 0.999:
            try:
                session, provider, note = open_session(Path(model_path), self.threads)
            except Exception as exc:
                session, provider, note = None, "CPU", str(exc)
            if session is not None:
                self.fast_session = session
                self.fast_input = session.get_inputs()[0].name
                shape = session.get_inputs()[0].shape
                if len(shape) == 4 and isinstance(shape[2], int) and shape[2] > 0:
                    self.input_size = int(shape[2])
                self.fast_provider = provider
                self.fast_note = note
        strong_path = None
        strong_name = "DINOv2-small"
        strong_id = "dinov2-small"
        if dinov3_path and Path(dinov3_path).is_file():
            strong_path = Path(dinov3_path)
            strong_name = "DINOv3 ViT-S/16"
            strong_id = "dinov3-vits16"
        elif accurate_path and Path(accurate_path).is_file():
            strong_path = Path(accurate_path)
        self.strong_id = strong_id
        self.strong_name = strong_name
        if strong_path is not None and ort is not None:
            try:
                session, provider, note = open_session(strong_path, self.threads)
                self.accurate_session = session
                self.accurate_input = session.get_inputs()[0].name
                self.accurate_provider = provider
                self.accurate_note = note
            except Exception as exc:
                self.accurate_note = str(exc)
        self.use_profile("auto")

    def use_profile(self, profile: str) -> None:
        """auto and fast stay on MobileNet. Accurate uses DINOv2 when the file is here.

        On the measured set DINOv2 was not more accurate than MobileNet, and it
        costs about 50 ms on CPU instead of 5 ms. It is there for the Quadro
        when someone asks for it. auto does not switch by itself.
        """
        choice = profile if profile in ("auto", "fast", "accurate") else "fast"
        self.profile = choice
        # auto uses DINOv2 when that file loaded. The small network is the fallback
        # only when the strong file is missing. Color/HOG alone is never a recognizer.
        use_dino = self.accurate_session is not None and choice in ("auto", "accurate")
        if use_dino:
            self.engine = "accurate"
            self.backend_id = self.strong_id
            self.model_name = self.strong_name
            self.backend = self.accurate_provider
            self.note = self.accurate_note
            self.neural_ready = True
        elif self.fast_session is not None and choice != "accurate":
            self.engine = "fast"
            self.backend_id = "mobilenet"
            self.model_name = "MobileNetV3-Small + color"
            self.backend = self.fast_provider
            self.note = self.fast_note or "DINOv2 is not loaded. Using the smaller network, and only accepting a name when the photo lines up."
            self.neural_ready = True
        else:
            self.engine = "fast"
            self.backend_id = "classic"
            self.model_name = "color + HOG"
            self.backend = "CPU"
            self.note = self.accurate_note or self.fast_note or "Recognition model not loaded"
            self.neural_ready = False
        probe = self.embed(np.full((64, 64, 3), 120, np.uint8))
        self.dim = int(probe.shape[0])
        self.runtime_label = _runtime_label(self.backend, self.note)
        self.signature = f"{self.backend_id}:{self.model_name}:open6"

    @property
    def provider(self) -> str:
        return self.backend

    @property
    def session(self):
        """Older call sites. The fast graph."""
        return self.fast_session

    def _cnn(self, bgr: np.ndarray) -> np.ndarray:
        assert self.fast_session is not None
        image = cv2.resize(as_bgr(bgr), (self.input_size, self.input_size), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        rgb = (rgb - IMAGENET_MEAN) / IMAGENET_STD
        tensor = np.transpose(rgb, (2, 0, 1))[None].astype(np.float32)
        output = self.fast_session.run(None, {self.fast_input: tensor})[0]
        return l2(output)

    def _dino(self, bgr: np.ndarray) -> np.ndarray:
        assert self.accurate_session is not None
        image = cv2.resize(as_bgr(bgr), (224, 224), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        rgb = (rgb - IMAGENET_MEAN) / IMAGENET_STD
        tensor = np.transpose(rgb, (2, 0, 1))[None].astype(np.float32)
        hidden = np.asarray(self.accurate_session.run(None, {self.accurate_input: tensor})[0])
        if hidden.ndim >= 3:
            return l2(hidden[0, 0])
        return l2(hidden)

    def embed(self, bgr: np.ndarray) -> np.ndarray:
        if self.engine == "accurate" and self.accurate_session is not None:
            return self._dino(bgr)
        classic = classic_embed(bgr)
        if self.fast_session is None:
            return classic
        weight = min(max(self.classic_weight, 0.0), 1.0)
        neural = self._cnn(bgr)
        return l2(np.concatenate([classic * np.sqrt(weight), neural * np.sqrt(1.0 - weight)]))

    @property
    def text_ready(self) -> bool:
        return self.text_session is not None and bool(self._vocab)

    def activate(self, spec, path: Path) -> None:
        """Load a drop-in ONNX file. The caller has already checked it exists."""
        if ort is None:
            raise ValueError("onnxruntime is not installed.")
        session, provider, note = open_session(Path(path), self.threads)
        if session is None:
            raise ValueError(note or f"{spec.title} did not load.")
        self.accurate_session = session
        self.accurate_input = session.get_inputs()[0].name
        self.accurate_provider = provider
        self.accurate_note = note
        self.engine = "accurate"
        self.backend_id = spec.id
        self.model_name = spec.title
        self.backend = provider
        self.note = note or spec.summary
        self.neural_ready = True
        self.profile = "accurate"
        self._load_text_tower(Path(path).parent, spec.id)
        probe = self.embed(np.full((64, 64, 3), 120, np.uint8))
        self.dim = int(probe.shape[0])
        self.runtime_label = _runtime_label(self.backend, self.note)
        self.signature = f"{self.backend_id}:{self.model_name}:open6"

    def _load_text_tower(self, folder: Path, backend_id: str) -> None:
        self.text_session = None
        self._vocab = None
        weights = folder / f"{backend_id}-text.onnx"
        vocab_path = folder / f"{backend_id}-vocab.json"
        if not weights.is_file() or not vocab_path.is_file() or ort is None:
            return
        try:
            import json

            vocab = json.loads(vocab_path.read_text(encoding="utf-8"))
            if not isinstance(vocab, list) or not vocab:
                return
            session, _provider, _note = open_session(weights, self.threads)
        except Exception:
            return
        if session is None:
            return
        self.text_session = session
        self.text_input = session.get_inputs()[0].name
        self._vocab = [str(token) for token in vocab]

    def embed_text(self, text: str) -> np.ndarray | None:
        """CLIP/SigLIP-style prior. None when that tower is not installed."""
        if not self.text_ready or self._vocab is None or self.text_session is None:
            return None
        ids = _token_ids(text, self._vocab)
        tensor = np.asarray([ids], dtype=np.int64)
        output = self.text_session.run(None, {self.text_input: tensor})[0]
        vector = np.asarray(output, dtype=np.float32).reshape(-1)
        if vector.shape[0] != self.dim:
            return None
        return l2(vector)

    def embed_timed(self, bgr: np.ndarray) -> tuple[np.ndarray, float]:
        started = time.perf_counter()
        vector = self.embed(bgr)
        return vector, (time.perf_counter() - started) * 1000.0


def _runtime_label(provider: str, note: str) -> str:
    if provider == "CUDA":
        return "GPU"
    if note and "fallback" in note.lower():
        return note if note.lower().startswith("cpu fallback") else f"CPU fallback ({note})"
    try:
        from sis.providers import cuda_skip_reason

        reason = cuda_skip_reason()
    except Exception:
        reason = ""
    if reason == "NVIDIA GPU not detected":
        return "CPU - NVIDIA GPU not detected"
    if reason == "no nvidia-smi":
        return "CPU - no nvidia-smi"
    if reason.startswith("driver too old"):
        return "CPU - driver too old"
    if reason.startswith("CUDA probe failed"):
        first = reason.split("CUDA probe failed:", 1)[-1].strip().splitlines()
        detail = first[0][:120] if first else "probe failed"
        return "CPU - CUDA probe failed: " + detail
    if reason.startswith("nvidia-smi failed"):
        return "CPU - " + reason
    if provider == "CPU":
        return "CPU"
    return provider or "CPU"


def _token_ids(text: str, vocab: list[str], length: int = 77) -> list[int]:
    """Exact token lookup. Padding is index 0. Unknown words stay 0.

    This matches a text tower that was exported for this vocab. It is not a
    silent substitute for a tokenizer the file did not ship.
    """
    index = {token: pos for pos, token in enumerate(vocab)}
    ids = [index.get(piece, 0) for piece in text.lower().split()]
    ids = ids[:length]
    if len(ids) < length:
        ids.extend([0] * (length - len(ids)))
    return ids
