"""Recognition backends the station can swap.

The live path keeps using whichever file is already loaded. A stronger
model is used only after it is placed in models/ and chosen in Model lab.
Nothing here downloads a network, and nothing here changes a settled-item
decision by itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BackendSpec:
    id: str
    kind: str  # embed | segment
    title: str
    filename: str
    summary: str
    text: bool = False


SPECS: tuple[BackendSpec, ...] = (
    BackendSpec(
        "dinov3-vits16",
        "embed",
        "DINOv3 ViT-S/16",
        "dinov3-vits16.onnx",
        "Default on the Quadro. About 23 ms and the best 5-shot score in the P1000 benchmark. DINOv3 license, commercial use allowed.",
    ),
    BackendSpec(
        "dinov3-vitb16",
        "embed",
        "DINOv3 ViT-B/16",
        "dinov3-vitb16.onnx",
        "Max accuracy. About 65 ms and 545 MB. Same DINOv3 license. Drop the ONNX in models/ or let the installer fetch it.",
    ),
    BackendSpec(
        "dinov2-small",
        "embed",
        "DINOv2 small",
        "dinov2-small.onnx",
        "Previous default. Apache-2.0. Weaker few-shot score at the same speed.",
    ),
    BackendSpec(
        "dinov2-base",
        "embed",
        "DINOv2 base",
        "dinov2-base.onnx",
        "Stronger image embedding. Drop the ONNX in models/ when a benchmark picks it.",
    ),
    BackendSpec(
        "clip-vit-b32",
        "embed",
        "CLIP ViT-B/32",
        "clip-vit-b32.onnx",
        "Image and text in one space. Also needs clip-vit-b32-text.onnx and clip-vit-b32-vocab.json.",
        text=True,
    ),
    BackendSpec(
        "siglip",
        "embed",
        "SigLIP",
        "siglip.onnx",
        "Text-image prior. Also needs siglip-text.onnx and siglip-vocab.json.",
        text=True,
    ),
    BackendSpec(
        "mobilenet",
        "embed",
        "MobileNetV3-Small",
        "embedder.onnx",
        "Small fallback network. A name is still rejected unless a saved photo lines up.",
    ),
    BackendSpec(
        "u2netp",
        "segment",
        "U2-Netp",
        "u2netp.onnx",
        "Background removal. The live path uses it only when a GPU probe is under 80 ms.",
    ),
    BackendSpec(
        "fastsam",
        "segment",
        "FastSAM",
        "fastsam.onnx",
        "Class-agnostic proposals. Listed for Model lab. Not on the live path until selected by a benchmark.",
    ),
    BackendSpec(
        "mobilesam",
        "segment",
        "MobileSAM",
        "mobilesam.onnx",
        "Class-agnostic mask. Drop the ONNX in models/. Not loaded during packing.",
    ),
)


def get_spec(backend_id: str) -> BackendSpec:
    for spec in SPECS:
        if spec.id == backend_id:
            return spec
    known = ", ".join(spec.id for spec in SPECS)
    raise ValueError(f"Unknown model. Choose one of: {known}.")


def catalog(root: Path) -> list[dict]:
    folder = root / "models"
    rows = []
    for spec in SPECS:
        path = folder / spec.filename
        text_file = folder / f"{spec.id}-text.onnx"
        vocab = folder / f"{spec.id}-vocab.json"
        rows.append(
            {
                "id": spec.id,
                "kind": spec.kind,
                "title": spec.title,
                "file": spec.filename,
                "summary": spec.summary,
                "text": spec.text,
                "present": path.is_file(),
                "text_tower": bool(spec.text and text_file.is_file() and vocab.is_file()),
                "bytes": path.stat().st_size if path.is_file() else 0,
            }
        )
    return rows
