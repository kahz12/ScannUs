"""
analysis/vision/compare.py — Direct 1:1 forensic image & facial comparison
(``--vision-compare IMG_A IMG_B``).

Computes exact SHA-256, 256-bit PDQ Dihedral D4 distance (catching mirrors &
rotations), all-pairs ArcFace cosine similarity with reference flip-augmentation
(catching cropped+mirrored evasions), annotated bounding-box overlays, and a
RAM-safe sequential CLIP visual fallback when both images contain zero faces.
"""

from __future__ import annotations

import base64
import io
import os
import tempfile
from typing import Any
from urllib.parse import urlparse

import numpy as np
import requests
from PIL import Image, ImageDraw

from analysis.vision.clustering import (
    classify_face_similarity,
    cosine_similarity,
    l2_normalize,
)
from analysis.vision.config import VisionConfig, chmod_private_file
from analysis.vision.face_onnx import PureOnnxFaceEngine
from analysis.vision.hashing import (
    compute_pdq_dihedral,
    decode_canonical_rgb,
    min_dihedral_distance,
    sha256_file,
)
from analysis.vision.workers import trim_native_memory
from core.net_safety import read_bounded_bytes, safe_requests_get

_COMPARE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ScannUs/0.2; +OSINT-vision-compare)",
    "Accept": "image/*,*/*;q=0.8",
}

_VERDICT_COLORS: dict[str, tuple[int, int, int]] = {
    "high":   (46, 204, 113),   # green — CONFIRMED_SAME_PERSON
    "medium": (241, 196, 15),   # amber — CANDIDATE_REVIEW
    "low":    (121, 192, 255),  # blue  — unmatched / neutral
}


def _is_url(val: str) -> bool:
    low = (val or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _resolve_local_image(target: str, work_dir: str, tag: str, cfg: VisionConfig) -> str:
    cleaned = (target or "").strip()
    if not cleaned:
        raise ValueError("Comparison image path or URL cannot be empty.")
    if _is_url(cleaned):
        resp = None
        try:
            resp = safe_requests_get(
                requests.get, cleaned, headers=_COMPARE_HEADERS, timeout=20, stream=True
            )
            resp.raise_for_status()
            raw = read_bounded_bytes(resp, cfg.max_image_bytes)
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()
        ext = os.path.splitext(urlparse(cleaned).path)[1].lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
            ext = ".jpg"
        out = os.path.join(work_dir, f"{tag}{ext}")
        with open(out, "wb") as fh:
            fh.write(raw)
        chmod_private_file(out)
        return out
    if not os.path.isfile(cleaned):
        raise FileNotFoundError(f"Comparison image not found: {cleaned}")
    return os.path.abspath(cleaned)


def _rgb_to_data_uri(rgb: np.ndarray, *, max_side: int = 720, quality: int = 86) -> str:
    im = Image.fromarray(rgb, mode="RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def draw_annotated_faces(
    rgb: np.ndarray,
    boxes: list[list[float]],
    labels: list[str],
    bands: list[str] | None = None,
    *,
    max_side: int = 720,
) -> str:
    """
    Draw numbered bounding boxes and colored labels onto a copy of *rgb* via
    Pillow (zero GUI dependencies) and return an inline JPEG data URI.
    """
    im = Image.fromarray(rgb, mode="RGB")
    orig_w, orig_h = im.size
    scale = 1.0
    if max(orig_w, orig_h) > max_side:
        scale = max_side / float(max(orig_w, orig_h))
        im = im.resize(
            (max(1, int(round(orig_w * scale))), max(1, int(round(orig_h * scale)))),
            Image.Resampling.LANCZOS,
        )
    draw = ImageDraw.Draw(im)
    line_w = max(2, int(round(min(im.size) / 140.0)))

    for idx, bbox in enumerate(boxes):
        if len(bbox) < 4:
            continue
        x1, y1, x2, y2 = [float(v) * scale for v in bbox[:4]]
        band = (bands[idx] if bands and idx < len(bands) else "low")
        color = _VERDICT_COLORS.get(band, _VERDICT_COLORS["low"])
        draw.rectangle([x1, y1, x2, y2], outline=color, width=line_w)
        lbl = labels[idx] if idx < len(labels) else f"#{idx + 1}"
        tx = max(2.0, x1)
        ty = max(2.0, y1 - 16.0)
        draw.rectangle([tx, ty, tx + max(24, len(lbl) * 8 + 8), ty + 16], fill=color)
        draw.text((tx + 4, ty + 2), lbl, fill=(13, 17, 23))

    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _flip_augment_embedding(
    engine: Any,
    rgb: np.ndarray,
    face: dict[str, Any],
) -> np.ndarray:
    """
    Combine original ArcFace embedding with horizontally flipped aligned face
    embedding (``l2_normalize(emb + emb_fliplr)``) for cropped+mirrored resilience.
    """
    emb = l2_normalize(face["embedding"])
    aligned = face.get("aligned_rgb")
    if aligned is None:
        return emb
    try:
        # Prefer direct embedder call on mirrored 112x112 crop if engine exposes it
        if hasattr(engine, "embed_aligned_crop"):
            emb_flip = engine.embed_aligned_crop(np.ascontiguousarray(np.fliplr(aligned)))
            return l2_normalize(emb + l2_normalize(emb_flip))
        # Fallback: detect on horizontally mirrored full RGB and pick best-matching bbox
        _h, w = rgb.shape[:2]
        bx1, by1, bx2, by2 = face["bbox"]
        expected_cx = w - (bx1 + bx2) / 2.0
        expected_cy = (by1 + by2) / 2.0
        flipped_faces = engine.extract_faces(np.ascontiguousarray(np.fliplr(rgb)))
        if flipped_faces:
            nearest = min(
                flipped_faces,
                key=lambda ff: (
                    ((ff["bbox"][0] + ff["bbox"][2]) / 2.0 - expected_cx) ** 2
                    + ((ff["bbox"][1] + ff["bbox"][3]) / 2.0 - expected_cy) ** 2
                ),
            )
            return l2_normalize(emb + l2_normalize(nearest["embedding"]))
    except Exception:
        pass
    return emb


def compare_images_biometric(
    target_a: str,
    target_b: str,
    *,
    config: VisionConfig | None = None,
    face_engine: Any = None,
    clip_engine: Any = None,
    report_file: str = "",
) -> dict[str, Any]:
    """
    Perform direct 1:1 cryptographic, perceptual (PDQ Dihedral D4), facial
    (ArcFace with flip-augmentation), and sequential 0-face CLIP comparison
    between *target_a* and *target_b*.
    """
    cfg = config or VisionConfig()
    cfg.ensure_dirs()

    with tempfile.TemporaryDirectory(prefix="scannus_cmp_") as tmp_dir:
        path_a = _resolve_local_image(target_a, tmp_dir, "img_a", cfg)
        path_b = _resolve_local_image(target_b, tmp_dir, "img_b", cfg)

        sha_a = sha256_file(path_a)
        sha_b = sha256_file(path_b)
        exact_sha = sha_a == sha_b

        pdq_a = compute_pdq_dihedral(
            path_a, max_bytes=cfg.max_image_bytes, max_pixels=cfg.max_image_pixels
        )
        pdq_b = compute_pdq_dihedral(
            path_b, max_bytes=cfg.max_image_bytes, max_pixels=cfg.max_image_pixels
        )

        pdq_dist: int | None = None
        pdq_transform = "orig"
        if pdq_a["dihedral_hexes"] and pdq_b["pdq_hex"]:
            pdq_dist, pdq_transform = min_dihedral_distance(
                pdq_b["pdq_hex"], pdq_a["dihedral_hexes"]
            )

        rgb_a, w_a, h_a = decode_canonical_rgb(
            path_a, max_bytes=cfg.max_image_bytes, max_pixels=cfg.max_image_pixels
        )
        rgb_b, w_b, h_b = decode_canonical_rgb(
            path_b, max_bytes=cfg.max_image_bytes, max_pixels=cfg.max_image_pixels
        )

        # Extract and compare ArcFace biometric embeddings, then release the ONNX
        # runtime and trim native heap arenas before any optional CLIP pass loads.
        owned_face = face_engine is None
        if owned_face:
            face_engine = PureOnnxFaceEngine(
                models_dir=cfg.models_dir,
                profile=cfg.face_profile,
                det_size=cfg.det_size,
                det_score_min=cfg.det_score_min,
                nms_iou=cfg.nms_iou,
                intra_op_threads=cfg.intra_op_threads,
                inter_op_threads=cfg.inter_op_threads,
            )
        try:
            faces_a = face_engine.extract_faces(rgb_a)
            faces_b = face_engine.extract_faces(rgb_b)
            embs_a = [_flip_augment_embedding(face_engine, rgb_a, f) for f in faces_a]
            embs_b = [l2_normalize(f["embedding"]) for f in faces_b]
        finally:
            if owned_face and hasattr(face_engine, "close"):
                face_engine.close()
                del face_engine
                trim_native_memory()

        # Pairwise similarity matrix
        pairs: list[dict[str, Any]] = []
        best_band_a = ["low"] * len(faces_a)
        best_band_b = ["low"] * len(faces_b)
        rank = {"high": 2, "medium": 1, "low": 0}

        for ia, ea in enumerate(embs_a):
            for ib, eb in enumerate(embs_b):
                sim = round(float(cosine_similarity(ea, eb)), 4)
                band, review_req = classify_face_similarity(
                    sim, high_sim=cfg.face_high_sim, medium_sim=cfg.face_medium_sim
                )
                verdict = (
                    "CONFIRMED_SAME_PERSON"
                    if band == "high"
                    else ("CANDIDATE_REVIEW" if band == "medium" else "DIFFERENT_PERSON")
                )
                if rank[band] > rank[best_band_a[ia]]:
                    best_band_a[ia] = band
                if rank[band] > rank[best_band_b[ib]]:
                    best_band_b[ib] = band
                pairs.append({
                    "face_a":          f"A{ia + 1}",
                    "face_b":          f"B{ib + 1}",
                    "similarity":      sim,
                    "confidence":      band,
                    "review_required": review_req,
                    "verdict":         verdict,
                    "crop_a_uri":      _rgb_to_data_uri(faces_a[ia]["aligned_rgb"], max_side=112),
                    "crop_b_uri":      _rgb_to_data_uri(faces_b[ib]["aligned_rgb"], max_side=112),
                })
        pairs.sort(key=lambda p: -p["similarity"])

        # Run CLIP visual comparison only after ArcFace has been unloaded and only
        # when both inputs contain zero faces, keeping peak resident memory bounded.
        clip_similarity: float | None = None
        clip_verdict = ""
        if not faces_a and not faces_b and cfg.enable_clip:
            try:
                from analysis.vision.workers import encode_clip_images
                vecs = encode_clip_images([path_a, path_b], cfg, embedder=clip_engine)
                if len(vecs) == 2:
                    clip_similarity = round(float(cosine_similarity(vecs[0], vecs[1])), 4)
                if clip_similarity is not None:
                    if clip_similarity >= 0.88:
                        clip_verdict = "CONFIRMED_VISUAL"
                    elif clip_similarity >= 0.82:
                        clip_verdict = "CANDIDATE_VISUAL"
                    else:
                        clip_verdict = "DIFFERENT_SCENE"
            except Exception:
                clip_similarity = None

        # Annotated overlays
        labels_a = [f"A{i + 1}" for i in range(len(faces_a))]
        labels_b = [f"B{i + 1}" for i in range(len(faces_b))]
        annotated_a = (
            draw_annotated_faces(rgb_a, [f["bbox"] for f in faces_a], labels_a, best_band_a)
            if faces_a
            else _rgb_to_data_uri(rgb_a)
        )
        annotated_b = (
            draw_annotated_faces(rgb_b, [f["bbox"] for f in faces_b], labels_b, best_band_b)
            if faces_b
            else _rgb_to_data_uri(rgb_b)
        )

        # Overall verdict
        top_pair = pairs[0] if pairs else None
        if exact_sha:
            overall = "EXACT_IDENTICAL_FILE"
        elif pdq_dist is not None and pdq_dist <= 31:
            overall = (
                "EXACT_REPOST"
                if pdq_transform == "orig"
                else f"TRANSFORMED_REPOST ({pdq_transform})"
            )
        elif top_pair and top_pair["confidence"] == "high":
            overall = "CONFIRMED_SAME_PERSON"
        elif top_pair and top_pair["confidence"] == "medium":
            overall = "CANDIDATE_REVIEW"
        elif clip_verdict in ("CONFIRMED_VISUAL", "CANDIDATE_VISUAL"):
            overall = clip_verdict
        else:
            overall = "NO_MATCH"

        report: dict[str, Any] = {
            "target_a":         target_a,
            "target_b":         target_b,
            "dimensions_a":     [w_a, h_a],
            "dimensions_b":     [w_b, h_b],
            "exact_sha256":     exact_sha,
            "pdq_distance":     pdq_dist,
            "pdq_transform":    pdq_transform,
            "faces_a_count":    len(faces_a),
            "faces_b_count":    len(faces_b),
            "best_face_sim":    top_pair["similarity"] if top_pair else None,
            "clip_similarity":  clip_similarity,
            "clip_verdict":     clip_verdict,
            "overall_verdict":  overall,
            "pairs":            pairs,
            "annotated_a_uri":  annotated_a,
            "annotated_b_uri":  annotated_b,
            "report_path":      "",
        }

        if report_file:
            from analysis.vision.report_html import render_face_comparison_html
            out_p = (
                report_file
                if os.path.isabs(report_file)
                else os.path.join(cfg.reports_dir, os.path.basename(report_file))
            )
            report["report_path"] = render_face_comparison_html(report, out_p)

        return report
