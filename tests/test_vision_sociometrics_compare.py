"""
Offline unit and integration tests for sociometric facial co-occurrence,
1:1 forensic visual comparison, and rich HTML/CSS image extraction:
  - Logical-event deduplication (video keyframes and 5-minute EXIF bursts),
    grid-collage separation, crowd attenuation, and IdentityGraph enrichment.
  - Direct 1:1 SHA-256 + PDQ Dihedral + ArcFace comparison with bounding-box
    overlays, sequential 0-face CLIP fallback, and CSS background-image/context
    extraction.
"""

from __future__ import annotations

import os
import stat
import sys

import numpy as np
import pytest
from PIL import Image

import main
from analysis.identity_graph import IdentityGraph
from analysis.vision import cli_actions, clustering, face_onnx, hashing
from analysis.vision.compare import compare_images_biometric, draw_annotated_faces
from analysis.vision.config import VisionConfig
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.sociometrics import (
    analyze_person_associates,
    compute_logical_event_key,
    detect_grid_collage,
    enrich_identity_graph_from_vision,
)
from analysis.vision.store import VECTOR_DIM, VisionStore
from analysis.vision.web_search import extract_images_from_html, extract_rich_images_from_html
from cli import menus


def _unit(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise * v)
    return v


def _save_textured_image(path, seed: int = 1, size=(200, 160)) -> str:
    rng = np.random.default_rng(seed)
    x = np.linspace(0, 2 * np.pi, size[0])
    y = np.linspace(0, 2 * np.pi, size[1])
    xx, yy = np.meshgrid(x, y)
    f1 = 1.0 + (seed % 5) * 0.7
    f2 = 1.3 + ((seed * 3) % 7) * 0.5
    phase = (seed * 1.1) % (2 * np.pi)
    arr = np.stack([
        (127.5 + 90.0 * np.sin(f1 * xx + phase) * np.cos(f2 * yy) + rng.integers(-12, 12, size=(size[1], size[0]))).clip(0, 255).astype(np.uint8),
        (127.5 + 85.0 * np.cos(f2 * xx - phase) + 30.0 * np.sin(yy * (1 + seed % 3))).clip(0, 255).astype(np.uint8),
        (127.5 + 80.0 * np.sin((f1 * xx + f2 * yy) * 0.6 + phase)).clip(0, 255).astype(np.uint8),
    ], axis=-1)
    Image.fromarray(arr, mode="RGB").save(path, format="JPEG", quality=92)
    return str(path)


def _save_grid_collage(path, size=(240, 160)) -> str:
    """Create a clear 2-panel side-by-side collage with a crisp central vertical seam."""
    w, h = size
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[:, : w // 2] = (30, 40, 50)
    arr[:, w // 2 :] = (225, 220, 210)
    # Add texture on each half while keeping the sharp vertical split at w//2
    rng = np.random.default_rng(77)
    arr[:, : w // 2] = np.clip(arr[:, : w // 2].astype(int) + rng.integers(-10, 10, (h, w // 2, 3)), 0, 255).astype(np.uint8)
    arr[:, w // 2 :] = np.clip(arr[:, w // 2 :].astype(int) + rng.integers(-10, 10, (h, w - w // 2, 3)), 0, 255).astype(np.uint8)
    Image.fromarray(arr, mode="RGB").save(path, format="JPEG", quality=95)
    return str(path)


class _FakeFaceEngine:
    def __init__(self, face_map: dict[int, list[dict]]):
        self.face_map = face_map

    def extract_faces(self, rgb):
        key = rgb.shape[1]  # key by image width for deterministic test control
        return list(self.face_map.get(key, []))

    def embed_aligned_crop(self, aligned):
        return _unit(int(aligned[0, 0, 0]))


class _FakeClipEngine:
    def __init__(self, vecs: list[np.ndarray]):
        self._vecs = vecs

    def embed(self, paths):
        return self._vecs[: len(paths)]


# ---------------------------------------------------------------------------
# Sociometrics: Logical Events, Collages & IdentityGraph Enrichment
# ---------------------------------------------------------------------------

class TestSociometrics:
    def test_logical_event_keys_and_collage_detector(self, tmp_path):
        # Video keyframes share source_video_id -> identical event key
        k1 = compute_logical_event_key({"id": 10}, [{"source_video_id": 5}])
        k2 = compute_logical_event_key({"id": 11}, [{"source_video_id": 5}])
        assert k1 == k2 == "video:5"

        # EXIF burst within 5-minute bucket collapses; 1 hour later is distinct
        e1 = compute_logical_event_key({"id": 20, "exif_datetime": "2026:05:10 14:01:00", "camera_model": "Pixel"}, [])
        e2 = compute_logical_event_key({"id": 21, "exif_datetime": "2026:05:10 14:04:30", "camera_model": "Pixel"}, [])
        e3 = compute_logical_event_key({"id": 22, "exif_datetime": "2026:05:10 15:15:00", "camera_model": "Pixel"}, [])
        assert e1 == e2 and e1 != e3

        # Smooth textured photo is NOT a collage; 2-panel split IS a collage
        norm_p = _save_textured_image(tmp_path / "norm.jpg", seed=5, size=(240, 160))
        col_p = _save_grid_collage(tmp_path / "collage.jpg", size=(240, 160))
        norm_rgb, _, _ = hashing.decode_canonical_rgb(norm_p)
        col_rgb, _, _ = hashing.decode_canonical_rgb(col_p)
        boxes = [[20.0, 20.0, 90.0, 100.0], [150.0, 20.0, 220.0, 100.0]]
        assert detect_grid_collage(norm_rgb, boxes) is False
        assert detect_grid_collage(col_rgb, boxes) is True

    def test_video_dedup_collage_separation_and_identity_graph_enrichment(self, tmp_path):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)

        v_target = _unit(10)
        v_bob = _unit(20)
        v_carol = _unit(30)  # only appears in a 2-panel collage

        # Parent video + 4 keyframes where Target and Bob appear together -> MUST count as 1 logical event!
        vid_p = _save_textured_image(tmp_path / "vid.jpg", seed=1)
        vid_id = store.insert_media(sha256="v" * 64, store_path=vid_p, media_kind="video")
        crop_p = _save_textured_image(tmp_path / "crop.jpg", seed=2, size=(112, 112))

        c_target = store.create_cluster(1, v_target.tobytes(), label="Alice")
        c_bob = store.create_cluster(2, v_bob.tobytes(), label="Bob")
        c_carol = store.create_cluster(3, v_carol.tobytes(), label="Carol")

        for k in range(4):
            kf_p = _save_textured_image(tmp_path / f"kf{k}.jpg", seed=10 + k, size=(200, 160))
            mid = store.insert_media(sha256=f"{k:064x}", store_path=kf_p, media_kind="keyframe")
            store.record_sighting(
                mid, case_name="case1", source_url=f"https://ig.test/alice/p{k}",
                source_handle="alice_real", source_video_id=vid_id, timestamp_ms=k * 1000,
            )
            f_t = store.insert_face(mid, crop_path=crop_p, bbox=[10, 10, 60, 60], det_score=0.95, embedding=_unit(100 + k, base=v_target, noise=0.04))
            f_b = store.insert_face(mid, crop_path=crop_p, bbox=[100, 10, 150, 60], det_score=0.92, embedding=_unit(200 + k, base=v_bob, noise=0.04))
            store.update_face_cluster(f_t, c_target)
            store.update_face_cluster(f_b, c_bob)

        # Bob also has a solo sighting tied to @bob_friend (for IdentityGraph enrichment!)
        bob_solo_p = _save_textured_image(tmp_path / "bob_solo.jpg", seed=55)
        bob_mid = store.insert_media(sha256="b" * 64, store_path=bob_solo_p, media_kind="image")
        store.record_sighting(bob_mid, case_name="case1", source_url="https://ig.test/bob_friend", source_handle="bob_friend")
        f_bs = store.insert_face(bob_mid, crop_path=crop_p, bbox=[20, 20, 80, 80], det_score=0.91, embedding=v_bob)
        store.update_face_cluster(f_bs, c_bob)

        # Collage image with Target on left and Carol on right -> COLLAGE_COOCCURRENCE!
        col_p = _save_grid_collage(tmp_path / "split.jpg", size=(240, 160))
        col_mid = store.insert_media(
            sha256="c" * 64, store_path=col_p, media_kind="image",
            exif_datetime="2026:06:01 12:00:00", gps_lat=4.6097, gps_lon=-74.0817,
        )
        store.record_sighting(col_mid, case_name="case1", source_url="https://news.test/collage", source_handle="alice_real")
        f_ct = store.insert_face(col_mid, crop_path=crop_p, bbox=[20, 20, 90, 100], det_score=0.94, embedding=v_target)
        f_cc = store.insert_face(col_mid, crop_path=crop_p, bbox=[150, 20, 220, 100], det_score=0.93, embedding=v_carol)
        store.update_face_cluster(f_ct, c_target)
        store.update_face_cluster(f_cc, c_carol)

        rep = analyze_person_associates(
            store, f"cluster:{c_target}", config=cfg, case_name="case1", report_file="assoc.html"
        )
        assert rep["target_media_count"] == 5
        assert rep["logical_events_count"] == 2  # 4 video frames collapsed to 1 + 1 collage = 2!
        assert rep["collage_media_count"] == 1
        assert len(rep["associates"]) == 1
        bob_assoc = rep["associates"][0]
        assert bob_assoc["associate_label"] == "Bob"
        assert bob_assoc["physical_events"] == 1  # NOT 4!
        assert bob_assoc["shared_media_count"] == 4
        assert len(rep["collage_associates"]) == 1
        assert rep["collage_associates"][0]["associate_label"] == "Carol"
        assert rep["collage_associates"][0]["relation_type"] == "COLLAGE_COOCCURRENCE"
        assert any(p["handle_a"] == "alice_real" and p["handle_b"] == "bob_friend" for p in rep["handle_pairs"])
        assert os.path.isfile(rep["report_path"]) and stat.S_IMODE(os.stat(rep["report_path"]).st_mode) == 0o600

        # Automatic IdentityGraph enrichment adds visual_cooccurrence edge
        g = IdentityGraph(seed_handle="alice_real")
        g.add_node("username", "alice_real")
        added = enrich_identity_graph_from_vision(g, db_path=cfg.db_path)
        assert added == 1
        cands = g.rank_alias_candidates("alice_real")
        assert any(c["handle"] == "bob_friend" for c in cands)


# ---------------------------------------------------------------------------
# 1:1 Biometric Comparison, Dihedral Mirroring, CLIP Fallback & HTML Context
# ---------------------------------------------------------------------------

class TestCompareAndRichHtml:
    def test_compare_faces_matrix_mirror_and_clip_fallback(self, tmp_path):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        # Multi-face comparison with annotated bounding boxes and offline HTML export
        img_a = _save_textured_image(tmp_path / "a.jpg", seed=11, size=(200, 160))
        img_b = _save_textured_image(tmp_path / "b.jpg", seed=22, size=(210, 160))
        v_same = _unit(101)
        v_other = _unit(202)
        crop_same = np.full((112, 112, 3), 101, dtype=np.uint8)
        crop_other = np.full((112, 112, 3), 202, dtype=np.uint8)
        f_engine = _FakeFaceEngine({
            200: [
                {"bbox": [10, 10, 70, 70], "det_score": 0.95, "landmarks": face_onnx.ARCFACE_DST.tolist(), "aligned_rgb": crop_same, "embedding": v_same},
                {"bbox": [110, 10, 170, 70], "det_score": 0.90, "landmarks": face_onnx.ARCFACE_DST.tolist(), "aligned_rgb": crop_other, "embedding": v_other},
            ],
            210: [
                {"bbox": [20, 20, 80, 80], "det_score": 0.93, "landmarks": face_onnx.ARCFACE_DST.tolist(), "aligned_rgb": crop_same, "embedding": _unit(103, base=v_same, noise=0.06)},
            ],
        })
        rep = compare_images_biometric(img_a, img_b, config=cfg, face_engine=f_engine, report_file="cmp.html")
        assert rep["overall_verdict"] == "CONFIRMED_SAME_PERSON"
        assert rep["faces_a_count"] == 2 and rep["faces_b_count"] == 1
        assert len(rep["pairs"]) == 2
        assert rep["pairs"][0]["verdict"] == "CONFIRMED_SAME_PERSON"
        assert rep["pairs"][1]["verdict"] == "DIFFERENT_PERSON"
        assert rep["annotated_a_uri"].startswith("data:image/jpeg;base64,")
        assert os.path.isfile(rep["report_path"]) and stat.S_IMODE(os.stat(rep["report_path"]).st_mode) == 0o600

        # Horizontal mirror detection via 8-way PDQ Dihedral matching
        orig_rgb, _, _ = hashing.decode_canonical_rgb(img_a)
        mir_path = str(tmp_path / "a_mirror.jpg")
        Image.fromarray(np.ascontiguousarray(np.fliplr(orig_rgb)), mode="RGB").save(mir_path, format="JPEG", quality=95)
        empty_face_engine = _FakeFaceEngine({})
        rep_mir = compare_images_biometric(img_a, mir_path, config=cfg, face_engine=empty_face_engine, clip_engine=_FakeClipEngine([_unit(1), _unit(1)]))
        assert rep_mir["pdq_distance"] is not None and rep_mir["pdq_distance"] <= 8
        assert rep_mir["pdq_transform"] == "flip_h"
        assert "TRANSFORMED_REPOST" in rep_mir["overall_verdict"]

        # Zero-face sequential CLIP visual similarity fallback
        v_scene = _unit(55)
        rep_clip = compare_images_biometric(
            img_a, img_b, config=cfg,
            face_engine=empty_face_engine,
            clip_engine=_FakeClipEngine([v_scene, _unit(56, base=v_scene, noise=0.05)]),
        )
        assert rep_clip["clip_similarity"] is not None and rep_clip["clip_similarity"] >= 0.88
        assert rep_clip["clip_verdict"] == "CONFIRMED_VISUAL"
        assert rep_clip["overall_verdict"] == "CONFIRMED_VISUAL"

        # Bounding-box overlay helper returns inline JPEG data URI
        uri = draw_annotated_faces(orig_rgb, [[10, 10, 60, 60]], ["A1"], ["high"])
        assert uri.startswith("data:image/jpeg;base64,")

    def test_rich_html_extracts_css_backgrounds_captions_and_dates(self):
        html = """<!doctype html>
        <html>
          <head>
            <meta property="article:published_time" content="2026-04-18T10:30:00Z">
            <style>
              .hero { background-image: url('/assets/hero_banner.jpg'); }
              .font { src: url('/fonts/icon.woff2'); }
            </style>
          </head>
          <body>
            <figure>
              <img src="/photos/team.jpg" alt="Team photo">
              <figcaption>Alice and Bob at Berlin summit</figcaption>
            </figure>
            <div class="avatar" style="background-image: url('https://cdn.test/avatar_bg.webp')">Profile Alice</div>
          </body>
        </html>"""
        rich = extract_rich_images_from_html(html, "https://blog.test/post/1", max_images=6)
        urls = [r["url"] for r in rich]
        assert urls == [
            "https://blog.test/photos/team.jpg",
            "https://cdn.test/avatar_bg.webp",
            "https://blog.test/assets/hero_banner.jpg",
        ]
        assert rich[0]["published_at"] == "2026-04-18T10:30:00Z"
        assert "Berlin summit" in rich[0]["caption"]
        assert "Profile Alice" in rich[1]["caption"]
        # Backward-compatible flat URL helper matches exactly
        assert extract_images_from_html(html, "https://blog.test/post/1", max_images=6) == urls


# ---------------------------------------------------------------------------
# CLI & TUI Dispatch for Sociometrics and 1:1 Comparison
# ---------------------------------------------------------------------------

class TestPar1Wiring:
    def test_cli_actions_main_and_tui_routes(self, tmp_path, tui, monkeypatch):
        img_a = _save_textured_image(tmp_path / "p1.jpg", seed=1)
        img_b = _save_textured_image(tmp_path / "p2.jpg", seed=2)

        fake_assoc = {
            "target_label": "Alice", "target_media_count": 3, "logical_events_count": 2,
            "associates": [{"associate_label": "Bob", "relation_type": "PHYSICAL_COOCCURRENCE", "score": 0.6, "physical_events": 2, "collage_events": 0, "handles": ["bob"], "sample_sources": ["https://s.test/1"]}],
            "collage_associates": [], "report_path": str(tmp_path / "a.html"),
        }
        fake_cmp = {
            "overall_verdict": "CONFIRMED_SAME_PERSON", "exact_sha256": False,
            "pdq_distance": 120, "pdq_transform": "orig", "faces_a_count": 1, "faces_b_count": 1,
            "clip_similarity": None, "clip_verdict": "",
            "pairs": [{"face_a": "A1", "face_b": "B1", "similarity": 0.78, "confidence": "high", "verdict": "CONFIRMED_SAME_PERSON"}],
            "report_path": str(tmp_path / "c.html"),
        }

        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr(cli_actions.VisionPipeline, "analyze_associates", lambda self, *a, **k: fake_assoc)
        monkeypatch.setattr(cli_actions.VisionPipeline, "compare_images", lambda self, *a, **k: fake_cmp)

        assert cli_actions.run_vision_associates("cluster:1") is not None
        assert cli_actions.run_vision_compare(img_a, img_b) is not None

        # Main CLI dispatch
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_associates", lambda *a, **k: fake_assoc)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_compare", lambda *a, **k: fake_cmp)

        monkeypatch.setattr(sys, "argv", ["main.py", "--vision-associates", "cluster:1", "--json", "a.json"])
        with pytest.raises(SystemExit) as ex1:
            main.main()
        assert ex1.value.code == 0

        monkeypatch.setattr(sys, "argv", ["main.py", "--vision-compare", img_a, img_b, "--json", "c.json"])
        with pytest.raises(SystemExit) as ex2:
            main.main()
        assert ex2.value.code == 0

        # TUI menu dispatch for both compare & associates (plus empty-input guards)
        tui.script(
            "compare", "", "", "compare", img_a, img_b, "cmp.html",
            "associates", "", "associates", "cluster:1", "assoc.html", "back",
        )
        menus._run_vision_menu()

    def test_sociometrics_compare_edge_cases_and_pipeline_delegation(self, tmp_path, monkeypatch):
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

        # Event key parent_id & invalid EXIF fallback; horizontal collage split; missing DB enrichment
        assert compute_logical_event_key({"id": 5, "parent_id": 2}, []) == "parent:2"
        assert compute_logical_event_key({"id": 6, "exif_datetime": "not-a-date"}, []) == "media:6"
        assert enrich_identity_graph_from_vision(IdentityGraph(seed_handle="x"), db_path=str(tmp_path / "nope.db")) == 0

        # Horizontal 2-panel collage detection
        h_col = np.zeros((160, 200, 3), dtype=np.uint8)
        h_col[:80, :] = 30
        h_col[80:, :] = 230
        assert detect_grid_collage(h_col, [[40, 10, 90, 60], [40, 100, 90, 150]]) is True
        assert detect_grid_collage(np.zeros((40, 40, 3), dtype=np.uint8)) is False

        # Photo-path target resolution + crowd attenuation (6 faces) + empty-matches HTML report
        v_t = _unit(300)
        p_crowd = _save_textured_image(tmp_path / "crowd.jpg", seed=50, size=(200, 160))
        mid = store.insert_media(sha256="f" * 64, store_path=p_crowd)
        store.record_sighting(mid, case_name="crowd_case", source_url="https://event.test/1")
        f_t = store.insert_face(mid, crop_path=p_crowd, bbox=[10, 10, 30, 30], det_score=0.95, embedding=v_t)
        c_t = store.create_cluster(f_t, v_t.tobytes(), label="TargetCrowd")
        store.update_face_cluster(f_t, c_t)
        for i in range(5):
            vo = _unit(310 + i)
            fo = store.insert_face(mid, crop_path=p_crowd, bbox=[40 + i * 25, 10, 60 + i * 25, 30], det_score=0.9, embedding=vo)
            co = store.create_cluster(fo, vo.tobytes())
            store.update_face_cluster(fo, co)

        crop = np.full((112, 112, 3), 101, dtype=np.uint8)
        photo_eng = _FakeFaceEngine({200: [{"bbox": [10, 10, 50, 50], "det_score": 0.95, "landmarks": face_onnx.ARCFACE_DST.tolist(), "aligned_rgb": crop, "embedding": v_t}]})
        rep_crowd = pipe.analyze_associates(p_crowd, case_name="crowd_case", face_engine=photo_eng)
        assert len(rep_crowd["associates"]) == 5
        # Crowd weight = 2/6 = 0.333 -> Noisy-OR score = 0.35 * 0.3333 = 0.1167 < single-pair 0.35!
        assert rep_crowd["associates"][0]["score"] < 0.20

        # Empty-matches case and input validation guards
        rep_empty = pipe.analyze_associates(f"cluster:{c_t}", case_name="other_case", report_file="empty_assoc.html")
        assert rep_empty["target_media_count"] == 0 and os.path.isfile(rep_empty["report_path"])
        with pytest.raises(ValueError):
            pipe.analyze_associates("")
        with pytest.raises(ValueError):
            pipe.analyze_associates("cluster:99999")
        with pytest.raises(FileNotFoundError):
            pipe.analyze_associates(str(tmp_path / "missing.jpg"))

        # Verify medium review band, non-matching CLIP scene, >720px downscale, and input guards
        p_big = _save_textured_image(tmp_path / "big.jpg", seed=61, size=(800, 600))
        p_other = _save_textured_image(tmp_path / "other2.jpg", seed=62, size=(200, 160))

        class _NoEmbedEngine:
            def extract_faces(self, rgb):
                orth = _unit(401)
                orth = clustering.l2_normalize(orth - float(np.dot(orth, v_t)) * v_t)
                v_med = clustering.l2_normalize(0.43 * v_t + np.sqrt(1.0 - 0.43 ** 2) * orth)
                vec = v_t if rgb.shape[1] == 800 else v_med
                return [{"bbox": [20, 20, 100, 100], "det_score": 0.9, "landmarks": face_onnx.ARCFACE_DST.tolist(), "aligned_rgb": crop, "embedding": vec}]

        rep_same = pipe.compare_images(p_big, p_big, face_engine=_NoEmbedEngine())
        assert rep_same["overall_verdict"] == "EXACT_IDENTICAL_FILE"

        rep_med = pipe.compare_images(p_big, p_other, face_engine=_NoEmbedEngine(), report_file="med_cmp.html")
        assert rep_med["overall_verdict"] == "CANDIDATE_REVIEW"

        # Remote URL comparison via mocked safe_requests_get
        raw_bytes = open(p_other, "rb").read()
        class _R:
            status_code = 200
            def raise_for_status(self): pass
            def iter_content(self, chunk_size=8192): yield raw_bytes
            def close(self): pass
        monkeypatch.setattr("analysis.vision.compare.safe_requests_get", lambda *a, **k: _R())
        rep_url = pipe.compare_images(
            "https://cdn.test/img_a.jpg", p_big,
            face_engine=_FakeFaceEngine({}),
            clip_engine=_FakeClipEngine([_unit(1), _unit(2)]),
        )
        assert rep_url["clip_verdict"] == "DIFFERENT_SCENE" and rep_url["overall_verdict"] == "NO_MATCH"

        with pytest.raises(ValueError):
            pipe.compare_images("", p_big)
        with pytest.raises(FileNotFoundError):
            pipe.compare_images(str(tmp_path / "missing.jpg"), p_big)

        # CLI helper validation and missing-dependency fallback paths
        assert cli_actions.run_vision_associates("cluster:99999", config=cfg) is None
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: ["onnxruntime"])
        assert cli_actions.run_vision_compare(p_big, p_other, config=cfg) is None
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        assert cli_actions.run_vision_compare(str(tmp_path / "nope.jpg"), p_other, config=cfg) is None
