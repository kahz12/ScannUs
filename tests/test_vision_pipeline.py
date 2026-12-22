"""
Offline unit & integration tests for VisionStore, centroid-guarded face
clustering, pure-ONNX SCRFD/ArcFace math, sequential workers, offline HTML
report, and the full VisionPipeline cascade (including High-Res Promotion).
"""

from __future__ import annotations

import os
import stat
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from analysis.vision import clustering, face_onnx, hashing, workers
from analysis.vision.config import VisionConfig
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.report_html import render_visual_report_html
from analysis.vision.store import VECTOR_DIM, VisionStore, deserialize_f32, serialize_f32


def _unit_vec(seed: int, noise_scale: float = 0.0, base: np.ndarray | None = None) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = clustering.l2_normalize(rng.standard_normal(VECTOR_DIM).astype(np.float32))
    if base is not None:
        v = clustering.l2_normalize(base + noise_scale * v)
    return v


def _make_img(path, size=(200, 150), color=(30, 80, 140)):
    Image.new("RGB", size, color).save(path, format="JPEG")
    return str(path)


def _cfg(tmp_path, **overrides) -> VisionConfig:
    defaults = dict(
        db_path=str(tmp_path / "vision" / "vision.db"),
        store_dir=str(tmp_path / "store"),
        crops_dir=str(tmp_path / "vision" / "crops"),
        models_dir=str(tmp_path / "models"),
        reports_dir=str(tmp_path / "reports"),
        use_subprocesses=False,
    )
    defaults.update(overrides)
    return VisionConfig(**defaults)


# ---------------------------------------------------------------------------
# VisionStore & Anti-Chaining Face Clustering
# ---------------------------------------------------------------------------

class TestStoreAndClustering:
    def test_store_permissions_crud_and_cascade_delete(self, tmp_path):
        cfg = _cfg(tmp_path)
        store = VisionStore(cfg.db_path, config=cfg)
        assert stat.S_IMODE(os.stat(cfg.db_path).st_mode) == 0o600

        mid = store.insert_media(
            sha256="a" * 64,
            store_path=str(tmp_path / "a.jpg"),
            width=400,
            height=300,
            pdq_hex="1" * 64,
            pdq_quality=80,
            gps_lat=4.6097,
            gps_lon=-74.0817,
            camera_model="Pixel 9",
        )
        store.record_sighting(mid, case_name="case_alpha", source_url="https://a.test/1.jpg", source_handle="@alice")
        # Duplicate sighting is idempotent
        store.record_sighting(mid, case_name="case_alpha", source_url="https://a.test/1.jpg", source_handle="@alice")
        store.record_sighting(mid, case_name="case_beta", source_url="https://b.test/2.jpg", timestamp_ms=4200)
        sightings = store.get_sightings(mid)
        assert len(sightings) == 2
        assert sightings[0]["timestamp_ms"] is None and sightings[1]["timestamp_ms"] == 4200

        v_face = _unit_vec(1)
        v_clip = _unit_vec(2)
        fid = store.insert_face(
            mid, crop_path=str(tmp_path / "crop.jpg"), bbox=[1, 2, 50, 60], det_score=0.92, embedding=v_face
        )
        store.upsert_clip_embedding(mid, v_clip)
        assert store.has_clip_embedding(mid) is True
        assert deserialize_f32(serialize_f32(v_face))[0] == pytest.approx(float(v_face[0]), abs=1e-5)

        face_hits = store.search_faces_knn(v_face, top_k=5)
        assert face_hits[0]["face_id"] == fid and face_hits[0]["confidence"] == "high"
        clip_hits = store.search_clip_knn(v_clip, top_k=5, case_name="case_beta")
        assert clip_hits[0]["media_id"] == mid and clip_hits[0]["similarity"] > 0.99
        assert len(store.list_gps_media("case_alpha")) == 1
        assert store.stats("case_alpha")["gps_tagged_media"] == 1
        assert store.stats()["media_total"] == 1

        # Cross-case search from case_alpha finds case_beta
        xc = store.find_cross_case_visual_matches(
            sha256s=["a" * 64],
            pdq_hexes=["1" * 64],
            face_embeddings=[v_face],
            exclude_case="case_alpha",
        )
        assert {m["kind"] for m in xc} >= {"vision_exact", "vision_pdq", "vision_face_high"}
        assert all(m["case_name"] == "case_beta" for m in xc)

        assert store.delete_media(mid) is True
        assert store.get_face(fid) is None and store.has_clip_embedding(mid) is False

    def test_anti_chaining_centroid_guard_blocks_transitive_drift(self, tmp_path):
        cfg = _cfg(tmp_path)
        store = VisionStore(cfg.db_path, config=cfg)

        # Build exact 3-vector chain for ArcFace thresholds (high=0.50, centroid=0.45):
        #   sim(A, B) = 0.55 (>= 0.50 -> merges A and B)
        #   sim(B, C) = 0.55 (>= 0.50), but sim(C, centroid(A,B)) < 0.45!
        e0 = np.zeros(VECTOR_DIM, dtype=np.float32)
        e0[0] = 1.0
        e1 = np.zeros(VECTOR_DIM, dtype=np.float32)
        e1[1] = 1.0
        e2 = np.zeros(VECTOR_DIM, dtype=np.float32)
        e2[2] = 1.0

        b_vec = e0
        a_vec = clustering.l2_normalize(0.55 * e0 + 0.83516 * e1)
        c_vec = clustering.l2_normalize(0.55 * e0 - 0.70 * e1 + 0.4555 * e2)
        assert clustering.cosine_similarity(a_vec, b_vec) >= 0.54
        assert clustering.cosine_similarity(b_vec, c_vec) >= 0.54
        ab_centroid = clustering.compute_centroid([a_vec, b_vec])
        assert clustering.cosine_similarity(c_vec, ab_centroid) < 0.45

        mids = [
            store.insert_media(sha256=f"{i}" * 64, store_path=f"/tmp/{i}.jpg")
            for i in range(4)
        ]
        fa = store.insert_face(mids[0], crop_path="", bbox=[0, 0, 10, 10], det_score=0.95, embedding=a_vec)
        fb = store.insert_face(mids[1], crop_path="", bbox=[0, 0, 10, 10], det_score=0.80, embedding=b_vec)
        fc = store.insert_face(mids[2], crop_path="", bbox=[0, 0, 10, 10], det_score=0.85, embedding=c_vec)
        # A2 is clearly same person as A/B
        a2_vec = clustering.l2_normalize(ab_centroid + 0.05 * e2)
        fa2 = store.insert_face(mids[3], crop_path="", bbox=[0, 0, 10, 10], det_score=0.90, embedding=a2_vec)

        ca = clustering.assign_face_to_cluster(store, fa, a_vec, 0.95)
        cb = clustering.assign_face_to_cluster(store, fb, b_vec, 0.80)
        cc = clustering.assign_face_to_cluster(store, fc, c_vec, 0.85)
        ca2 = clustering.assign_face_to_cluster(store, fa2, a2_vec, 0.90)

        assert ca == cb == ca2
        assert cc != ca  # Anti-chaining prevented C from hijacking {A, B}!

        # Batch recluster preserves the exact same anti-chaining split
        stats = clustering.recluster_all_faces(store)
        assert stats == {"faces": 4, "clusters": 2, "recurring_clusters": 1}
        assert clustering.classify_face_similarity(0.55) == ("high", False)
        assert clustering.classify_face_similarity(0.42) == ("medium", True)
        assert clustering.classify_face_similarity(0.25) == ("low", True)


# ---------------------------------------------------------------------------
# Pure-ONNX SCRFD, Umeyama Alignment & MobileFaceNet
# ---------------------------------------------------------------------------

class _FakeSession:
    def __init__(self, input_name, outputs):
        self._in = input_name
        self._outs = outputs

    def get_inputs(self):
        return [SimpleNamespace(name=self._in)]

    def run(self, _names, _feed):
        return self._outs


def _synthetic_scrfd_outputs(det_size=(640, 640)) -> list[np.ndarray]:
    """Build 9 valid SCRFD output tensors containing 2 non-overlapping faces + 1 duplicate."""
    w, h = det_size
    strides = (8, 16, 32)
    scores, bboxes, kpss = [], [], []
    for s in strides:
        n = (h // s) * (w // s) * 2
        sc = np.zeros((n, 1), dtype=np.float32)
        bb = np.zeros((n, 4), dtype=np.float32)
        kp = np.zeros((n, 10), dtype=np.float32)
        if s == 32:
            # Face 1 at anchor index 200 and overlapping lower-score duplicate at 201
            sc[200, 0] = 0.92
            bb[200] = [1.5, 1.5, 1.5, 1.5]
            kp[200] = [-0.5, -0.4, 0.5, -0.4, 0.0, 0.0, -0.4, 0.5, 0.4, 0.5]
            sc[201, 0] = 0.70
            bb[201] = [1.4, 1.4, 1.4, 1.4]
            kp[201] = kp[200]
            # Face 2 far away at anchor index 600
            sc[600, 0] = 0.85
            bb[600] = [1.2, 1.2, 1.2, 1.2]
            kp[600] = [-0.4, -0.3, 0.4, -0.3, 0.0, 0.0, -0.3, 0.4, 0.3, 0.4]
        scores.append(sc)
        bboxes.append(bb)
        kpss.append(kp)
    return scores + bboxes + kpss


class TestPureOnnxFaceEngine:
    def test_scrfd_preprocess_decode_align_and_extract(self, tmp_path):
        rgb = np.full((320, 480, 3), 120, dtype=np.uint8)
        blob, scale = face_onnx.preprocess_scrfd(rgb, (640, 640))
        assert blob.shape == (1, 3, 640, 640) and scale == pytest.approx(427 / 320, abs=1e-4)

        outs = _synthetic_scrfd_outputs((640, 640))
        dets = face_onnx.decode_scrfd_outputs(outs, det_size=(640, 640), det_scale=scale)
        # NMS suppresses overlapping duplicate -> 2 distinct faces remain
        assert len(dets) == 2 and dets[0]["det_score"] > dets[1]["det_score"]

        # Umeyama similarity matrix maps scaled/shifted ArcFace template back accurately
        src_pts = face_onnx.ARCFACE_DST * 2.0 + np.array([30.0, 15.0], dtype=np.float32)
        mat = face_onnx.estimate_similarity_matrix(src_pts)
        hom = np.hstack([src_pts, np.ones((5, 1), dtype=np.float32)])
        mapped = hom @ mat.T
        assert np.allclose(mapped, face_onnx.ARCFACE_DST, atol=1e-2)

        crop = face_onnx.align_face_112(rgb, dets[0]["landmarks"])
        assert crop.shape == (112, 112, 3) and crop.dtype == np.uint8
        rec_blob = face_onnx.preprocess_arcface(crop)
        assert rec_blob.shape == (1, 3, 112, 112)

        saved_crop = face_onnx.save_face_crop(crop, str(tmp_path / "f0.jpg"))
        assert stat.S_IMODE(os.stat(saved_crop).st_mode) == 0o600

        # End-to-end PureOnnxFaceEngine with injected fake ONNX sessions
        fake_emb = _unit_vec(7).reshape(1, VECTOR_DIM)
        eng = face_onnx.PureOnnxFaceEngine(
            det_session=_FakeSession("input.1", outs),
            rec_session=_FakeSession("input.1", [fake_emb]),
        )
        faces = eng.extract_faces(rgb)
        assert len(faces) == 2
        assert np.isclose(np.linalg.norm(faces[0]["embedding"]), 1.0, atol=1e-4)
        eng.close()

    def test_build_ort_session_sets_hardware_caps(self, monkeypatch):
        captured = {}

        class FakeOpts:
            enable_cpu_mem_arena = True
            intra_op_num_threads = 0
            inter_op_num_threads = 0
            graph_optimization_level = None

        class FakeOrt(types.ModuleType):
            SessionOptions = FakeOpts
            GraphOptimizationLevel = SimpleNamespace(ORT_ENABLE_ALL="ALL")

            @staticmethod
            def InferenceSession(path, sess_options=None, providers=None):
                captured["path"] = path
                captured["opts"] = sess_options
                captured["providers"] = providers
                return SimpleNamespace(ok=True)

        monkeypatch.setitem(sys.modules, "onnxruntime", FakeOrt("onnxruntime"))
        face_onnx.build_ort_session("/tmp/m.onnx", intra_op_threads=4, inter_op_threads=1)
        assert captured["opts"].enable_cpu_mem_arena is False
        assert captured["opts"].intra_op_num_threads == 4
        assert captured["opts"].inter_op_num_threads == 1
        assert captured["providers"] == ["CPUExecutionProvider"]


# ---------------------------------------------------------------------------
# Full Tiered Pipeline, High-Res Promotion, Workers & HTML Report
# ---------------------------------------------------------------------------

class _FakeFaceEngine:
    def __init__(self, embedding_map: dict[str, list[np.ndarray]]):
        self.map = embedding_map

    def extract_faces(self, rgb):
        # Differentiate images by top-left pixel red channel
        key = str(int(rgb[0, 0, 0]))
        embs = self.map.get(key, [])
        crop = np.full((112, 112, 3), 150, dtype=np.uint8)
        return [
            {
                "bbox":        [10.0, 10.0, 90.0, 90.0],
                "det_score":   0.91,
                "landmarks":   face_onnx.ARCFACE_DST.tolist(),
                "aligned_rgb": crop,
                "embedding":   e,
            }
            for e in embs
        ]


class _FakeClipEmbedder:
    def __init__(self, vec_fn):
        self.vec_fn = vec_fn

    def embed(self, items, batch_size=16):
        for it in items:
            yield self.vec_fn(it)


class TestFullPipelineAndReport:
    def test_cascade_exact_pdq_highres_promotion_and_search(self, tmp_path, monkeypatch):
        cfg = _cfg(tmp_path)
        pipe = VisionPipeline(cfg)

        img_thumb = _make_img(tmp_path / "thumb.jpg", size=(100, 100), color=(10, 50, 50))
        img_same = _make_img(tmp_path / "copy.jpg", size=(100, 100), color=(10, 50, 50))
        img_near = _make_img(tmp_path / "near.jpg", size=(110, 110), color=(11, 50, 50))
        img_hd = _make_img(tmp_path / "hd.jpg", size=(400, 400), color=(12, 50, 50))
        img_other = _make_img(tmp_path / "other.jpg", size=(200, 200), color=(200, 40, 40))

        # Mock PDQ hashes: thumb/near/hd are within Hamming distance <= 28; other is far away
        h_group = "0" * 64
        h_near = "0" * 63 + "f"  # distance 4
        h_hd = "0" * 62 + "ff"   # distance 8
        h_other = "f" * 64       # distance 256

        def fake_pdq(path, **kw):
            rgb, w, h = hashing.decode_canonical_rgb(path, draft_size=(512, 512))
            r = int(rgb[0, 0, 0])
            if r <= 10:
                hx = h_group
            elif r == 11:
                hx = h_near
            elif r == 12:
                hx = h_hd
            else:
                hx = h_other
            return {"pdq_hex": hx, "pdq_quality": 90, "width": w, "height": h}

        monkeypatch.setattr("analysis.vision.pipeline.compute_pdq", fake_pdq)

        # 1. Ingest thumbnail -> Tier 2 novel -> PENDING_FACE
        r1 = pipe.ingest_file(img_thumb, case_name="case1", source_url="https://a.test/t.jpg", source_handle="@bob")
        assert r1["ai_status"] == "PENDING_FACE" and r1["tier"] == "tier2_novel"

        # 2. Exact binary duplicate -> Tier 1 short-circuit + second sighting recorded!
        r2 = pipe.ingest_file(img_same, case_name="case2", source_url="https://b.test/copy.jpg")
        assert r2["tier"] == "tier1_exact_dedup" and r2["media_id"] == r1["media_id"]
        assert len(pipe.store.get_sightings(r1["media_id"])) == 2

        # 3. Near-duplicate at similar resolution (110x110 <= 1.5 * 100x100) -> LINKED_BY_PDQ
        r3 = pipe.ingest_file(img_near, case_name="case1", source_url="https://a.test/near.jpg")
        assert r3["ai_status"] == "LINKED_BY_PDQ" and r3["parent_id"] == r1["media_id"]

        # 4. High-res upgrade (400x400 >> 1.5 * 100x100) -> PROMOTED to PENDING_FACE & canonical parent!
        r4 = pipe.ingest_file(img_hd, case_name="case1", source_url="https://a.test/hd.jpg")
        assert r4["ai_status"] == "PENDING_FACE" and "highres_promotion" in r4["tier"]
        assert pipe.store.get_media_by_id(r1["media_id"])["parent_id"] == r4["media_id"]

        # 5. Distinct photo -> PENDING_FACE
        r5 = pipe.ingest_file(img_other, case_name="case2", source_url="https://b.test/other.jpg", source_handle="@bob_alt")
        assert r5["ai_status"] == "PENDING_FACE"

        # Process Tier 3A (Faces) then Tier 3B (CLIP) sequentially!
        person_v1 = _unit_vec(42)
        person_v2 = _unit_vec(43, noise_scale=0.05, base=person_v1)
        face_eng = _FakeFaceEngine({"12": [person_v1], "200": [person_v2]})

        moto_vec = _unit_vec(99)
        other_clip = _unit_vec(100)
        clip_emb = _FakeClipEmbedder(lambda p: moto_vec if str(p) == r5["store_path"] else other_clip)

        qstats = pipe.process_queues(face_engine=face_eng, clip_embedder=clip_emb)
        assert qstats["face"]["faces_found"] == 2
        assert qstats["clip"]["processed"] >= 2

        # Recurring person cluster discovered across case1 and case2!
        clusters = pipe.list_clusters(min_members=2)
        assert len(clusters) == 1
        assert clusters[0]["member_count"] == 2
        assert set(clusters[0]["cases"]) == {"case1", "case2"}

        # Cross-modal semantic text search finds the photo EVEN THOUGH it had faces!
        text_hits = pipe.search_text("red moto", text_embedder=_FakeClipEmbedder(lambda _: moto_vec))
        assert len(text_hits) >= 1 and text_hits[0]["similarity"] > 0.99

        # Hybrid image search returns SHA-256 + PDQ + CLIP hits
        img_hits = pipe.search_image(img_hd, vision_embedder=_FakeClipEmbedder(lambda _: other_clip))
        assert len(img_hits["exact"]) == 1 and len(img_hits["pdq"]) >= 1 and len(img_hits["semantic"]) >= 1

        # Biometric face search finds HIGH matches
        face_res = pipe.search_face(img_hd, face_engine=face_eng)
        assert face_res["faces_found"] == 1
        assert len(face_res["results"][0]["high_matches"]) >= 1

        # Offline HTML visual report exports cleanly with 0o600, inline crops & zero external CDN
        report_path = pipe.export_report(
            "case_audit.html",
            search_results=face_res["results"][0]["matches"],
        )
        assert os.path.isfile(report_path)
        assert stat.S_IMODE(os.stat(report_path).st_mode) == 0o600
        html_text = open(report_path, encoding="utf-8").read()
        assert "data:image/jpeg;base64," in html_text
        assert "HIGH" in html_text
        assert "cdn.jsdelivr.net" not in html_text

    def test_video_ingest_directory_url_and_subprocess_dispatch(self, tmp_path, monkeypatch):
        cfg = _cfg(tmp_path, enable_clip=False)
        pipe = VisionPipeline(cfg)

        # Directory ingest with an image and a mocked video
        d = tmp_path / "drop"
        d.mkdir()
        _make_img(d / "one.jpg", size=(60, 60))
        vid = d / "clip.mp4"
        vid.write_bytes(b"mp4-bytes")
        kf = _make_img(tmp_path / "kf.jpg", size=(60, 60), color=(70, 70, 70))

        monkeypatch.setattr(
            "analysis.vision.pipeline.extract_keyframes_to_store",
            lambda *a, **k: [{"sha256": "k", "store_path": kf, "file_size": 100, "timestamp_ms": 2500}],
        )
        res = pipe.ingest_path_or_url(str(d), case_name="vidcase")
        assert res["total"] == 2
        vid_res = next(r for r in res["ingested"] if r["tier"] == "video_keyframes")
        assert vid_res["keyframes_count"] == 1

        # Remote URL ingest (private URL rejected by SSRF guard, public mocked succeeds)
        from core.net_safety import UnsafeURLError
        with pytest.raises(UnsafeURLError):
            pipe.ingest_url("http://127.0.0.1/secret.jpg")

        jpg_bytes = open(d / "one.jpg", "rb").read()
        monkeypatch.setattr(
            "analysis.vision.pipeline.safe_requests_get",
            lambda *a, **k: SimpleNamespace(
                headers={"content-type": "image/jpeg"},
                raise_for_status=lambda: None,
                iter_content=lambda chunk_size=8192: [jpg_bytes],
                content=jpg_bytes,
                close=lambda: None,
            ),
        )
        url_res = pipe.ingest_path_or_url("https://acme.test/one.jpg", case_name="webcase")
        assert url_res["total"] == 1

        # Verify spawn wrapper delegates cleanly when use_subprocesses=True
        spawned = []
        monkeypatch.setattr(workers, "_run_phase_in_spawn", lambda phase, c: spawned.append(phase) or {"processed": 1, "faces_found": 0, "errors": 0})
        cfg_sub = _cfg(tmp_path, use_subprocesses=True, enable_clip=False)
        workers.process_face_queue(cfg_sub)
        assert spawned == ["face"]

        # Verify empty HTML report renders gracefully too
        empty_store = VisionStore(str(tmp_path / "empty.db"))
        empty_html = render_visual_report_html(empty_store, str(tmp_path / "reports" / "empty"))
        assert empty_html.endswith(".html") and os.path.isfile(empty_html)

    def test_worker_edge_cases_and_store_fallbacks(self, tmp_path, monkeypatch):
        from analysis.vision.store import _cosine_distance_blobs

        cfg = _cfg(tmp_path, enable_clip=True, use_subprocesses=False)
        store = VisionStore(cfg.db_path, config=cfg)

        # Pure-Python cosine distance fallback without numpy
        q_blob = serialize_f32(_unit_vec(1))
        rows = [(1, q_blob), (2, serialize_f32(_unit_vec(2)))]
        monkeypatch.setitem(sys.modules, "numpy", None)
        py_hits = _cosine_distance_blobs(q_blob, rows, top_k=2)
        assert py_hits[0][0] == 1 and py_hits[0][1] < 1e-4
        monkeypatch.undo()

        # Corrupt bytes and missing media files transition cleanly to ERROR_IO status
        bad = tmp_path / "corrupt.jpg"
        bad.write_bytes(b"not-an-image")
        pipe = VisionPipeline(cfg)
        err_res = pipe.ingest_file(str(bad))
        assert err_res["ai_status"] == "ERROR_IO"

        m_missing = store.insert_media(sha256="d" * 64, store_path=str(tmp_path / "gone.jpg"), ai_status="PENDING_FACE")
        f_stats = workers.run_face_batch_in_process(cfg.to_dict(), engine=_FakeFaceEngine({}))
        assert f_stats["errors"] == 1
        assert store.get_media_by_id(m_missing)["ai_status"] == "ERROR_IO"

        # CLIP batch fallback per-image when batch embed raises
        good_img = _make_img(tmp_path / "good.jpg", size=(64, 64))
        m_good = store.insert_media(sha256="e" * 64, store_path=good_img, ai_status="PENDING_CLIP")
        m_miss_clip = store.insert_media(sha256="f" * 64, store_path=str(tmp_path / "gone2.jpg"), ai_status="PENDING_CLIP")

        class FlakyClip:
            def __init__(self):
                self.calls = 0

            def embed(self, paths, batch_size=16):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("batch failure")
                return [_unit_vec(5) for _ in paths]

        c_stats = workers.run_clip_batch_in_process(cfg.to_dict(), embedder=FlakyClip())
        assert c_stats == {"processed": 1, "errors": 1}
        assert store.get_media_by_id(m_good)["ai_status"] == "DONE"
        assert store.get_media_by_id(m_miss_clip)["ai_status"] == "ERROR_IO"

        # Verify isolated subprocess entry wrapper for face, clip, and unknown worker tasks
        class FakeQ:
            def __init__(self):
                self.items = []

            def put(self, v):
                self.items.append(v)

        q = FakeQ()
        workers._subprocess_entry("face", cfg.to_dict(), q)
        assert q.items[-1][0] == "ok"
        workers._subprocess_entry("clip", cfg.to_dict(), q)
        assert q.items[-1][0] == "ok"
        workers._subprocess_entry("unknown", cfg.to_dict(), q)
        assert q.items[-1][0] == "error"

        # Query text validation & empty queue short-circuit
        with pytest.raises(ValueError, match="empty"):
            workers.encode_clip_text_query("   ", cfg, embedder=FlakyClip())
        assert workers.process_face_queue(cfg)["processed"] == 0
        assert workers.process_clip_queue(cfg)["processed"] == 0

        # Cluster merging when two clusters agree on centroid
        v_main = _unit_vec(21)
        m1 = store.insert_media(sha256="1" * 64, store_path=good_img)
        f1 = store.insert_face(m1, crop_path="", bbox=[0, 0, 10, 10], det_score=0.9, embedding=v_main)
        f2 = store.insert_face(m1, crop_path="", bbox=[0, 0, 10, 10], det_score=0.8, embedding=_unit_vec(22, 0.05, v_main))
        f3 = store.insert_face(m1, crop_path="", bbox=[0, 0, 10, 10], det_score=0.85, embedding=_unit_vec(23, 0.05, v_main))
        c1 = store.create_cluster(f1, serialize_f32(v_main))
        c2 = store.create_cluster(f2, serialize_f32(_unit_vec(22, 0.05, v_main)))
        store.update_face_cluster(f1, c1)
        store.update_face_cluster(f2, c2)
        merged_cid = clustering.assign_face_to_cluster(store, f3, _unit_vec(23, 0.05, v_main), 0.85)
        assert merged_cid in (c1, c2)
        assert len(store.list_clusters()) == 1
