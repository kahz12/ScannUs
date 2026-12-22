"""
Offline unit and integration tests for bounded domain/RSS visual crawling,
persistent biometric watchlists, and manual cluster curation:
  - Single-domain and RSS/Atom crawling with robots.txt (Sitemap discovery and
    Disallow/Crawl-delay defaults), XXE-safe XML parsing, root-domain scoping,
    SSRF validation, and 14-day TTL image caching.
  - Standalone Watchlist targets surviving cluster rebuilds, dismissed-alert
    suppression, HTML alert banners, and persistent CANNOT_LINK constraints.
"""

from __future__ import annotations

import io
import os
import stat
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import main
from analysis.vision import cli_actions, clustering, face_onnx
from analysis.vision.config import VisionConfig
from analysis.vision.domain_crawler import (
    DomainFaceCrawler,
    parse_feed_xml_safe,
    parse_sitemap_xml_safe,
    parse_xml_safe,
)
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.report_html import render_visual_report_html
from analysis.vision.store import VECTOR_DIM, VisionStore
from analysis.vision.watchlist import (
    add_to_watchlist,
    evaluate_watchlist_hits,
    exclude_face_from_cluster,
    label_cluster,
    merge_face_clusters,
)
from cli import menus
from core import planner, state
from core.findings import FindingsHub
from core.net_safety import validate_target_url


def _unit(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise * v)
    return v


def _jpeg_bytes(seed: int, size=(160, 160), marker_r: int = 40) -> bytes:
    buf = io.BytesIO()
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 255, size=(size[1], size[0], 3), dtype=np.uint8)
    arr[:16, :16] = (marker_r, 80, 120)
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _save_jpeg(path, seed: int = 1, marker_r: int = 40) -> str:
    data = _jpeg_bytes(seed, marker_r=marker_r)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


class _Resp:
    def __init__(self, *, status=200, text="", content=b"", headers=None):
        self.status_code = status
        self.text = text
        self.content = content or text.encode("utf-8")
        self.headers = headers or {}

    def iter_content(self, chunk_size=8192):
        yield self.content

    def close(self):
        pass


class _MarkerFaceEngine:
    def __init__(self, mapping: dict[int, list[np.ndarray]]):
        self.mapping = mapping

    def extract_faces(self, rgb):
        r = int(rgb[0, 0, 0])
        best = min(self.mapping, key=lambda k: abs(k - r)) if self.mapping else -999
        embs = self.mapping[best] if abs(best - r) <= 8 else []
        crop = np.full((112, 112, 3), 120, dtype=np.uint8)
        return [
            {
                "bbox":        [20.0, 20.0, 110.0, 110.0],
                "det_score":   0.93,
                "landmarks":   face_onnx.ARCFACE_DST.tolist(),
                "aligned_rgb": crop,
                "embedding":   e,
            }
            for e in embs
        ]


# ---------------------------------------------------------------------------
# XML Security, Robots/Sitemap Discovery, Domain/RSS Crawl & Cache TTL
# ---------------------------------------------------------------------------

class TestDomainAndRssCrawler:
    def test_xml_xxe_rejection_and_sitemap_rss_atom_parsing(self):
        with pytest.raises(ValueError, match="DOCTYPE/ENTITY"):
            parse_xml_safe('<!DOCTYPE foo [<!ENTITY xxe "boom">]><rss/>')

        sm_xml = """<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://portal.test/news/1?utm_source=x</loc></url>
          <url><loc>https://other.test/external</loc></url>
        </urlset>"""
        pages, children = parse_sitemap_xml_safe(sm_xml)
        assert pages == ["https://portal.test/news/1", "https://other.test/external"]
        assert children == []

        rss_xml = """<?xml version="1.0"?>
        <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
          <channel>
            <item>
              <title>Summit Photos</title>
              <link>https://portal.test/post/1</link>
              <pubDate>2026-05-01</pubDate>
              <enclosure url="https://portal.test/img/alice.jpg" type="image/jpeg"/>
            </item>
          </channel>
        </rss>"""
        entries = parse_feed_xml_safe(rss_xml, "https://portal.test/feed.xml")
        assert len(entries) == 1
        assert entries[0]["image_urls"] == ["https://portal.test/img/alice.jpg"]

        atom_xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Atom Story</title>
            <link rel="alternate" href="/story/2"/>
            <updated>2026-05-02T10:00:00Z</updated>
          </entry>
        </feed>"""
        a_entries = parse_feed_xml_safe(atom_xml, "https://portal.test/atom.xml")
        assert a_entries[0]["link"] == "https://portal.test/story/2"

    def test_domain_crawl_robots_sitemap_ttl_cache_and_reuse(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        v_alice = _unit(11)
        v_bob = _unit(22)
        engine = _MarkerFaceEngine({40: [v_alice], 120: [v_bob], 210: []})

        ref_alice = _save_jpeg(tmp_path / "ref_alice.jpg", seed=1, marker_r=40)
        ref_bob = _save_jpeg(tmp_path / "ref_bob.jpg", seed=2, marker_r=120)
        alice_bytes = _jpeg_bytes(seed=10, marker_r=40)
        bob_bytes = _jpeg_bytes(seed=20, marker_r=120)
        logo_bytes = _jpeg_bytes(seed=30, marker_r=210)

        url_map = {
            "https://portal.test/robots.txt": _Resp(
                text="User-agent: *\nDisallow: /private/\nSitemap: https://portal.test/sitemap.xml\n",
                headers={"content-type": "text/plain"},
            ),
            "https://portal.test/sitemap.xml": _Resp(
                text='<urlset><url><loc>https://portal.test/team</loc></url><url><loc>https://evil.other/leak</loc></url></urlset>',
                headers={"content-type": "application/xml"},
            ),
            "https://portal.test/": _Resp(
                text='<html><head><title>Portal</title></head><body>'
                     '<a href="/private/secret">secret</a><a href="https://outside.test/x">out</a>'
                     '<img src="/img/logo.jpg" alt="Logo">'
                     '</body></html>',
                headers={"content-type": "text/html"},
            ),
            "https://portal.test/team": _Resp(
                text='<html><head><title>Team</title></head><body>'
                     '<img src="/img/alice.jpg" alt="Alice">'
                     '<div style="background-image:url(\'/img/bob.jpg\')">Bob</div>'
                     '</body></html>',
                headers={"content-type": "text/html"},
            ),
            "https://portal.test/private/secret": _Resp(
                text='<html><body><img src="/img/secret.jpg"></body></html>',
                headers={"content-type": "text/html"},
            ),
            "https://portal.test/img/logo.jpg":  _Resp(content=logo_bytes, headers={"content-type": "image/jpeg"}),
            "https://portal.test/img/alice.jpg": _Resp(content=alice_bytes, headers={"content-type": "image/jpeg"}),
            "https://portal.test/img/bob.jpg":   _Resp(content=bob_bytes, headers={"content-type": "image/jpeg"}),
        }
        fetch_counts: dict[str, int] = {}

        def fake_safe_get(_fn, url, **k):
            validate_target_url(url)
            fetch_counts[url] = fetch_counts.get(url, 0) + 1
            return url_map.get(url, _Resp(status=404))

        monkeypatch.setattr("analysis.vision.domain_crawler.safe_requests_get", fake_safe_get)
        monkeypatch.setattr("analysis.vision.domain_crawler.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr("analysis.vision.web_search.safe_requests_get", fake_safe_get)
        monkeypatch.setattr("analysis.vision.web_search.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr("analysis.vision.web_search.get_hub", lambda: FindingsHub())
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        crawler = DomainFaceCrawler(cfg, store, face_engine=engine)

        # Pass 1: Index mode -> respects robots.txt Disallow (/private/), seeds sitemap (/team),
        # indexes Alice & Bob into vision.db, caches logo.jpg as has_face=0!
        idx_rep = crawler.crawl_domain("https://portal.test/", max_depth=2, max_pages=10, case_name="site1")
        assert idx_rep["robots_skipped"] == 1
        assert idx_rep["sitemaps_seeded"] == 1
        assert "https://portal.test/private/secret" not in fetch_counts
        assert "https://outside.test/x" not in fetch_counts
        assert idx_rep["media_indexed"] == 2
        assert idx_rep["faces_indexed"] == 2
        assert fetch_counts["https://portal.test/img/logo.jpg"] == 1

        # Pass 2: Hunt mode for Bob -> logo.jpg skipped via 14d no-face cache (NOT re-fetched!),
        # Bob's persisted vision.db face reused directly (ZERO extra image downloads!)
        logo_before = fetch_counts["https://portal.test/img/logo.jpg"]
        bob_before = fetch_counts["https://portal.test/img/bob.jpg"]
        hunt_rep = crawler.crawl_domain(
            "https://portal.test/", target=ref_bob, max_depth=2, max_pages=10, report_file="dom.html"
        )
        assert hunt_rep["cache_skipped_no_face"] == 1
        assert hunt_rep["cache_reused_faces"] == 2
        assert fetch_counts["https://portal.test/img/logo.jpg"] == logo_before
        assert fetch_counts["https://portal.test/img/bob.jpg"] == bob_before
        assert len(hunt_rep["matches"]) == 1 and hunt_rep["matches"][0]["image_url"].endswith("/bob.jpg")
        assert os.path.isfile(hunt_rep["report_path"]) and stat.S_IMODE(os.stat(hunt_rep["report_path"]).st_mode) == 0o600

        # Expire logo.jpg beyond 14d TTL -> must re-fetch on next crawl!
        store.upsert_checked_web_image(
            "https://portal.test/img/logo.jpg", has_face=False, checked_at="2020-01-01 00:00:00"
        )
        expired_check = store.get_checked_web_image("https://portal.test/img/logo.jpg", ttl_days=14)
        assert expired_check is not None and expired_check["within_ttl"] is False

        # RSS file crawl + target hunt for Alice
        feeds_file = tmp_path / "feeds.txt"
        feeds_file.write_text("# comment\nhttps://portal.test/feed.xml\n", encoding="utf-8")
        url_map["https://portal.test/feed.xml"] = _Resp(
            text='<rss><channel><item><title>Alice</title><link>https://portal.test/team</link>'
                 '<enclosure url="https://portal.test/img/alice.jpg" type="image/jpeg"/></item></channel></rss>',
            headers={"content-type": "application/xml"},
        )
        rss_rep = crawler.crawl_rss(str(feeds_file), target=ref_alice)
        assert rss_rep["feeds_processed"] == 1 and len(rss_rep["matches"]) == 1


# ---------------------------------------------------------------------------
# Persistent Watchlist, Alert Dismissal & Manual Cluster Curation
# ---------------------------------------------------------------------------

class TestWatchlistAndCuration:
    def test_watchlist_survives_reset_clusters_and_dismissal_suppresses_repeat_alerts(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        monkeypatch.setattr("analysis.vision.watchlist.get_hub", lambda: FindingsHub())
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        v_target = _unit(70)
        p1 = _save_jpeg(tmp_path / "t1.jpg", seed=1)
        mid = store.insert_media(sha256="a" * 64, store_path=p1, pdq_hex="0" * 64, pdq_quality=90)
        fid = store.insert_face(mid, crop_path=p1, bbox=[0, 0, 50, 50], det_score=0.95, embedding=v_target)
        cid = store.create_cluster(fid, v_target.tobytes(), label="Suspect Alpha")
        store.update_face_cluster(fid, cid)

        wl = add_to_watchlist(store, f"cluster:{cid}", label="Target Alpha", notes="VIP", config=cfg)
        tid = wl["target_id"]

        # Wipe & rebuild face_clusters -> watchlist_targets MUST survive untouched!
        store.reset_clusters()
        assert len(store.list_watchlist_targets()) == 1
        assert store.get_watchlist_target(tid)["label"] == "Target Alpha"

        # New incoming face matches Target Alpha -> fires alert + shows in HTML report
        v_incoming = _unit(71, base=v_target, noise=0.05)
        alerts_1 = evaluate_watchlist_hits(
            store,
            [{"face_id": fid, "media_id": mid, "media_sha256": "b" * 64, "embedding": v_incoming, "source_url": "https://site.test/hit1"}],
            config=cfg,
            case_name="wl_case",
        )
        assert len(alerts_1) == 1 and alerts_1[0]["match_band"] == "CONFIRMED"
        hit_id = alerts_1[0]["hit_id"]

        html_p = render_visual_report_html(store, str(tmp_path / "wl_rep.html"), case_name="wl_case")
        assert "Watchlist Alerts (1)" in open(html_p, encoding="utf-8").read()

        # Dismiss the alert -> identical (target_id, media_sha256) MUST be suppressed next time!
        assert store.review_watchlist_hit(hit_id, "dismiss") is True
        alerts_2 = evaluate_watchlist_hits(
            store,
            [{"face_id": fid, "media_id": mid, "media_sha256": "b" * 64, "embedding": v_incoming, "source_url": "https://site.test/hit1"}],
            config=cfg,
        )
        assert alerts_2 == []
        assert store.list_watchlist_hits(include_dismissed=False) == []
        assert len(store.list_watchlist_hits(include_dismissed=True)) == 1

    def test_manual_cluster_label_merge_and_cannot_link_persists_through_recluster(self, tmp_path):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        p = _save_jpeg(tmp_path / "f.jpg", seed=5)
        mid = store.insert_media(sha256="e" * 64, store_path=p)

        v_base = _unit(80)
        v_near = _unit(81, base=v_base, noise=0.05)  # very close look-alike
        v_split = _unit(82, base=v_base, noise=0.08)

        f1 = store.insert_face(mid, crop_path=p, bbox=[0, 0, 40, 40], det_score=0.95, embedding=v_base)
        f2 = store.insert_face(mid, crop_path=p, bbox=[40, 0, 80, 40], det_score=0.92, embedding=v_near)
        f3 = store.insert_face(mid, crop_path=p, bbox=[80, 0, 120, 40], det_score=0.90, embedding=v_split)

        c1 = clustering.assign_face_to_cluster(store, f1, v_base, 0.95)
        c2 = clustering.assign_face_to_cluster(store, f2, v_near, 0.92)
        assert c1 == c2  # auto-clustered together initially

        # Label c1, then manually exclude f2 -> creates new cluster + CANNOT_LINK(f1, f2)!
        assert label_cluster(store, c1, "Real Alice") is True
        ex = exclude_face_from_cluster(store, f2)
        assert ex["constraints_added"] == 1
        assert ex["new_cluster_id"] != c1

        # Recluster ALL faces -> f1 and f2 MUST remain in separate clusters despite high cosine similarity!
        clustering.recluster_all_faces(store)
        f1_after = store.get_face(f1)
        f2_after = store.get_face(f2)
        assert f1_after["cluster_id"] != f2_after["cluster_id"]

        # Manual merge of two separate clusters works cleanly
        c_keep = f1_after["cluster_id"]
        c_drop = store.create_cluster(f3, v_split.tobytes())
        store.update_face_cluster(f3, c_drop)
        mres = merge_face_clusters(store, c_keep, c_drop)
        assert mres["cluster_id"] == c_keep and mres["member_count"] >= 2


# ---------------------------------------------------------------------------
# CLI, TUI & AI Planner Dispatch for Crawling, Watchlist & Curation
# ---------------------------------------------------------------------------

class TestPar2Wiring:
    def test_cli_tui_and_planner_wiring(self, tmp_path, tui, monkeypatch):
        fake_crawl = {
            "mode": "hunt", "root_domain": "portal.test", "pages_crawled": 4,
            "robots_skipped": 1, "candidates_discovered": 6, "cache_skipped_no_face": 2,
            "cache_reused_faces": 1, "matches": [{"match_type": "CONFIRMED_FACE", "similarity": 0.72, "page_url": "https://portal.test/p", "caption": "Bio"}],
            "report_path": str(tmp_path / "d.html"),
        }
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr(cli_actions.VisionPipeline, "crawl_domain_faces", lambda self, *a, **k: fake_crawl)
        monkeypatch.setattr(cli_actions.VisionPipeline, "crawl_rss_faces", lambda self, *a, **k: {**fake_crawl, "feeds_processed": 1})
        monkeypatch.setattr(cli_actions.VisionPipeline, "watch_add", lambda self, *a, **k: {"target_id": 1, "label": "A", "embedding_count": 1, "pdq_count": 1})
        monkeypatch.setattr(cli_actions.VisionPipeline, "watch_list", lambda self, *a, **k: {
            "targets": [{"id": 1, "label": "A", "gallery_embeddings": [[0.1]], "notes": ""}],
            "hits": [{"id": 7, "target_label": "A", "match_band": "CONFIRMED", "similarity": 0.77, "review_status": "UNREVIEWED", "source_url": "https://portal.test/hit"}],
        })
        monkeypatch.setattr(cli_actions.VisionPipeline, "watch_remove", lambda self, tid: True)
        monkeypatch.setattr(cli_actions.VisionPipeline, "watch_review", lambda self, hid, dec: True)
        monkeypatch.setattr(cli_actions.VisionPipeline, "label_cluster", lambda self, cid, lbl: True)
        monkeypatch.setattr(cli_actions.VisionPipeline, "merge_clusters", lambda self, k, d: {"cluster_id": k, "merged_from": d, "member_count": 3})
        monkeypatch.setattr(cli_actions.VisionPipeline, "exclude_face", lambda self, fid: {"face_id": fid, "new_cluster_id": 9, "constraints_added": 1})

        assert cli_actions.run_vision_crawl_domain("https://portal.test") is not None
        assert cli_actions.run_vision_crawl_rss("https://portal.test/feed.xml") is not None
        assert cli_actions.run_vision_watch_add("cluster:1", label="A") is not None
        assert cli_actions.run_vision_watch_list()["targets"]
        assert cli_actions.run_vision_watch_review(1, "dismiss") is True
        assert cli_actions.run_vision_watch_remove(1) is True
        assert cli_actions.run_vision_cluster_curation(label_args=["1", "Alice"], merge_args=[1, 2], exclude_face_id=3) is True

        # Main CLI route
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_crawl_domain", lambda *a, **k: fake_crawl)
        monkeypatch.setattr(sys, "argv", ["main.py", "--vision-crawl-domain", "https://portal.test", "--json", "crawl.json"])
        with pytest.raises(SystemExit) as ex:
            main.main()
        assert ex.value.code == 0

        # TUI menu crawl (empty + domain + RSS) + watchlist (add target + rename cluster)
        tui.script(
            "crawl", "", "crawl", "https://portal.test", "", "crawl", "https://portal.test/feed.xml", "",
            "watchlist", "cluster:1", "Alias1", "1", "Renamed", "back",
        )
        menus._run_vision_menu()

        # AI Planner vision_crawl_domain_faces security guards (rejects non-http & local file target)
        assert planner.TOOL_DISPATCH["vision_crawl_domain_faces"]({"url": "/etc/passwd"}, None)["status"] == "error"
        assert planner.TOOL_DISPATCH["vision_crawl_domain_faces"]({"url": "https://portal.test", "target": "/tmp/local.jpg"}, None)["status"] == "error"
        ok_step = planner.TOOL_DISPATCH["vision_crawl_domain_faces"]({"url": "https://portal.test", "target": "cluster:1"}, None)
        assert ok_step["status"] == "ok" and len(ok_step["data"]["matches"]) == 1

    def test_crawler_watchlist_pipeline_and_error_edge_cases(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        pipe = VisionPipeline(cfg)
        store = pipe.store

        # Sitemapindex child recursion + Crawl-delay + autodiscovered RSS + article HTML fallback + ignore_robots
        sm_idx = '<sitemapindex><sitemap><loc>https://sub.portal.test/sm1.xml</loc></sitemap></sitemapindex>'
        sm_child = '<urlset><url><loc>https://sub.portal.test/page1</loc></url></urlset>'
        rss_no_enc = (
            '<rss><channel>'
            '<item><title>Story</title><link>https://sub.portal.test/art1</link></item>'
            '<item><title>PicStory</title><link>https://sub.portal.test/art2</link>'
            '<enclosure url="https://sub.portal.test/pic2.jpg" type="image/jpeg"/></item>'
            '</channel></rss>'
        )
        img_bytes = _jpeg_bytes(seed=77, marker_r=40)
        img_bytes_2 = _jpeg_bytes(seed=78, marker_r=40)
        url_map = {
            "https://portal.test/robots.txt": _Resp(
                text="User-agent: *\nCrawl-delay: 1\nDisallow: /blocked\nSitemap: https://sub.portal.test/idx.xml\n",
                headers={"content-type": "text/plain"},
            ),
            "https://sub.portal.test/idx.xml": _Resp(text=sm_idx, headers={"content-type": "application/xml"}),
            "https://sub.portal.test/sm1.xml": _Resp(text=sm_child, headers={"content-type": "application/xml"}),
            "https://portal.test/": _Resp(
                text='<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head>'
                     '<body><a href="/blocked">b</a><a href="mailto:a@b.c">m</a><a href="/doc.pdf">p</a></body></html>',
                headers={"content-type": "text/html"},
            ),
            "https://portal.test/blocked": _Resp(text="<html><body>ok</body></html>", headers={"content-type": "text/html"}),
            "https://portal.test/feed.xml": _Resp(text=rss_no_enc, headers={"content-type": "application/xml"}),
            "https://sub.portal.test/page1": _Resp(text="<html><body>hi</body></html>", headers={"content-type": "text/html"}),
            "https://sub.portal.test/art1": _Resp(
                text='<html><meta property="og:image" content="https://sub.portal.test/pic.jpg"></html>',
                headers={"content-type": "text/html"},
            ),
            "https://sub.portal.test/pic.jpg": _Resp(content=img_bytes, headers={"content-type": "image/jpeg"}),
            "https://sub.portal.test/pic2.jpg": _Resp(content=img_bytes_2, headers={"content-type": "image/jpeg"}),
        }
        monkeypatch.setattr("analysis.vision.domain_crawler.safe_requests_get", lambda _fn, u, **k: url_map.get(u, _Resp(status=404)))
        monkeypatch.setattr("analysis.vision.domain_crawler.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr("analysis.vision.web_search.safe_requests_get", lambda _fn, u, **k: url_map.get(u, _Resp(status=404)))
        monkeypatch.setattr("analysis.vision.web_search.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr("analysis.vision.watchlist.get_hub", lambda: FindingsHub())
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        v_target = _unit(91)
        eng = _MarkerFaceEngine({40: [v_target]})

        # Pin watchlist directly from photo path via VisionPipeline.watch_add
        ref_photo = _save_jpeg(tmp_path / "wl_ref.jpg", seed=88, marker_r=40)
        wl = pipe.watch_add(ref_photo, label="PhotoVIP", notes="note", face_engine=eng)
        assert wl["target_id"] >= 1
        assert pipe.watch_list()["targets"][0]["label"] == "PhotoVIP"

        # Crawl with include_subdomains=True & ignore_robots=True -> triggers watchlist alert in Index Mode!
        drep = pipe.crawl_domain_faces(
            "https://portal.test/", max_depth=2, max_pages=10,
            include_subdomains=True, ignore_robots=True, face_engine=eng,
        )
        assert drep["robots_skipped"] == 0 and drep["feeds_discovered"] == 1 and drep["media_indexed"] == 1
        rrep = pipe.crawl_rss_faces("https://portal.test/feed.xml", face_engine=eng)
        assert rrep["media_indexed"] == 1 and len(rrep["watchlist_alerts"]) == 1
        hit_id = rrep["watchlist_alerts"][0]["hit_id"]
        assert pipe.watch_review(hit_id, "confirm") is True
        with pytest.raises(ValueError):
            pipe.watch_review(hit_id, "bogus_status")
        assert pipe.watch_remove(wl["target_id"]) is True

        # Input validation and curation guardrails
        with pytest.raises(ValueError):
            pipe.crawl_domain_faces("ftp://bad.test")
        with pytest.raises(ValueError):
            pipe.crawl_rss_faces("")
        with pytest.raises(ValueError):
            pipe.watch_add("")
        with pytest.raises(ValueError):
            pipe.watch_add("cluster:99999")
        with pytest.raises(ValueError):
            pipe.watch_add(ref_photo, face_engine=_MarkerFaceEngine({}))  # zero faces
        with pytest.raises(ValueError):
            pipe.label_cluster(1, "")
        with pytest.raises(ValueError):
            pipe.merge_clusters(1, 1)
        with pytest.raises(ValueError):
            pipe.merge_clusters(999, 998)
        with pytest.raises(ValueError):
            pipe.exclude_face(99999)

        # Singleton exclude deletes empty old cluster cleanly
        m_s = store.insert_media(sha256="9" * 64, store_path=ref_photo)
        f_s = store.insert_face(m_s, crop_path=ref_photo, bbox=[0, 0, 20, 20], det_score=0.9, embedding=v_target)
        c_s = store.create_cluster(f_s, v_target.tobytes())
        store.update_face_cluster(f_s, c_s)
        ex_s = pipe.exclude_face(f_s)
        assert ex_s["constraints_added"] == 0 and store.get_cluster(c_s) is None

        # Verify real cli_actions empty and invalid-input branches before stubbing for main()
        cli_actions._render_crawl_summary({
            "mode": "index", "pages_crawled": 2, "media_indexed": 1, "faces_indexed": 1,
            "cache_skipped_no_face": 0,
            "watchlist_alerts": [{"match_band": "CONFIRMED", "target_label": "VIP", "similarity": 0.8, "source_url": "https://a.test"}],
        }, "Test")
        cli_actions._render_crawl_summary({"mode": "hunt", "matches": []}, "EmptyHunt")
        assert cli_actions.run_vision_watch_list(config=cfg, include_dismissed=True)["targets"] == []
        assert cli_actions.run_vision_watch_add("cluster:99999", config=cfg) is None
        assert cli_actions.run_vision_watch_remove(99999, config=cfg) is False
        assert cli_actions.run_vision_watch_review(99999, "bad", config=cfg) is False
        assert cli_actions.run_vision_watch_review(99999, "confirm", config=cfg) is False
        assert cli_actions.run_vision_cluster_curation(label_args=["99999", "X"], config=cfg) is False
        assert cli_actions.run_vision_cluster_curation(exclude_face_id=99999, config=cfg) is False
        assert cli_actions.run_vision_crawl_domain("ftp://bad.test", config=cfg) is None
        assert cli_actions.run_vision_crawl_rss("", config=cfg) is None
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: ["onnxruntime"])
        assert cli_actions.run_vision_crawl_domain("https://portal.test", config=cfg) is None
        assert cli_actions.run_vision_crawl_rss("https://portal.test/feed.xml", config=cfg) is None

        # CLI main routes for rss, watch-add/review/remove/list, cluster curation
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_crawl_rss", lambda *a, **k: {"mode": "index", "pages_crawled": 1, "media_indexed": 1, "faces_indexed": 1, "cache_skipped_no_face": 0, "watchlist_alerts": []})
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_watch_add", lambda *a, **k: {"target_id": 1, "label": "X", "embedding_count": 1, "pdq_count": 0})
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_watch_list", lambda *a, **k: {"targets": [], "hits": []})
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_watch_review", lambda *a, **k: True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_watch_remove", lambda *a, **k: True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_cluster_curation", lambda *a, **k: True)
        monkeypatch.setattr(sys, "argv", [
            "main.py", "--vision-crawl-rss", "https://portal.test/feed.xml",
            "--vision-watch-add", "cluster:1", "--vision-watch-label", "X",
            "--vision-watch-review", "1", "dismiss", "--vision-watch-remove", "1",
            "--vision-watch-list", "--vision-cluster-label", "1", "Alias",
            "--json", "wl.json",
        ])
        with pytest.raises(SystemExit) as ex:
            main.main()
        assert ex.value.code == 0
