"""
Integration tests verifying ScannUs <-> Visual Intelligence wiring:
media_downloader persistent store, IdentityGraph PDQ/face signals, DBManager
cross-case visual hits, AI Planner privacy-safe vision tools, CLI routes,
and interactive TUI menus.
"""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest
from PIL import Image

import main
import utils.media_downloader as md
from analysis.identity_graph import IdentityGraph
from analysis.vision import cli_actions, clustering
from analysis.vision.config import VisionConfig
from analysis.vision.store import VECTOR_DIM, VisionStore
from cli import menus, results_menu
from core import database, planner


def _unit(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> list[float]:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise * v)
    return v.tolist()


class TestMediaDownloaderStoreIntegration:
    def test_download_media_persists_content_store_and_optional_zip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(md, "DIR_MEDIA", str(tmp_path))
        monkeypatch.setattr(md, "_download_videos_ytdlp", lambda u, d: [])
        monkeypatch.setattr(md, "_extract_video_urls_selenium_interaction", lambda u: [])
        monkeypatch.setattr(md, "_scrape_media_urls_static", lambda u, h, k: ["https://acme.test/p.jpg"])

        def write_img(urls, temp_dir, *args, **kwargs):
            folder = os.path.join(temp_dir, "images")
            os.makedirs(folder, exist_ok=True)
            Image.new("RGB", (64, 64), (10, 20, 30)).save(os.path.join(folder, "p.jpg"), format="JPEG")
            return 1, 0, 0

        monkeypatch.setattr(md, "_download_batch_sync", write_img)
        monkeypatch.setattr("core.config.DIR_VISION", str(tmp_path / "vision"))
        monkeypatch.setattr("core.config.DIR_VISION_CROPS", str(tmp_path / "vision" / "crops"))
        monkeypatch.setattr("core.config.DIR_MODELS", str(tmp_path / "models"))
        monkeypatch.setattr("core.config.DIR_REPORTS", str(tmp_path / "reports"))

        ok = md.download_media(
            "https://acme.test/gallery",
            None,
            media_type="images",
            persist_store=True,
            create_zip=False,
            index_vision=True,
            case_name="scrape_case",
        )
        assert ok is True
        assert list(tmp_path.glob("*.zip")) == []
        store_files = list((tmp_path / "store").rglob("*.jpg"))
        assert len(store_files) == 1
        vstore = VisionStore(str(tmp_path / "vision" / "vision.db"))
        assert vstore.stats("scrape_case")["media_total"] == 1


class TestIdentityGraphAndCrossCaseVision:
    def test_identity_graph_correlates_avatar_pdq_and_two_band_faces(self, tmp_path, monkeypatch):
        g = IdentityGraph("alice")
        v_base = np.array(_unit(11), dtype=np.float32)
        v_high = _unit(12, base=v_base, noise=0.05)  # similarity >> 0.50
        # Build vector at exact ~0.43 similarity (medium band 0.38..0.50 -> review required)
        orth = np.array(_unit(13), dtype=np.float32)
        orth = orth - float(np.dot(orth, v_base)) * v_base
        orth = clustering.l2_normalize(orth)
        v_med = clustering.l2_normalize(0.43 * v_base + np.sqrt(1.0 - 0.43 ** 2) * orth).tolist()

        g.link_artifact("alice", "avatar", "sha_a", meta={
            "sha256": "a" * 64, "pdq_hex": "0" * 64, "pdq_quality": 90, "face_embedding": v_base.tolist(),
        })
        g.link_artifact("alice_new", "avatar", "sha_b", meta={
            "sha256": "b" * 64, "pdq_hex": "0" * 63 + "f", "pdq_quality": 85, "face_embedding": v_high,
        })
        g.link_artifact("alice_maybe", "avatar", "sha_c", meta={
            "sha256": "c" * 64, "face_embedding": v_med,
        })

        added = g.correlate_shared_artifacts()
        assert added >= 3
        cands = {c["handle"]: c for c in g.rank_alias_candidates("alice")}
        assert "alice_new" in cands and cands["alice_new"]["confidence"] == "high"
        assert "alice_maybe" in cands
        assert any("review required" in r for r in cands["alice_maybe"]["reasons"])

        sels = g.selectors_summary()
        assert "avatar_pdqs" in sels and "face_embeddings" in sels

        # Cross-case lookup via DBManager enriches hits from vision.db
        monkeypatch.setattr(database, "DIR_VISION", str(tmp_path / "vision"))
        vstore = VisionStore(str(tmp_path / "vision" / "vision.db"))
        mid = vstore.insert_media(sha256="a" * 64, store_path="/tmp/a.jpg", pdq_hex="0" * 64, pdq_quality=90)
        vstore.record_sighting(mid, case_name="older_case", source_url="https://old.test/av.jpg")

        db = database.DBManager(str(tmp_path / "cases.db"))
        xc = db.find_cross_case_matches(sels, exclude_case="current_case")
        assert any(m["case_name"] == "older_case" and m["kind"].startswith("vision_") for m in xc)


class TestPlannerVisionTools:
    def test_vision_search_text_redacts_paths_and_handles_missing_deps(self, monkeypatch):
        assert planner.TOOL_DISPATCH["vision_search_text"]({"query": " "}, None)["status"] == "error"

        # Missing optional dep -> clean error
        class NoDepsPipe:
            def search_text(self, *a, **k):
                raise ImportError("fastembed missing")

        monkeypatch.setattr("analysis.vision.pipeline.VisionPipeline", NoDepsPipe)
        res_err = planner.TOOL_DISPATCH["vision_search_text"]({"query": "passport"}, None)
        assert res_err["status"] == "error" and "vision extras" in res_err["summary"]

        # Success -> returns ONLY redacted metadata (no store_path, no raw vectors)
        class OkPipe:
            def search_text(self, q, top_k=8, case_name=""):
                return [{
                    "media_id": 7,
                    "similarity": 0.81,
                    "store_path": "/home/secret_user/outputs/media/store/aa/x.jpg",
                    "gps_lat": 4.6,
                    "gps_lon": -74.0,
                    "camera_model": "Pixel 9",
                    "sightings": [{"source_url": "https://site.test/p.jpg", "source_handle": "alice", "case_name": "c1", "timestamp_ms": 1500}],
                }]

        monkeypatch.setattr("analysis.vision.pipeline.VisionPipeline", OkPipe)
        res_ok = planner.TOOL_DISPATCH["vision_search_text"]({"query": "passport", "top_k": "bad"}, None)
        assert res_ok["status"] == "ok"
        match = res_ok["data"]["matches"][0]
        assert "store_path" not in match and "embedding" not in match
        assert match["gps_present"] is True and match["handles"] == ["alice"]

    def test_vision_case_summary(self, tmp_path, monkeypatch):
        vstore = VisionStore(str(tmp_path / "vision.db"))
        monkeypatch.setattr("analysis.vision.store.VisionStore", lambda *a, **k: vstore)
        res = planner.TOOL_DISPATCH["vision_case_summary"]({"case_name": ""}, None)
        assert res["status"] == "ok" and "0 media" in res["summary"]


class TestCliActionsMainAndMenus:
    def test_cli_actions_render_and_warn_gracefully(self, tmp_path, monkeypatch, capsys):
        cfg = VisionConfig(
            db_path=str(tmp_path / "v.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        img = tmp_path / "pic.jpg"
        Image.new("RGB", (64, 64), (20, 40, 60)).save(img, format="JPEG")

        assert cli_actions.run_vision_ingest(str(img), config=cfg, process=False) is True
        assert cli_actions.run_vision_clusters(config=cfg) is True
        assert cli_actions.run_vision_report("audit.html", config=cfg) is True
        assert cli_actions.run_vision_search_image(str(img), config=cfg) is True
        st = cli_actions.run_vision_status(config=cfg)
        assert st["media_total"] == 1

        # Missing optional deps display clean warning instead of crashing
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: ["fastembed"])
        assert cli_actions.run_vision_search_text("car", config=cfg) is False
        assert cli_actions.run_vision_search_face(str(img), config=cfg) is False
        assert cli_actions.run_vision_process(config=cfg) is False
        flat_out = " ".join(capsys.readouterr().out.split())
        assert 'pip install -e ".[vision]"' in flat_out

        # Happy rendering paths for text search, face search, process, clusters & pull_models
        monkeypatch.setattr(cli_actions, "missing_vision_deps", lambda req=None: [])
        monkeypatch.setattr(
            cli_actions.VisionPipeline, "process_queues",
            lambda self: {"face": {"processed": 2, "faces_found": 3, "errors": 0}, "clip": {"processed": 2, "errors": 0}},
        )
        assert cli_actions.run_vision_process(config=cfg) is True

        monkeypatch.setattr(
            cli_actions.VisionPipeline, "search_text",
            lambda self, q, **k: [{"media_id": 1, "similarity": 0.88, "store_path": str(img), "sightings": [{"case_name": "c1", "source_url": "https://a.test/1.jpg"}]}],
        )
        assert cli_actions.run_vision_search_text("car", config=cfg) is True
        monkeypatch.setattr(cli_actions.VisionPipeline, "search_text", lambda self, q, **k: [])
        assert cli_actions.run_vision_search_text("nothing", config=cfg) is True

        monkeypatch.setattr(
            cli_actions.VisionPipeline, "search_face",
            lambda self, t, **k: {
                "faces_found": 1,
                "results": [{
                    "query_face_index": 0, "det_score": 0.92,
                    "matches": [
                        {"similarity": 0.81, "confidence": "high", "cluster_id": 1, "store_path": str(img), "sightings": [{"case_name": "c1", "source_url": "https://a.test/f.jpg"}]},
                        {"similarity": 0.62, "confidence": "medium", "cluster_id": None, "store_path": str(img), "sightings": []},
                    ],
                }],
            },
        )
        assert cli_actions.run_vision_search_face(str(img), config=cfg) is True
        monkeypatch.setattr(cli_actions.VisionPipeline, "search_face", lambda self, t, **k: {"faces_found": 0, "results": []})
        assert cli_actions.run_vision_search_face(str(img), config=cfg) is True

        monkeypatch.setattr(cli_actions, "pull_all_models", lambda *a, **k: {"buffalo_sc": ["det.onnx"]})
        assert cli_actions.run_vision_pull_models(config=cfg) is True
        monkeypatch.setattr(cli_actions, "pull_all_models", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("net err")))
        assert cli_actions.run_vision_pull_models(config=cfg) is False

        assert cli_actions.run_vision_search_text("", config=cfg) is False
        assert cli_actions.run_vision_ingest(str(tmp_path / "missing.jpg"), config=cfg, process=False) is False
        assert cli_actions.build_vision_config(det_size=960, face_profile="high_precision").det_size == (960, 960)

    def test_main_vision_routes_and_media_scrape_flags(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)

        called = []
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_pull_models", lambda **k: called.append("pull") or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_ingest", lambda t, **k: called.append(("ingest", t)) or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_process", lambda **k: called.append("process") or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_search_text", lambda q, **k: called.append(("text", q)) or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_search_image", lambda t, **k: called.append(("image", t)) or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_search_face", lambda t, **k: called.append(("face", t)) or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_clusters", lambda **k: called.append("clusters") or True)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_report", lambda f, **k: called.append(("report", f)) or True)

        monkeypatch.setattr(sys, "argv", [
            "main.py", "--vision-pull-models", "--vision-ingest", "a.jpg",
            "--vision-process", "--vision-search-text", "car",
            "--vision-search-image", "b.jpg", "--vision-search-face", "c.jpg",
            "--vision-clusters", "--vision-report", "out.html", "--det-size", "960", "--no-clip",
        ])
        with pytest.raises(SystemExit) as ex:
            main.main()
        assert ex.value.code == 0
        assert "pull" in called and ("ingest", "a.jpg") in called and ("report", "out.html") in called

        # --media-scrape with --index-vision --zip forwards kwargs
        seen = {}
        monkeypatch.setattr(main, "download_media", lambda *a, **k: seen.update(k) or True)
        monkeypatch.setattr(sys, "argv", ["main.py", "--media-scrape", "https://acme.test", "--index-vision", "--zip"])
        with pytest.raises(SystemExit) as ex2:
            main.main()
        assert ex2.value.code == 0 and seen["index_vision"] is True and seen["create_zip"] is True

    def test_tui_vision_submenu_and_results_menu_vision_action(self, tui, monkeypatch, record):
        fakes = {
            name: record(True)
            for name in (
                "run_vision_ingest", "run_vision_search_text", "run_vision_search_face",
                "run_vision_search_image", "run_vision_clusters", "run_vision_process",
                "run_vision_report", "run_vision_status", "run_vision_pull_models",
            )
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(f"analysis.vision.cli_actions.{name}", fake)

        tui.script(
            "ingest", "",
            "ingest", "img.jpg", True,
            "text", "",
            "text", "passport",
            "face", "",
            "face", "f.jpg",
            "image", "",
            "image", "i.jpg",
            "clusters",
            "process",
            "report", "r.html",
            "status",
            "pull", False,
            "back",
        )
        menus._run_vision_menu()
        assert all(len(f.calls) == 1 for f in fakes.values())

        # URL analysis menu vision action
        tui.script("vision", "back")
        results_menu.process_selected_url("https://acme.test/photo.jpg")
        assert len(fakes["run_vision_ingest"].calls) == 2

        # Main menu choice "vision" dispatches to _run_vision_menu
        hit = record()
        monkeypatch.setattr(menus, "_run_vision_menu", hit)
        menus._run_main_choice("vision")
        assert len(hit.calls) == 1
