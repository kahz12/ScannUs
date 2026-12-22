"""
analysis/vision/domain_crawler.py — Bounded single-domain and RSS/Atom visual
crawler built on ScannUs's SSRF-safe HTTP client, SQLite cache, and ONNX
biometric pipeline.

Architecture overview:
  - Queries ``/robots.txt`` first to harvest ``Sitemap:`` directives and honor
    ``Disallow`` / ``Crawl-delay`` rules by default (``--ignore-robots`` opt-in).
  - Seeds crawl queues from XML sitemaps and HTML ``<link rel="alternate">``
    RSS/Atom feeds before executing bounded root-domain BFS.
  - Parses XML sitemaps and RSS 2.0 / Atom feeds with stdlib ``ElementTree``
    after rejecting ``<!DOCTYPE`` / ``<!ENTITY`` declarations (XXE defense).
  - Maintains a 14-day TTL cache in ``checked_web_images``: skips HTTP fetches
    strictly for ``has_face=0`` images within TTL and reuses persisted face
    embeddings for ``has_face=1`` media so future target hunts remain complete.
  - Supports Target Hunt Mode (biometric/perceptual matching against a reference)
    and Index Mode (persisting face-bearing media and evaluating Watchlist alerts).
"""

from __future__ import annotations

import os
import re
import tempfile
import xml.etree.ElementTree as ET
from collections import deque
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from analysis.vision.clustering import bytes_to_vec, classify_face_similarity, cosine_similarity, l2_normalize
from analysis.vision.config import VisionConfig
from analysis.vision.face_onnx import PureOnnxFaceEngine
from analysis.vision.hashing import (
    compute_pdq,
    decode_canonical_rgb,
    guess_mime_type,
    persist_bytes_to_content_store,
)
from analysis.vision.report_html import render_web_hunt_report_html
from analysis.vision.store import VisionStore
from analysis.vision.web_search import (
    WebFaceHunter,
    _ext_from_bytes_or_url,
    extract_rich_images_from_html,
)
from analysis.vision.workers import trim_native_memory
from core.logging_setup import get_logger
from core.net_safety import MAX_HTML_BYTES, UnsafeURLError, read_bounded_text, safe_requests_get
from core.throttle import get_bucket

_log = get_logger(__name__)

_CRAWL_UA = "ScannUsVisionCrawler/0.2 (+OSINT-local-research)"
_CRAWL_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; ScannUsVisionCrawler/0.2; +OSINT-local-research)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
_UNSAFE_XML_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_SKIP_LINK_EXTS = frozenset({
    ".pdf", ".zip", ".gz", ".tar", ".mp4", ".mp3", ".avi", ".mov", ".exe",
    ".dmg", ".iso", ".css", ".js", ".json", ".svg", ".ico", ".woff", ".woff2",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
})


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def normalize_crawl_url(url: str) -> str:
    """Strip fragments and ``utm_*`` tracking parameters for clean deduplication."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
    ]
    cleaned = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        fragment="",
        query=urlencode(kept),
    )
    return urlunparse(cleaned)


def _root_domain(host: str) -> str:
    cleaned = (host or "").split(":")[0].lower()
    if cleaned.startswith("www."):
        cleaned = cleaned[4:]
    return cleaned


def _host_in_scope(host: str, root: str, *, include_subdomains: bool) -> bool:
    h = _root_domain(host)
    if h == root:
        return True
    return include_subdomains and h.endswith(f".{root}")


def parse_xml_safe(xml_text: str) -> ET.Element:
    """
    Parse *xml_text* with stdlib ElementTree while rejecting ``<!DOCTYPE`` and
    ``<!ENTITY`` declarations to defend against XXE / Billion Laughs attacks.
    """
    if not xml_text or not xml_text.strip():
        raise ValueError("XML payload is empty.")
    if _UNSAFE_XML_RE.search(xml_text):
        raise ValueError("Unsafe XML payload containing DOCTYPE/ENTITY rejected.")
    return ET.fromstring(xml_text)


def parse_sitemap_xml_safe(xml_text: str, *, max_urls: int = 80) -> tuple[list[str], list[str]]:
    """
    Parse an XML sitemap safely.
    Returns ``(page_urls, child_sitemap_urls)``.
    """
    root = parse_xml_safe(xml_text)
    rtag = _strip_ns(root.tag)
    pages: list[str] = []
    child_maps: list[str] = []

    if rtag == "sitemapindex":
        for sm in root:
            if _strip_ns(sm.tag) != "sitemap":
                continue
            for child in sm:
                if _strip_ns(child.tag) == "loc" and child.text:
                    u = normalize_crawl_url(child.text)
                    if u:
                        child_maps.append(u)
            if len(child_maps) >= 5:
                break
    elif rtag == "urlset":
        for el in root:
            if _strip_ns(el.tag) != "url":
                continue
            for child in el:
                if _strip_ns(child.tag) == "loc" and child.text:
                    u = normalize_crawl_url(child.text)
                    if u:
                        pages.append(u)
            if len(pages) >= max_urls:
                break
    return pages, child_maps


def parse_feed_xml_safe(
    xml_text: str,
    base_url: str = "",
    *,
    max_entries: int = 40,
) -> list[dict[str, Any]]:
    """
    Parse RSS 2.0 or Atom XML safely using stdlib ElementTree.
    Returns entries ``{title, link, published_at, image_urls}``.
    """
    root = parse_xml_safe(xml_text)
    entries: list[dict[str, Any]] = []

    def _maybe_img(raw_u: str, mtype: str = "") -> str:
        u = urljoin(base_url, (raw_u or "").strip())
        if not u.startswith(("http://", "https://")):
            return ""
        if mtype and mtype.lower().startswith("image/"):
            return u
        low_p = urlparse(u).path.lower()
        if any(low_p.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp")):
            return u
        return ""

    # RSS 2.0 (<rss><channel><item>) and Atom (<feed><entry>)
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag not in ("item", "entry"):
            continue
        title = ""
        link = ""
        pub = ""
        imgs: list[str] = []
        for child in el:
            ctag = _strip_ns(child.tag)
            txt = (child.text or "").strip()
            if ctag == "title" and txt:
                title = txt[:160]
            elif ctag == "link":
                href = (child.attrib.get("href") or "").strip()
                rel = (child.attrib.get("rel") or "alternate").lower()
                if href and rel in ("alternate", ""):
                    link = urljoin(base_url, href)
                elif txt and not link:
                    link = urljoin(base_url, txt)
            elif ctag in ("pubdate", "published", "updated", "date") and txt and not pub:
                pub = txt[:40]
            elif ctag in ("enclosure", "content", "thumbnail"):
                iu = _maybe_img(
                    child.attrib.get("url") or child.attrib.get("href") or "",
                    child.attrib.get("type") or child.attrib.get("medium") or "",
                )
                if iu and iu not in imgs:
                    imgs.append(iu)
            elif ctag in ("encoded", "description", "summary") and txt and "<img" in txt.lower():
                for found in extract_rich_images_from_html(txt, link or base_url, max_images=3):
                    if found["url"] not in imgs:
                        imgs.append(found["url"])
        if link or imgs:
            entries.append({
                "title":        title or link or "Feed item",
                "link":         normalize_crawl_url(link) if link else "",
                "published_at": pub,
                "image_urls":   imgs,
            })
        if len(entries) >= max_entries:
            break
    return entries


class _RobotsPolicy:
    """Thin wrapper around stdlib ``RobotFileParser`` plus ``Sitemap:`` harvesting."""

    def __init__(self, *, ignore_robots: bool = False) -> None:
        self.ignore_robots = ignore_robots
        self.parser = RobotFileParser()
        self.sitemaps: list[str] = []
        self.crawl_delay: float = 0.0
        self.loaded = False

    def load_text(self, robots_txt: str) -> None:
        lines = (robots_txt or "").splitlines()
        self.parser.parse(lines)
        for line in lines:
            stripped = line.strip()
            if stripped.lower().startswith("sitemap:"):
                sm_url = normalize_crawl_url(stripped.split(":", 1)[1].strip())
                if sm_url and sm_url not in self.sitemaps:
                    self.sitemaps.append(sm_url)
        try:
            delay = self.parser.crawl_delay(_CRAWL_UA) or self.parser.crawl_delay("*")
            if delay is not None:
                self.crawl_delay = min(10.0, max(0.0, float(delay)))
        except Exception:
            self.crawl_delay = 0.0
        self.loaded = True

    def can_fetch(self, url: str) -> bool:
        if self.ignore_robots or not self.loaded:
            return True
        try:
            return bool(self.parser.can_fetch(_CRAWL_UA, url))
        except Exception:
            return True


class DomainFaceCrawler:
    """
    Bounded domain & RSS/Atom visual crawler integrated with ``checked_web_images``
    (14-day TTL for ``has_face=0``), ``WebFaceHunter``, and ``Watchlist``.
    """

    def __init__(
        self,
        config: VisionConfig | None = None,
        store: VisionStore | None = None,
        *,
        face_engine: Any = None,
        cache_ttl_days: int = 14,
    ) -> None:
        self.config = config or VisionConfig()
        self.config.ensure_dirs()
        self.store = store or VisionStore(self.config.db_path, config=self.config)
        self._face_engine = face_engine
        self.cache_ttl_days = max(1, int(cache_ttl_days))

    def _fetch_text(self, url: str, *, timeout: int = 12) -> tuple[str, str]:
        resp = None
        try:
            get_bucket("default").wait()
            resp = safe_requests_get(
                requests.get, url, headers=_CRAWL_HEADERS, timeout=timeout, stream=True
            )
            if getattr(resp, "status_code", 200) >= 400:
                return "", ""
            headers = getattr(resp, "headers", None) or {}
            ctype = (headers.get("content-type") or headers.get("Content-Type") or "").lower()
            text = read_bounded_text(resp, MAX_HTML_BYTES)
            return text or "", ctype
        except (requests.exceptions.RequestException, UnsafeURLError, ValueError):
            return "", ""
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()

    def _load_robots(self, origin: str, *, ignore_robots: bool) -> _RobotsPolicy:
        policy = _RobotsPolicy(ignore_robots=ignore_robots)
        txt, _ = self._fetch_text(f"{origin}/robots.txt", timeout=8)
        if txt:
            policy.load_text(txt)
        return policy

    def _discover_sitemap_pages(
        self,
        sitemap_urls: list[str],
        root_dom: str,
        *,
        include_subdomains: bool,
        max_urls: int,
    ) -> list[str]:
        discovered: list[str] = []
        seen: set[str] = set()
        queue = list(sitemap_urls[:4])
        while queue and len(discovered) < max_urls:
            sm_u = queue.pop(0)
            xml_txt, _ = self._fetch_text(sm_u, timeout=10)
            if not xml_txt:
                continue
            try:
                pages, children = parse_sitemap_xml_safe(xml_txt, max_urls=max_urls)
            except Exception as exc:
                _log.debug("Skipping invalid/unsafe sitemap %s: %s", sm_u, exc)
                continue
            for cu in children:
                if cu not in seen and len(queue) < 4:
                    seen.add(cu)
                    queue.append(cu)
            for pu in pages:
                if pu in seen:
                    continue
                if not _host_in_scope(urlparse(pu).netloc, root_dom, include_subdomains=include_subdomains):
                    continue
                seen.add(pu)
                discovered.append(pu)
                if len(discovered) >= max_urls:
                    break
        return discovered

    def _extract_page_links_and_feeds(
        self,
        html: str,
        page_url: str,
        root_dom: str,
        *,
        include_subdomains: bool,
    ) -> tuple[list[str], list[str]]:
        soup = BeautifulSoup(html or "", "html.parser")
        links: list[str] = []
        feeds: list[str] = []
        seen_l: set[str] = set()

        # Autodiscover RSS/Atom feeds advertised in <head>
        for lnk in soup.find_all("link", attrs={"rel": True, "href": True}):
            ltype = str(lnk.get("type") or "").lower()
            if "rss" in ltype or "atom" in ltype:
                fu = normalize_crawl_url(urljoin(page_url, str(lnk["href"])))
                if fu and fu not in feeds:
                    feeds.append(fu)

        for a_el in soup.find_all("a", href=True):
            raw = str(a_el["href"]).strip()
            if not raw or raw.startswith(("mailto:", "javascript:", "tel:", "#")):
                continue
            full = normalize_crawl_url(urljoin(page_url, raw))
            if not full or full in seen_l:
                continue
            parsed = urlparse(full)
            if not _host_in_scope(parsed.netloc, root_dom, include_subdomains=include_subdomains):
                continue
            ext = os.path.splitext(parsed.path)[1].lower()
            if ext in _SKIP_LINK_EXTS:
                continue
            seen_l.add(full)
            links.append(full)
        return links, feeds

    def _collect_domain_candidates(
        self,
        start_url: str,
        *,
        max_depth: int = 2,
        max_pages: int = 30,
        max_images_per_page: int = 8,
        include_subdomains: bool = False,
        ignore_robots: bool = False,
    ) -> dict[str, Any]:
        norm_start = normalize_crawl_url(start_url)
        if not norm_start:
            raise ValueError(f"Invalid public http(s) URL: {start_url}")
        parsed_start = urlparse(norm_start)
        origin = f"{parsed_start.scheme}://{parsed_start.netloc}"
        root_dom = _root_domain(parsed_start.netloc)

        depth_cap = max(0, min(5, int(max_depth)))
        page_cap = max(1, min(200, int(max_pages)))

        robots = self._load_robots(origin, ignore_robots=ignore_robots)
        sitemap_urls = list(robots.sitemaps)
        if not sitemap_urls:
            sitemap_urls.append(f"{origin}/sitemap.xml")
        sitemap_pages = self._discover_sitemap_pages(
            sitemap_urls, root_dom, include_subdomains=include_subdomains, max_urls=page_cap
        )

        queue: deque[tuple[str, int]] = deque()
        visited: set[str] = set()

        def _enqueue(u: str, depth: int) -> None:
            if u and u not in visited and depth <= depth_cap:
                visited.add(u)
                queue.append((u, depth))

        _enqueue(norm_start, 0)
        for sp in sitemap_pages:
            _enqueue(sp, 1)

        candidates: list[dict[str, Any]] = []
        seen_imgs: set[str] = set()
        pages_crawled = 0
        robots_skipped = 0
        feeds_discovered: list[str] = []

        while queue and pages_crawled < page_cap:
            page_url, depth = queue.popleft()
            if not robots.can_fetch(page_url):
                robots_skipped += 1
                continue

            html, ctype = self._fetch_text(page_url, timeout=12)
            if not html or (ctype and "html" not in ctype and "xml" not in ctype):
                continue
            pages_crawled += 1

            soup_title = ""
            m_title = re.search(r"<title[^>]*>(.*?)</title>", html[:12_000], re.IGNORECASE | re.DOTALL)
            if m_title:
                soup_title = " ".join(m_title.group(1).split())[:140]

            for item in extract_rich_images_from_html(html, page_url, max_images=max_images_per_page):
                iu = item["url"]
                if iu in seen_imgs:
                    continue
                seen_imgs.add(iu)
                candidates.append({
                    "title":        soup_title or urlparse(page_url).netloc,
                    "link":         page_url,
                    "image_url":    iu,
                    "thumbnail_url": "",
                    "caption":      item.get("caption", ""),
                    "published_at": item.get("published_at", ""),
                    "engine":       "domain_crawl",
                })

            if depth < depth_cap:
                child_links, page_feeds = self._extract_page_links_and_feeds(
                    html, page_url, root_dom, include_subdomains=include_subdomains
                )
                for fu in page_feeds:
                    if fu not in feeds_discovered:
                        feeds_discovered.append(fu)
                for cl in child_links:
                    if len(visited) >= page_cap * 3:
                        break
                    _enqueue(cl, depth + 1)

        # Harvest direct article URLs from any autodiscovered RSS/Atom feeds if budget remains
        for fu in feeds_discovered[:2]:
            xml_txt, _ = self._fetch_text(fu, timeout=10)
            if not xml_txt:
                continue
            try:
                for entry in parse_feed_xml_safe(xml_txt, fu, max_entries=15):
                    for iu in entry["image_urls"]:
                        if iu not in seen_imgs:
                            seen_imgs.add(iu)
                            candidates.append({
                                "title":        entry["title"],
                                "link":         entry["link"] or fu,
                                "image_url":    iu,
                                "thumbnail_url": "",
                                "caption":      entry["title"],
                                "published_at": entry["published_at"],
                                "engine":       "rss_autodiscovery",
                            })
            except Exception:
                continue

        return {
            "root_domain":      root_dom,
            "pages_crawled":    pages_crawled,
            "robots_skipped":   robots_skipped,
            "sitemaps_seeded":  len(sitemap_pages),
            "feeds_discovered": len(feeds_discovered),
            "candidates":       candidates,
        }

    def _partition_by_cache(
        self,
        candidates: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """
        Apply TTL-safe ``checked_web_images`` cache semantics:
          - Skip HTTP fetch ONLY if ``has_face == 0`` AND ``within_ttl``.
          - Reuse stored ``vision.db`` face embeddings when ``has_face == 1``
            and ``media_id`` has persisted faces (zero extra network/ONNX!).
          - Otherwise queue for fresh download & inspection.
        """
        to_fetch: list[dict[str, Any]] = []
        reusable: list[dict[str, Any]] = []
        skipped_no_face = 0

        for cand in candidates:
            iu = (cand.get("image_url") or "").strip()
            if not iu:
                to_fetch.append(cand)
                continue
            cached = self.store.get_checked_web_image(iu, ttl_days=self.cache_ttl_days)
            if cached is None:
                to_fetch.append(cand)
                continue
            if not cached["has_face"] and cached["within_ttl"]:
                skipped_no_face += 1
                continue
            if cached["has_face"] and cached.get("media_id"):
                faces = self.store.get_media_face_embeddings(int(cached["media_id"]))
                if faces:
                    reusable.append({**cand, "_cached_media_id": int(cached["media_id"]), "_cached_faces": faces})
                    continue
            # Entries with expired no-face TTL, or face-bearing URLs whose embeddings
            # were not persisted to vision.db, must be re-fetched to preserve recall.
            to_fetch.append(cand)

        return to_fetch, reusable, skipped_no_face

    def _verify_candidates_with_cache(
        self,
        candidates: list[dict[str, Any]],
        *,
        target: str = "",
        case_name: str = "",
        max_total_images: int = 80,
        report_file: str = "",
    ) -> dict[str, Any]:
        """
        Execute either **Target Hunt Mode** (when *target* is given) or
        **Index Mode** (persisting face-bearing images into ``vision.db`` and
        running Watchlist alerts), keeping ``checked_web_images`` updated.
        """
        to_fetch, reusable, skipped_no_face = self._partition_by_cache(candidates)
        hunter = WebFaceHunter(self.config, self.store, face_engine=self._face_engine)

        # Target Hunt Mode: compare discovered media against a reference signature.
        if (target or "").strip():
            with tempfile.TemporaryDirectory(prefix="scannus_crawl_ref_") as work_dir:
                sig = hunter.build_reference_signature(target, max_probes=2, work_dir=work_dir)

            # Evaluate already-indexed face embeddings locally before touching the network.
            cached_matches: list[dict[str, Any]] = []
            reused_count = 0
            if sig.centroid is not None:
                for item in reusable:
                    reused_count += 1
                    best_sim = 0.0
                    best_crop = ""
                    for f in item["_cached_faces"]:
                        emb = l2_normalize(bytes_to_vec(f["embedding_blob"]))
                        sim = max(
                            [cosine_similarity(emb, sig.centroid)]
                            + [cosine_similarity(emb, ge) for ge in sig.gallery_embeddings]
                        )
                        if sim > best_sim:
                            best_sim = sim
                            best_crop = f.get("crop_path", "")
                    band, review_req = classify_face_similarity(
                        best_sim,
                        high_sim=self.config.face_high_sim,
                        medium_sim=self.config.face_medium_sim,
                    )
                    if band in ("high", "medium"):
                        cached_matches.append({
                            "match_type":      "CONFIRMED_FACE" if band == "high" else "CANDIDATE_FACE",
                            "confidence":      band,
                            "review_required": review_req,
                            "similarity":      round(float(best_sim), 4),
                            "pdq_distance":    None,
                            "exact_sha256":    False,
                            "page_url":        item.get("link", ""),
                            "image_url":       item.get("image_url", ""),
                            "title":           item.get("title", ""),
                            "caption":         item.get("caption", ""),
                            "published_at":    item.get("published_at", ""),
                            "engine":          item.get("engine", "domain_crawl"),
                            "platform":        "",
                            "handle":          "",
                            "media_id":        item["_cached_media_id"],
                            "store_path":      "",
                            "ref_crop_path":   sig.gallery_crops[0] if sig.gallery_crops else "",
                            "cand_crop_path":  best_crop,
                        })

            # Download and verify uncached candidates; max_pages=0 skips re-crawling
            # HTML pages because image extraction already ran during BFS collection.
            verified = hunter.verify_and_record(
                sig,
                to_fetch[:max_total_images],
                max_pages=0,
                max_total_images=max_total_images,
                case_name=case_name,
                persist_hits=True,
                record_checked_cache=True,
            )
            all_matches = cached_matches + verified["matches"]
            all_matches.sort(key=lambda m: -float(m.get("similarity", 0.0)))

            report: dict[str, Any] = {
                "mode":                      "hunt",
                "target":                    target,
                "case_name":                 case_name,
                "reference_photos":          len(sig.reference_paths),
                "reference_faces":           len(sig.gallery_embeddings),
                "candidates_discovered":     len(candidates),
                "cache_skipped_no_face":     skipped_no_face,
                "cache_reused_faces":        reused_count,
                "images_inspected":          verified["images_inspected"] + reused_count,
                "discarded_false_positives": verified["discarded_false_positives"],
                "exact_reposts":             sum(1 for m in all_matches if m["match_type"] == "EXACT_REPOST"),
                "confirmed_faces":           sum(1 for m in all_matches if m["match_type"] == "CONFIRMED_FACE"),
                "candidate_faces":           sum(1 for m in all_matches if m["match_type"] == "CANDIDATE_FACE"),
                "discovered_handles":        verified["discovered_handles"],
                "matches":                   all_matches,
                "engine_notes":              [],
                "report_path":               "",
            }
            if report_file:
                out_p = (
                    report_file
                    if os.path.isabs(report_file)
                    else os.path.join(self.config.reports_dir, os.path.basename(report_file))
                )
                report["report_path"] = render_web_hunt_report_html(
                    report, out_p, title="ScannUs Domain / RSS Face Hunt Report"
                )
            return report

        # Index Mode: persist face-bearing assets into vision.db and evaluate Watchlist.
        indexed_media = 0
        faces_indexed = 0
        inspected = 0
        new_face_records: list[dict[str, Any]] = []

        owned = self._face_engine is None
        engine = self._face_engine
        if owned and to_fetch:
            engine = PureOnnxFaceEngine(
                models_dir=self.config.models_dir,
                profile=self.config.face_profile,
                det_size=self.config.det_size,
                det_score_min=self.config.det_score_min,
                nms_iou=self.config.nms_iou,
                intra_op_threads=self.config.intra_op_threads,
                inter_op_threads=self.config.inter_op_threads,
            )

        from analysis.vision.clustering import assign_face_to_cluster
        from analysis.vision.face_onnx import save_face_crop

        with tempfile.TemporaryDirectory(prefix="scannus_idx_") as tmp_dir:
            try:
                for idx, cand in enumerate(to_fetch[:max_total_images]):
                    iu = (cand.get("image_url") or "").strip()
                    if not iu:
                        continue
                    raw = hunter._fetch_image_bytes(iu)
                    if not raw:
                        continue
                    inspected += 1
                    ext = _ext_from_bytes_or_url(raw, iu)
                    tmp_p = os.path.join(tmp_dir, f"img_{idx}{ext}")
                    with open(tmp_p, "wb") as fh:
                        fh.write(raw)
                    try:
                        rgb, _, _ = decode_canonical_rgb(
                            tmp_p,
                            max_bytes=self.config.max_image_bytes,
                            max_pixels=self.config.max_image_pixels,
                        )
                        faces = engine.extract_faces(rgb) if engine is not None else []
                    except Exception:
                        faces = []

                    if not faces:
                        self.store.upsert_checked_web_image(
                            iu, page_url=cand.get("link", ""), has_face=False, face_count=0
                        )
                        continue

                    sha, store_path, fsize = persist_bytes_to_content_store(
                        raw, self.config.store_dir, ext=ext
                    )
                    pdq_info = compute_pdq(
                        store_path,
                        max_bytes=self.config.max_image_bytes,
                        max_pixels=self.config.max_image_pixels,
                    )
                    existing = self.store.get_media_by_sha256(sha)
                    if existing is None:
                        mid = self.store.insert_media(
                            sha256=sha,
                            store_path=store_path,
                            media_kind="image",
                            mime_type=guess_mime_type(store_path),
                            file_size=fsize,
                            width=int(pdq_info["width"]),
                            height=int(pdq_info["height"]),
                            pdq_hex=pdq_info["pdq_hex"],
                            pdq_quality=int(pdq_info["pdq_quality"]),
                            ai_status="DONE",
                        )
                        indexed_media += 1
                        for f_idx, f in enumerate(faces):
                            crop_p = os.path.join(self.config.crops_dir, f"crawl_{sha[:12]}_f{f_idx}.jpg")
                            save_face_crop(f["aligned_rgb"], crop_p)
                            fid = self.store.insert_face(
                                mid,
                                crop_path=crop_p,
                                bbox=f["bbox"],
                                landmarks=f["landmarks"],
                                det_score=f["det_score"],
                                embedding=f["embedding"],
                            )
                            assign_face_to_cluster(
                                self.store, fid, f["embedding"], f["det_score"],
                                high_sim=self.config.face_high_sim,
                                medium_sim=self.config.face_medium_sim,
                                centroid_sim=self.config.cluster_centroid_sim,
                            )
                            faces_indexed += 1
                            new_face_records.append({
                                "face_id":      fid,
                                "media_id":     mid,
                                "media_sha256": sha,
                                "embedding":    f["embedding"],
                                "source_url":   cand.get("link") or iu,
                            })
                    else:
                        mid = int(existing["id"])

                    self.store.record_sighting(
                        mid,
                        case_name=case_name,
                        source_url=cand.get("link") or iu,
                        origin_path=iu,
                    )
                    self.store.upsert_checked_web_image(
                        iu,
                        page_url=cand.get("link", ""),
                        media_id=mid,
                        has_face=True,
                        face_count=len(faces),
                        pdq_hex=pdq_info["pdq_hex"],
                    )
            finally:
                if owned and engine is not None and hasattr(engine, "close"):
                    engine.close()
                    del engine
                    trim_native_memory()

        # Automatically evaluate newly indexed faces against persistent Watchlist
        watchlist_alerts: list[dict[str, Any]] = []
        if new_face_records:
            from analysis.vision.watchlist import evaluate_watchlist_hits
            watchlist_alerts = evaluate_watchlist_hits(
                self.store, new_face_records, config=self.config, case_name=case_name
            )

        return {
            "mode":                  "index",
            "case_name":             case_name,
            "candidates_discovered": len(candidates),
            "cache_skipped_no_face": skipped_no_face,
            "cache_reused_faces":    len(reusable),
            "images_inspected":      inspected,
            "media_indexed":         indexed_media,
            "faces_indexed":         faces_indexed,
            "watchlist_alerts":      watchlist_alerts,
            "matches":               [],
            "report_path":           "",
        }

    def crawl_domain(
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
    ) -> dict[str, Any]:
        """Crawl *url* within its root domain and hunt or index discovered faces."""
        crawl = self._collect_domain_candidates(
            url,
            max_depth=max_depth,
            max_pages=max_pages,
            include_subdomains=include_subdomains,
            ignore_robots=ignore_robots,
        )
        res = self._verify_candidates_with_cache(
            crawl["candidates"],
            target=target,
            case_name=case_name,
            max_total_images=max_total_images,
            report_file=report_file,
        )
        res["source"] = url
        res["root_domain"] = crawl["root_domain"]
        res["pages_crawled"] = crawl["pages_crawled"]
        res["robots_skipped"] = crawl["robots_skipped"]
        res["sitemaps_seeded"] = crawl["sitemaps_seeded"]
        res["feeds_discovered"] = crawl["feeds_discovered"]
        return res

    def crawl_rss(
        self,
        feed_url_or_file: str,
        *,
        target: str = "",
        max_entries_per_feed: int = 25,
        max_total_images: int = 80,
        case_name: str = "",
        report_file: str = "",
    ) -> dict[str, Any]:
        """Crawl one RSS/Atom URL or a text file listing feed URLs (one per line)."""
        cleaned = (feed_url_or_file or "").strip()
        if not cleaned:
            raise ValueError("RSS/Atom feed URL or file path cannot be empty.")

        feed_urls: list[str] = []
        if os.path.isfile(cleaned):
            with open(cleaned, encoding="utf-8") as fh:
                for line in fh:
                    u = normalize_crawl_url(line.strip())
                    if u and not line.lstrip().startswith("#"):
                        feed_urls.append(u)
        else:
            u = normalize_crawl_url(cleaned)
            if not u:
                raise ValueError(f"Invalid RSS/Atom URL or missing file: {cleaned}")
            feed_urls.append(u)

        candidates: list[dict[str, Any]] = []
        seen_imgs: set[str] = set()
        entries_seen = 0
        pages_crawled = 0

        for fu in feed_urls:
            xml_txt, _ = self._fetch_text(fu, timeout=15)
            if not xml_txt:
                continue
            try:
                entries = parse_feed_xml_safe(xml_txt, fu, max_entries=max_entries_per_feed)
            except Exception as exc:
                _log.debug("Skipping invalid/unsafe RSS feed %s: %s", fu, exc)
                continue
            for entry in entries:
                entries_seen += 1
                for iu in entry["image_urls"]:
                    if iu not in seen_imgs:
                        seen_imgs.add(iu)
                        candidates.append({
                            "title":        entry["title"],
                            "link":         entry["link"] or fu,
                            "image_url":    iu,
                            "thumbnail_url": "",
                            "caption":      entry["title"],
                            "published_at": entry["published_at"],
                            "engine":       "rss",
                        })
                # Also inspect article HTML for og:image/CSS photos if entry had no direct enclosure
                if entry["link"] and not entry["image_urls"] and pages_crawled < 25:
                    html, ctype = self._fetch_text(entry["link"], timeout=12)
                    if html and (not ctype or "html" in ctype or "xml" in ctype):
                        pages_crawled += 1
                        for item in extract_rich_images_from_html(html, entry["link"], max_images=4):
                            iu = item["url"]
                            if iu not in seen_imgs:
                                seen_imgs.add(iu)
                                candidates.append({
                                    "title":        entry["title"],
                                    "link":         entry["link"],
                                    "image_url":    iu,
                                    "thumbnail_url": "",
                                    "caption":      item.get("caption") or entry["title"],
                                    "published_at": item.get("published_at") or entry["published_at"],
                                    "engine":       "rss",
                                })

        res = self._verify_candidates_with_cache(
            candidates,
            target=target,
            case_name=case_name,
            max_total_images=max_total_images,
            report_file=report_file,
        )
        res["source"] = feed_url_or_file
        res["feeds_processed"] = len(feed_urls)
        res["entries_seen"] = entries_seen
        res["pages_crawled"] = pages_crawled
        return res
