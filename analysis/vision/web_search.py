"""
analysis/vision/web_search.py — Two-part Web Facial Discovery and Local
Biometric Verification engine (``WebFaceHunter``).

Candidate discovery queries configured reverse-image upload backends (Yandex
CBIR, SerpApi Google Lens, Bing Visual Search, TinEye) alongside contextual
OSINT search engines (Tavily ``include_images=True``, Exa, Brave Images,
DuckDuckGo, and ``FindingsHub``).

Local verification fetches candidate web images through SSRF-guarded,
rate-limited HTTP requests and evaluates each image locally via cryptographic
SHA-256, 256-bit PDQ Dihedral (D4), and ``PureOnnxFaceEngine`` ArcFace
embeddings (with a sequential CLIP visual fallback when the reference image
contains zero faces). Visually similar false positives are discarded before
persisting verified matches and extracted ``@handles``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import numpy as np
import requests
from bs4 import BeautifulSoup
from PIL import Image

from analysis.profile_extractor import extract_handle_from_url
from analysis.vision.clustering import (
    bytes_to_vec,
    classify_face_similarity,
    compute_centroid,
    cosine_similarity,
    l2_normalize,
)
from analysis.vision.config import VisionConfig, chmod_private_file, ensure_private_dir
from analysis.vision.face_onnx import PureOnnxFaceEngine, save_face_crop
from analysis.vision.hashing import (
    compute_pdq,
    compute_pdq_dihedral,
    decode_canonical_rgb,
    guess_mime_type,
    min_dihedral_distance,
    persist_bytes_to_content_store,
    sha256_file,
)
from analysis.vision.mih import hamming_distance_hex
from analysis.vision.report_html import render_web_hunt_report_html
from analysis.vision.store import VisionStore
from analysis.vision.workers import trim_native_memory
from core import state
from core.findings import get_hub
from core.logging_setup import get_logger
from core.net_safety import (
    MAX_HTML_BYTES,
    UnsafeURLError,
    read_bounded_bytes,
    read_bounded_text,
    safe_requests_get,
)
from core.throttle import get_bucket
from search.reverse_image_engines import discover_reverse_image_candidates
from search.web_image_discovery import discover_hint_image_candidates

_log = get_logger(__name__)

_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"})
_MIN_CANDIDATE_BYTES = 5 * 1024
_MAX_CANDIDATE_BYTES = 8 * 1024 * 1024
_PDQ_REPOST_MAX_DIST = 31

_FETCH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,image/*;q=0.9,*/*;q=0.8",
}

_IMAGE_MAGIC = (
    b"\xff\xd8\xff",       # JPEG
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"RIFF",               # WebP (RIFF....WEBP)
    b"GIF8",               # GIF
    b"BM",                 # BMP
)


def _is_url(val: str) -> bool:
    low = (val or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _looks_like_raster_image(raw: bytes, content_type: str = "") -> bool:
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype == "image/svg+xml" or ctype == "image/x-icon":
        return False
    if any(raw.startswith(sig) for sig in _IMAGE_MAGIC):
        if raw.startswith(b"RIFF") and len(raw) >= 12 and raw[8:12] != b"WEBP":
            return False
        return True
    return ctype.startswith("image/")


def _ext_from_bytes_or_url(raw: bytes, url: str) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith(b"\x89PNG"):
        return ".png"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return ".webp"
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    return ext if ext in _IMAGE_EXTS else ".jpg"


def make_padded_portrait_crop(
    rgb_img: np.ndarray,
    bbox: list[float],
    out_path: str,
    *,
    scale: float = 2.2,
) -> str:
    """
    Save an expanded portrait crop (``scale`` × face bbox) around the target
    face so visual search engines receive hair/shoulders context without room
    background clutter.
    """
    h, w = rgb_img.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in bbox]
    bw = max(1.0, x2 - x1)
    bh = max(1.0, y2 - y1)
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    side = max(bw, bh) * float(scale)
    nx1 = max(0, int(round(cx - side / 2.0)))
    ny1 = max(0, int(round(cy - side * 0.45)))
    nx2 = min(w, int(round(cx + side / 2.0)))
    ny2 = min(h, int(round(cy + side * 0.55)))
    cropped = rgb_img[ny1:ny2, nx1:nx2]
    if cropped.size == 0:
        cropped = rgb_img
    ensure_private_dir(os.path.dirname(os.path.abspath(out_path)))
    Image.fromarray(cropped, mode="RGB").save(out_path, format="JPEG", quality=90)
    chmod_private_file(out_path)
    return out_path


_CSS_URL_RE = re.compile(r'url\(\s*["\']?([^"\')\s]+)["\']?\s*\)', re.IGNORECASE)


def _extract_page_published_at(soup: BeautifulSoup) -> str:
    """Extract publication timestamp from OpenGraph, JSON-LD, or ``<time>`` tags."""
    for prop in ("article:published_time", "og:updated_time", "publish_date", "date"):
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            return str(tag["content"]).strip()[:40]
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_txt = (script.string or script.get_text() or "").strip()
        if not raw_txt:
            continue
        try:
            payload = json.loads(raw_txt)
        except ValueError:
            continue
        for obj in (payload if isinstance(payload, list) else [payload]):
            if isinstance(obj, dict):
                for key in ("datePublished", "uploadDate", "dateCreated", "dateModified"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()[:40]
    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag and time_tag.get("datetime"):
        return str(time_tag["datetime"]).strip()[:40]
    return ""


def _nearby_img_caption(img_tag: Any) -> str:
    """Collect ``alt``, ``title``, ancestor ``<figcaption>``, or brief nearby text."""
    parts: list[str] = []
    alt = str(img_tag.get("alt") or img_tag.get("title") or "").strip()
    if alt:
        parts.append(alt)
    fig = img_tag.find_parent("figure")
    if fig:
        cap = fig.find("figcaption")
        if cap:
            txt = " ".join(cap.get_text(" ", strip=True).split())
            if txt and txt not in parts:
                parts.append(txt)
    if not parts:
        parent = img_tag.parent
        if parent is not None:
            txt = " ".join(parent.get_text(" ", strip=True).split())
            if 4 <= len(txt) <= 220:
                parts.append(txt)
    return " · ".join(parts)[:200]


def extract_rich_images_from_html(
    html: str,
    base_url: str,
    *,
    max_images: int = 6,
) -> list[dict[str, str]]:
    """
    Extract primary raster images **and forensic page context** from *html*:
    ``og:image``, ``twitter:image``, JSON-LD ``image``, content ``<img>`` tags,
    and inline/embedded CSS ``background-image: url(...)`` (never fetching
    external stylesheets).

    Each item is ``{url, alt, caption, published_at}``.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    published_at = _extract_page_published_at(soup)
    found: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(raw_url: str, *, alt: str = "", caption: str = "") -> None:
        if len(found) >= max_images or not raw_url:
            return
        cleaned = raw_url.strip()
        if cleaned.startswith(("data:", "blob:", "javascript:")):
            return
        full = urljoin(base_url, cleaned)
        if not full.startswith(("http://", "https://")) or full in seen:
            return
        low_path = urlparse(full).path.lower()
        if low_path.endswith((".svg", ".ico", ".gif", ".woff", ".woff2", ".ttf", ".eot", ".css", ".js")):
            return
        seen.add(full)
        found.append({
            "url":          full,
            "alt":          alt[:160],
            "caption":      (caption or alt)[:200],
            "published_at": published_at,
        })

    # 1. OpenGraph & Twitter Card meta images
    og_desc_tag = soup.find("meta", attrs={"property": "og:description"}) or soup.find(
        "meta", attrs={"name": "description"}
    )
    og_desc = str(og_desc_tag.get("content") or "").strip()[:180] if og_desc_tag else ""
    for prop in ("og:image", "og:image:secure_url", "twitter:image", "twitter:image:src"):
        for tag in soup.find_all("meta", attrs={"property": prop}) + soup.find_all(
            "meta", attrs={"name": prop}
        ):
            if tag.get("content"):
                _add(str(tag["content"]), caption=og_desc)

    # 2. JSON-LD image fields
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_txt = (script.string or script.get_text() or "").strip()
        if not raw_txt:
            continue
        try:
            payload = json.loads(raw_txt)
        except ValueError:
            continue
        items = payload if isinstance(payload, list) else [payload]
        for obj in items:
            if not isinstance(obj, dict):
                continue
            ld_cap = str(obj.get("headline") or obj.get("name") or obj.get("caption") or "").strip()[:180]
            img_field = obj.get("image")
            if isinstance(img_field, str):
                _add(img_field, caption=ld_cap)
            elif isinstance(img_field, dict) and isinstance(img_field.get("url"), str):
                _add(img_field["url"], caption=str(img_field.get("caption") or ld_cap))
            elif isinstance(img_field, list):
                for entry in img_field[:3]:
                    if isinstance(entry, str):
                        _add(entry, caption=ld_cap)
                    elif isinstance(entry, dict) and isinstance(entry.get("url"), str):
                        _add(entry["url"], caption=str(entry.get("caption") or ld_cap))

    # 3. Content <img> tags (skip tiny declared icons)
    for img in soup.find_all("img"):
        if len(found) >= max_images:
            break
        try:
            w = int(str(img.get("width") or "0").rstrip("px"))
            h = int(str(img.get("height") or "0").rstrip("px"))
            if (0 < w < 48) or (0 < h < 48):
                continue
        except ValueError:
            pass
        alt_txt = str(img.get("alt") or "").strip()
        cap_txt = _nearby_img_caption(img)
        srcset = img.get("srcset")
        if srcset:
            parts = [p.strip().split()[0] for p in str(srcset).split(",") if p.strip()]
            if parts:
                _add(parts[-1], alt=alt_txt, caption=cap_txt)
        for attr in ("src", "data-src", "data-lazy-src", "data-original"):
            val = img.get(attr)
            if val:
                _add(str(val), alt=alt_txt, caption=cap_txt)

    # 4. Inline style="background-image: url(...)" & embedded <style> blocks
    # (Strictly local HTML parse — never fetches external .css URLs or disables TLS)
    if len(found) < max_images:
        for el in soup.find_all(attrs={"style": True}):
            if len(found) >= max_images:
                break
            style_val = str(el.get("style") or "")
            if "url(" not in style_val.lower():
                continue
            el_txt = " ".join(el.get_text(" ", strip=True).split())[:160]
            for m in _CSS_URL_RE.finditer(style_val):
                _add(m.group(1), caption=el_txt)

    if len(found) < max_images:
        for st in soup.find_all("style"):
            if len(found) >= max_images:
                break
            css_txt = st.string or st.get_text() or ""
            if "url(" not in css_txt.lower():
                continue
            for m in _CSS_URL_RE.finditer(css_txt):
                cand_u = m.group(1)
                low_p = urlparse(cand_u).path.lower()
                if any(low_p.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp")):
                    _add(cand_u)
    return found


def extract_images_from_html(
    html: str,
    base_url: str,
    *,
    max_images: int = 6,
) -> list[str]:
    """
    Extract primary raster image URLs from an HTML page, prioritising
    ``og:image``, ``twitter:image``, JSON-LD ``image``, content ``<img>``
    tags, and inline/embedded CSS ``url(...)`` backgrounds.
    """
    return [item["url"] for item in extract_rich_images_from_html(html, base_url, max_images=max_images)]


@dataclass
class ReferenceSignature:
    """Multi-photo biometric & perceptual signature representing the target."""
    source_label: str
    reference_paths: list[str] = field(default_factory=list)
    reference_sha256s: set[str] = field(default_factory=set)
    reference_pdqs: list[tuple[str, str]] = field(default_factory=list)
    reference_dihedral_pdqs: list[tuple[list[tuple[str, str]], str]] = field(default_factory=list)
    centroid: np.ndarray | None = None
    gallery_embeddings: list[np.ndarray] = field(default_factory=list)
    gallery_crops: list[str] = field(default_factory=list)
    probe_paths: list[str] = field(default_factory=list)
    probe_url: str = ""


class WebFaceHunter:
    """
    Coordinates online visual candidate discovery and local ONNX ArcFace +
    256-bit PDQ Dihedral biometric verification to filter false positives.
    """

    def __init__(
        self,
        config: VisionConfig | None = None,
        store: VisionStore | None = None,
        *,
        face_engine: Any = None,
    ) -> None:
        self.config = config or VisionConfig()
        self.config.ensure_dirs()
        self.store = store or VisionStore(self.config.db_path, config=self.config)
        self._injected_engine = face_engine

    def _acquire_engine(self) -> tuple[Any, bool]:
        if self._injected_engine is not None:
            return self._injected_engine, False
        eng = PureOnnxFaceEngine(
            models_dir=self.config.models_dir,
            profile=self.config.face_profile,
            det_size=self.config.det_size,
            det_score_min=self.config.det_score_min,
            nms_iou=self.config.nms_iou,
            intra_op_threads=self.config.intra_op_threads,
            inter_op_threads=self.config.inter_op_threads,
        )
        return eng, True

    @staticmethod
    def _release_engine(engine: Any, owned: bool) -> None:
        if owned and engine is not None:
            if hasattr(engine, "close"):
                engine.close()
            del engine
            trim_native_memory()

    # ------------------------------------------------------------------
    # Reference Signature Extraction
    # ------------------------------------------------------------------

    def build_reference_signature(
        self,
        target: str,
        *,
        max_probes: int = 3,
        work_dir: str,
        engine: Any = None,
    ) -> ReferenceSignature:
        """
        Build a combined PDQ + ArcFace reference signature from a local photo,
        folder of photos, public image URL, or ``cluster:<id>`` in ``vision.db``.
        """
        cleaned = (target or "").strip()
        if not cleaned:
            raise ValueError("Target path, URL, or cluster:<id> cannot be empty.")

        # Mode 1: Existing cluster:<id> in vision.db
        if cleaned.lower().startswith("cluster:"):
            cid = int(cleaned.split(":", 1)[1].strip())
            return self._signature_from_cluster(cid, max_probes=max_probes, work_dir=work_dir)

        # Mode 2: Public image URL
        probe_url = ""
        image_paths: list[str] = []
        if _is_url(cleaned):
            probe_url = cleaned
            raw = self._fetch_image_bytes(cleaned)
            if not raw:
                raise RuntimeError(f"Could not download reference image URL: {cleaned}")
            ext = _ext_from_bytes_or_url(raw, cleaned)
            local_ref = os.path.join(work_dir, f"url_ref{ext}")
            with open(local_ref, "wb") as fh:
                fh.write(raw)
            chmod_private_file(local_ref)
            image_paths = [local_ref]
        elif os.path.isdir(cleaned):
            for root, _, files in os.walk(cleaned):
                for name in sorted(files):
                    if os.path.splitext(name)[1].lower() in _IMAGE_EXTS:
                        image_paths.append(os.path.join(root, name))
            if not image_paths:
                raise ValueError(f"No supported images found in directory: {cleaned}")
        elif os.path.isfile(cleaned):
            image_paths = [os.path.abspath(cleaned)]
        else:
            raise FileNotFoundError(f"Reference target not found: {cleaned}")

        sig = ReferenceSignature(
            source_label=cleaned,
            reference_paths=list(image_paths),
            probe_url=probe_url,
        )

        # Extract SHA-256, PDQ, and all faces across reference photos
        ref_faces: list[dict[str, Any]] = []
        owned = False
        if engine is None:
            engine, owned = self._acquire_engine()
        try:
            for p_idx, path in enumerate(image_paths):
                sha = sha256_file(path)
                sig.reference_sha256s.add(sha)
                pdq_info = compute_pdq_dihedral(
                    path,
                    max_bytes=self.config.max_image_bytes,
                    max_pixels=self.config.max_image_pixels,
                )
                if pdq_info["pdq_hex"] and pdq_info["pdq_quality"] >= self.config.pdq_quality_min:
                    sig.reference_pdqs.append((pdq_info["pdq_hex"], os.path.basename(path)))
                    if pdq_info.get("dihedral_hexes"):
                        sig.reference_dihedral_pdqs.append(
                            (pdq_info["dihedral_hexes"], os.path.basename(path))
                        )

                rgb, _, _ = decode_canonical_rgb(
                    path,
                    max_bytes=self.config.max_image_bytes,
                    max_pixels=self.config.max_image_pixels,
                )
                faces = engine.extract_faces(rgb)
                for f_idx, f in enumerate(faces):
                    bx1, by1, bx2, by2 = f["bbox"]
                    area = max(1.0, (bx2 - bx1) * (by2 - by1))
                    crop_path = os.path.join(
                        self.config.crops_dir, f"ref_{sha[:12]}_f{f_idx}.jpg"
                    )
                    save_face_crop(f["aligned_rgb"], crop_path)
                    emb = l2_normalize(f["embedding"])
                    # Average original and horizontally mirrored aligned embeddings so
                    # cropped-and-mirrored portraits retain high cosine similarity without
                    # doubling stored gallery vectors.
                    if hasattr(engine, "embed_aligned_crop") and f.get("aligned_rgb") is not None:
                        try:
                            emb_fl = engine.embed_aligned_crop(
                                np.ascontiguousarray(np.fliplr(f["aligned_rgb"]))
                            )
                            emb = l2_normalize(emb + l2_normalize(emb_fl))
                        except Exception:
                            pass
                    ref_faces.append({
                        "path":      path,
                        "pdq_hex":   pdq_info["pdq_hex"],
                        "det_score": float(f["det_score"]),
                        "area":      area,
                        "bbox":      f["bbox"],
                        "embedding": emb,
                        "crop_path": crop_path,
                        "rgb":       rgb if p_idx < 12 else None,
                    })
        finally:
            self._release_engine(engine, owned)

        if ref_faces:
            dominant = self._select_dominant_person_faces(ref_faces)
            sig.gallery_embeddings = [f["embedding"] for f in dominant]
            sig.gallery_crops = [f["crop_path"] for f in dominant]
            sig.centroid = compute_centroid(sig.gallery_embeddings)

            # Pick top-K sharpest diverse full photos + 1 padded portrait crop
            ranked = sorted(dominant, key=lambda f: -(f["det_score"] * (f["area"] ** 0.5)))
            chosen_probes: list[str] = []
            chosen_pdqs: list[str] = []
            for item in ranked:
                if item["path"] in chosen_probes:
                    continue
                pdq = item.get("pdq_hex")
                if pdq and any(hamming_distance_hex(pdq, p) <= 28 for p in chosen_pdqs):
                    continue
                chosen_probes.append(item["path"])
                if pdq:
                    chosen_pdqs.append(pdq)
                if len(chosen_probes) >= max(1, int(max_probes)):
                    break

            # Add a 2.2x padded portrait crop of the best face for clean visual search
            best = ranked[0]
            best_rgb = best["rgb"]
            if best_rgb is None:
                best_rgb, _, _ = decode_canonical_rgb(
                    best["path"],
                    max_bytes=self.config.max_image_bytes,
                    max_pixels=self.config.max_image_pixels,
                )
            portrait_path = os.path.join(work_dir, "portrait_probe.jpg")
            make_padded_portrait_crop(best_rgb, best["bbox"], portrait_path, scale=2.2)
            sig.probe_paths = [portrait_path] + chosen_probes[: max(1, int(max_probes))]
        else:
            # No faces detected in reference -> still allow PDQ / exact repost web search
            sig.probe_paths = image_paths[: max(1, int(max_probes))]

        return sig

    def _signature_from_cluster(
        self,
        cluster_id: int,
        *,
        max_probes: int,
        work_dir: str,
    ) -> ReferenceSignature:
        cl = self.store.get_cluster(cluster_id)
        if not cl:
            raise ValueError(f"Face cluster #{cluster_id} not found in vision.db.")
        members = self.store.get_cluster_face_embeddings(cluster_id)
        if not members:
            raise ValueError(f"Face cluster #{cluster_id} has no indexed faces.")

        sig = ReferenceSignature(
            source_label=f"cluster:{cluster_id}",
            centroid=bytes_to_vec(bytes(cl["centroid"])),
        )
        probe_candidates: list[tuple[float, str]] = []
        for fid, det_score, blob in members:
            sig.gallery_embeddings.append(bytes_to_vec(blob))
            face = self.store.get_face(fid)
            if not face:
                continue
            if face.get("crop_path"):
                sig.gallery_crops.append(face["crop_path"])
            media = self.store.get_media_by_id(int(face["media_id"]))
            if not media:
                continue
            sig.reference_sha256s.add(media["sha256"])
            if media.get("pdq_hex") and int(media.get("pdq_quality") or 0) >= self.config.pdq_quality_min:
                sig.reference_pdqs.append((media["pdq_hex"], f"media#{media['id']}"))
            if os.path.isfile(media["store_path"]):
                sig.reference_paths.append(media["store_path"])
                probe_candidates.append((det_score, media["store_path"]))

        probe_candidates.sort(key=lambda item: -item[0])
        seen_p: set[str] = set()
        for _, p in probe_candidates:
            if p not in seen_p:
                seen_p.add(p)
                sig.probe_paths.append(p)
            if len(sig.probe_paths) >= max(1, int(max_probes)):
                break
        if sig.gallery_crops and os.path.isfile(sig.gallery_crops[0]):
            sig.probe_paths.insert(0, sig.gallery_crops[0])
        return sig

    def _select_dominant_person_faces(self, faces: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """When multiple photos contain faces, cluster and keep the dominant person."""
        if len(faces) <= 1:
            return faces
        n = len(faces)
        parent = list(range(n))
        groups: dict[int, list[int]] = {i: [i] for i in range(n)}
        centroids: dict[int, np.ndarray] = {i: faces[i]["embedding"] for i in range(n)}

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        pairs: list[tuple[float, int, int]] = []
        for i in range(n):
            for j in range(i + 1, n):
                sim = cosine_similarity(faces[i]["embedding"], faces[j]["embedding"])
                if sim >= self.config.face_high_sim:
                    pairs.append((sim, i, j))
        pairs.sort(key=lambda t: -t[0])

        for _, i, j in pairs:
            ra, rb = _find(i), _find(j)
            if ra == rb:
                continue
            if cosine_similarity(centroids[ra], centroids[rb]) < self.config.cluster_centroid_sim:
                continue
            if len(groups[ra]) < len(groups[rb]):
                ra, rb = rb, ra
            parent[rb] = ra
            merged = groups[ra] + groups.pop(rb)
            groups[ra] = merged
            centroids.pop(rb)
            centroids[ra] = compute_centroid([faces[k]["embedding"] for k in merged])

        best_group = max(
            groups.values(),
            key=lambda idxs: (len(idxs), sum(faces[k]["det_score"] for k in idxs)),
        )
        return [faces[k] for k in best_group]

    # ------------------------------------------------------------------
    # Web Candidate Discovery
    # ------------------------------------------------------------------

    def discover_candidates(
        self,
        sig: ReferenceSignature,
        *,
        hint: str = "",
        engines: list[str] | None = None,
        include_hub: bool = False,
        use_browser_fallback: bool = True,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Collect deduplicated candidate pages & image URLs across web channels."""
        all_candidates: list[dict[str, Any]] = []
        notes: list[str] = []

        # 1. Reverse-image search on probes (URL or local multipart upload)
        if sig.probe_url:
            cands, nts = discover_reverse_image_candidates(
                image_url=sig.probe_url,
                engines=engines,
                use_browser_fallback=use_browser_fallback,
            )
            all_candidates.extend(cands)
            notes.extend(nts)
        else:
            for probe in sig.probe_paths:
                cands, nts = discover_reverse_image_candidates(
                    image_path=probe,
                    engines=engines,
                    use_browser_fallback=use_browser_fallback,
                )
                all_candidates.extend(cands)
                tag = os.path.basename(probe)
                notes.extend(f"[{tag}] {n}" for n in nts)

        # 2. Contextual web image search (Tavily / Exa / Brave / DDG / FindingsHub)
        hub = get_hub() if include_hub else None
        if (hint or "").strip() or (hub is not None and not hub.is_empty()):
            hint_cands, hint_notes = discover_hint_image_candidates(
                hint,
                hub=hub,
            )
            all_candidates.extend(hint_cands)
            notes.extend(hint_notes)

        # Deduplicate while keeping order
        deduped: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for item in all_candidates:
            link = (item.get("link") or "").strip()
            img_u = (item.get("image_url") or item.get("thumbnail_url") or "").strip()
            if not (link or img_u):
                continue
            key = (link, img_u)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)

        return deduped, notes

    # ------------------------------------------------------------------
    # Safe Candidate Harvesting & Local Biometric Verification
    # ------------------------------------------------------------------

    def _fetch_image_bytes(self, url: str) -> bytes | None:
        resp = None
        try:
            get_bucket("default").wait()
            resp = safe_requests_get(
                requests.get, url, headers=_FETCH_HEADERS, timeout=15, stream=True
            )
            if getattr(resp, "status_code", 200) >= 400:
                return None
            headers = getattr(resp, "headers", None) or {}
            ctype = headers.get("content-type") or headers.get("Content-Type") or ""
            raw = read_bounded_bytes(resp, _MAX_CANDIDATE_BYTES)
            if not raw or len(raw) < _MIN_CANDIDATE_BYTES:
                return None
            if not _looks_like_raster_image(raw, ctype):
                return None
            return raw
        except (requests.exceptions.RequestException, UnsafeURLError, ValueError):
            return None
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()

    def _crawl_page_for_images(self, page_url: str, max_images: int = 6) -> list[dict[str, str]]:
        resp = None
        try:
            get_bucket("default").wait()
            resp = safe_requests_get(
                requests.get, page_url, headers=_FETCH_HEADERS, timeout=12, stream=True
            )
            if getattr(resp, "status_code", 200) >= 400:
                return []
            headers = getattr(resp, "headers", None) or {}
            ctype = (headers.get("content-type") or headers.get("Content-Type") or "").lower()
            if ctype and "html" not in ctype and "xml" not in ctype:
                return []
            html = read_bounded_text(resp, MAX_HTML_BYTES)
            return extract_rich_images_from_html(html, page_url, max_images=max_images) if html else []
        except (requests.exceptions.RequestException, UnsafeURLError, ValueError):
            return []
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()

    def _fetch_task_image(self, task: dict[str, str]) -> bytes | None:
        raw = self._fetch_image_bytes(task["image_url"])
        if raw is not None:
            return raw
        fallback = task.get("fallback_url") or ""
        if fallback and fallback != task["image_url"]:
            return self._fetch_image_bytes(fallback)
        return None

    def _harvest_image_tasks(
        self,
        candidates: list[dict[str, Any]],
        *,
        max_pages: int = 25,
        max_images_per_page: int = 6,
        max_total_images: int = 80,
    ) -> tuple[list[dict[str, str]], int]:
        """Resolve direct image URLs and crawl candidate HTML pages for primary images."""
        tasks: list[dict[str, str]] = []
        seen_img: set[str] = set()
        pages_to_crawl: list[dict[str, Any]] = []
        seen_pages: set[str] = set()

        def _queue_img(
            img_url: str,
            page_url: str,
            title: str,
            engine: str,
            fallback_url: str = "",
            caption: str = "",
            published_at: str = "",
        ) -> None:
            if len(tasks) >= max_total_images or not img_url or img_url in seen_img:
                return
            seen_img.add(img_url)
            tasks.append({
                "image_url":    img_url,
                "fallback_url": fallback_url if fallback_url != img_url else "",
                "page_url":     page_url or img_url,
                "title":        title,
                "engine":       engine,
                "caption":      caption,
                "published_at": published_at,
            })

        for cand in candidates:
            link = (cand.get("link") or "").strip()
            img_u = (cand.get("image_url") or "").strip()
            thumb_u = (cand.get("thumbnail_url") or "").strip()
            primary_img = img_u or thumb_u
            title = str(cand.get("title") or "")
            engine = str(cand.get("engine") or "web")
            caption = str(cand.get("caption") or "")
            published_at = str(cand.get("published_at") or "")
            if primary_img:
                _queue_img(
                    primary_img, link, title, engine,
                    fallback_url=thumb_u, caption=caption, published_at=published_at,
                )
            if link and link != primary_img and link not in seen_pages and len(pages_to_crawl) < max_pages:
                seen_pages.add(link)
                pages_to_crawl.append({"page_url": link, "title": title, "engine": engine})

        crawled = 0
        if pages_to_crawl and len(tasks) < max_total_images:
            with ThreadPoolExecutor(max_workers=6) as pool:
                future_map = {
                    pool.submit(self._crawl_page_for_images, item["page_url"], max_images_per_page): item
                    for item in pages_to_crawl
                }
                for fut in as_completed(future_map):
                    item = future_map[fut]
                    crawled += 1
                    try:
                        img_items = fut.result() or []
                    except Exception:
                        continue
                    for img_meta in img_items:
                        if isinstance(img_meta, dict):
                            _queue_img(
                                img_meta.get("url", ""),
                                item["page_url"],
                                item["title"],
                                item["engine"],
                                caption=img_meta.get("caption", ""),
                                published_at=img_meta.get("published_at", ""),
                            )
                        else:
                            _queue_img(str(img_meta), item["page_url"], item["title"], item["engine"])

        return tasks[:max_total_images], crawled

    def verify_and_record(
        self,
        sig: ReferenceSignature,
        candidates: list[dict[str, Any]],
        *,
        max_pages: int = 25,
        max_images_per_page: int = 6,
        max_total_images: int = 80,
        case_name: str = "",
        persist_hits: bool = True,
        record_checked_cache: bool = False,
        engine: Any = None,
    ) -> dict[str, Any]:
        """
        Download candidate images safely, run local SHA-256 + PDQ + ArcFace
        verification, filter false positives, and persist verified OSINT hits.
        """
        image_tasks, pages_crawled = self._harvest_image_tasks(
            candidates,
            max_pages=max_pages,
            max_images_per_page=max_images_per_page,
            max_total_images=max_total_images,
        )

        # Download raw image bytes concurrently (network I/O only — zero ONNX in threads)
        downloaded: list[tuple[dict[str, str], bytes]] = []
        if image_tasks:
            with ThreadPoolExecutor(max_workers=6) as pool:
                fmap = {
                    pool.submit(self._fetch_task_image, t): t
                    for t in image_tasks
                }
                for fut in as_completed(fmap):
                    task = fmap[fut]
                    try:
                        raw = fut.result()
                    except Exception:
                        raw = None
                    if raw:
                        downloaded.append((task, raw))

        verified_matches: list[dict[str, Any]] = []
        discarded = 0
        discovered_handles: list[dict[str, str]] = []
        seen_handles: set[tuple[str, str]] = set()
        seen_match_keys: set[tuple[str, str]] = set()
        clip_pending: list[dict[str, Any]] = []
        wl_face_records: list[dict[str, Any]] = []

        owned = False
        if engine is None and sig.centroid is not None and downloaded:
            engine, owned = self._acquire_engine()

        with tempfile.TemporaryDirectory(prefix="scannus_webverify_") as tmp_dir:
            try:
                for idx, (task, raw) in enumerate(downloaded):
                    sha = hashlib.sha256(raw).hexdigest()
                    ext = _ext_from_bytes_or_url(raw, task["image_url"])
                    tmp_path = os.path.join(tmp_dir, f"cand_{idx}{ext}")
                    with open(tmp_path, "wb") as fh:
                        fh.write(raw)

                    # 1. Exact SHA-256 or 256-bit PDQ Dihedral D4 repost check
                    exact_sha = sha in sig.reference_sha256s
                    pdq_info: dict[str, Any] = {"pdq_hex": None, "pdq_quality": 0, "width": 0, "height": 0}
                    try:
                        pdq_info = compute_pdq(
                            tmp_path,
                            max_bytes=self.config.max_image_bytes,
                            max_pixels=self.config.max_image_pixels,
                        )
                    except Exception:
                        discarded += 1
                        continue

                    min_pdq_dist: int | None = None
                    pdq_transform = "orig"
                    if pdq_info["pdq_hex"]:
                        if sig.reference_dihedral_pdqs:
                            for dih_list, _ in sig.reference_dihedral_pdqs:
                                d_val, d_lbl = min_dihedral_distance(pdq_info["pdq_hex"], dih_list)
                                if min_pdq_dist is None or d_val < min_pdq_dist:
                                    min_pdq_dist = d_val
                                    pdq_transform = d_lbl
                        elif sig.reference_pdqs:
                            min_pdq_dist = min(
                                hamming_distance_hex(pdq_info["pdq_hex"], r_pdq)
                                for r_pdq, _ in sig.reference_pdqs
                            )
                    is_repost = exact_sha or (
                        min_pdq_dist is not None and min_pdq_dist <= _PDQ_REPOST_MAX_DIST
                    )

                    # 2. Local ArcFace biometric verification
                    best_sim = 0.0
                    best_face: dict[str, Any] | None = None
                    best_ref_crop = sig.gallery_crops[0] if sig.gallery_crops else ""
                    cand_faces: list[dict[str, Any]] = []

                    if engine is not None and sig.centroid is not None:
                        try:
                            rgb, _, _ = decode_canonical_rgb(
                                tmp_path,
                                max_bytes=self.config.max_image_bytes,
                                max_pixels=self.config.max_image_pixels,
                            )
                            cand_faces = engine.extract_faces(rgb)
                        except Exception:
                            cand_faces = []

                        for cf in cand_faces:
                            emb = l2_normalize(cf["embedding"])
                            wl_face_records.append({
                                "media_sha256": sha,
                                "embedding":    emb,
                                "source_url":   task["page_url"],
                            })
                            sim_c = cosine_similarity(emb, sig.centroid)
                            best_g_idx = 0
                            best_g_sim = -1.0
                            for gi, g_emb in enumerate(sig.gallery_embeddings):
                                gs = cosine_similarity(emb, g_emb)
                                if gs > best_g_sim:
                                    best_g_sim = gs
                                    best_g_idx = gi
                            eff = max(sim_c, best_g_sim)
                            if eff > best_sim:
                                best_sim = eff
                                best_face = cf
                                if best_g_idx < len(sig.gallery_crops):
                                    best_ref_crop = sig.gallery_crops[best_g_idx]

                    band, review_req = classify_face_similarity(
                        best_sim,
                        high_sim=self.config.face_high_sim,
                        medium_sim=self.config.face_medium_sim,
                    )

                    if is_repost:
                        match_type = "EXACT_REPOST"
                        confidence = "high"
                        review_req = False
                    elif band == "high":
                        match_type = "CONFIRMED_FACE"
                        confidence = "high"
                        review_req = False
                    elif band == "medium":
                        match_type = "CANDIDATE_FACE"
                        confidence = "medium"
                        review_req = True
                    else:
                        if sig.centroid is None and self.config.enable_clip and sig.reference_paths:
                            clip_pending.append({
                                "task": task, "raw": raw, "sha": sha, "ext": ext,
                                "tmp_path": tmp_path, "pdq_info": pdq_info, "min_pdq_dist": min_pdq_dist,
                            })
                            continue
                        if record_checked_cache:
                            self.store.upsert_checked_web_image(
                                task["image_url"],
                                page_url=task["page_url"],
                                has_face=bool(cand_faces),
                                face_count=len(cand_faces),
                                pdq_hex=pdq_info["pdq_hex"],
                            )
                        discarded += 1
                        continue

                    # Deduplicate identical verified (page_url, sha256)
                    m_key = (task["page_url"], sha)
                    if m_key in seen_match_keys:
                        continue
                    seen_match_keys.add(m_key)

                    # Persist verified crop & store asset
                    cand_crop_path = ""
                    if best_face is not None:
                        cand_crop_path = os.path.join(
                            self.config.crops_dir, f"web_{sha[:12]}.jpg"
                        )
                        save_face_crop(best_face["aligned_rgb"], cand_crop_path)

                    parsed_handle = extract_handle_from_url(task["page_url"])
                    platform, handle = parsed_handle if parsed_handle else ("", "")
                    if handle and (platform, handle.lower()) not in seen_handles:
                        seen_handles.add((platform, handle.lower()))
                        discovered_handles.append({
                            "platform": platform,
                            "handle":   handle,
                            "url":      task["page_url"],
                        })

                    media_id: int | None = None
                    store_path = ""
                    if persist_hits:
                        _, store_path, file_size = persist_bytes_to_content_store(
                            raw, self.config.store_dir, ext=ext
                        )
                        existing = self.store.get_media_by_sha256(sha)
                        if existing is not None:
                            media_id = int(existing["id"])
                        else:
                            media_id = self.store.insert_media(
                                sha256=sha,
                                store_path=store_path,
                                media_kind="image",
                                mime_type=guess_mime_type(store_path),
                                file_size=file_size,
                                width=int(pdq_info["width"]),
                                height=int(pdq_info["height"]),
                                pdq_hex=pdq_info["pdq_hex"],
                                pdq_quality=int(pdq_info["pdq_quality"]),
                                ai_status="DONE",
                            )
                        self.store.record_sighting(
                            media_id,
                            case_name=case_name,
                            source_url=task["page_url"],
                            source_handle=handle,
                            origin_path=task["image_url"],
                        )
                    if record_checked_cache:
                        self.store.upsert_checked_web_image(
                            task["image_url"],
                            page_url=task["page_url"],
                            media_id=media_id,
                            has_face=bool(cand_faces),
                            face_count=len(cand_faces),
                            pdq_hex=pdq_info["pdq_hex"],
                        )

                    verified_matches.append({
                        "match_type":      match_type,
                        "confidence":      confidence,
                        "review_required": review_req,
                        "similarity":      round(float(best_sim), 4),
                        "pdq_distance":    min_pdq_dist,
                        "pdq_transform":   pdq_transform,
                        "exact_sha256":    exact_sha,
                        "page_url":        task["page_url"],
                        "image_url":       task["image_url"],
                        "title":           task["title"],
                        "caption":         task.get("caption", ""),
                        "published_at":    task.get("published_at", ""),
                        "engine":          task["engine"],
                        "platform":        platform,
                        "handle":          handle,
                        "media_id":        media_id,
                        "store_path":      store_path,
                        "ref_crop_path":   best_ref_crop,
                        "cand_crop_path":  cand_crop_path,
                    })
            finally:
                self._release_engine(engine, owned)

            # Sequential CLIP visual fallback executes strictly after the ArcFace
            # session is closed and native memory is trimmed, and only for reference
            # inputs without detectable faces (e.g. objects, tattoos, or rooms).
            if clip_pending and sig.centroid is None and self.config.enable_clip:
                valid_refs = [p for p in sig.reference_paths if os.path.isfile(p)][:3]
                if valid_refs:
                    try:
                        from analysis.vision.workers import encode_clip_images
                        all_paths = valid_refs + [c["tmp_path"] for c in clip_pending]
                        clip_vecs = encode_clip_images(all_paths, self.config)
                        ref_vecs = clip_vecs[: len(valid_refs)]
                        cand_vecs = clip_vecs[len(valid_refs) :]
                        for c_item, c_vec in zip(clip_pending, cand_vecs, strict=True):
                            csim = max(cosine_similarity(c_vec, rv) for rv in ref_vecs)
                            if csim >= 0.88:
                                mt, conf, rev = "CONFIRMED_VISUAL", "high", False
                            elif csim >= 0.82:
                                mt, conf, rev = "CANDIDATE_VISUAL", "medium", True
                            else:
                                discarded += 1
                                continue
                            task = c_item["task"]
                            sha = c_item["sha"]
                            m_key = (task["page_url"], sha)
                            if m_key in seen_match_keys:
                                continue
                            seen_match_keys.add(m_key)
                            verified_matches.append({
                                "match_type":      mt,
                                "confidence":      conf,
                                "review_required": rev,
                                "similarity":      round(float(csim), 4),
                                "pdq_distance":    c_item["min_pdq_dist"],
                                "pdq_transform":   "orig",
                                "exact_sha256":    False,
                                "page_url":        task["page_url"],
                                "image_url":       task["image_url"],
                                "title":           task["title"],
                                "caption":         task.get("caption", ""),
                                "published_at":    task.get("published_at", ""),
                                "engine":          task["engine"],
                                "platform":        "",
                                "handle":          "",
                                "media_id":        None,
                                "store_path":      "",
                                "ref_crop_path":   "",
                                "cand_crop_path":  "",
                            })
                    except Exception:
                        discarded += len(clip_pending)
                else:
                    discarded += len(clip_pending)

        # Evaluate discovered faces against persistent Watchlist
        if wl_face_records:
            try:
                from analysis.vision.watchlist import evaluate_watchlist_hits
                evaluate_watchlist_hits(self.store, wl_face_records, config=self.config, case_name=case_name)
            except Exception:
                pass

        # Rank: EXACT_REPOST & CONFIRMED_FACE (high) first, then CANDIDATE_FACE (medium)
        rank_order = {"EXACT_REPOST": 0, "CONFIRMED_FACE": 1, "CANDIDATE_FACE": 2}
        verified_matches.sort(
            key=lambda m: (rank_order.get(m["match_type"], 9), -m["similarity"], m["pdq_distance"] or 999)
        )

        # Feed verified web URLs & discovered @handles into FindingsHub & Case evidence
        self._emit_osint_pivots(verified_matches, discovered_handles)

        return {
            "pages_crawled":             pages_crawled,
            "images_inspected":          len(downloaded),
            "discarded_false_positives": discarded,
            "discovered_handles":        discovered_handles,
            "matches":                   verified_matches,
        }

    def _emit_osint_pivots(
        self,
        matches: list[dict[str, Any]],
        handles: list[dict[str, str]],
    ) -> None:
        hub = get_hub()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        ev_records: list[dict[str, Any]] = []

        for m in matches:
            hub.add_url(m["page_url"], source=f"web-face:{m['engine']}", label=m["match_type"])
            ev_records.append({
                "category":       "web_face_match",
                "value":          f"{m['match_type']} ({m['similarity']:.0%}) -> {m['page_url']}",
                "confidence":     m["confidence"],
                "source":         m["page_url"],
                "tool":           f"vision:web:{m['engine']}",
                "found_at":       now,
                "content_sha256": "",
            })
        for h in handles:
            hub.add_username(h["handle"], source="web-face", label=h["platform"])
            ev_records.append({
                "category":       "usernames",
                "value":          h["handle"],
                "confidence":     "medium",
                "source":         h["url"],
                "tool":           "vision:web",
                "found_at":       now,
                "content_sha256": "",
            })
        if ev_records:
            state.add_evidence(ev_records)

    # ------------------------------------------------------------------
    # Public End-to-End Orchestrator
    # ------------------------------------------------------------------

    def hunt(
        self,
        target: str,
        *,
        hint: str = "",
        engines: list[str] | None = None,
        max_probes: int = 3,
        max_pages: int = 25,
        max_images_per_page: int = 6,
        max_total_images: int = 80,
        include_hub: bool = False,
        use_browser_fallback: bool = True,
        case_name: str = "",
        report_file: str = "",
        persist_hits: bool = True,
    ) -> dict[str, Any]:
        """Execute end-to-end web candidate discovery and local biometric verification."""
        with tempfile.TemporaryDirectory(prefix="scannus_ref_") as work_dir:
            sig = self.build_reference_signature(
                target, max_probes=max_probes, work_dir=work_dir
            )
            candidates, notes = self.discover_candidates(
                sig,
                hint=hint,
                engines=engines,
                include_hub=include_hub,
                use_browser_fallback=use_browser_fallback,
            )
            verified = self.verify_and_record(
                sig,
                candidates,
                max_pages=max_pages,
                max_images_per_page=max_images_per_page,
                max_total_images=max_total_images,
                case_name=case_name,
                persist_hits=persist_hits,
            )

        matches = verified["matches"]
        report = {
            "target":                    target,
            "hint":                      hint,
            "case_name":                 case_name,
            "reference_photos":          len(sig.reference_paths),
            "reference_faces":           len(sig.gallery_embeddings),
            "probes_sent":               len(sig.probe_paths) if not sig.probe_url else 1,
            "engine_notes":              notes,
            "candidates_discovered":     len(candidates),
            "pages_crawled":             verified["pages_crawled"],
            "images_inspected":          verified["images_inspected"],
            "discarded_false_positives": verified["discarded_false_positives"],
            "exact_reposts":             sum(1 for m in matches if m["match_type"] == "EXACT_REPOST"),
            "confirmed_faces":           sum(1 for m in matches if m["match_type"] == "CONFIRMED_FACE"),
            "candidate_faces":           sum(1 for m in matches if m["match_type"] == "CANDIDATE_FACE"),
            "discovered_handles":        verified["discovered_handles"],
            "matches":                   matches,
            "report_path":               "",
        }

        if report_file:
            out_path = (
                report_file
                if os.path.isabs(report_file)
                else os.path.join(self.config.reports_dir, os.path.basename(report_file))
            )
            report["report_path"] = render_web_hunt_report_html(report, out_path)

        return report
