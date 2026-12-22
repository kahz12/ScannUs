"""
analysis/vision/hashing.py — Tier 1 streaming SHA-256, content-addressed media
store, safe EXIF-transposed RGB decoding, and Tier 2 256-bit PDQ hashing.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import shutil
from typing import Any

from analysis.vision.config import chmod_private_file, ensure_private_dir
from core.logging_setup import get_logger

_log = get_logger(__name__)

_STREAM_CHUNK = 64 * 1024
_DEFAULT_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_MAX_PIXELS = 40_000_000

_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")


def _safe_ext(ext: str, fallback: str = ".bin") -> str:
    cleaned = (ext or "").strip().lower()
    if cleaned and not cleaned.startswith("."):
        cleaned = f".{cleaned}"
    return cleaned if _EXT_RE.fullmatch(cleaned) else fallback


def sha256_file(path: str, chunk_size: int = _STREAM_CHUNK) -> str:
    """Compute SHA-256 hex digest of *path* streaming in 64 KiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def persist_to_content_store(
    src_path: str,
    store_dir: str,
    *,
    ext: str = "",
    sha256_hex: str | None = None,
) -> tuple[str, str, int]:
    """
    Copy *src_path* into ``<store_dir>/<sha256[:2]>/<sha256><ext>`` with
    ``0o700``/``0o600`` permissions. Idempotent when the target already exists.

    Returns ``(sha256_hex, store_path, file_size)``.
    """
    digest = (sha256_hex or sha256_file(src_path)).lower()
    src_ext = ext or os.path.splitext(src_path)[1]
    safe_ext = _safe_ext(src_ext)
    bucket = ensure_private_dir(os.path.join(store_dir, digest[:2]))
    target = os.path.join(bucket, f"{digest}{safe_ext}")
    file_size = os.path.getsize(src_path)

    if not os.path.exists(target):
        tmp_path = f"{target}.{os.getpid()}.tmp"
        try:
            shutil.copyfile(src_path, tmp_path)
            chmod_private_file(tmp_path)
            os.replace(tmp_path, target)
            chmod_private_file(target)
        except BaseException:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            raise
    else:
        chmod_private_file(target)
    return digest, target, file_size


def persist_bytes_to_content_store(
    data: bytes,
    store_dir: str,
    *,
    ext: str = ".bin",
) -> tuple[str, str, int]:
    """Write raw *data* into the content-addressed store under its SHA-256."""
    digest = hashlib.sha256(data).hexdigest()
    safe_ext = _safe_ext(ext)
    bucket = ensure_private_dir(os.path.join(store_dir, digest[:2]))
    target = os.path.join(bucket, f"{digest}{safe_ext}")
    if not os.path.exists(target):
        tmp_path = f"{target}.{os.getpid()}.tmp"
        try:
            with open(tmp_path, "wb") as fh:
                fh.write(data)
            chmod_private_file(tmp_path)
            os.replace(tmp_path, target)
            chmod_private_file(target)
        except BaseException:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            raise
    else:
        chmod_private_file(target)
    return digest, target, len(data)


def guess_mime_type(path: str) -> str:
    """Best-effort MIME type guess from filename extension."""
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def decode_canonical_rgb(
    path: str,
    *,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
    draft_size: tuple[int, int] | None = None,
) -> tuple[Any, int, int]:
    """
    Safely decode *path* into a canonical EXIF-transposed RGB ``uint8`` NumPy
    array while defending against decompression bombs.

    Returns ``(rgb_array, orig_width, orig_height)`` where ``orig_width`` and
    ``orig_height`` reflect the EXIF-oriented dimensions of the full image.
    """
    import numpy as np
    from PIL import Image, ImageOps

    size = os.path.getsize(path)
    if size > max_bytes:
        raise ValueError(f"Image exceeds max_image_bytes ({size} > {max_bytes}): {path}")

    prev_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        try:
            img_ctx = Image.open(path)
        except Image.DecompressionBombError as exc:
            raise ValueError(
                f"Image exceeds max_image_pixels ({max_pixels}): {exc}"
            ) from exc
        with img_ctx as img:
            raw_w, raw_h = img.size
            if raw_w <= 0 or raw_h <= 0 or raw_w * raw_h > max_pixels:
                raise ValueError(
                    f"Image dimensions ({raw_w}x{raw_h}) exceed max_image_pixels ({max_pixels})"
                )
            # EXIF orientations 5..8 rotate by 90/270 degrees, swapping width & height.
            orientation = 1
            try:
                exif = img.getexif()
                orientation = int(exif.get(274, 1)) if exif else 1
            except Exception:
                orientation = 1
            orig_w, orig_h = (raw_h, raw_w) if orientation in (5, 6, 7, 8) else (raw_w, raw_h)

            if draft_size is not None:
                # Uses libjpeg DCT subsampling on JPEGs (no-op on WebP/PNG).
                img.draft("RGB", draft_size)
            img = ImageOps.exif_transpose(img)
            if img.mode == "P" and "transparency" in img.info:
                img = img.convert("RGBA")
            if img.mode != "RGB":
                img = img.convert("RGB")
            if draft_size is not None and (img.width > draft_size[0] or img.height > draft_size[1]):
                img.thumbnail(draft_size, Image.Resampling.BILINEAR)

            arr = np.asarray(img, dtype=np.uint8)
            return arr, orig_w, orig_h
    finally:
        Image.MAX_IMAGE_PIXELS = prev_limit


def normalize_pdq_hex(raw_hash: Any) -> str:
    """
    Convert any ``pdqhash.compute`` hash output (256-bit uint8/bool sequence,
    256-char bit string, or 64-char hex string) into a lowercase 64-char hex
    string representing the 256-bit PDQ hash.
    """
    if isinstance(raw_hash, str):
        cleaned = raw_hash.strip().lower()
        if len(cleaned) == 64:
            int(cleaned, 16)
            return cleaned
        if len(cleaned) == 256 and set(cleaned) <= {"0", "1"}:
            return f"{int(cleaned, 2):064x}"
        raise ValueError(f"Unsupported PDQ string format (len={len(cleaned)})")

    bits = list(raw_hash)
    if len(bits) != 256:
        raise ValueError(f"Expected 256 PDQ bits, got {len(bits)}")
    val = 0
    for bit in bits:
        val = (val << 1) | (1 if int(bit) else 0)
    return f"{val:064x}"


def compute_pdq(
    path: str,
    *,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
) -> dict[str, Any]:
    """
    Decode *path* via subsampled canonical RGB (``<= 512x512``) and compute its
    256-bit PDQ hash and quality score ``Q`` (``0..100``).

    When ``pdqhash`` is not installed, returns ``pdq_hex=None, pdq_quality=0``
    alongside the true EXIF-oriented ``width`` and ``height``.
    """
    rgb, orig_w, orig_h = decode_canonical_rgb(
        path,
        max_bytes=max_bytes,
        max_pixels=max_pixels,
        draft_size=(512, 512),
    )
    try:
        import pdqhash  # type: ignore
    except ImportError:
        return {
            "pdq_hex":     None,
            "pdq_quality": 0,
            "width":       orig_w,
            "height":      orig_h,
        }

    raw_hash, quality = pdqhash.compute(rgb)
    return {
        "pdq_hex":     normalize_pdq_hex(raw_hash),
        "pdq_quality": int(round(float(quality))),
        "width":       orig_w,
        "height":      orig_h,
    }


# Verified exact index order emitted by pdqhash.compute_dihedral(rgb):
#   0: orig, 1: rot90 (CCW), 2: rot180, 3: rot270 (CW),
#   4: flip_v (flipud), 5: flip_h (fliplr mirror), 6: transpose, 7: antitranspose
DIHEDRAL_LABELS: tuple[str, ...] = (
    "orig",
    "rot90",
    "rot180",
    "rot270",
    "flip_v",
    "flip_h",
    "transpose",
    "antitranspose",
)


def compute_pdq_dihedral(
    path: str,
    *,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    max_pixels: int = _DEFAULT_MAX_PIXELS,
) -> dict[str, Any]:
    """
    Compute all 8 dihedral (D4) 256-bit PDQ hashes (original, 90/180/270 deg
    rotations, and horizontal/vertical mirror flips) in a single C++ DCT pass.

    Returns ``{pdq_hex, dihedral_hexes: list[tuple[str, str]], pdq_quality,
    width, height}``.
    """
    rgb, orig_w, orig_h = decode_canonical_rgb(
        path,
        max_bytes=max_bytes,
        max_pixels=max_pixels,
        draft_size=(512, 512),
    )
    try:
        import pdqhash  # type: ignore
    except ImportError:
        return {
            "pdq_hex":        None,
            "dihedral_hexes": [],
            "pdq_quality":    0,
            "width":          orig_w,
            "height":         orig_h,
        }

    if hasattr(pdqhash, "compute_dihedral"):
        import numpy as np

        raw_hashes, quality = pdqhash.compute_dihedral(rgb)
        labeled = [
            (DIHEDRAL_LABELS[i] if i < len(DIHEDRAL_LABELS) else f"d{i}", normalize_pdq_hex(h))
            for i, h in enumerate(raw_hashes)
        ]
        # Compute flip_h directly from fliplr(rgb) because the C++ dihedral shortcut
        # applies its Jarosz box filter prior to mirroring the 64x64 DCT buffer,
        # introducing a 1-pixel asymmetry on even widths (reducing mirror drift ~10x).
        if len(labeled) > 5:
            fh_raw, _ = pdqhash.compute(np.ascontiguousarray(np.fliplr(rgb)))
            labeled[5] = ("flip_h", normalize_pdq_hex(fh_raw))
        return {
            "pdq_hex":        labeled[0][1] if labeled else None,
            "dihedral_hexes": labeled,
            "pdq_quality":    int(round(float(quality))),
            "width":          orig_w,
            "height":         orig_h,
        }

    raw_hash, quality = pdqhash.compute(rgb)
    h_hex = normalize_pdq_hex(raw_hash)
    return {
        "pdq_hex":        h_hex,
        "dihedral_hexes": [("orig", h_hex)],
        "pdq_quality":    int(round(float(quality))),
        "width":          orig_w,
        "height":         orig_h,
    }


def min_dihedral_distance(
    pdq_hex: str,
    dihedral_hexes: list[tuple[str, str]],
) -> tuple[int, str]:
    """
    Return ``(min_hamming_distance, transform_label)`` comparing *pdq_hex*
    against a reference image's 8 dihedral hashes.
    """
    from analysis.vision.mih import hamming_distance_hex

    best_dist = 256
    best_label = "orig"
    for label, ref_hex in dihedral_hexes:
        dist = hamming_distance_hex(pdq_hex, ref_hex)
        if dist < best_dist:
            best_dist = dist
            best_label = label
    return best_dist, best_label
