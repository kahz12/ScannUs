"""
analysis/vision/models.py — Pinned ONNX model registry with SHA-256 verification.

Downloads InsightFace ONNX model packs (``buffalo_sc`` default, optional
``buffalo_l`` for high-precision ArcFace ResNet-50) straight into
``outputs/cache/models/`` without ever installing the ``insightface`` PyPI
package (which forces non-headless ``opencv-python``, ``scipy`` and
``scikit-image``). Every downloaded archive is verified against its pinned
SHA-256 digest before extracting only whitelisted ``.onnx`` members.
"""

from __future__ import annotations

import gc
import hashlib
import os
import tempfile
import zipfile
from dataclasses import dataclass

import requests

from analysis.vision.config import VisionConfig, chmod_private_file, ensure_private_dir
from core.logging_setup import get_logger
from core.net_safety import safe_requests_get

_log = get_logger(__name__)

_DOWNLOAD_TIMEOUT = 120
_CHUNK_SIZE = 64 * 1024
_MAX_ARCHIVE_BYTES = 400 * 1024 * 1024  # 400 MiB safety ceiling


@dataclass(frozen=True)
class ModelPackSpec:
    """Immutable download and integrity descriptor for an ONNX zip pack."""
    name: str
    url: str
    sha256: str
    members: tuple[str, ...]


# Official InsightFace v0.7 ONNX releases with pinned archive SHA-256 digests.
MODEL_PACKS: dict[str, ModelPackSpec] = {
    "buffalo_sc": ModelPackSpec(
        name="buffalo_sc",
        url="https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_sc.zip",
        sha256="57d31b56b6ffa911c8a73cfc1707c73cab76efe7f13b675a05223bf42de47c72",
        members=("det_500m.onnx", "w600k_mbf.onnx"),
    ),
    "buffalo_l": ModelPackSpec(
        name="buffalo_l",
        url="https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
        sha256="80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f",
        members=("w600k_r50.onnx",),
    ),
}

FACE_PROFILES: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    # profile -> ((det_pack, det_filename), (rec_pack, rec_filename))
    "fast":           (("buffalo_sc", "det_500m.onnx"), ("buffalo_sc", "w600k_mbf.onnx")),
    "high_precision": (("buffalo_sc", "det_500m.onnx"), ("buffalo_l",  "w600k_r50.onnx")),
}


class ModelIntegrityError(RuntimeError):
    """Raised when a downloaded model archive fails SHA-256 verification."""


def compute_sha256(path: str, chunk_size: int = _CHUNK_SIZE) -> str:
    """Compute lowercase SHA-256 hex digest of *path* by streaming chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path: str, expected_sha256: str) -> bool:
    """Return True iff *path* exists and matches *expected_sha256*."""
    if not os.path.isfile(path):
        return False
    return compute_sha256(path).lower() == expected_sha256.strip().lower()


def _extract_whitelisted_onnx(zip_path: str, dest_dir: str, members: tuple[str, ...]) -> list[str]:
    """Safely extract only whitelisted ``.onnx`` basenames from *zip_path*."""
    wanted = set(members)
    extracted: list[str] = []
    ensure_private_dir(dest_dir)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            base = os.path.basename(info.filename)
            if base not in wanted or not base.endswith(".onnx"):
                continue
            target = os.path.join(dest_dir, base)
            tmp_target = f"{target}.tmp"
            with zf.open(info, "r") as src, open(tmp_target, "wb") as dst:
                while True:
                    chunk = src.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    dst.write(chunk)
            chmod_private_file(tmp_target)
            os.replace(tmp_target, target)
            chmod_private_file(target)
            extracted.append(target)
            wanted.discard(base)
    if wanted:
        missing = ", ".join(sorted(wanted))
        raise ModelIntegrityError(f"Model archive missing expected ONNX file(s): {missing}")
    return extracted


def download_and_verify_pack(spec: ModelPackSpec, models_dir: str) -> list[str]:
    """
    Download *spec* to a temporary file, verify its pinned SHA-256 digest,
    and extract its whitelisted ``.onnx`` members into ``<models_dir>/<name>/``.
    """
    pack_dir = ensure_private_dir(os.path.join(models_dir, spec.name))
    expected_paths = [os.path.join(pack_dir, m) for m in spec.members]
    if all(os.path.isfile(p) and os.path.getsize(p) > 0 for p in expected_paths):
        return expected_paths

    _log.info("Downloading ONNX model pack '%s' from %s", spec.name, spec.url)
    fd, tmp_zip = tempfile.mkstemp(prefix=f"scannus_{spec.name}_", suffix=".zip", dir=pack_dir)
    os.close(fd)
    chmod_private_file(tmp_zip)

    resp = None
    try:
        resp = safe_requests_get(
            requests.get, spec.url, stream=True, timeout=_DOWNLOAD_TIMEOUT,
            headers={"User-Agent": "ScannUs/0.2 (VisionModelLoader)"},
        )
        resp.raise_for_status()
        h = hashlib.sha256()
        written = 0
        with open(tmp_zip, "wb") as out:
            for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                if not chunk:
                    continue
                written += len(chunk)
                if written > _MAX_ARCHIVE_BYTES:
                    raise ModelIntegrityError(
                        f"Archive '{spec.name}' exceeded {_MAX_ARCHIVE_BYTES} bytes limit."
                    )
                out.write(chunk)
                h.update(chunk)

        actual = h.hexdigest().lower()
        if actual != spec.sha256.lower():
            raise ModelIntegrityError(
                f"SHA-256 mismatch for '{spec.name}': expected {spec.sha256}, got {actual}"
            )
        return _extract_whitelisted_onnx(tmp_zip, pack_dir, spec.members)
    finally:
        if resp is not None and hasattr(resp, "close"):
            resp.close()
        try:
            if os.path.exists(tmp_zip):
                os.unlink(tmp_zip)
        except OSError:
            pass


def ensure_face_models(
    models_dir: str,
    profile: str = "fast",
    *,
    download: bool = True,
) -> tuple[str, str]:
    """
    Resolve ``(detector_onnx_path, recognizer_onnx_path)`` for *profile*
    (``"fast"`` or ``"high_precision"``), downloading & verifying on demand
    when *download* is True.
    """
    if profile not in FACE_PROFILES:
        raise ValueError(f"Unknown face_profile '{profile}'. Use: {', '.join(FACE_PROFILES)}")

    (det_pack, det_file), (rec_pack, rec_file) = FACE_PROFILES[profile]
    det_path = os.path.join(models_dir, det_pack, det_file)
    rec_path = os.path.join(models_dir, rec_pack, rec_file)

    needed_packs: list[str] = []
    if not os.path.isfile(det_path):
        needed_packs.append(det_pack)
    if not os.path.isfile(rec_path) and rec_pack not in needed_packs:
        needed_packs.append(rec_pack)

    if needed_packs:
        if not download:
            raise FileNotFoundError(
                f"Missing face ONNX model(s): {', '.join(needed_packs)}. "
                "Run with --vision-pull-models first."
            )
        for pack_name in needed_packs:
            download_and_verify_pack(MODEL_PACKS[pack_name], models_dir)

    return det_path, rec_path


def pull_all_models(
    config: VisionConfig,
    *,
    include_high_precision: bool = False,
    include_clip: bool = True,
) -> dict[str, list[str] | str]:
    """Pre-download and verify face ONNX packs and (optionally) CLIP INT8 models."""
    ensure_private_dir(config.models_dir)
    pulled: dict[str, list[str] | str] = {}
    pulled["buffalo_sc"] = download_and_verify_pack(MODEL_PACKS["buffalo_sc"], config.models_dir)
    if include_high_precision or config.face_profile == "high_precision":
        pulled["buffalo_l"] = download_and_verify_pack(MODEL_PACKS["buffalo_l"], config.models_dir)

    if include_clip:
        try:
            from fastembed import ImageEmbedding, TextEmbedding
        except ImportError:
            pulled["clip"] = "skipped (fastembed not installed)"
        else:
            clip_cache = ensure_private_dir(os.path.join(config.models_dir, "fastembed"))
            # Load and release sequentially so vision + text weights never sit in RAM together.
            vis_model = ImageEmbedding(
                model_name=config.clip_vision_model,
                cache_dir=clip_cache,
                providers=["CPUExecutionProvider"],
            )
            del vis_model
            gc.collect()
            txt_model = TextEmbedding(
                model_name=config.clip_text_model,
                cache_dir=clip_cache,
                providers=["CPUExecutionProvider"],
            )
            del txt_model
            gc.collect()
            try:
                from analysis.vision.workers import trim_native_memory
                trim_native_memory()
            except Exception:
                pass
            pulled["clip"] = [config.clip_vision_model, config.clip_text_model]
    return pulled
