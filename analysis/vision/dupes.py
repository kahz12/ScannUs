"""
analysis/vision/dupes.py — Non-destructive forensic perceptual near-duplicate
clustering (``--vision-dupes``) and incremental repost detection.

Built on Meta 256-bit PDQ, in-memory Multi-Index Hashing (``MIH256``), and
8-way D4 dihedral hashing:
  - Dual similarity threshold parser accepting percentages (``"90%"``) or
    Hamming bit distances (``"25b"``).
  - Medoid-guarded anti-chaining clustering: every cluster member must lie
    within the threshold directly from the highest-resolution canonical medoid,
    preventing transitive drift across loosely connected chains.
  - D4 dihedral symmetry lookup catches horizontally mirrored and rotated copies.
  - Incremental ``O(|new|)`` lookup matches newly ingested assets against the
    historical index and feeds cross-handle repost links into ``FindingsHub``.
"""

from __future__ import annotations

import math
import os
import re
from datetime import datetime, timezone
from typing import Any

from analysis.vision.config import VisionConfig
from analysis.vision.hashing import compute_pdq_dihedral, min_dihedral_distance
from analysis.vision.mih import MIH256
from analysis.vision.store import VisionStore
from core import state
from core.findings import get_hub


def parse_pdq_threshold(spec: str | int | float = "90%") -> int:
    """
    Parse a human-friendly PDQ similarity threshold into max Hamming distance
    in bits (clamped to ``[0, 64]``):
      - ``"90%"`` -> ``floor(2.56 * (100 - 90)) = 25``
      - ``"25b"`` -> ``25``
      - ``28``    -> ``28``
    """
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return max(0, min(64, int(spec)))
    cleaned = str(spec or "90%").strip().lower()
    m_pct = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*%", cleaned)
    if m_pct:
        pct = max(0.0, min(100.0, float(m_pct.group(1))))
        return max(0, min(64, int(math.floor(2.56 * (100.0 - pct)))))
    m_bits = re.fullmatch(r"([0-9]+)\s*b?", cleaned)
    if m_bits:
        return max(0, min(64, int(m_bits.group(1))))
    raise ValueError(f"Invalid PDQ threshold '{spec}' (expected e.g. '90%', '25b', or integer bits).")


def _media_dihedral_map(
    media_rows: list[dict[str, Any]],
    *,
    dihedral: bool,
    cfg: VisionConfig,
) -> dict[int, list[tuple[str, str]]]:
    """Compute (or wrap stored) dihedral PDQ hex variants for each indexed media item."""
    out: dict[int, list[tuple[str, str]]] = {}
    for m in media_rows:
        mid = int(m["id"])
        stored_hex = (m.get("pdq_hex") or "").strip().lower()
        if len(stored_hex) != 64:
            continue
        if dihedral and os.path.isfile(m.get("store_path") or ""):
            try:
                info = compute_pdq_dihedral(
                    m["store_path"],
                    max_bytes=cfg.max_image_bytes,
                    max_pixels=cfg.max_image_pixels,
                )
                if info["dihedral_hexes"]:
                    out[mid] = info["dihedral_hexes"]
                    continue
            except Exception:
                pass
        out[mid] = [("orig", stored_hex)]
    return out


def _emit_repost_pivots(handle_pairs: list[dict[str, Any]]) -> None:
    if not handle_pairs:
        return
    hub = get_hub()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ev_rows: list[dict[str, Any]] = []
    for hp in handle_pairs:
        hub.add_username(hp["handle_a"], source="vision-dupes")
        hub.add_username(hp["handle_b"], source="vision-dupes")
        ev_rows.append({
            "category":       "shared_media_repost",
            "value":          f"@{hp['handle_a']} <-> @{hp['handle_b']} (PDQ {hp['distance']}/256 {hp['transform']})",
            "confidence":     "high",
            "source":         hp.get("source") or "vision.db",
            "tool":           "vision:dupes",
            "found_at":       now,
            "content_sha256": "",
        })
    state.add_evidence(ev_rows)


def cluster_near_duplicates(
    store: VisionStore,
    *,
    threshold: str | int = "90%",
    dihedral: bool = True,
    case_name: str = "",
    config: VisionConfig | None = None,
    report_file: str = "",
) -> dict[str, Any]:
    """
    Strictly non-destructive forensic grouping of perceptually similar images
    in ``vision.db`` using ``MIH256`` + medoid-guarded anti-chaining + optional
    D4 dihedral mirror/rotation matching.
    """
    cfg = config or VisionConfig()
    max_bits = parse_pdq_threshold(threshold)
    raw_rows = store.list_pdq_media(min_quality=cfg.pdq_quality_min, case_name=case_name)
    if not raw_rows:
        report = {
            "threshold_spec":    str(threshold),
            "threshold_bits":    max_bits,
            "dihedral":          bool(dihedral),
            "case_name":         case_name,
            "media_evaluated":   0,
            "groups_count":      0,
            "duplicates_total":  0,
            "groups":            [],
            "handle_pairs":      [],
            "report_path":       "",
        }
        if report_file:
            from analysis.vision.report_html import render_dupes_report_html
            out_p = (
                report_file
                if os.path.isabs(report_file)
                else os.path.join(cfg.reports_dir, os.path.basename(report_file))
            )
            report["report_path"] = render_dupes_report_html(report, out_p)
        return report

    # Hydrate MIH256 index with canonical PDQ hashes
    mih = MIH256()
    by_id: dict[int, dict[str, Any]] = {}
    for row in raw_rows:
        mid = int(row["id"])
        by_id[mid] = row
        mih.insert(mid, row["pdq_hex"])

    dihedral_map = _media_dihedral_map(raw_rows, dihedral=dihedral, cfg=cfg)

    # Order highest resolution & PDQ quality first so each cluster's medoid is the canonical master
    ordered_ids = sorted(
        by_id.keys(),
        key=lambda mid: (
            -(int(by_id[mid].get("width") or 0) * int(by_id[mid].get("height") or 0)),
            -int(by_id[mid].get("pdq_quality") or 0),
            mid,
        ),
    )

    assigned: set[int] = set()
    groups: list[dict[str, Any]] = []
    handle_pairs: list[dict[str, Any]] = []
    seen_hp: set[tuple[str, str]] = set()

    for medoid_id in ordered_ids:
        if medoid_id in assigned:
            continue
        medoid = by_id[medoid_id]
        medoid_dih = dihedral_map.get(medoid_id, [("orig", medoid["pdq_hex"])])

        # Query MIH256 across all active dihedral orientations of the medoid
        cand_best: dict[int, tuple[int, str]] = {}
        for label, q_hex in medoid_dih:
            for hit_id, dist in mih.query(q_hex, max_distance=max_bits):
                if hit_id == medoid_id or hit_id in assigned:
                    continue
                prev = cand_best.get(hit_id)
                if prev is None or dist < prev[0]:
                    cand_best[hit_id] = (dist, label)

        if not cand_best:
            continue

        # Anti-chaining medoid verification: EVERY member is directly <= max_bits from medoid
        assigned.add(medoid_id)
        member_entries: list[dict[str, Any]] = []

        def _entry(mid: int, dist: int, transform: str, is_canonical: bool) -> dict[str, Any]:
            m = by_id[mid]
            sights = store.get_family_sightings(mid)
            handles = sorted({
                s["source_handle"].strip().lstrip("@")
                for s in sights if s.get("source_handle")
            })
            sources = list(dict.fromkeys(
                s.get("source_url") or os.path.basename(s.get("origin_path") or "")
                for s in sights if (s.get("source_url") or s.get("origin_path"))
            ))
            return {
                "media_id":     mid,
                "sha256":       m["sha256"],
                "store_path":   m["store_path"],
                "width":        int(m.get("width") or 0),
                "height":       int(m.get("height") or 0),
                "pdq_quality":  int(m.get("pdq_quality") or 0),
                "distance":     int(dist),
                "similarity":   round(max(0.0, (256.0 - dist) / 256.0), 4),
                "transform":    transform,
                "is_canonical": is_canonical,
                "handles":      handles,
                "sources":      sources[:4],
            }

        member_entries.append(_entry(medoid_id, 0, "orig", True))
        for hit_id, (_dist, _label) in sorted(cand_best.items(), key=lambda kv: (kv[1][0], kv[0])):
            # Double-check against medoid dihedral directly
            ver_dist, ver_label = min_dihedral_distance(by_id[hit_id]["pdq_hex"], medoid_dih)
            if ver_dist > max_bits:
                continue
            assigned.add(hit_id)
            member_entries.append(_entry(hit_id, ver_dist, ver_label, False))

        if len(member_entries) < 2:
            continue

        grp_handles = sorted({h for m in member_entries for h in m["handles"]})
        if len(grp_handles) >= 2:
            max_d = max(m["distance"] for m in member_entries[1:])
            tr = member_entries[1]["transform"]
            src = (member_entries[0]["sources"] or ["vision.db"])[0]
            for i in range(len(grp_handles)):
                for j in range(i + 1, len(grp_handles)):
                    key = (grp_handles[i].lower(), grp_handles[j].lower())
                    if key not in seen_hp:
                        seen_hp.add(key)
                        handle_pairs.append({
                            "handle_a":  grp_handles[i],
                            "handle_b":  grp_handles[j],
                            "distance":  max_d,
                            "transform": tr,
                            "source":    src,
                        })

        groups.append({
            "group_id":       len(groups) + 1,
            "canonical_id":   medoid_id,
            "member_count":   len(member_entries),
            "handles":        grp_handles,
            "has_dihedral":   any(m["transform"] != "orig" for m in member_entries),
            "members":        member_entries,
        })

    _emit_repost_pivots(handle_pairs)

    report = {
        "threshold_spec":    str(threshold),
        "threshold_bits":    max_bits,
        "dihedral":          bool(dihedral),
        "case_name":         case_name,
        "media_evaluated":   len(by_id),
        "groups_count":      len(groups),
        "duplicates_total":  sum(g["member_count"] - 1 for g in groups),
        "groups":            groups,
        "handle_pairs":      handle_pairs,
        "report_path":       "",
    }
    if report_file:
        from analysis.vision.report_html import render_dupes_report_html
        out_p = (
            report_file
            if os.path.isabs(report_file)
            else os.path.join(cfg.reports_dir, os.path.basename(report_file))
        )
        report["report_path"] = render_dupes_report_html(report, out_p)
    return report


def find_incremental_reposts(
    store: VisionStore,
    new_media_ids: list[int],
    *,
    threshold: str | int = "90%",
    dihedral: bool = True,
    config: VisionConfig | None = None,
) -> list[dict[str, Any]]:
    """
    Incremental ``O(|new|)`` near-duplicate check comparing only *new_media_ids*
    against the full historical PDQ index without re-scanning older pairs.
    """
    if not new_media_ids:
        return []
    cfg = config or VisionConfig()
    max_bits = parse_pdq_threshold(threshold)
    new_set = {int(mid) for mid in new_media_ids}

    all_rows = store.list_pdq_media(min_quality=cfg.pdq_quality_min)
    if len(all_rows) < 2:
        return []

    mih = MIH256()
    by_id: dict[int, dict[str, Any]] = {}
    for row in all_rows:
        mid = int(row["id"])
        by_id[mid] = row
        mih.insert(mid, row["pdq_hex"])

    hits: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    handle_pairs: list[dict[str, Any]] = []

    for nid in sorted(new_set):
        mrow = by_id.get(nid)
        if not mrow:
            continue
        dih_list = [("orig", mrow["pdq_hex"])]
        if dihedral and os.path.isfile(mrow.get("store_path") or ""):
            try:
                info = compute_pdq_dihedral(
                    mrow["store_path"],
                    max_bytes=cfg.max_image_bytes,
                    max_pixels=cfg.max_image_pixels,
                )
                if info["dihedral_hexes"]:
                    dih_list = info["dihedral_hexes"]
            except Exception:
                pass

        best_per_other: dict[int, tuple[int, str]] = {}
        for label, q_hex in dih_list:
            for oid, dist in mih.query(q_hex, max_distance=max_bits):
                if oid == nid:
                    continue
                prev = best_per_other.get(oid)
                if prev is None or dist < prev[0]:
                    best_per_other[oid] = (dist, label)

        new_sights = store.get_family_sightings(nid)
        new_handles = {s["source_handle"].strip().lstrip("@") for s in new_sights if s.get("source_handle")}
        for oid, (dist, label) in sorted(best_per_other.items(), key=lambda kv: kv[1][0]):
            pair = (min(nid, oid), max(nid, oid))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            old_sights = store.get_family_sightings(oid)
            old_handles = {s["source_handle"].strip().lstrip("@") for s in old_sights if s.get("source_handle")}
            hits.append({
                "new_media_id":   nid,
                "match_media_id": oid,
                "distance":       dist,
                "transform":      label,
                "new_handles":    sorted(new_handles),
                "match_handles":  sorted(old_handles),
            })
            for ha in new_handles:
                for hb in old_handles:
                    if ha.lower() != hb.lower():
                        handle_pairs.append({
                            "handle_a":  ha,
                            "handle_b":  hb,
                            "distance":  dist,
                            "transform": label,
                            "source":    (old_sights[0].get("source_url") if old_sights else "vision.db") or "vision.db",
                        })

    _emit_repost_pivots(handle_pairs)
    return hits
