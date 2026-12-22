"""
analysis/vision/sociometrics.py — Logical-event facial co-occurrence analysis
over ScannUs's local SQLite + ONNX vision index.

Aggregates recurring face co-appearances into a weighted social graph while
enforcing three forensic invariants:
  1. Logical-event deduplication collapses multi-keyframe video extracts
     (shared ``source_video_id``) and rapid EXIF camera bursts (<= 5 min) so
     a single scene cannot artificially inflate co-occurrence scores.
  2. Multi-panel grid collages are separated into ``COLLAGE_COOCCURRENCE``
     with attenuated weight instead of physical in-frame co-presence.
  3. Large crowd frames (6+ faces) receive inverse-size weight attenuation,
     and verified cross-handle co-presence feeds into ``IdentityGraph``.
"""

from __future__ import annotations

import math
import os
import re
from datetime import datetime
from typing import Any

import numpy as np

from analysis.vision.clustering import (
    bytes_to_vec,
    compute_centroid,
    cosine_similarity,
    l2_normalize,
)
from analysis.vision.config import VisionConfig
from analysis.vision.face_onnx import PureOnnxFaceEngine
from analysis.vision.hashing import decode_canonical_rgb
from analysis.vision.store import VisionStore
from analysis.vision.workers import trim_native_memory
from core.logging_setup import get_logger

_log = get_logger(__name__)

_EXIF_DT_FORMATS = (
    "%Y:%m:%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)
_EXIF_BURST_WINDOW_SECS = 300  # 5-minute camera burst bucket


def _parse_exif_epoch(raw_dt: str | None) -> int | None:
    txt = (raw_dt or "").strip()
    if not txt:
        return None
    # Strip trailing timezone offset / fractional seconds for simple local grouping
    cleaned = re.sub(r"([+-]\d{2}:?\d{2}|Z|\.\d+)$", "", txt).strip()
    for fmt in _EXIF_DT_FORMATS:
        try:
            return int(datetime.strptime(cleaned, fmt).timestamp())
        except ValueError:
            continue
    return None


def compute_logical_event_key(
    media_row: dict[str, Any],
    sightings: list[dict[str, Any]] | None = None,
) -> str:
    """
    Map *media_row* and its *sightings* to a logical co-occurrence event key so:
      1. Multiple keyframes extracted from the same video collapse to 1 event.
      2. Photos taken in a rapid EXIF camera burst (<= 5 min, same camera/case)
         collapse to 1 event.
    """
    for s in sightings or ():
        vid = s.get("source_video_id")
        if vid is not None:
            return f"video:{int(vid)}"

    parent_id = media_row.get("parent_id")
    if parent_id is not None:
        return f"parent:{int(parent_id)}"

    epoch = _parse_exif_epoch(media_row.get("exif_datetime"))
    if epoch is not None:
        bucket = epoch // _EXIF_BURST_WINDOW_SECS
        cam = (media_row.get("camera_model") or "").strip().lower()
        if not cam and sightings:
            cam = (sightings[0].get("case_name") or "").strip().lower()
        return f"exif:{cam}:{bucket}"

    return f"media:{int(media_row['id'])}"


def detect_grid_collage(
    rgb: np.ndarray,
    face_bboxes: list[list[float]] | None = None,
) -> bool:
    """
    Heuristically detect a multi-panel grid collage (2-up vertical/horizontal
    or 3-up split) by looking for a sharp straight-line border/seam across the
    full width or height at halves/thirds where detected faces fall on opposite
    sides of the split.
    """
    if rgb is None or rgb.ndim != 3:
        return False
    h, w = rgb.shape[:2]
    if h < 80 or w < 80:
        return False

    gray = rgb.mean(axis=2).astype(np.float32)

    def _has_seam_along_axis(axis: int, fractions: tuple[float, ...]) -> list[float]:
        # axis=1 scans vertical column boundaries; axis=0 scans horizontal row boundaries.
        dim = w if axis == 1 else h
        diffs = np.abs(np.diff(gray, axis=axis))
        # Using the median across the entire orthogonal span ignores local subject edges
        # while remaining sensitive to full-span panel seams.
        line_profile = np.median(diffs, axis=0 if axis == 1 else 1)
        baseline = float(np.median(line_profile))
        mad = float(np.median(np.abs(line_profile - baseline))) + 1.0
        # Per-line standard deviation catches uniform white/black divider bars between panels.
        line_std = np.std(gray, axis=0 if axis == 1 else 1)

        found_splits: list[float] = []
        win = max(3, int(dim * 0.025))
        for frac in fractions:
            center = int(round(dim * frac))
            lo = max(2, center - win)
            hi = min(dim - 3, center + win)
            if hi <= lo:
                continue
            local_grad = float(np.max(line_profile[lo:hi]))
            # Require a sharp luminance step spanning over half the full frame dimension.
            if local_grad >= max(16.0, baseline + 6.0 * mad):
                found_splits.append(float(center))
                continue
            # Also catch narrow uniform divider bars against a textured surrounding frame.
            local_min_std_idx = lo + int(np.argmin(line_std[lo:hi]))
            if float(line_std[local_min_std_idx]) <= 3.0 and float(np.median(line_std)) >= 12.0:
                found_splits.append(float(local_min_std_idx))
        return found_splits

    v_splits = _has_seam_along_axis(1, (0.5, 1.0 / 3.0, 2.0 / 3.0))
    h_splits = _has_seam_along_axis(0, (0.5, 1.0 / 3.0, 2.0 / 3.0))
    if not v_splits and not h_splits:
        return False

    if not face_bboxes or len(face_bboxes) < 2:
        return True

    # Confirm faces actually sit on opposite sides of a detected seam
    centers = [((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0) for b in face_bboxes if len(b) >= 4]
    if len(centers) < 2:
        return True
    for sx in v_splits:
        left = any(cx < sx for cx, _ in centers)
        right = any(cx > sx for cx, _ in centers)
        if left and right:
            return True
    for sy in h_splits:
        top = any(cy < sy for _, cy in centers)
        bot = any(cy > sy for _, cy in centers)
        if top and bot:
            return True
    return False


def _cluster_subset(
    faces: list[dict[str, Any]],
    *,
    high_sim: float = 0.50,
    centroid_sim: float = 0.45,
    cannot_link: set[tuple[int, int]] | None = None,
) -> list[list[dict[str, Any]]]:
    """
    Run a local "Cluster All" agglomerative pass over all faces co-occurring in
    target media so self-matches, unclustered faces, and look-alikes are cleanly
    separated while respecting any persisted ``CANNOT_LINK`` constraints.
    """
    n = len(faces)
    if n == 0:
        return []
    blocked = cannot_link or set()
    parent = list(range(n))
    groups: dict[int, list[int]] = {i: [i] for i in range(n)}
    centroids: dict[int, np.ndarray] = {i: faces[i]["embedding"] for i in range(n)}

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _is_blocked(ga: list[int], gb: list[int]) -> bool:
        if not blocked:
            return False
        for ia in ga:
            fa = int(faces[ia]["face_id"])
            for ib in gb:
                fb = int(faces[ib]["face_id"])
                pair = (min(fa, fb), max(fa, fb))
                if pair in blocked:
                    return True
        return False

    pairs: list[tuple[float, int, int]] = []
    for i in range(n):
        for j in range(i + 1, n):
            sim = cosine_similarity(faces[i]["embedding"], faces[j]["embedding"])
            if sim >= high_sim:
                pairs.append((sim, i, j))
    pairs.sort(key=lambda t: -t[0])

    for _, i, j in pairs:
        ra, rb = _find(i), _find(j)
        if ra == rb:
            continue
        if cosine_similarity(centroids[ra], centroids[rb]) < centroid_sim:
            continue
        if _is_blocked(groups[ra], groups[rb]):
            continue
        if len(groups[ra]) < len(groups[rb]):
            ra, rb = rb, ra
        parent[rb] = ra
        merged = groups[ra] + groups.pop(rb)
        groups[ra] = merged
        centroids.pop(rb)
        centroids[ra] = compute_centroid([faces[k]["embedding"] for k in merged])

    return [[faces[k] for k in idxs] for idxs in groups.values()]


def _resolve_target_faces(
    store: VisionStore,
    target: str,
    *,
    config: VisionConfig,
    case_name: str = "",
    face_engine: Any = None,
) -> tuple[str, int | None, list[int], np.ndarray | None]:
    """
    Resolve *target* (``cluster:<id>``, numeric cluster id, or photo path) to
    ``(label, cluster_id, matched_media_ids, target_centroid)``.
    """
    cleaned = (target or "").strip()
    if not cleaned:
        raise ValueError("Target cluster:<id> or photo path cannot be empty.")

    cid: int | None = None
    if cleaned.lower().startswith("cluster:"):
        cid = int(cleaned.split(":", 1)[1].strip())
    elif cleaned.isdigit():
        cid = int(cleaned)

    if cid is not None:
        cl = store.get_cluster(cid)
        if not cl:
            raise ValueError(f"Face cluster #{cid} not found in vision.db.")
        members = store.get_cluster_face_embeddings(cid)
        if not members:
            raise ValueError(f"Face cluster #{cid} has no indexed faces.")
        media_ids: list[int] = []
        seen_m: set[int] = set()
        for fid, _, _ in members:
            face = store.get_face(fid)
            if not face:
                continue
            mid = int(face["media_id"])
            if mid not in seen_m:
                if case_name:
                    sights = store.get_family_sightings(mid)
                    if not any(s.get("case_name") == case_name for s in sights):
                        continue
                seen_m.add(mid)
                media_ids.append(mid)
        label = cl.get("label") or f"Person #{cid}"
        centroid = bytes_to_vec(bytes(cl["centroid"]))
        return label, cid, media_ids, centroid

    if not os.path.isfile(cleaned):
        raise FileNotFoundError(f"Target image not found: {cleaned}")

    rgb, _, _ = decode_canonical_rgb(
        cleaned, max_bytes=config.max_image_bytes, max_pixels=config.max_image_pixels
    )
    owned = face_engine is None
    if owned:
        face_engine = PureOnnxFaceEngine(
            models_dir=config.models_dir,
            profile=config.face_profile,
            det_size=config.det_size,
            det_score_min=config.det_score_min,
            nms_iou=config.nms_iou,
            intra_op_threads=config.intra_op_threads,
            inter_op_threads=config.inter_op_threads,
        )
    try:
        detected = face_engine.extract_faces(rgb)
    finally:
        if owned and hasattr(face_engine, "close"):
            face_engine.close()
            trim_native_memory()

    if not detected:
        raise ValueError(f"No faces detected in reference photo: {cleaned}")

    best_face = max(detected, key=lambda f: float(f.get("det_score", 0.0)))
    centroid = l2_normalize(best_face["embedding"])
    hits = store.search_faces_knn(
        centroid,
        top_k=50,
        case_name=case_name,
        high_sim=config.face_high_sim,
        medium_sim=config.face_medium_sim,
    )
    high_hits = [h for h in hits if h["similarity"] >= config.face_high_sim]
    media_ids = list(dict.fromkeys(int(h["media_id"]) for h in high_hits))
    top_cid = high_hits[0].get("cluster_id") if high_hits else None
    return os.path.basename(cleaned), top_cid, media_ids, centroid


def analyze_person_associates(
    store: VisionStore,
    target: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    min_shared: int = 1,
    face_engine: Any = None,
    report_file: str = "",
) -> dict[str, Any]:
    """
    Perform logical-event sociometric co-occurrence analysis for *target*
    (``cluster:<id>`` or local photo path).

    Returns a structured report separating ``PHYSICAL_COOCCURRENCE`` from
    ``COLLAGE_COOCCURRENCE``, attenuating crowd scenes (6+ faces), deduplicating
    video keyframes & 5-minute EXIF bursts, and emitting cross-handle pairs for
    ``IdentityGraph``.
    """
    cfg = config or VisionConfig()
    target_label, target_cid, target_media_ids, target_centroid = _resolve_target_faces(
        store, target, config=cfg, case_name=case_name, face_engine=face_engine
    )

    if not target_media_ids:
        report = {
            "target":               target,
            "target_label":         target_label,
            "target_cluster_id":    target_cid,
            "case_name":            case_name,
            "target_media_count":   0,
            "logical_events_count": 0,
            "collage_media_count":  0,
            "associates":           [],
            "collage_associates":   [],
            "handle_pairs":         [],
            "report_path":          "",
        }
        if report_file:
            from analysis.vision.report_html import render_associates_report_html
            out_p = (
                report_file
                if os.path.isabs(report_file)
                else os.path.join(cfg.reports_dir, os.path.basename(report_file))
            )
            report["report_path"] = render_associates_report_html(report, out_p)
        return report

    # Fetch all co-occurring faces and media context in one batched query.
    ctx = store.get_cooccurring_faces_with_context(target_media_ids, case_name=case_name)
    all_faces = ctx["faces"]
    media_map = ctx["media"]
    sightings_map = ctx["sightings"]

    # Decode float32 embedding blobs once before running subset clustering.
    for f in all_faces:
        f["embedding"] = bytes_to_vec(f["embedding_blob"])

    cannot_link = store.get_cannot_link_pairs() if hasattr(store, "get_cannot_link_pairs") else set()
    groups = _cluster_subset(
        all_faces,
        high_sim=cfg.face_high_sim,
        centroid_sim=cfg.cluster_centroid_sim,
        cannot_link=cannot_link,
    )

    # Identify which local group(s) belong to the target person
    target_group_idxs: set[int] = set()
    group_centroids: list[np.ndarray] = []
    for idx, grp in enumerate(groups):
        cvec = compute_centroid([f["embedding"] for f in grp])
        group_centroids.append(cvec)
        has_target_cid = target_cid is not None and any(f.get("cluster_id") == target_cid for f in grp)
        sim_to_target = (
            cosine_similarity(cvec, target_centroid) if target_centroid is not None else 0.0
        )
        if has_target_cid or sim_to_target >= cfg.face_high_sim:
            target_group_idxs.add(idx)

    # Per-media face count, logical event key, and collage classification
    faces_per_media: dict[int, list[dict[str, Any]]] = {}
    for f in all_faces:
        faces_per_media.setdefault(int(f["media_id"]), []).append(f)

    media_event_key: dict[int, str] = {}
    media_is_collage: dict[int, bool] = {}
    for mid, mrow in media_map.items():
        media_event_key[mid] = compute_logical_event_key(mrow, sightings_map.get(mid, []))
        mfaces = faces_per_media.get(mid, [])
        is_col = False
        if len(mfaces) >= 2 and os.path.isfile(mrow.get("store_path") or ""):
            try:
                rgb, orig_w, orig_h = decode_canonical_rgb(
                    mrow["store_path"],
                    max_bytes=cfg.max_image_bytes,
                    max_pixels=cfg.max_image_pixels,
                    draft_size=(512, 512),
                )
                sx = rgb.shape[1] / max(1.0, float(orig_w))
                sy = rgb.shape[0] / max(1.0, float(orig_h))
                scaled_boxes = [
                    [b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy]
                    for f in mfaces
                    if (b := f.get("bbox")) and len(b) >= 4
                ]
                is_col = detect_grid_collage(rgb, scaled_boxes)
            except Exception:
                is_col = False
        media_is_collage[mid] = is_col

    # Collect target handles from target's sightings for IdentityGraph handle-pair output
    target_handles: set[str] = set()
    for mid in target_media_ids:
        for s in sightings_map.get(mid, []):
            h = (s.get("source_handle") or "").strip().lstrip("@")
            if h:
                target_handles.add(h)

    # Media where the target group actually appears
    target_present_media: set[int] = set()
    for tidx in target_group_idxs:
        for f in groups[tidx]:
            target_present_media.add(int(f["media_id"]))

    # Evaluate every non-target associate group
    physical_associates: list[dict[str, Any]] = []
    collage_associates: list[dict[str, Any]] = []
    handle_pairs: list[dict[str, Any]] = []
    seen_hp: set[tuple[str, str]] = set()

    for idx, grp in enumerate(groups):
        if idx in target_group_idxs:
            continue
        shared_mids = sorted({int(f["media_id"]) for f in grp} & target_present_media)
        if not shared_mids:
            continue

        # Collapse by logical event key, keeping strongest weight per event
        phys_events: dict[str, float] = {}
        coll_events: dict[str, float] = {}
        shared_cases: set[str] = set()
        shared_handles: set[str] = set()
        shared_sources: list[str] = []
        exif_dates: list[str] = []
        gps_points: list[tuple[float, float]] = []
        scene_thumbs: list[str] = []

        for mid in shared_mids:
            mrow = media_map[mid]
            ev_key = media_event_key[mid]
            n_faces = max(2, len(faces_per_media.get(mid, [])))
            if media_is_collage.get(mid):
                coll_events[ev_key] = max(coll_events.get(ev_key, 0.0), 0.25)
            else:
                crowd_w = 1.0 if n_faces <= 5 else (2.0 / float(n_faces))
                phys_events[ev_key] = max(phys_events.get(ev_key, 0.0), crowd_w)

            if mrow.get("exif_datetime") and mrow["exif_datetime"] not in exif_dates:
                exif_dates.append(mrow["exif_datetime"])
            if mrow.get("gps_lat") is not None and mrow.get("gps_lon") is not None:
                pt = (float(mrow["gps_lat"]), float(mrow["gps_lon"]))
                if pt not in gps_points:
                    gps_points.append(pt)
            if mrow.get("store_path") and mrow["store_path"] not in scene_thumbs and len(scene_thumbs) < 4:
                scene_thumbs.append(mrow["store_path"])
            for s in sightings_map.get(mid, []):
                if s.get("case_name"):
                    shared_cases.add(s["case_name"])
                h = (s.get("source_handle") or "").strip().lstrip("@")
                if h:
                    shared_handles.add(h)
                src = s.get("source_url") or (
                    os.path.basename(s["origin_path"]) if s.get("origin_path") else ""
                )
                if src and src not in shared_sources:
                    shared_sources.append(src)

        total_events = len(set(phys_events) | set(coll_events))
        if total_events < max(1, int(min_shared)):
            continue

        # Noisy-OR score over deduplicated logical events
        all_weights = list(phys_events.values()) + list(coll_events.values())
        score = round(
            min(0.99, 1.0 - math.prod(max(0.0, 1.0 - min(0.95, 0.35 * w)) for w in all_weights)),
            4,
        )

        rep = max(grp, key=lambda f: float(f.get("det_score", 0.0)))
        assoc_cid = rep.get("cluster_id")
        cl_row = store.get_cluster(int(assoc_cid)) if assoc_cid is not None else None
        assoc_label = (
            (cl_row.get("label") if cl_row else "")
            or (f"Person #{assoc_cid}" if assoc_cid is not None else f"Face #{rep['face_id']}")
        )

        # Also harvest handles linked to the associate's *other* sightings in vision.db
        assoc_own_handles: set[str] = set()
        if assoc_cid is not None:
            for s_h in store.get_cluster_handles(int(assoc_cid)):
                assoc_own_handles.add(s_h)

        co_kind = "PHYSICAL_COOCCURRENCE" if phys_events else "COLLAGE_COOCCURRENCE"
        entry = {
            "associate_cluster_id":   assoc_cid,
            "associate_label":        assoc_label,
            "representative_face_id": int(rep["face_id"]),
            "representative_crop":    rep.get("crop_path", ""),
            "relation_type":          co_kind,
            "physical_events":        len(phys_events),
            "collage_events":         len(coll_events),
            "shared_media_count":     len(shared_mids),
            "score":                  score,
            "cases":                  sorted(shared_cases),
            "handles":                sorted(shared_handles | assoc_own_handles),
            "sample_sources":         shared_sources[:6],
            "exif_dates":             sorted(exif_dates)[:6],
            "gps_points":             gps_points[:4],
            "scene_paths":            scene_thumbs,
        }
        if phys_events:
            physical_associates.append(entry)
            for th in target_handles:
                for ah in assoc_own_handles:
                    if th.lower() == ah.lower():
                        continue
                    pair_key = tuple(sorted((th.lower(), ah.lower())))
                    if pair_key not in seen_hp:
                        seen_hp.add(pair_key)
                        handle_pairs.append({
                            "handle_a":        th,
                            "handle_b":        ah,
                            "physical_events": len(phys_events),
                            "score":           score,
                            "source":          shared_sources[0] if shared_sources else "vision.db",
                        })
        else:
            collage_associates.append(entry)

    physical_associates.sort(key=lambda a: (-a["score"], -a["physical_events"]))
    collage_associates.sort(key=lambda a: (-a["score"], -a["collage_events"]))

    rep_target_crop = ""
    if target_group_idxs:
        t_faces = [f for idx in target_group_idxs for f in groups[idx]]
        if t_faces:
            rep_target_crop = max(t_faces, key=lambda f: float(f.get("det_score", 0.0))).get(
                "crop_path", ""
            )

    report = {
        "target":               target,
        "target_label":         target_label,
        "target_cluster_id":    target_cid,
        "target_crop":          rep_target_crop,
        "case_name":            case_name,
        "target_media_count":   len(target_media_ids),
        "logical_events_count": len(set(media_event_key.values())),
        "collage_media_count":  sum(1 for v in media_is_collage.values() if v),
        "associates":           physical_associates,
        "collage_associates":   collage_associates,
        "handle_pairs":         handle_pairs,
        "report_path":          "",
    }

    if report_file:
        from analysis.vision.report_html import render_associates_report_html
        out_p = (
            report_file
            if os.path.isabs(report_file)
            else os.path.join(cfg.reports_dir, os.path.basename(report_file))
        )
        report["report_path"] = render_associates_report_html(report, out_p)

    return report


def enrich_identity_graph_from_vision(
    graph: Any,
    *,
    db_path: str | None = None,
) -> int:
    """
    Automatically enrich an ``IdentityGraph`` with ``visual_cooccurrence`` edges
    when two distinct ``@handles`` share physical group photos indexed in
    ``vision.db``. Safe no-op if ``vision.db`` is missing or empty.
    """
    cfg = VisionConfig(db_path=db_path) if db_path else VisionConfig()
    if not os.path.isfile(cfg.db_path):
        return 0
    try:
        store = VisionStore(cfg.db_path, config=cfg)
        usernames = [
            n.value for n in graph.nodes.values() if getattr(n, "kind", "") == "username"
        ]
        if not usernames:
            return 0
        pairs = store.get_handle_cooccurrence_pairs(usernames)
    except Exception as exc:
        _log.debug("Vision co-occurrence enrichment skipped: %s", exc)
        return 0

    added = 0
    for item in pairs:
        ha = (item.get("handle_a") or "").strip().lstrip("@")
        hb = (item.get("handle_b") or "").strip().lstrip("@")
        if not ha or not hb or ha.lower() == hb.lower():
            continue
        events = int(item.get("shared_events", 1))
        src = item.get("sample_source") or "vision.db"
        graph.add_evidence_edge(
            "username", ha, "username", hb,
            signal="visual_cooccurrence",
            source=src,
            detail=f"co-appeared in {events} indexed group photo event(s) (vision.db)",
            relation="related_to",
        )
        added += 1
    return added
