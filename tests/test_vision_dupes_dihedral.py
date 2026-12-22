"""
Offline unit and integration tests for perceptual near-duplicate clustering,
D4 dihedral mirror/rotation matching, orphan pruning, and DB merging:
  - Dual threshold syntax ('90%' vs '25b'), medoid-guarded anti-chaining
    clustering (non-destructive), incremental repost lookup, cross-handle
    pivots, and MIH256 cross-case queries.
  - Dihedral mirror matching and sequential 0-face CLIP fallback in
    WebFaceHunter, orphan cleanup preserving Watchlist targets, and
    hardlink-first external DB merging.
"""

from __future__ import annotations

import os
import stat
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import main
from analysis.vision import cli_actions, clustering, hashing
from analysis.vision.config import VisionConfig
from analysis.vision.dupes import (
    cluster_near_duplicates,
    find_incremental_reposts,
    parse_pdq_threshold,
)
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.store import VECTOR_DIM, VisionStore
from analysis.vision.watchlist import add_to_watchlist
from analysis.vision.web_search import WebFaceHunter
from cli import menus
from core import state
from core.findings import FindingsHub


def _unit(seed: int, base: np.ndarray | None = None, noise: float = 0.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise * v)
    return v


def _save_asymmetric_photo(path, seed: int = 1, size=(240, 200)) -> str:
    rng = np.random.default_rng(seed)
    x = np.linspace(0, 2 * np.pi, size[0])
    y = np.linspace(0, 2 * np.pi, size[1])
    xx, yy = np.meshgrid(x, y)
    arr = np.stack([
        (127 + 90 * np.sin(1.4 * xx + seed) * np.cos(1.7 * yy) + rng.integers(-6, 6, (size[1], size[0]))).clip(0, 255).astype(np.uint8),
        (127 + 80 * np.cos(2.1 * xx - seed) + 35 * np.sin(1.3 * yy)).clip(0, 255).astype(np.uint8),
        (127 + 85 * np.sin(0.9 * xx + 1.5 * yy + seed)).clip(0, 255).astype(np.uint8),
    ], axis=-1)
    Image.fromarray(arr, mode="RGB").save(path, format="JPEG", quality=92)
    return str(path)


def _flip_hex_bits(hex_str: str, n_bits: int, start_bit: int = 0) -> str:
    val = int(hex_str, 16)
    for b in range(start_bit, start_bit + n_bits):
        val ^= 1 << b
    return f"{val:064x}"


class _Resp:
    def __init__(self, *, content=b"", headers=None, status=200):
        self.status_code = status
        self.content = content
        self.headers = headers or {"content-type": "image/jpeg"}

    def iter_content(self, chunk_size=8192):
        yield self.content

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Dual Thresholds, Anti-Chaining Near-Duplicates, Dihedral & Incremental Lookup
# ---------------------------------------------------------------------------

class TestNearDuplicatesAndDihedral:
    def test_parse_pdq_threshold_variants(self):
        assert parse_pdq_threshold("90%") == 25
        assert parse_pdq_threshold("25b") == 25
        assert parse_pdq_threshold("31") == 31
        assert parse_pdq_threshold(28) == 28
        assert parse_pdq_threshold("100%") == 0
        with pytest.raises(ValueError):
            parse_pdq_threshold("invalid!")

    def test_anti_chaining_medoid_guard_and_dihedral_mirror_grouping(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        monkeypatch.setattr("analysis.vision.dupes.get_hub", lambda: FindingsHub())
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        # Pair an image with its horizontally mirrored copy to verify flip_h grouping
        orig_p = _save_asymmetric_photo(tmp_path / "orig.jpg", seed=3, size=(240, 200))
        orig_rgb, _, _ = hashing.decode_canonical_rgb(orig_p)
        mir_p = str(tmp_path / "mirror.jpg")
        Image.fromarray(np.ascontiguousarray(np.fliplr(orig_rgb)), mode="RGB").save(mir_p, format="JPEG", quality=92)

        pdq_orig = hashing.compute_pdq(orig_p)
        pdq_mir = hashing.compute_pdq(mir_p)
        m1 = store.insert_media(
            sha256=hashing.sha256_file(orig_p), store_path=orig_p,
            width=240, height=200, pdq_hex=pdq_orig["pdq_hex"], pdq_quality=95,
        )
        m2 = store.insert_media(
            sha256=hashing.sha256_file(mir_p), store_path=mir_p,
            width=240, height=200, pdq_hex=pdq_mir["pdq_hex"], pdq_quality=90,
        )
        store.record_sighting(m1, case_name="c1", source_url="https://ig.test/alice", source_handle="alice")
        store.record_sighting(m2, case_name="c2", source_url="https://x.test/alice_alt", source_handle="alice_alt")

        # Anti-chaining check: B is 20 bits from A and C is 20 bits from B (40 bits from A);
        # at 25b threshold, A and B group together while C remains excluded from A's group.
        h_a = "0" * 64
        h_b = _flip_hex_bits(h_a, 20, start_bit=0)
        h_c = _flip_hex_bits(h_b, 20, start_bit=20)  # dist(A, C) == 40 > 25!
        ma = store.insert_media(sha256="1" * 64, store_path="/nonexistent/a.jpg", width=800, height=600, pdq_hex=h_a, pdq_quality=99)
        mb = store.insert_media(sha256="2" * 64, store_path="/nonexistent/b.jpg", width=600, height=400, pdq_hex=h_b, pdq_quality=90)
        mc = store.insert_media(sha256="3" * 64, store_path="/nonexistent/c.jpg", width=400, height=300, pdq_hex=h_c, pdq_quality=85)

        rep = cluster_near_duplicates(store, threshold="90%", dihedral=True, config=cfg, report_file="dupes.html")
        assert rep["groups_count"] == 2
        # Confirm mirror group detected flip_h + emitted cross-handle link (alice <-> alice_alt)
        mir_grp = next(g for g in rep["groups"] if m1 in {x["media_id"] for x in g["members"]})
        assert mir_grp["has_dihedral"] is True
        assert any(x["transform"] == "flip_h" for x in mir_grp["members"])
        assert any(p["handle_a"] == "alice" and p["handle_b"] == "alice_alt" for p in rep["handle_pairs"])
        # Confirm anti-chaining: C (40b from A) was NOT absorbed into A+B's group!
        ab_grp = next(g for g in rep["groups"] if ma in {x["media_id"] for x in g["members"]})
        ab_ids = {x["media_id"] for x in ab_grp["members"]}
        assert ab_ids == {ma, mb} and mc not in ab_ids
        # Non-destructive check: both files still exist on disk + HTML report 0o600
        assert os.path.isfile(orig_p) and os.path.isfile(mir_p)
        assert os.path.isfile(rep["report_path"]) and stat.S_IMODE(os.stat(rep["report_path"]).st_mode) == 0o600

        # Incremental O(|new|) lookup on newly added m2 identifies m1 as a flip_h repost
        inc = find_incremental_reposts(store, [m2], threshold="25b", dihedral=True, config=cfg)
        assert len(inc) == 1 and inc[0]["match_media_id"] == m1 and inc[0]["transform"] == "flip_h"

        # MIH256 cross-case lookup surfaces c1 when excluding c2
        cross = store.find_cross_case_visual_matches(pdq_hexes=[pdq_orig["pdq_hex"]], exclude_case="c2")
        assert any(c["case_name"] == "c1" and c["kind"] == "vision_pdq" for c in cross)


# ---------------------------------------------------------------------------
# Dihedral & Sequential CLIP Verification, Orphan Pruning & Hardlink Merge
# ---------------------------------------------------------------------------

class TestAntiEvasionPruneAndMerge:
    def test_web_hunter_dihedral_mirror_and_zero_face_clip_fallback(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            enable_clip=True,
            use_subprocesses=False,
        )
        store = VisionStore(cfg.db_path, config=cfg)
        monkeypatch.setattr("analysis.vision.web_search.get_hub", lambda: FindingsHub())
        monkeypatch.setattr("analysis.vision.web_search.get_bucket", lambda name: SimpleNamespace(wait=lambda: None))
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        ref_p = _save_asymmetric_photo(tmp_path / "obj_ref.jpg", seed=9, size=(240, 200))
        ref_rgb, _, _ = hashing.decode_canonical_rgb(ref_p)
        mir_p = str(tmp_path / "obj_mir.jpg")
        Image.fromarray(np.ascontiguousarray(np.fliplr(ref_rgb)), mode="RGB").save(mir_p, format="JPEG", quality=92)
        other_p = _save_asymmetric_photo(tmp_path / "obj_other.jpg", seed=99, size=(240, 200))

        mir_bytes = open(mir_p, "rb").read()
        other_bytes = open(other_p, "rb").read()

        # Zero-face engine exercises both PDQ Dihedral repost detection and sequential CLIP fallback
        empty_engine = SimpleNamespace(extract_faces=lambda rgb: [])
        hunter = WebFaceHunter(cfg, store, face_engine=empty_engine)
        work_d = tmp_path / "work"
        work_d.mkdir()
        sig = hunter.build_reference_signature(ref_p, max_probes=1, work_dir=str(work_d))
        assert sig.centroid is None and len(sig.reference_dihedral_pdqs) == 1

        url_map = {
            "https://cdn.test/mir.jpg":   _Resp(content=mir_bytes),
            "https://cdn.test/scene.jpg": _Resp(content=other_bytes),
        }
        monkeypatch.setattr("analysis.vision.web_search.safe_requests_get", lambda _fn, u, **k: url_map[u])

        v_scene = _unit(44)
        monkeypatch.setattr(
            "analysis.vision.workers.encode_clip_images",
            lambda paths, c: [v_scene, _unit(45, base=v_scene, noise=0.05)],
        )

        res = hunter.verify_and_record(
            sig,
            [
                {"title": "Mirrored", "link": "https://site.test/m", "image_url": "https://cdn.test/mir.jpg", "engine": "yandex"},
                {"title": "Cropped Scene", "link": "https://site.test/s", "image_url": "https://cdn.test/scene.jpg", "engine": "yandex"},
            ],
            max_pages=0,
            persist_hits=False,
        )
        m_types = {m["page_url"]: (m["match_type"], m["pdq_transform"]) for m in res["matches"]}
        assert m_types["https://site.test/m"] == ("EXACT_REPOST", "flip_h")
        assert m_types["https://site.test/s"] == ("CONFIRMED_VISUAL", "orig")

    def test_prune_missing_media_preserves_watchlist_and_merge_uses_hardlink(self, tmp_path):
        # Source DB (case B) and Target DB (case A) on same filesystem -> hardlink merge!
        cfg_a = VisionConfig(
            db_path=str(tmp_path / "a" / "vision.db"),
            store_dir=str(tmp_path / "a" / "store"),
            crops_dir=str(tmp_path / "a" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        cfg_b = VisionConfig(
            db_path=str(tmp_path / "b" / "vision.db"),
            store_dir=str(tmp_path / "b" / "store"),
            crops_dir=str(tmp_path / "b" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        cfg_a.ensure_dirs()
        cfg_b.ensure_dirs()
        store_a = VisionStore(cfg_a.db_path, config=cfg_a)
        store_b = VisionStore(cfg_b.db_path, config=cfg_b)

        # Populate DB A with 1 live file and 1 missing file + Watchlist target
        live_a = _save_asymmetric_photo(tmp_path / "a" / "store" / "live_a.jpg", seed=1)
        dead_a = _save_asymmetric_photo(tmp_path / "a" / "store" / "dead_a.jpg", seed=2)
        v_a = _unit(10)
        m_live = store_a.insert_media(sha256=hashing.sha256_file(live_a), store_path=live_a, pdq_hex="a" * 64, pdq_quality=90)
        m_dead = store_a.insert_media(sha256=hashing.sha256_file(dead_a), store_path=dead_a, pdq_hex="b" * 64, pdq_quality=90)
        f_dead = store_a.insert_face(m_dead, crop_path=dead_a, bbox=[0, 0, 50, 50], det_score=0.9, embedding=v_a)
        c_dead = store_a.create_cluster(f_dead, v_a.tobytes(), label="ToPrune")
        store_a.update_face_cluster(f_dead, c_dead)
        add_to_watchlist(store_a, f"cluster:{c_dead}", label="Pinned VIP", config=cfg_a)

        # Delete dead_a from disk and prune -> media & empty cluster removed, partial cluster updated, Watchlist SURVIVES!
        live_a2 = _save_asymmetric_photo(tmp_path / "a" / "store" / "live_a2.jpg", seed=4)
        dead_a2 = _save_asymmetric_photo(tmp_path / "a" / "store" / "dead_a2.jpg", seed=5)
        m_pa = store_a.insert_media(sha256=hashing.sha256_file(live_a2), store_path=live_a2)
        m_pb = store_a.insert_media(sha256=hashing.sha256_file(dead_a2), store_path=dead_a2)
        fp1 = store_a.insert_face(m_pa, crop_path=live_a2, bbox=[0, 0, 40, 40], det_score=0.9, embedding=_unit(55))
        fp2 = store_a.insert_face(m_pb, crop_path=dead_a2, bbox=[0, 0, 40, 40], det_score=0.8, embedding=_unit(55))
        cp = store_a.create_cluster(fp1, _unit(55).tobytes(), member_count=2)
        store_a.update_face_cluster(fp1, cp)
        store_a.update_face_cluster(fp2, cp)

        os.unlink(dead_a)
        os.unlink(dead_a2)
        pruned = store_a.prune_missing_media()
        assert pruned["media_removed"] == 2
        assert pruned["clusters_removed"] == 1
        assert pruned["clusters_updated"] == 1
        assert store_a.get_media_by_id(m_live) is not None
        assert len(store_a.list_watchlist_targets()) == 1

        # Populate DB B with 1 new image (+ face + CLIP + watchlist) + 1 duplicate of live_a
        new_b = _save_asymmetric_photo(tmp_path / "b" / "store" / "new_b.jpg", seed=3)
        v_b = _unit(20)
        m_dup = store_b.insert_media(sha256=hashing.sha256_file(live_a), store_path=live_a)
        store_b.record_sighting(m_dup, case_name="case_b", source_url="https://b.test/dup")
        m_new = store_b.insert_media(sha256=hashing.sha256_file(new_b), store_path=new_b, pdq_hex="c" * 64, pdq_quality=92)
        store_b.record_sighting(m_new, case_name="case_b", source_url="https://b.test/new")
        store_b.insert_face(m_new, crop_path=new_b, bbox=[0, 0, 50, 50], det_score=0.94, embedding=v_b)
        store_b.upsert_clip_embedding(m_new, _unit(30))
        store_b.create_watchlist_target("Target B", v_b.tobytes())

        merged = store_a.merge_external_db(cfg_b.db_path, config=cfg_a)
        assert merged["media_imported"] == 1
        assert merged["media_deduplicated"] == 1
        assert merged["hardlinks_used"] == 1  # same filesystem -> zero extra disk bytes!
        assert merged["faces_imported"] == 1
        assert merged["clip_imported"] == 1
        assert merged["watchlist_merged"] == 1
        imported_row = store_a.get_media_by_sha256(hashing.sha256_file(new_b))
        assert imported_row is not None and os.stat(imported_row["store_path"]).st_nlink >= 2


# ---------------------------------------------------------------------------
# CLI & TUI Dispatch for Near-Duplicates, Pruning & DB Merging
# ---------------------------------------------------------------------------

class TestPar3Wiring:
    def test_cli_main_and_tui_routes(self, tmp_path, tui, monkeypatch):
        fake_dupes = {
            "threshold_spec": "90%", "threshold_bits": 25, "dihedral": True,
            "media_evaluated": 4, "groups_count": 1, "duplicates_total": 1,
            "groups": [{"group_id": 1, "member_count": 2, "handles": ["alice"], "members": [{"media_id": 1, "transform": "orig", "store_path": "/a.jpg", "sources": ["a.jpg"]}, {"media_id": 2, "transform": "flip_h", "store_path": "/b.jpg", "sources": ["b.jpg"]}]}],
            "report_path": str(tmp_path / "dupes.html"),
        }
        monkeypatch.setattr(cli_actions.VisionPipeline, "find_near_duplicates", lambda self, *a, **k: fake_dupes)
        monkeypatch.setattr(cli_actions.VisionPipeline, "prune_missing_media", lambda self: {"media_removed": 1, "clusters_removed": 0, "clusters_updated": 0})
        monkeypatch.setattr(cli_actions.VisionPipeline, "merge_external_db", lambda self, p: {"media_imported": 2, "media_deduplicated": 1, "hardlinks_used": 2, "copies_used": 0, "faces_imported": 1, "watchlist_merged": 0})

        assert cli_actions.run_vision_dupes() is not None
        assert cli_actions.run_vision_prune()["media_removed"] == 1
        assert cli_actions.run_vision_merge("/other/vision.db")["media_imported"] == 2

        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(main, "init_directories", lambda: None)
        monkeypatch.setattr(main, "setup_logging", lambda debug: None)
        monkeypatch.setattr(main, "print_startup_banner", lambda has_key: None)
        monkeypatch.setattr(main, "load_environment", lambda: None)
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_dupes", lambda *a, **k: fake_dupes)
        monkeypatch.setattr(sys, "argv", ["main.py", "--vision-dupes", "--pdq-threshold", "25b", "--json", "d.json"])
        with pytest.raises(SystemExit) as ex:
            main.main()
        assert ex.value.code == 0

        tui.script("dupes", "90%", "d.html", "maintain", True, "/other/vision.db", "back")
        menus._run_vision_menu()

        # Main routes for --vision-prune and --vision-merge
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_prune", lambda *a, **k: {"media_removed": 0, "clusters_removed": 0, "clusters_updated": 0})
        monkeypatch.setattr("analysis.vision.cli_actions.run_vision_merge", lambda *a, **k: {"media_imported": 0, "media_deduplicated": 0, "hardlinks_used": 0, "copies_used": 0, "faces_imported": 0, "watchlist_merged": 0})
        monkeypatch.setattr(sys, "argv", ["main.py", "--vision-prune", "--vision-merge", "/other/vision.db"])
        with pytest.raises(SystemExit) as ex2:
            main.main()
        assert ex2.value.code == 0

    def test_dupes_prune_merge_pipeline_and_copy_fallback(self, tmp_path, monkeypatch):
        cfg = VisionConfig(
            db_path=str(tmp_path / "p1" / "vision.db"),
            store_dir=str(tmp_path / "p1" / "store"),
            crops_dir=str(tmp_path / "p1" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        pipe = VisionPipeline(cfg)

        # Empty DB dupes + HTML export + empty incremental reposts
        empty_rep = pipe.find_near_duplicates(threshold="90%", dihedral=False, report_file="empty_dupes.html")
        assert empty_rep["groups_count"] == 0 and os.path.isfile(empty_rep["report_path"])
        assert pipe.find_incremental_reposts([]) == []

        # Empty-index duplicate scan and invalid-argument handling in cli_actions
        assert cli_actions.run_vision_dupes(config=cfg)["groups_count"] == 0
        assert cli_actions.run_vision_dupes(threshold="bad!", config=cfg) is None
        assert cli_actions.run_vision_merge(str(tmp_path / "missing.db"), config=cfg) is None

        # Merge input validation and atomic 0o600 copy fallback when os.link fails across filesystems
        with pytest.raises(FileNotFoundError):
            pipe.merge_external_db(str(tmp_path / "nope.db"))
        with pytest.raises(ValueError):
            pipe.merge_external_db(cfg.db_path)

        bad_db = tmp_path / "bad.db"
        import sqlite3
        sqlite3.connect(str(bad_db)).close()
        with pytest.raises(ValueError, match="missing 'media'"):
            pipe.merge_external_db(str(bad_db))

        # Copy fallback when os.link fails across filesystems
        cfg2 = VisionConfig(
            db_path=str(tmp_path / "p2" / "vision.db"),
            store_dir=str(tmp_path / "p2" / "store"),
            crops_dir=str(tmp_path / "p2" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            use_subprocesses=False,
        )
        cfg2.ensure_dirs()
        s2 = VisionStore(cfg2.db_path, config=cfg2)
        p_copy = _save_asymmetric_photo(tmp_path / "p2" / "store" / "cross_fs.jpg", seed=77)
        s2.insert_media(sha256=hashing.sha256_file(p_copy), store_path=p_copy)
        monkeypatch.setattr(os, "link", lambda src, dst: (_ for _ in ()).throw(OSError("EXDEV")))
        mres = pipe.merge_external_db(cfg2.db_path)
        assert mres["copies_used"] == 1 and mres["media_imported"] == 1
        assert pipe.prune_missing_media()["media_removed"] == 0
