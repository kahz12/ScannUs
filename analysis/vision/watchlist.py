"""
analysis/vision/watchlist.py — Persistent biometric Watchlist (immune to
``reset_clusters()``) and manual identity curation (``label``, ``merge``,
``exclude`` with persistent ``CANNOT_LINK`` constraints).
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from typing import Any

import numpy as np

from analysis.vision.clustering import (
    bytes_to_vec,
    classify_face_similarity,
    compute_centroid,
    cosine_similarity,
    l2_normalize,
)
from analysis.vision.config import VisionConfig
from analysis.vision.store import VisionStore, serialize_f32
from core import state
from core.findings import get_hub


def add_to_watchlist(
    store: VisionStore,
    target: str,
    *,
    label: str = "",
    notes: str = "",
    config: VisionConfig | None = None,
    face_engine: Any = None,
) -> dict[str, Any]:
    """
    Create a persistent ``watchlist_targets`` entry from ``cluster:<id>``,
    a numeric cluster ID, a single reference photo, or a folder of photos.
    Stores pinned centroid + gallery embeddings + PDQ hashes so the target
    survives any future ``reset_clusters()``.
    """
    cfg = config or VisionConfig()
    cleaned = (target or "").strip()
    if not cleaned:
        raise ValueError("Watchlist target (cluster:<id> or photo/folder path) cannot be empty.")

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
        vecs = [l2_normalize(bytes_to_vec(blob)) for _, _, blob in members]
        centroid = compute_centroid(vecs)
        pdqs: list[str] = []
        for fid, _, _ in members:
            f = store.get_face(fid)
            if f:
                m = store.get_media_by_id(int(f["media_id"]))
                if m and m.get("pdq_hex") and m["pdq_hex"] not in pdqs:
                    pdqs.append(m["pdq_hex"])
        final_label = (label or "").strip() or cl.get("label") or f"Person #{cid}"
        tid = store.create_watchlist_target(
            final_label,
            serialize_f32(centroid),
            gallery_embeddings=[v.tolist() for v in vecs[:16]],
            pdq_hexes=pdqs[:16],
            notes=notes,
        )
        return {
            "target_id":       tid,
            "label":           final_label,
            "notes":           notes,
            "embedding_count": len(vecs[:16]),
            "pdq_count":       len(pdqs[:16]),
        }

    # Photo, folder, or public URL -> build dominant multi-photo ReferenceSignature
    from analysis.vision.web_search import WebFaceHunter

    hunter = WebFaceHunter(cfg, store, face_engine=face_engine)
    with tempfile.TemporaryDirectory(prefix="scannus_wl_") as tmp_dir:
        sig = hunter.build_reference_signature(cleaned, max_probes=3, work_dir=tmp_dir)
    if sig.centroid is None or not sig.gallery_embeddings:
        raise ValueError(f"No faces detected in watchlist target: {cleaned}")

    final_label = (label or "").strip() or os.path.basename(cleaned.rstrip("/")) or "Watchlist Target"
    pdqs = [h for h, _ in sig.reference_pdqs[:16]]
    tid = store.create_watchlist_target(
        final_label,
        serialize_f32(sig.centroid),
        gallery_embeddings=[l2_normalize(v).tolist() for v in sig.gallery_embeddings[:16]],
        pdq_hexes=pdqs,
        notes=notes,
    )
    return {
        "target_id":       tid,
        "label":           final_label,
        "notes":           notes,
        "embedding_count": len(sig.gallery_embeddings[:16]),
        "pdq_count":       len(pdqs),
    }


def evaluate_watchlist_hits(
    store: VisionStore,
    face_records: list[dict[str, Any]],
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
) -> list[dict[str, Any]]:
    """
    Compare newly extracted face embeddings in *face_records* (each containing
    ``embedding`` + ``media_sha256`` + optional ``face_id``, ``media_id``,
    ``source_url``) against every active ``watchlist_targets`` entry.

    Previously ``DISMISSED`` ``(target_id, media_sha256)`` pairs are silently
    suppressed. Active matches emit ``watchlist_alert`` records to
    ``core.state`` and ``FindingsHub``.
    """
    if not face_records:
        return []
    targets = store.list_watchlist_targets(active_only=True)
    if not targets:
        return []

    cfg = config or VisionConfig()
    prepared: list[tuple[dict[str, Any], np.ndarray, list[np.ndarray]]] = []
    for t in targets:
        cvec = l2_normalize(bytes_to_vec(t["centroid"]))
        gvecs = [l2_normalize(np.asarray(v, dtype=np.float32)) for v in (t.get("gallery_embeddings") or [])]
        prepared.append((t, cvec, gvecs))

    alerts: list[dict[str, Any]] = []
    ev_records: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    hub = get_hub()

    for rec in face_records:
        raw_emb = rec.get("embedding")
        if raw_emb is None:
            continue
        emb = l2_normalize(bytes_to_vec(raw_emb) if isinstance(raw_emb, (bytes, bytearray)) else raw_emb)
        sha = str(rec.get("media_sha256") or "")
        if not sha:
            continue

        for t, cvec, gvecs in prepared:
            sim = cosine_similarity(emb, cvec)
            for gv in gvecs:
                gs = cosine_similarity(emb, gv)
                if gs > sim:
                    sim = gs
            band, review_req = classify_face_similarity(
                sim, high_sim=cfg.face_high_sim, medium_sim=cfg.face_medium_sim
            )
            if band not in ("high", "medium"):
                continue

            match_band = "CONFIRMED" if band == "high" else "CANDIDATE"
            res = store.record_watchlist_hit(
                int(t["id"]),
                sha,
                media_id=rec.get("media_id"),
                face_id=rec.get("face_id"),
                similarity=sim,
                match_band=match_band,
                source_url=str(rec.get("source_url") or ""),
                case_name=case_name,
            )
            if res.get("suppressed"):
                continue

            alert = {
                "hit_id":          res["id"],
                "target_id":       int(t["id"]),
                "target_label":    t["label"],
                "media_id":        rec.get("media_id"),
                "media_sha256":    sha,
                "face_id":         rec.get("face_id"),
                "similarity":      round(float(sim), 4),
                "match_band":      match_band,
                "review_required": review_req,
                "review_status":   res["review_status"],
                "source_url":      str(rec.get("source_url") or ""),
            }
            alerts.append(alert)
            if alert["source_url"].startswith(("http://", "https://")):
                hub.add_url(alert["source_url"], source="watchlist", label=t["label"])
            ev_records.append({
                "category":       "watchlist_alert",
                "value":          f"[{match_band}] {t['label']} ({sim:.0%}) -> {alert['source_url'] or sha[:12]}",
                "confidence":     band,
                "source":         alert["source_url"] or sha[:16],
                "tool":           "vision:watchlist",
                "found_at":       now,
                "content_sha256": sha,
            })

    if ev_records:
        state.add_evidence(ev_records)
    return alerts


# ---------------------------------------------------------------------------
# Manual Cluster Curation (label / merge / exclude + CANNOT_LINK)
# ---------------------------------------------------------------------------

def label_cluster(store: VisionStore, cluster_id: int, label: str) -> bool:
    """Assign a human-readable alias to *cluster_id*."""
    if not (label or "").strip():
        raise ValueError("Cluster label cannot be empty.")
    return store.set_cluster_label(cluster_id, label)


def merge_face_clusters(store: VisionStore, keep_id: int, drop_id: int) -> dict[str, Any]:
    """Manually merge *drop_id* into *keep_id* and recompute centroid/representative."""
    if int(keep_id) == int(drop_id):
        raise ValueError("keep_id and drop_id must be distinct cluster IDs.")
    c_keep = store.get_cluster(keep_id)
    c_drop = store.get_cluster(drop_id)
    if not c_keep:
        raise ValueError(f"Cluster #{keep_id} not found.")
    if not c_drop:
        raise ValueError(f"Cluster #{drop_id} not found.")

    m_keep = store.get_cluster_face_embeddings(keep_id)
    m_drop = store.get_cluster_face_embeddings(drop_id)
    combined = m_keep + m_drop
    if not combined:
        raise ValueError("No face embeddings available in clusters to merge.")
    vecs = [bytes_to_vec(blob) for _, _, blob in combined]
    new_centroid = compute_centroid(vecs)
    best_rep = max(combined, key=lambda m: (m[1], -m[0]))[0]
    store.merge_clusters(
        keep_id,
        drop_id,
        centroid=serialize_f32(new_centroid),
        member_count=len(combined),
        representative_face_id=best_rep,
    )
    return {
        "cluster_id":             int(keep_id),
        "merged_from":            int(drop_id),
        "member_count":           len(combined),
        "representative_face_id": best_rep,
    }


def exclude_face_from_cluster(store: VisionStore, face_id: int) -> dict[str, Any]:
    """
    Split *face_id* out of its current cluster into a new singleton cluster,
    recompute the original cluster's centroid, and record persistent
    ``CANNOT_LINK`` constraints against the remaining members so future
    re-clustering never re-merges them.
    """
    face = store.get_face(face_id)
    if not face:
        raise ValueError(f"Face #{face_id} not found.")
    old_cid = face.get("cluster_id")
    all_embs = store.get_media_face_embeddings(int(face["media_id"]))
    f_row = next((r for r in all_embs if r["face_id"] == int(face_id)), None)
    if not f_row:
        raise ValueError(f"Face #{face_id} has no stored embedding.")

    f_vec = l2_normalize(bytes_to_vec(f_row["embedding_blob"]))
    remaining: list[tuple[int, float, bytes]] = []
    if old_cid is not None:
        members = store.get_cluster_face_embeddings(int(old_cid))
        remaining = [m for m in members if m[0] != int(face_id)]

    new_cid = store.create_cluster(
        representative_face_id=int(face_id),
        centroid=serialize_f32(f_vec),
        member_count=1,
    )
    store.update_face_cluster(int(face_id), new_cid)

    constraints_added = 0
    if old_cid is not None:
        if remaining:
            rem_vecs = [bytes_to_vec(blob) for _, _, blob in remaining]
            new_old_centroid = compute_centroid(rem_vecs)
            best_rep = max(remaining, key=lambda m: (m[1], -m[0]))[0]
            store.update_cluster(
                int(old_cid),
                centroid=serialize_f32(new_old_centroid),
                member_count=len(remaining),
                representative_face_id=best_rep,
            )
            for other_fid, _, _ in remaining:
                store.add_cannot_link(int(face_id), int(other_fid))
                constraints_added += 1
        else:
            store.delete_cluster(int(old_cid))

    return {
        "face_id":           int(face_id),
        "old_cluster_id":    old_cid,
        "new_cluster_id":    new_cid,
        "constraints_added": constraints_added,
    }
