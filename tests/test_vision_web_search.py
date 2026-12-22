"""
Offline unit & integration tests for Web Facial Discovery + Local Biometric
Verification: reverse-image local uploads (Yandex CBIR + SmartCaptcha guard,
SerpApi Google Lens, Bing, TinEye), contextual web image discovery (Tavily,
Exa, Brave, DDG), WebFaceHunter, side-by-side HTML report, CLI/TUI, and
privacy-safe AI Planner tool.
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
from analysis.vision import cli_actions, clustering, face_onnx, hashing
from analysis.vision.config import VisionConfig
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.report_html import render_web_hunt_report_html
from analysis.vision.store import VECTOR_DIM, VisionStore
from analysis.vision.web_search import (
    WebFaceHunter,
    extract_images_from_html,
    make_padded_portrait_crop,
)
from cli import menus
from core import planner, state
from core.findings import FindingsHub
from search import engines as search_engines
from search import reverse_image as ri
from search import reverse_image_engines as rie
from search import web_image_discovery as wid


def _unit(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise * v)
    return v


def _jpeg_bytes(size=(160, 160), color=(30, 80, 140)) -> bytes:
    buf = io.BytesIO()
    # Pad image size above 5 KiB with noise-like pixels so candidate size filters pass
    rng = np.random.default_rng(color[0] * 65536 + color[1] * 256 + color[2] + size[0])
    arr = rng.integers(0, 255, size=(size[1], size[0], 3), dtype=np.uint8)
    arr[:16, :16] = color
    Image.fromarray(arr, mode="RGB").save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _save_jpeg(path, size=(160, 160), color=(30, 80, 140)) -> str:
    data = _jpeg_bytes(size=size, color=color)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


class _Resp:
    def __init__(self, *, status=200, text="", json_data=None, content=b"", headers=None, url="https://example.test"):
        self.status_code = status
        self.ok = status < 400
        self.text = text
        self._json = json_data
        self.content = content or text.encode("utf-8")
        self.headers = headers or {}
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json

    def iter_content(self, chunk_size=8192):
        yield self.content

    def close(self):
        pass


# ---------------------------------------------------------------------------
# 1. Local-Upload Reverse Image Engines
# ---------------------------------------------------------------------------

class TestLocalUploadReverseEngines:
    def test_yandex_upload_http_happy_and_smartcaptcha_cooldown(self, tmp_path, monkeypatch):
        search_engines._TEMP_BLOCKED.clear()
        img = _save_jpeg(tmp_path / "p.jpg")

        # Verify HTTP CBIR upload, real Yandex Thumb/Domain parsing, and utm_* stripping
        cbir_html = """
        <ul>
          <li class="CbirSites-Item">
            <a class="Link Thumb" href="https://cdn.site.test/full_alice.jpg">
              <img class="Thumb-Image" src="//avatars.mds.yandex.net/i?id=123">
            </a>
            <div class="CbirSites-ItemTitle">Alice Insta</div>
            <a class="Link CbirSites-ItemDomain" href="https://instagram.com/alice_real?utm_medium=organic&utm_source=yandexsmartcamera">go</a>
          </li>
        </ul>"""
        monkeypatch.setattr(
            rie.requests, "post",
            lambda *a, **k: _Resp(json_data={"blocks": [{"params": {"url": "rpt=imageview&cbir_id=1"}}]}),
        )
        monkeypatch.setattr(rie.requests, "get", lambda *a, **k: _Resp(text=cbir_html))

        hits, note = rie.yandex_upload_search(img, use_browser_fallback=False)
        assert len(hits) == 1 and hits[0]["link"] == "https://instagram.com/alice_real"
        assert hits[0]["image_url"] == "https://cdn.site.test/full_alice.jpg"
        assert hits[0]["thumbnail_url"] == "https://avatars.mds.yandex.net/i?id=123"
        assert "HTTP CBIR" in note

        # SmartCaptcha detection aborts immediately and activates session cooldown
        monkeypatch.setattr(
            rie.requests, "post",
            lambda *a, **k: _Resp(url="https://yandex.com/showcaptcha", text="SmartCaptcha check"),
        )
        hits_blk, note_blk = rie.yandex_upload_search(img, use_browser_fallback=True)
        assert hits_blk == [] and "SmartCaptcha" in note_blk
        assert search_engines.is_temporarily_blocked("yandex_cbir") is True

        # Subsequent call respects cooldown without touching network
        monkeypatch.setattr(rie.requests, "post", lambda *a, **k: pytest.fail("should respect cooldown"))
        hits_cd, note_cd = rie.yandex_upload_search(img)
        assert hits_cd == [] and "cooldown" in note_cd
        search_engines._TEMP_BLOCKED.clear()

        # Secondary JSON regex parser fallback
        ssr = '{"url":"https:\\/\\/site.test\\/post\\/1","title":"Blog Photo"}'
        parsed = rie._parse_yandex_cbir_html(ssr)
        assert len(parsed) == 1 and parsed[0]["link"] == "https://site.test/post/1"

    def test_serpapi_bing_and_tineye_local_uploads(self, tmp_path, monkeypatch):
        img = _save_jpeg(tmp_path / "probe.jpg")

        # SerpApi Google Lens local file upload -> image_id -> search.json
        monkeypatch.setattr(
            rie.requests, "post",
            lambda url, **k: _Resp(json_data={"image_id": "img_99"})
            if "serpapi.com/images" in url
            else (
                _Resp(json_data={"tags": [{"actions": [{"actionType": "PagesIncluding", "data": {"value": [
                    {"name": "Bing Hit", "hostPageUrl": "https://b.test/p", "contentUrl": "https://b.test/i.jpg", "thumbnailUrl": "https://b.test/t.jpg"}
                ]}}]}]})
                if "bing.microsoft.com" in url
                else _Resp(json_data={"results": {"matches": [
                    {"score": 99.1, "image_url": "https://t.test/i.jpg", "backlinks": [{"backlink": "https://t.test/page", "backlink_label": "TinEye Page", "crawl_date": "2026-01-01"}]}
                ]}})
            ),
        )
        monkeypatch.setattr(
            rie.requests, "get",
            lambda url, **k: _Resp(json_data={
                "exact_matches": [{"title": "Exact Lens", "link": "https://x.com/alice", "thumbnail": "https://cdn.test/1.jpg", "source": "X"}],
                "visual_matches": [{"title": "Visual Lens", "link": "https://site.test/2", "image": "https://cdn.test/2.jpg", "source": "Site"}],
            }),
        )

        lens_hits = rie.serpapi_google_lens_search(image_path=img, api_key="serp-key")
        assert len(lens_hits) == 2 and lens_hits[0]["engine"] == "serpapi_lens"
        bing_hits = rie.bing_upload_search(img, api_key="bing-key")
        assert len(bing_hits) == 1 and bing_hits[0]["image_url"] == "https://b.test/i.jpg"
        tineye_hits = rie.tineye_upload_search(img, api_key="te-key")
        assert len(tineye_hits) == 1 and tineye_hits[0]["link"] == "https://t.test/page"

        # Aggregate discovery orchestrator
        monkeypatch.setenv("SERPAPI_API_KEY", "serp-key")
        monkeypatch.setenv("BING_VISUAL_SEARCH_KEY", "bing-key")
        monkeypatch.setenv("TINEYE_API_KEY", "te-key")
        monkeypatch.setattr(rie, "yandex_upload_search", lambda p, **k: ([{"link": "https://y.test/1", "engine": "yandex"}], "1 candidate"))
        cands, notes = rie.discover_reverse_image_candidates(image_path=img)
        assert len(cands) == 5 and len(notes) == 4


# ---------------------------------------------------------------------------
# 2. Contextual Web Image Discovery (Tavily, Exa, Brave, DDG, FindingsHub)
# ---------------------------------------------------------------------------

class TestWebImageDiscovery:
    def test_tavily_exa_brave_ddg_and_hub_discovery(self, monkeypatch):
        monkeypatch.setenv("TAVILY_API_KEY", "tk")
        monkeypatch.setenv("EXA_API_KEY", "ek")
        monkeypatch.setenv("BRAVE_API_KEY", "bk")

        def fake_post(url, **k):
            if "tavily" in url:
                return _Resp(json_data={
                    "images": [
                        "https://cdn.test/raw.jpg",
                        {"url": "https://cdn.test/desc.jpg", "description": "Alice portrait"},
                    ],
                    "results": [{"title": "Profile", "url": "https://instagram.com/alice", "content": "bio"}],
                })
            return _Resp(json_data={
                "results": [{"title": "Exa Hit", "url": "https://tiktok.com/@alice", "image": "https://cdn.test/exa.jpg"}],
            })

        def fake_get(url, **k):
            return _Resp(json_data={
                "results": [{
                    "title": "Brave Pic",
                    "url": "https://blog.test/alice",
                    "properties": {"url": "https://blog.test/a.jpg"},
                    "thumbnail": {"src": "https://blog.test/t.jpg"},
                }]
            })

        monkeypatch.setattr(wid.requests, "post", fake_post)
        monkeypatch.setattr(wid.requests, "get", fake_get)
        monkeypatch.setattr(
            "search.engines.duckduckgosearch.DuckDuckGoSearch.search",
            lambda self, q, pages=1, start_page=1: [{"title": "DDG", "link": "https://news.test/alice", "description": "d"}],
        )

        hub = FindingsHub()
        hub.add_url("https://github.com/alice_hub", source="enum")

        cands, notes = wid.discover_hint_image_candidates("Alice site:instagram.com", hub=hub)
        engines = {c["engine"] for c in cands}
        assert {"tavily_images", "tavily_pages", "exa", "brave_images", "duckduckgo", "findings_hub"} <= engines
        assert len(notes) == 5


# ---------------------------------------------------------------------------
# 3. WebFaceHunter End-to-End Verification, Filtering & Side-by-Side Report
# ---------------------------------------------------------------------------

class _FakeHunterEngine:
    """Maps pixel (0,0) red channel to controlled 512D embeddings for deterministic tests."""

    def __init__(self, r_to_emb: dict[int, list[np.ndarray]]):
        self.r_to_emb = r_to_emb

    def extract_faces(self, rgb):
        r_val = int(rgb[0, 0, 0])
        # JPEG compression may shift corner pixel by +-3, so pick nearest key within 5
        best_key = min(self.r_to_emb, key=lambda k: abs(k - r_val))
        embs = self.r_to_emb[best_key] if abs(best_key - r_val) <= 6 else []
        crop = np.full((112, 112, 3), 140, dtype=np.uint8)
        return [
            {
                "bbox":        [20.0, 20.0, 120.0, 120.0],
                "det_score":   0.92,
                "landmarks":   face_onnx.ARCFACE_DST.tolist(),
                "aligned_rgb": crop,
                "embedding":   e,
            }
            for e in embs
        ]


class TestWebFaceHunter:
    def test_html_image_extraction_and_padded_portrait_crop(self, tmp_path):
        html = """<!doctype html>
        <html>
          <head>
            <meta property="og:image" content="/og.jpg">
            <script type="application/ld+json">{"@type":"Person","image":{"url":"https://cdn.test/ld.jpg"}}</script>
          </head>
          <body>
            <img src="/tiny.png" width="16" height="16">
            <img src="/logo.svg">
            <img srcset="/small.jpg 200w, /large.jpg 1200w">
            <img data-src="https://cdn.test/lazy.webp">
          </body>
        </html>"""
        imgs = extract_images_from_html(html, "https://site.test/profile", max_images=6)
        assert imgs == [
            "https://site.test/og.jpg",
            "https://cdn.test/ld.jpg",
            "https://site.test/large.jpg",
            "https://cdn.test/lazy.webp",
        ]

        rgb = np.full((240, 240, 3), 120, dtype=np.uint8)
        out = make_padded_portrait_crop(rgb, [80.0, 80.0, 140.0, 140.0], str(tmp_path / "port.jpg"))
        assert os.path.isfile(out) and stat.S_IMODE(os.stat(out).st_mode) == 0o600

    def test_full_hunt_filters_impostors_classifies_matches_and_exports_html(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision" / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "vision" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        hub = FindingsHub()
        monkeypatch.setattr("analysis.vision.web_search.get_hub", lambda: hub)
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        # Create multi-photo reference folder: 2 photos of target + 1 photo of someone else
        ref_dir = tmp_path / "refs"
        ref_dir.mkdir()
        _save_jpeg(ref_dir / "ref1.jpg", color=(20, 80, 120))
        _save_jpeg(ref_dir / "ref2.jpg", color=(50, 80, 120))
        _save_jpeg(ref_dir / "other_person.jpg", color=(230, 80, 120))

        v_target = _unit(10)
        v_target_2 = _unit(11, base=v_target, noise=0.05)  # same person
        v_web_high = _unit(12, base=v_target, noise=0.10)  # NEW web photo -> CONFIRMED_FACE
        # Build vector at exact 0.43 similarity -> CANDIDATE_FACE (review required)
        orth = _unit(13)
        orth = clustering.l2_normalize(orth - float(np.dot(orth, v_target)) * v_target)
        v_web_med = clustering.l2_normalize(0.43 * v_target + np.sqrt(1.0 - 0.43 ** 2) * orth)
        v_impostor = _unit(99)  # unrelated person -> must be DISCARDED

        engine = _FakeHunterEngine({
            20:  [v_target],
            50:  [v_target_2],
            230: [v_impostor],
            90:  [v_web_high],
            140: [v_web_med],
            190: [v_impostor],
        })

        ref1_bytes = open(ref_dir / "ref1.jpg", "rb").read()
        web_high_bytes = _jpeg_bytes(color=(90, 40, 40))
        web_med_bytes = _jpeg_bytes(color=(140, 40, 40))
        web_imp_bytes = _jpeg_bytes(color=(190, 40, 40))

        # Stub reverse and contextual discovery with 5 candidates (including an HTML page and a loopback URL)
        monkeypatch.setattr(
            "analysis.vision.web_search.discover_reverse_image_candidates",
            lambda **k: (
                [
                    {"title": "Exact Repost", "link": "https://pinterest.com/pin/1", "image_url": "https://cdn.test/repost.jpg", "engine": "serpapi_lens"},
                    {"title": "Insta Profile", "link": "https://instagram.com/alice_found", "image_url": "", "engine": "yandex"},
                    {"title": "Candidate", "link": "https://blog.test/maybe", "image_url": "https://cdn.test/med.jpg", "engine": "yandex"},
                    {"title": "Impostor", "link": "https://stock.test/wrong", "image_url": "https://cdn.test/impostor.jpg", "engine": "yandex"},
                    {"title": "SSRF", "link": "http://127.0.0.1/private.jpg", "image_url": "http://127.0.0.1/private.jpg", "engine": "yandex"},
                ],
                ["yandex: 4 candidate(s)", "serpapi_lens: 1 candidate(s)"],
            ),
        )
        monkeypatch.setattr(
            "analysis.vision.web_search.discover_hint_image_candidates",
            lambda *a, **k: ([], ["tavily: 0 candidate(s)"]),
        )

        # Mock safe_requests_get for public URLs (still running real validate_target_url!)
        from core.net_safety import validate_target_url

        url_map = {
            "https://cdn.test/repost.jpg":   _Resp(content=ref1_bytes, headers={"content-type": "image/jpeg"}),
            "https://instagram.com/alice_found": _Resp(
                text='<html><meta property="og:image" content="https://cdn.test/web_high.jpg"></html>',
                headers={"content-type": "text/html"},
            ),
            "https://cdn.test/web_high.jpg": _Resp(content=web_high_bytes, headers={"content-type": "image/jpeg"}),
            "https://cdn.test/med.jpg":      _Resp(content=web_med_bytes, headers={"content-type": "image/jpeg"}),
            "https://cdn.test/impostor.jpg": _Resp(content=web_imp_bytes, headers={"content-type": "image/jpeg"}),
        }

        def fake_safe_get(_fn, url, **k):
            validate_target_url(url)
            return url_map.get(url, _Resp(status=404))

        monkeypatch.setattr("analysis.vision.web_search.safe_requests_get", fake_safe_get)
        monkeypatch.setattr("analysis.vision.web_search.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))

        pipe = VisionPipeline(cfg)
        rep = pipe.search_web_faces(
            str(ref_dir),
            hint="Alice",
            max_probes=2,
            case_name="hunt_case",
            report_file="hunt_audit.html",
            face_engine=engine,
        )

        assert rep["reference_photos"] == 3
        assert rep["reference_faces"] == 2  # dominant cluster filtered out other_person.jpg!
        assert rep["exact_reposts"] == 1
        assert rep["confirmed_faces"] == 1
        assert rep["candidate_faces"] == 1
        assert rep["discarded_false_positives"] == 1  # impostor filtered out!
        assert [m["match_type"] for m in rep["matches"]] == [
            "EXACT_REPOST", "CONFIRMED_FACE", "CANDIDATE_FACE"
        ]
        assert any(h["handle"] == "alice_found" and h["platform"] == "instagram" for h in rep["discovered_handles"])
        assert [f.value for f in hub.of_kind("username")] == ["alice_found"]
        assert os.path.isfile(rep["report_path"]) and stat.S_IMODE(os.stat(rep["report_path"]).st_mode) == 0o600

        html_doc = open(rep["report_path"], encoding="utf-8").read()
        assert "EXACT REPOST" in html_doc and "CONFIRMED FACE" in html_doc and "REVIEW REQUIRED" in html_doc
        assert "data:image/jpeg;base64," in html_doc
        assert "alice_found" in html_doc

    def test_signature_from_existing_cluster(self, tmp_path):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        img_p = _save_jpeg(tmp_path / "c.jpg")
        mid = store.insert_media(sha256=hashing.sha256_file(img_p), store_path=img_p, pdq_hex="0" * 64, pdq_quality=90)
        vec = _unit(7)
        fid = store.insert_face(mid, crop_path=img_p, bbox=[0, 0, 50, 50], det_score=0.9, embedding=vec)
        cid = store.create_cluster(fid, vec.tobytes())
        store.update_face_cluster(fid, cid)

        hunter = WebFaceHunter(cfg, store)
        sig = hunter.build_reference_signature(f"cluster:{cid}", max_probes=2, work_dir=str(tmp_path))
        assert sig.centroid is not None and len(sig.gallery_embeddings) == 1
        assert img_p in sig.probe_paths

        empty_html = render_web_hunt_report_html({"matches": []}, str(tmp_path / "empty_hunt"))
        assert empty_html.endswith(".html") and os.path.isfile(empty_html)


# ---------------------------------------------------------------------------
# 4. CLI, TUI, Reverse-Image Local Upgrade & AI Planner Tool
# ---------------------------------------------------------------------------

class TestWebSearchWiring:
    def test_cli_actions_main_tui_reverse_and_planner(self, tmp_path, tui, monkeypatch, record):
        img = _save_jpeg(tmp_path / "face.jpg")
        fake_report = {
            "reference_photos": 1, "reference_faces": 1, "candidates_discovered": 5,
            "images_inspected": 4, "discarded_false_positives": 2,
            "exact_reposts": 1, "confirmed_faces": 1, "candidate_faces": 0,
            "engine_notes": ["yandex: 5 candidate(s)"],
            "discovered_handles": [{"platform": "instagram", "handle": "alice", "url": "https://instagram.com/alice"}],
            "matches": [
                {"match_type": "EXACT_REPOST", "confidence": "high", "review_required": False, "similarity": 0.99, "pdq_distance": 2, "engine": "serpapi_lens", "platform": "instagram", "handle": "alice", "page_url": "https://instagram.com/alice"},
                {"match_type": "CONFIRMED_FACE", "confidence": "high", "review_required": False, "similarity": 0.62, "pdq_distance": None, "engine": "yandex", "platform": "", "handle": "", "page_url": "https://blog.test/a"},
                {"match_type": "CANDIDATE_FACE", "confidence": "medium", "review_required": True, "similarity": 0.42, "pdq_distance": None, "engine": "yandex", "platform": "", "handle": "", "page_url": "https://blog.test/b"},
            ],
            "report_path": str(tmp_path / "out.html"),
        }

        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr(cli_actions.VisionPipeline, "search_web_faces", lambda self, *a, **k: fake_report)
        res = cli_actions.run_vision_web_search(img, hint="Alice", report_file="out.html")
        assert res is not None and len(res["matches"]) == 3

        # Main CLI route --vision-web-search
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_web_search", lambda *a, **k: fake_report)
        monkeypatch.setattr(sys, "argv", [
            "main.py", "--vision-web-search", img, "--vision-hint", "Alice",
            "--vision-report", "hunt.html", "--json", "hunt.json",
        ])
        with pytest.raises(SystemExit) as ex:
            main.main()
        assert ex.value.code == 0

        # TUI web-hunt submenu action
        offer = record()
        monkeypatch.setattr(menus, "_offer_hub", offer)
        tui.script("web-hunt", "", "web-hunt", img, "Alice", "hunt.html", "back")
        menus._run_vision_menu()
        assert len(offer.calls) == 1

        # Reverse image search local-file path upgrade
        monkeypatch.setattr("analysis.vision.has_vision_deps", lambda req=None: True)
        assert ri.do_reverse_image_search(img)

        # AI Planner vision_web_face_search: rejects missing URL, rejects local file, redacts matches
        assert planner.TOOL_DISPATCH["vision_web_face_search"]({}, None)["status"] == "error"
        local_err = planner.TOOL_DISPATCH["vision_web_face_search"]({"image_url": img}, None)
        assert local_err["status"] == "error" and "public http(s)" in local_err["summary"]

        ok_step = planner.TOOL_DISPATCH["vision_web_face_search"](
            {"image_url": "https://cdn.test/avatar.jpg", "hint": "Alice"}, None
        )
        assert ok_step["status"] == "ok" and len(ok_step["data"]["matches"]) == 3
        assert "store_path" not in ok_step["data"]["matches"][0]
        assert "ref_crop_path" not in ok_step["data"]["matches"][0]

    def test_reverse_image_local_without_vision_deps_and_error_branches(self, tmp_path, monkeypatch):
        img = _save_jpeg(tmp_path / "local.jpg")
        sub = tmp_path / "folder"
        sub.mkdir()

        # Without vision deps: directory rejected cleanly
        monkeypatch.setattr("analysis.vision.has_vision_deps", lambda req=None: False)
        assert ri.do_reverse_image_search(str(sub)) is False

        # Without vision deps: single file uses local upload aggregator (empty + hit)
        monkeypatch.setattr(ri, "discover_reverse_image_candidates", lambda **k: ([], ["yandex: 0"]))
        assert ri.do_reverse_image_search(img) is False

        monkeypatch.setattr(
            ri,
            "discover_reverse_image_candidates",
            lambda **k: ([{"title": "Hit", "link": "https://site.test/1", "description": "d", "engine": "yandex"}], ["yandex: 1"]),
        )
        assert ri.do_reverse_image_search(img) is True

        # Empty input branch
        monkeypatch.setattr(ri.console, "input", lambda *a, **k: "   ")
        assert ri.do_reverse_image_search(None) is False

        # CLI actions missing deps & exception handling
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: ["onnxruntime"])
        assert cli_actions.run_vision_web_search(img) is None
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr(
            cli_actions.VisionPipeline, "search_web_faces",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        assert cli_actions.run_vision_web_search(img) is None

    def test_engine_edge_cases_and_browser_fallback(self, tmp_path, monkeypatch):
        img = _save_jpeg(tmp_path / "edge.jpg")
        missing = str(tmp_path / "missing.jpg")
        search_engines._TEMP_BLOCKED.clear()

        # Missing keys / missing files return [] cleanly
        for k in ("SERPAPI_API_KEY", "SERPAPI_KEY", "BING_VISUAL_SEARCH_KEY", "BING_SEARCH_KEY",
                  "TINEYE_API_KEY", "TINEYE_PUBLIC_KEY", "TINEYE_PRIVATE_KEY",
                  "TAVILY_API_KEY", "EXA_API_KEY", "BRAVE_API_KEY"):
            monkeypatch.delenv(k, raising=False)
        assert rie.bing_upload_search(img) == []
        assert rie.bing_upload_search(missing, api_key="k") == []
        assert rie.tineye_upload_search(img) == []
        assert rie.tineye_upload_search(missing, api_key="k") == []
        assert rie.serpapi_google_lens_search() == []
        assert rie.serpapi_google_lens_search(api_key="k") == []
        assert rie.yandex_upload_search(missing)[0] == []

        # Transport failures return empty lists cleanly across upload and hint engines
        monkeypatch.setattr(rie.requests, "post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net")))
        monkeypatch.setattr(rie.requests, "get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net")))
        assert rie.bing_upload_search(img, api_key="k") == []
        assert rie.tineye_upload_search(img, api_key="k") == []
        assert rie.serpapi_google_lens_search(image_path=img, api_key="k") == []
        assert rie.serpapi_google_lens_search(image_url="https://cdn.test/a.jpg", api_key="k") == []

        monkeypatch.setattr(wid.requests, "post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net")))
        monkeypatch.setattr(wid.requests, "get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net")))
        assert wid.tavily_image_search("q", api_key="k") == []
        assert wid.tavily_image_search("", api_key="k") == []
        assert wid.exa_image_search("q", api_key="k") == []
        assert wid.exa_image_search("", api_key="k") == []
        assert wid.brave_image_search("q", api_key="k") == []
        assert wid.brave_image_search("", api_key="k") == []
        assert wid.candidates_from_findings_hub(None) == []

        # DDG SearchBlockedError triggers cooldown + generic exception returns []
        from search.engines.duckduckgosearch import SearchBlockedError
        monkeypatch.setattr(
            "search.engines.duckduckgosearch.DuckDuckGoSearch.search",
            lambda self, *a, **k: (_ for _ in ()).throw(SearchBlockedError("captcha")),
        )
        assert wid.ddg_page_search("Alice") == []
        assert search_engines.is_temporarily_blocked("duckduckgo") is True
        _, notes = wid.discover_hint_image_candidates("Alice", engines=["duckduckgo"])
        assert any("cooldown" in n for n in notes)
        search_engines._TEMP_BLOCKED.clear()

        # Yandex HTTP fails -> browser fallback happy + SmartCaptcha blocked
        monkeypatch.setattr(rie, "_yandex_upload_via_browser", lambda p: ([{"link": "https://y.test/b", "engine": "yandex"}], False))
        hits, note = rie.yandex_upload_search(img, use_browser_fallback=True)
        assert len(hits) == 1 and "headless browser" in note

        monkeypatch.setattr(rie, "_yandex_upload_via_browser", lambda p: ([], True))
        hits_b, note_b = rie.yandex_upload_search(img, use_browser_fallback=True)
        assert hits_b == [] and "SmartCaptcha" in note_b
        search_engines._TEMP_BLOCKED.clear()

        # discover_reverse_image_candidates with public URL & 0-candidate notes
        monkeypatch.setenv("SERPAPI_API_KEY", "sk")
        monkeypatch.setenv("BING_VISUAL_SEARCH_KEY", "bk")
        monkeypatch.setenv("TINEYE_API_KEY", "tk")
        monkeypatch.setattr(rie, "serpapi_google_lens_search", lambda **k: [])
        monkeypatch.setattr(rie, "bing_visual_search", lambda u: [])
        monkeypatch.setattr(rie, "tineye_search", lambda u: [])
        monkeypatch.setattr(rie, "yandex_search", lambda u: [{"link": "https://y.test/u", "engine": "yandex"}])
        cands, notes = rie.discover_reverse_image_candidates(image_url="https://cdn.test/u.jpg")
        assert len(cands) == 1 and len(notes) == 4

    def test_web_search_helper_and_signature_edge_cases(self, tmp_path, monkeypatch):
        from analysis.vision import web_search as ws

        # Magic bytes & extension helpers
        assert ws._looks_like_raster_image(b"\x89PNG\r\n\x1a\nxxxx", "image/png") is True
        assert ws._looks_like_raster_image(b"RIFF1234AVI ", "application/octet-stream") is False
        assert ws._looks_like_raster_image(b"RIFF1234WEBP", "image/webp") is True
        assert ws._looks_like_raster_image(b"<svg/>", "image/svg+xml") is False
        assert ws._ext_from_bytes_or_url(b"\x89PNGxxxx", "https://a.test/x") == ".png"
        assert ws._ext_from_bytes_or_url(b"RIFF1234WEBP", "https://a.test/x") == ".webp"
        assert ws._ext_from_bytes_or_url(b"unknown", "https://a.test/img.bmp") == ".bmp"

        # HTML extraction edge cases: JSON-LD list, invalid JSON, data URI, gif
        html = """
        <script type="application/ld+json">{bad json</script>
        <script type="application/ld+json">[{"image":["https://cdn.test/a.jpg",{"url":"https://cdn.test/b.jpg"}]},{"image":"https://cdn.test/c.jpg"}]</script>
        <img src="data:image/png;base64,AAA"><img src="/anim.gif">
        """
        urls = extract_images_from_html(html, "https://site.test/", max_images=5)
        assert urls == ["https://cdn.test/a.jpg", "https://cdn.test/b.jpg", "https://cdn.test/c.jpg"]

        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        no_face_engine = _FakeHunterEngine({0: []})
        hunter = WebFaceHunter(cfg, face_engine=no_face_engine)

        # Reference target input validation guards
        with pytest.raises(ValueError):
            hunter.build_reference_signature("", work_dir=str(tmp_path))
        with pytest.raises(FileNotFoundError):
            hunter.build_reference_signature(str(tmp_path / "nope.jpg"), work_dir=str(tmp_path))
        empty_dir = tmp_path / "empty_dir"
        empty_dir.mkdir()
        with pytest.raises(ValueError):
            hunter.build_reference_signature(str(empty_dir), work_dir=str(tmp_path))
        with pytest.raises(ValueError):
            hunter.build_reference_signature("cluster:9999", work_dir=str(tmp_path))

        # Single file with zero detected faces -> falls back to PDQ-only probe
        no_face_img = _save_jpeg(tmp_path / "landscape.jpg", color=(120, 120, 120))
        sig = hunter.build_reference_signature(no_face_img, work_dir=str(tmp_path))
        assert sig.centroid is None and sig.probe_paths == [os.path.abspath(no_face_img)]

        # Public URL reference + discover_candidates with probe_url + hub
        raw_jpeg = _jpeg_bytes(color=(120, 120, 120))
        monkeypatch.setattr(ws, "get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr(
            ws, "safe_requests_get",
            lambda _fn, url, **k: _Resp(content=raw_jpeg, headers={"content-type": "image/jpeg"})
            if "ok.jpg" in url
            else (_Resp(status=404) if "404" in url else _Resp(content=b"tiny", headers={"content-type": "image/jpeg"})),
        )
        url_sig = hunter.build_reference_signature("https://cdn.test/ok.jpg", work_dir=str(tmp_path))
        assert url_sig.probe_url == "https://cdn.test/ok.jpg"
        assert hunter._fetch_image_bytes("https://cdn.test/404.jpg") is None
        assert hunter._fetch_image_bytes("https://cdn.test/tiny.jpg") is None
        assert hunter._crawl_page_for_images("https://cdn.test/ok.jpg") == []
        assert hunter._crawl_page_for_images("https://cdn.test/404") == []

        # Fallback thumbnail works when origin image_url returns 404/403
        assert hunter._fetch_task_image({
            "image_url": "https://cdn.test/404.jpg",
            "fallback_url": "https://cdn.test/ok.jpg",
        }) == raw_jpeg

        with pytest.raises(RuntimeError):
            hunter.build_reference_signature("https://cdn.test/404.jpg", work_dir=str(tmp_path))

        monkeypatch.setattr(ws, "discover_reverse_image_candidates", lambda **k: ([{"link": "https://a.test/1", "image_url": "https://a.test/1.jpg", "engine": "yandex"}], ["yandex: 1"]))
        monkeypatch.setattr(ws, "discover_hint_image_candidates", lambda *a, **k: ([{"link": "https://a.test/1", "image_url": "https://a.test/1.jpg", "engine": "tavily_images"}], ["tavily: 1"]))
        hub = FindingsHub()
        hub.add_url("https://hub.test/p", source="test")
        monkeypatch.setattr(ws, "get_hub", lambda: hub)
        deduped, notes = hunter.discover_candidates(url_sig, hint="test", include_hub=True)
        assert len(deduped) == 1 and len(notes) == 2
