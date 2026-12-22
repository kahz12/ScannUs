"""
analysis/vision — Local-first hybrid visual intelligence pipeline for ScannUs.

Provides tiered visual deduplication (SHA-256 + EXIF forensics + 256-bit PDQ /
MIH256), pure-ONNX multi-face biometrics and anti-chaining clustering, quantized
CLIP ViT-B/32 semantic indexing/search, optional ffmpeg video keyframe sampling,
and self-contained offline HTML forensic reporting.

Optional dependencies live under the ``[vision]`` extra in ``pyproject.toml``;
importing this package never fails when they are absent.
"""

from __future__ import annotations

import importlib.util

from analysis.vision.config import VisionConfig

# Maps module import name -> pip package name for user-facing install hints.
VISION_MODULES: dict[str, str] = {
    "numpy":       "numpy",
    "PIL":         "Pillow",
    "cv2":         "opencv-python-headless",
    "onnxruntime": "onnxruntime",
    "pdqhash":     "pdqhash",
    "fastembed":   "fastembed",
    "sqlite_vec":  "sqlite-vec",
}


def vision_capabilities() -> dict[str, bool]:
    """Return a dict mapping each optional vision module name to its availability."""
    return {
        mod: importlib.util.find_spec(mod) is not None
        for mod in VISION_MODULES
    }


def missing_vision_deps(required: tuple[str, ...] | None = None) -> list[str]:
    """Return pip package names missing for *required* (or all) vision modules."""
    caps = vision_capabilities()
    keys = required if required is not None else tuple(VISION_MODULES)
    return [VISION_MODULES[k] for k in keys if not caps.get(k, False)]


def has_vision_deps(required: tuple[str, ...] | None = None) -> bool:
    """Return True when all *required* (or full) vision dependencies are installed."""
    return len(missing_vision_deps(required)) == 0


__all__ = [
    "VISION_MODULES",
    "VisionConfig",
    "has_vision_deps",
    "missing_vision_deps",
    "vision_capabilities",
]
