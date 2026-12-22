"""
analysis/vision/config.py — Configuration dataclass and privacy helpers for
ScannUs's local-first visual intelligence subsystem.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any

from core import config as _core_config

_DEFAULT_THREADS = max(1, (os.cpu_count() or 2) // 2)


def ensure_private_dir(path: str) -> str:
    """Create *path* (if missing) and restrict its permissions to ``0o700``."""
    os.makedirs(path, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def chmod_private_file(path: str) -> None:
    """Restrict *path* to owner read/write (``0o600``), ignoring OS refusals."""
    try:
        if os.path.exists(path):
            os.chmod(path, 0o600)
    except OSError:
        pass


@dataclass
class VisionConfig:
    """Runtime paths, cascade thresholds, model profiles, and CPU caps."""

    db_path: str = field(
        default_factory=lambda: os.path.join(_core_config.DIR_VISION, "vision.db")
    )
    store_dir: str = field(default_factory=lambda: _core_config.DIR_MEDIA_STORE)
    crops_dir: str = field(default_factory=lambda: _core_config.DIR_VISION_CROPS)
    models_dir: str = field(default_factory=lambda: _core_config.DIR_MODELS)
    reports_dir: str = field(default_factory=lambda: _core_config.DIR_REPORTS)

    # Tier 1 & 2 limits
    max_image_bytes: int = 32 * 1024 * 1024
    max_image_pixels: int = 40_000_000
    pdq_quality_min: int = 50
    pdq_threshold: int = 28
    highres_area_ratio: float = 1.5

    # Tier 3A Face biometrics & clustering (calibrated for ArcFace WebFace600K)
    enable_faces: bool = True
    face_profile: str = "fast"  # "fast" (w600k_mbf) | "high_precision" (w600k_r50)
    det_size: tuple[int, int] = (640, 640)
    det_score_min: float = 0.55
    nms_iou: float = 0.40
    face_high_sim: float = 0.50
    face_medium_sim: float = 0.38
    cluster_centroid_sim: float = 0.45

    # Tier 3B CLIP semantic embeddings
    enable_clip: bool = True
    clip_vision_model: str = "Qdrant/clip-ViT-B-32-vision"
    clip_text_model: str = "Qdrant/clip-ViT-B-32-text"

    # Video keyframe sampling
    max_keyframes: int = 25
    scene_threshold: float = 0.35
    fallback_interval_s: int = 5
    keyframe_max_height: int = 720

    # Hardware throttling & worker isolation
    batch_size: int = 16
    intra_op_threads: int = _DEFAULT_THREADS
    inter_op_threads: int = 1
    nice_increment: int = 10
    use_subprocesses: bool = True

    def ensure_dirs(self) -> None:
        """Ensure every directory referenced by this config exists with ``0o700``."""
        for d in (
            os.path.dirname(self.db_path) or ".",
            self.store_dir,
            self.crops_dir,
            self.models_dir,
            self.reports_dir,
        ):
            ensure_private_dir(d)

    def to_dict(self) -> dict[str, Any]:
        """Serialise into a plain dict safe to pass across ``spawn`` processes."""
        data = asdict(self)
        data["det_size"] = list(self.det_size)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VisionConfig":
        """Reconstruct a :class:`VisionConfig` from :meth:`to_dict`."""
        copied = dict(data)
        if "det_size" in copied and copied["det_size"] is not None:
            ds = copied["det_size"]
            copied["det_size"] = (int(ds[0]), int(ds[1]))
        return cls(**copied)
