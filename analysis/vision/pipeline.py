"""
analysis/vision/pipeline.py — High-level facade orchestrating the tiered
visual intelligence cascade (Tier 1 SHA-256 + EXIF -> Tier 2 PDQ/MIH256 with
high-res promotion -> Tier 3A Face ONNX + clustering -> Tier 3B CLIP INT8).
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

import requests

from analysis.vision.config import VisionConfig
from analysis.vision.exif_forensics import emit_exif_evidence, extract_exif_metadata
from analysis.vision.face_onnx import PureOnnxFaceEngine
from analysis.vision.hashing import (
    compute_pdq,
    decode_canonical_rgb,
    guess_mime_type,
    persist_bytes_to_content_store,
    persist_to_content_store,
    sha256_file,
)
from analysis.vision.keyframes import extract_keyframes_to_store, is_video_path
from analysis.vision.mih import MIH256
from analysis.vision.report_html import render_visual_report_html
from analysis.vision.store import VisionStore
from analysis.vision.workers import (
    encode_clip_image_query,
    encode_clip_text_query,
    process_clip_queue,
    process_face_queue,
    trim_native_memory,
)
from core.logging_setup import get_logger
from core.net_safety import UnsafeURLError, read_bounded_bytes, safe_requests_get

_log = get_logger(__name__)

IMAGE_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".tif",
})

_URL_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}


def _is_url(target: str) -> bool:
    low = (target or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


class VisionPipeline:
    """High-level facade for ingestion, queue processing, search, and reporting."""

    def __init__(self, config: VisionConfig | None = None) -> None:
        self.config = config or VisionConfig()
        self.config.ensure_dirs()
        self.store = VisionStore(self.config.db_path, config=self.config)
        self.mih = MIH256()
        self._hydrated = False

    def _ensure_mih(self) -> MIH256:
        if not self._hydrated:
            self.mih.bulk_load(self.store.load_pdq_candidates(self.config.pdq_quality_min))
            self._hydrated = True
        return self.mih

    def rebuild_mih(self) -> MIH256:
        """Clear and rehydrate the in-memory MIH256 index from SQLite."""
        self.mih.clear()
        self._hydrated = False
        return self._ensure_mih()

    # ------------------------------------------------------------------
    # Tier 1 + Tier 2 Ingestion
    # ------------------------------------------------------------------

    def _next_initial_status(self) -> str:
        if self.config.enable_faces:
            return "PENDING_FACE"
        if self.config.enable_clip:
            return "PENDING_CLIP"
        return "DONE"

    def ingest_file(
        self,
        path: str,
        *,
        case_name: str = "",
        source_url: str = "",
        source_handle: str = "",
        media_kind: str = "image",
        source_video_id: int | None = None,
        timestamp_ms: int | None = None,
        record_exif_evidence: bool = True,
    ) -> dict[str, Any]:
        """
        Ingest one local image or video through Tier 1 (SHA-256 + EXIF) and
        Tier 2 (PDQ + MIH256 + high-res promotion).
        """
        abs_path = os.path.abspath(path)
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"Media file not found: {path}")

        if media_kind == "image" and is_video_path(abs_path):
            return self._ingest_video(
                abs_path,
                case_name=case_name,
                source_url=source_url,
                source_handle=source_handle,
            )

        # Tier 1: Streaming SHA-256 + persistent content store
        sha256_hex = sha256_file(abs_path)
        existing = self.store.get_media_by_sha256(sha256_hex)
        if existing is not None:
            mid = int(existing["id"])
            self.store.record_sighting(
                mid,
                case_name=case_name,
                source_url=source_url,
                source_handle=source_handle,
                origin_path=abs_path,
                source_video_id=source_video_id,
                timestamp_ms=timestamp_ms,
            )
            return {
                "media_id":   mid,
                "sha256":     sha256_hex,
                "store_path": existing["store_path"],
                "tier":       "tier1_exact_dedup",
                "ai_status":  existing["ai_status"],
                "parent_id":  existing["parent_id"],
                "exif":       None,
            }

        sha256_hex, store_path, file_size = persist_to_content_store(
            abs_path, self.config.store_dir, sha256_hex=sha256_hex
        )
        mime_type = guess_mime_type(store_path)

        # Tier 1B: Forensic EXIF / GPS extraction via exifread
        exif = extract_exif_metadata(store_path)
        if record_exif_evidence:
            emit_exif_evidence(
                exif,
                source=source_url or abs_path,
                content_sha256=sha256_hex,
                record_to_case=True,
            )

        # Tier 2: Subsampled canonical RGB decode + 256-bit PDQ + MIH256
        try:
            pdq_info = compute_pdq(
                store_path,
                max_bytes=self.config.max_image_bytes,
                max_pixels=self.config.max_image_pixels,
            )
        except Exception as exc:
            _log.debug("Tier 2 decode failed for %s: %s", store_path, exc)
            mid = self.store.insert_media(
                sha256=sha256_hex,
                store_path=store_path,
                media_kind=media_kind,
                mime_type=mime_type,
                file_size=file_size,
                exif_datetime=exif["exif_datetime"],
                gps_lat=exif["gps_lat"],
                gps_lon=exif["gps_lon"],
                camera_model=exif["camera_model"],
                exif_json=exif["exif_json"],
                ai_status="ERROR_IO",
            )
            self.store.record_sighting(
                mid,
                case_name=case_name,
                source_url=source_url,
                source_handle=source_handle,
                origin_path=abs_path,
                source_video_id=source_video_id,
                timestamp_ms=timestamp_ms,
            )
            return {
                "media_id":   mid,
                "sha256":     sha256_hex,
                "store_path": store_path,
                "tier":       "error_io",
                "ai_status":  "ERROR_IO",
                "parent_id":  None,
                "exif":       exif,
            }

        width = int(pdq_info["width"])
        height = int(pdq_info["height"])
        pdq_hex = pdq_info["pdq_hex"]
        pdq_q = int(pdq_info["pdq_quality"])

        mih = self._ensure_mih()
        parent_id: int | None = None
        ai_status = self._next_initial_status()
        tier = "tier2_novel"
        promoted_old_parent: int | None = None

        if pdq_hex and pdq_q >= self.config.pdq_quality_min:
            hits = mih.query(pdq_hex, max_distance=self.config.pdq_threshold)
            if hits:
                closest_id, dist = hits[0]
                parent_row = self.store.get_media_by_id(closest_id)
                parent_area = (
                    int(parent_row["width"]) * int(parent_row["height"])
                    if parent_row
                    else 0
                )
                new_area = width * height
                if parent_area > 0 and new_area > self.config.highres_area_ratio * parent_area:
                    # High-resolution upgrade: promote new asset so faces missed
                    # on an earlier low-res thumbnail are extracted by Tier 3A.
                    promoted_old_parent = closest_id
                    tier = f"tier2_highres_promotion(dist={dist})"
                else:
                    parent_id = closest_id
                    ai_status = "LINKED_BY_PDQ"
                    tier = f"tier2_pdq_linked(dist={dist})"

        mid = self.store.insert_media(
            sha256=sha256_hex,
            store_path=store_path,
            media_kind=media_kind,
            mime_type=mime_type,
            file_size=file_size,
            width=width,
            height=height,
            pdq_hex=pdq_hex,
            pdq_quality=pdq_q,
            parent_id=parent_id,
            exif_datetime=exif["exif_datetime"],
            gps_lat=exif["gps_lat"],
            gps_lon=exif["gps_lon"],
            camera_model=exif["camera_model"],
            exif_json=exif["exif_json"],
            ai_status=ai_status,
        )
        self.store.record_sighting(
            mid,
            case_name=case_name,
            source_url=source_url,
            source_handle=source_handle,
            origin_path=abs_path,
            source_video_id=source_video_id,
            timestamp_ms=timestamp_ms,
        )

        if promoted_old_parent is not None:
            self.store.promote_highres_parent(promoted_old_parent, mid)
            mih.remove(promoted_old_parent)
            mih.insert(mid, pdq_hex)
        elif parent_id is None and pdq_hex and pdq_q >= self.config.pdq_quality_min:
            mih.insert(mid, pdq_hex)

        return {
            "media_id":    mid,
            "sha256":      sha256_hex,
            "store_path":  store_path,
            "width":       width,
            "height":      height,
            "pdq_hex":     pdq_hex,
            "pdq_quality": pdq_q,
            "tier":        tier,
            "ai_status":   ai_status,
            "parent_id":   parent_id,
            "exif":        exif,
        }

    def _ingest_video(
        self,
        video_path: str,
        *,
        case_name: str = "",
        source_url: str = "",
        source_handle: str = "",
    ) -> dict[str, Any]:
        """Store video provenance and sample bounded scene-change keyframes."""
        sha = sha256_file(video_path)
        existing = self.store.get_media_by_sha256(sha)
        if existing is not None:
            video_id = int(existing["id"])
            store_path = existing["store_path"]
        else:
            sha, store_path, file_size = persist_to_content_store(
                video_path, self.config.store_dir, sha256_hex=sha
            )
            video_id = self.store.insert_media(
                sha256=sha,
                store_path=store_path,
                media_kind="video",
                mime_type=guess_mime_type(store_path),
                file_size=file_size,
                ai_status="DONE",
            )
        self.store.record_sighting(
            video_id,
            case_name=case_name,
            source_url=source_url,
            source_handle=source_handle,
            origin_path=video_path,
        )
        keyframes = extract_keyframes_to_store(
            store_path,
            self.config.store_dir,
            max_keyframes=self.config.max_keyframes,
            scene_threshold=self.config.scene_threshold,
            fallback_interval_s=self.config.fallback_interval_s,
            max_height=self.config.keyframe_max_height,
        )
        kf_results = [
            self.ingest_file(
                kf["store_path"],
                case_name=case_name,
                source_url=source_url,
                source_handle=source_handle,
                media_kind="keyframe",
                source_video_id=video_id,
                timestamp_ms=kf["timestamp_ms"],
                record_exif_evidence=False,
            )
            for kf in keyframes
        ]
        return {
            "media_id":        video_id,
            "sha256":          sha,
            "store_path":      store_path,
            "tier":            "video_keyframes",
            "ai_status":       "DONE",
            "keyframes_count": len(kf_results),
            "keyframes":       kf_results,
        }

    def ingest_url(
        self,
        url: str,
        *,
        case_name: str = "",
        source_handle: str = "",
    ) -> dict[str, Any]:
        """SSRF-safe download of a remote image URL into the store and cascade."""
        resp = None
        try:
            resp = safe_requests_get(
                requests.get, url, headers=_URL_HEADERS, timeout=20, stream=True
            )
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            if ctype and not (ctype.startswith("image/") or ctype.startswith("video/")):
                raise ValueError(f"Unsupported remote content-type '{ctype}' for {url}")
            raw = read_bounded_bytes(resp, self.config.max_image_bytes)
        except UnsafeURLError:
            raise
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()

        ext = os.path.splitext(urlparse(url).path)[1].lower()
        if not ext:
            ext = ".jpg" if "jpeg" in ctype else (".png" if "png" in ctype else ".webp")
        _, store_path, _ = persist_bytes_to_content_store(raw, self.config.store_dir, ext=ext)
        return self.ingest_file(
            store_path,
            case_name=case_name,
            source_url=url,
            source_handle=source_handle,
        )

    def ingest_directory(
        self,
        directory: str,
        *,
        case_name: str = "",
        source_handle: str = "",
        recursive: bool = True,
    ) -> dict[str, Any]:
        """Walk *directory* and ingest all recognised images and videos."""
        if not os.path.isdir(directory):
            raise NotADirectoryError(f"Directory not found: {directory}")

        ingested: list[dict[str, Any]] = []
        errors: list[str] = []
        walker = os.walk(directory) if recursive else [(directory, [], os.listdir(directory))]
        for root, _, files in walker:
            for name in sorted(files):
                ext = os.path.splitext(name)[1].lower()
                if ext not in IMAGE_EXTENSIONS and not is_video_path(name):
                    continue
                full = os.path.join(root, name)
                if not os.path.isfile(full):
                    continue
                try:
                    ingested.append(
                        self.ingest_file(
                            full, case_name=case_name, source_handle=source_handle
                        )
                    )
                except Exception as exc:
                    errors.append(f"{full}: {exc}")

        return {
            "total":    len(ingested),
            "errors":   errors,
            "ingested": ingested,
        }

    def ingest_path_or_url(
        self,
        target: str,
        *,
        case_name: str = "",
        source_handle: str = "",
    ) -> dict[str, Any]:
        """Dispatch ingestion for a single file, directory, or remote URL."""
        cleaned = (target or "").strip()
        if _is_url(cleaned):
            res = self.ingest_url(cleaned, case_name=case_name, source_handle=source_handle)
            return {"total": 1, "errors": [], "ingested": [res]}
        if os.path.isdir(cleaned):
            return self.ingest_directory(cleaned, case_name=case_name, source_handle=source_handle)
        res = self.ingest_file(cleaned, case_name=case_name, source_handle=source_handle)
        return {"total": 1, "errors": [], "ingested": [res]}

    # ------------------------------------------------------------------
    # Tier 3 Sequential Queue Processing
    # ------------------------------------------------------------------

    def process_queues(
        self,
        *,
        face_engine: Any = None,
        clip_embedder: Any = None,
    ) -> dict[str, Any]:
        """
        Execute Tier 3A (Face Biometrics) strictly BEFORE Tier 3B (CLIP INT8).
        When ``config.use_subprocesses`` is True, Tier 3A's child process exits
        completely before Tier 3B spawns.
        """
        face_stats = (
            process_face_queue(self.config, engine=face_engine)
            if self.config.enable_faces
            else {"processed": 0, "faces_found": 0, "errors": 0}
        )
        clip_stats = (
            process_clip_queue(self.config, embedder=clip_embedder)
            if self.config.enable_clip
            else {"processed": 0, "errors": 0}
        )
        return {"face": face_stats, "clip": clip_stats}

    # ------------------------------------------------------------------
    # Search & Reporting
    # ------------------------------------------------------------------

    def _resolve_query_image_path(self, target: str) -> str:
        if _is_url(target):
            resp = None
            try:
                resp = safe_requests_get(
                    requests.get, target, headers=_URL_HEADERS, timeout=20, stream=True
                )
                resp.raise_for_status()
                raw = read_bounded_bytes(resp, self.config.max_image_bytes)
            finally:
                if resp is not None and hasattr(resp, "close"):
                    resp.close()
            ext = os.path.splitext(urlparse(target).path)[1].lower() or ".jpg"
            _, path, _ = persist_bytes_to_content_store(raw, self.config.store_dir, ext=ext)
            return path
        if not os.path.isfile(target):
            raise FileNotFoundError(f"Query image not found: {target}")
        return os.path.abspath(target)

    def search_text(
        self,
        query: str,
        *,
        top_k: int = 10,
        case_name: str = "",
        text_embedder: Any = None,
    ) -> list[dict[str, Any]]:
        """Natural-language cross-modal search over CLIP visual embeddings."""
        q_vec = encode_clip_text_query(query, self.config, embedder=text_embedder)
        return self.store.search_clip_knn(q_vec, top_k=top_k, case_name=case_name)

    def search_image(
        self,
        target: str,
        *,
        top_k: int = 10,
        pdq_max_distance: int = 36,
        case_name: str = "",
        vision_embedder: Any = None,
    ) -> dict[str, Any]:
        """Hybrid visual lookup combining SHA-256, PDQ/MIH256, and CLIP KNN."""
        img_path = self._resolve_query_image_path(target)
        sha = sha256_file(img_path)
        exact = self.store.get_media_by_sha256(sha)
        exact_hits = []
        if exact is not None:
            exact_hits.append({
                "media_id":   int(exact["id"]),
                "sha256":     exact["sha256"],
                "store_path": exact["store_path"],
                "sightings":  self.store.get_family_sightings(int(exact["id"])),
            })

        pdq_hits: list[dict[str, Any]] = []
        pdq_info = compute_pdq(
            img_path,
            max_bytes=self.config.max_image_bytes,
            max_pixels=self.config.max_image_pixels,
        )
        if pdq_info["pdq_hex"]:
            mih = self._ensure_mih()
            for mid, dist in mih.query(pdq_info["pdq_hex"], max_distance=pdq_max_distance)[:top_k]:
                row = self.store.get_media_by_id(mid)
                if not row:
                    continue
                sightings = self.store.get_family_sightings(mid)
                if case_name and not any(s.get("case_name") == case_name for s in sightings):
                    continue
                pdq_hits.append({
                    "media_id":   mid,
                    "distance":   dist,
                    "similarity": round(1.0 - (dist / 256.0), 4),
                    "sha256":     row["sha256"],
                    "store_path": row["store_path"],
                    "sightings":  sightings,
                })

        clip_hits: list[dict[str, Any]] = []
        if self.config.enable_clip or vision_embedder is not None:
            try:
                q_vec = encode_clip_image_query(img_path, self.config, embedder=vision_embedder)
                clip_hits = self.store.search_clip_knn(q_vec, top_k=top_k, case_name=case_name)
            except ImportError:
                clip_hits = []

        return {
            "query_path": img_path,
            "sha256":     sha,
            "exact":      exact_hits,
            "pdq":        pdq_hits,
            "semantic":   clip_hits,
        }

    def search_face(
        self,
        target: str,
        *,
        top_k: int = 10,
        case_name: str = "",
        face_engine: Any = None,
    ) -> dict[str, Any]:
        """Biometric face search returning calibrated ``high`` and ``medium`` matches."""
        img_path = self._resolve_query_image_path(target)
        rgb, _, _ = decode_canonical_rgb(
            img_path,
            max_bytes=self.config.max_image_bytes,
            max_pixels=self.config.max_image_pixels,
        )
        owned = face_engine is None
        if owned:
            face_engine = PureOnnxFaceEngine(
                models_dir=self.config.models_dir,
                profile=self.config.face_profile,
                det_size=self.config.det_size,
                det_score_min=self.config.det_score_min,
                nms_iou=self.config.nms_iou,
                intra_op_threads=self.config.intra_op_threads,
                inter_op_threads=self.config.inter_op_threads,
            )
        try:
            detected = face_engine.extract_faces(rgb)
        finally:
            if owned and hasattr(face_engine, "close"):
                face_engine.close()
                trim_native_memory()

        query_results: list[dict[str, Any]] = []
        for idx, face in enumerate(detected):
            hits = self.store.search_faces_knn(
                face["embedding"],
                top_k=top_k,
                case_name=case_name,
                high_sim=self.config.face_high_sim,
                medium_sim=self.config.face_medium_sim,
            )
            relevant = [h for h in hits if h["similarity"] >= self.config.face_medium_sim]
            query_results.append({
                "query_face_index": idx,
                "bbox":             face["bbox"],
                "det_score":        face["det_score"],
                "high_matches":     [h for h in relevant if h["confidence"] == "high"],
                "medium_matches":   [h for h in relevant if h["confidence"] == "medium"],
                "matches":          relevant,
            })

        return {
            "query_path":  img_path,
            "faces_found": len(detected),
            "results":     query_results,
        }

    def list_clusters(self, *, case_name: str = "", min_members: int = 1) -> list[dict[str, Any]]:
        """List recurring or all face clusters from ``vision.db``."""
        return self.store.list_clusters(case_name=case_name, min_members=min_members)

    def export_report(
        self,
        filename: str = "vision_report.html",
        *,
        case_name: str = "",
        title: str = "ScannUs Visual Intelligence Report",
        search_results: list[dict[str, Any]] | None = None,
    ) -> str:
        """Render an offline self-contained HTML forensic report under ``DIR_REPORTS``."""
        target = (
            filename
            if os.path.isabs(filename)
            else os.path.join(self.config.reports_dir, os.path.basename(filename))
        )
        return render_visual_report_html(
            self.store,
            target,
            case_name=case_name,
            title=title,
            search_results=search_results,
        )

    def search_web_faces(
        self,
        target: str,
        *,
        hint: str = "",
        engines: list[str] | None = None,
        max_probes: int = 3,
        max_pages: int = 25,
        max_total_images: int = 80,
        include_hub: bool = False,
        use_browser_fallback: bool = True,
        case_name: str = "",
        report_file: str = "",
        persist_hits: bool = True,
        face_engine: Any = None,
    ) -> dict[str, Any]:
        """
        Discover web appearances of a local photo, directory, URL, or
        ``cluster:<id>`` and verify every candidate locally with ArcFace + PDQ.
        """
        from analysis.vision.web_search import WebFaceHunter

        hunter = WebFaceHunter(self.config, self.store, face_engine=face_engine)
        return hunter.hunt(
            target,
            hint=hint,
            engines=engines,
            max_probes=max_probes,
            max_pages=max_pages,
            max_total_images=max_total_images,
            include_hub=include_hub,
            use_browser_fallback=use_browser_fallback,
            case_name=case_name,
            report_file=report_file,
            persist_hits=persist_hits,
        )

    def analyze_associates(
        self,
        target: str,
        *,
        case_name: str = "",
        min_shared: int = 1,
        report_file: str = "",
        face_engine: Any = None,
    ) -> dict[str, Any]:
        """Logical-event sociometric co-occurrence analysis for a cluster or photo."""
        from analysis.vision.sociometrics import analyze_person_associates

        return analyze_person_associates(
            self.store,
            target,
            config=self.config,
            case_name=case_name,
            min_shared=min_shared,
            face_engine=face_engine,
            report_file=report_file,
        )

    def compare_images(
        self,
        target_a: str,
        target_b: str,
        *,
        report_file: str = "",
        face_engine: Any = None,
        clip_engine: Any = None,
    ) -> dict[str, Any]:
        """Direct 1:1 SHA-256 + PDQ Dihedral + ArcFace (+ 0-face CLIP) comparison."""
        from analysis.vision.compare import compare_images_biometric

        return compare_images_biometric(
            target_a,
            target_b,
            config=self.config,
            face_engine=face_engine,
            clip_engine=clip_engine,
            report_file=report_file,
        )

    def crawl_domain_faces(
        self,
        url: str,
        *,
        target: str = "",
        max_depth: int = 2,
        max_pages: int = 30,
        max_total_images: int = 80,
        include_subdomains: bool = False,
        ignore_robots: bool = False,
        case_name: str = "",
        report_file: str = "",
        face_engine: Any = None,
    ) -> dict[str, Any]:
        """Crawl a domain (robots/sitemap/BFS) to hunt for a target or index faces."""
        from analysis.vision.domain_crawler import DomainFaceCrawler

        crawler = DomainFaceCrawler(self.config, self.store, face_engine=face_engine)
        return crawler.crawl_domain(
            url,
            target=target,
            max_depth=max_depth,
            max_pages=max_pages,
            max_total_images=max_total_images,
            include_subdomains=include_subdomains,
            ignore_robots=ignore_robots,
            case_name=case_name,
            report_file=report_file,
        )

    def crawl_rss_faces(
        self,
        feed_url_or_file: str,
        *,
        target: str = "",
        max_entries_per_feed: int = 25,
        max_total_images: int = 80,
        case_name: str = "",
        report_file: str = "",
        face_engine: Any = None,
    ) -> dict[str, Any]:
        """Crawl RSS/Atom feed(s) to hunt for a target or index faces."""
        from analysis.vision.domain_crawler import DomainFaceCrawler

        crawler = DomainFaceCrawler(self.config, self.store, face_engine=face_engine)
        return crawler.crawl_rss(
            feed_url_or_file,
            target=target,
            max_entries_per_feed=max_entries_per_feed,
            max_total_images=max_total_images,
            case_name=case_name,
            report_file=report_file,
        )

    def watch_add(
        self,
        target: str,
        *,
        label: str = "",
        notes: str = "",
        face_engine: Any = None,
    ) -> dict[str, Any]:
        from analysis.vision.watchlist import add_to_watchlist
        return add_to_watchlist(
            self.store, target, label=label, notes=notes, config=self.config, face_engine=face_engine
        )

    def watch_list(self, *, include_dismissed: bool = False) -> dict[str, Any]:
        return {
            "targets": self.store.list_watchlist_targets(active_only=True),
            "hits":    self.store.list_watchlist_hits(include_dismissed=include_dismissed),
        }

    def watch_remove(self, target_id: int) -> bool:
        return self.store.remove_watchlist_target(target_id)

    def watch_review(self, hit_id: int, decision: str) -> bool:
        return self.store.review_watchlist_hit(hit_id, decision)

    def label_cluster(self, cluster_id: int, label: str) -> bool:
        from analysis.vision.watchlist import label_cluster
        return label_cluster(self.store, cluster_id, label)

    def merge_clusters(self, keep_id: int, drop_id: int) -> dict[str, Any]:
        from analysis.vision.watchlist import merge_face_clusters
        return merge_face_clusters(self.store, keep_id, drop_id)

    def exclude_face(self, face_id: int) -> dict[str, Any]:
        from analysis.vision.watchlist import exclude_face_from_cluster
        return exclude_face_from_cluster(self.store, face_id)

    def find_near_duplicates(
        self,
        *,
        threshold: str | int = "90%",
        dihedral: bool = True,
        case_name: str = "",
        report_file: str = "",
    ) -> dict[str, Any]:
        """Non-destructive forensic near-duplicate clustering via MIH256 + D4 dihedral."""
        from analysis.vision.dupes import cluster_near_duplicates
        return cluster_near_duplicates(
            self.store,
            threshold=threshold,
            dihedral=dihedral,
            case_name=case_name,
            config=self.config,
            report_file=report_file,
        )

    def find_incremental_reposts(
        self,
        new_media_ids: list[int],
        *,
        threshold: str | int = "90%",
        dihedral: bool = True,
    ) -> list[dict[str, Any]]:
        """O(|new|) incremental repost check for newly ingested media IDs."""
        from analysis.vision.dupes import find_incremental_reposts
        return find_incremental_reposts(
            self.store, new_media_ids, threshold=threshold, dihedral=dihedral, config=self.config
        )

    def prune_missing_media(self) -> dict[str, int]:
        """Purge orphaned media rows whose store files no longer exist on disk."""
        res = self.store.prune_missing_media()
        self.rebuild_mih()
        return res

    def merge_external_db(self, src_db_path: str) -> dict[str, int]:
        """Merge an external vision.db (read-only) using hardlink-first blob transfer."""
        res = self.store.merge_external_db(src_db_path, config=self.config)
        self.rebuild_mih()
        return res
