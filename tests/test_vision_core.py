"""
Offline unit tests for analysis.vision foundational modules:
capabilities, VisionConfig, hashing/EXIF-transpose, exif_forensics, keyframes,
MIH256 (including worst-case distance-31 pigeonhole guarantee), and models.
"""

from __future__ import annotations

import hashlib
import io
import os
import stat
import subprocess
import sys
import types
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import analysis.vision as vision_pkg
from analysis.vision.config import VisionConfig, chmod_private_file, ensure_private_dir
from analysis.vision import exif_forensics, hashing, keyframes, models
from analysis.vision.mih import MIH256, hamming_distance_hex
from core import state
from core.findings import FindingsHub


def _mode(path: str) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def _make_image(path, size=(120, 80), color=(40, 120, 200), fmt="JPEG", orientation=None):
    img = Image.new("RGB", size, color)
    if orientation is not None:
        exif = img.getexif()
        exif[274] = orientation
        img.save(path, format=fmt, exif=exif.tobytes())
    else:
        img.save(path, format=fmt)
    return str(path)


# ---------------------------------------------------------------------------
# Capabilities & Config
# ---------------------------------------------------------------------------

class TestCapabilitiesAndConfig:
    def test_capabilities_probe_and_missing(self):
        caps = vision_pkg.vision_capabilities()
        assert set(caps) == set(vision_pkg.VISION_MODULES)
        assert caps["numpy"] is True and caps["PIL"] is True
        assert vision_pkg.has_vision_deps(("numpy", "PIL")) is True
        missing = vision_pkg.missing_vision_deps(("numpy",))
        assert missing == []

    def test_config_roundtrip_and_private_dirs(self, tmp_path):
        cfg = VisionConfig(
            db_path=str(tmp_path / "vision" / "vision.db"),
            store_dir=str(tmp_path / "store"),
            crops_dir=str(tmp_path / "vision" / "crops"),
            models_dir=str(tmp_path / "models"),
            reports_dir=str(tmp_path / "reports"),
            det_size=(960, 960),
            face_profile="high_precision",
        )
        cfg.ensure_dirs()
        assert _mode(cfg.store_dir) == 0o700
        assert _mode(cfg.crops_dir) == 0o700
        assert _mode(cfg.models_dir) == 0o700

        restored = VisionConfig.from_dict(cfg.to_dict())
        assert restored.det_size == (960, 960)
        assert restored.face_profile == "high_precision"

        f = tmp_path / "secret.bin"
        f.write_bytes(b"123")
        f.chmod(0o644)
        chmod_private_file(str(f))
        assert _mode(str(f)) == 0o600
        assert ensure_private_dir(str(tmp_path / "sub")) == str(tmp_path / "sub")


# ---------------------------------------------------------------------------
# Hashing, Content Store & Canonical RGB Decode
# ---------------------------------------------------------------------------

class TestHashing:
    def test_sha256_and_content_store_idempotency(self, tmp_path):
        src = tmp_path / "sample.JPG"
        src.write_bytes(b"hello-osint-vision")
        expected = hashlib.sha256(b"hello-osint-vision").hexdigest()

        assert hashing.sha256_file(str(src)) == expected
        sha1, p1, sz1 = hashing.persist_to_content_store(str(src), str(tmp_path / "store"))
        sha2, p2, sz2 = hashing.persist_to_content_store(str(src), str(tmp_path / "store"))
        assert (sha1, p1, sz1) == (sha2, p2, sz2)
        assert p1.endswith(f"/{expected[:2]}/{expected}.jpg")
        assert _mode(p1) == 0o600

        sha_b, pb, sz_b = hashing.persist_bytes_to_content_store(
            b"raw-avatar", str(tmp_path / "store"), ext="png"
        )
        assert sha_b == hashlib.sha256(b"raw-avatar").hexdigest()
        assert sz_b == 10 and pb.endswith(".png") and _mode(pb) == 0o600
        # Calling again hits idempotent branch
        assert hashing.persist_bytes_to_content_store(
            b"raw-avatar", str(tmp_path / "store"), ext="../bad"
        )[1].endswith(".bin")
        assert hashing.guess_mime_type(pb) == "image/png"

    def test_decode_canonical_rgb_exif_transpose_and_draft(self, tmp_path):
        # 120x80 JPEG rotated 90 deg via EXIF Orientation=6 -> transposed becomes 80x120
        jpg = _make_image(tmp_path / "rot.jpg", size=(120, 80), fmt="JPEG", orientation=6)
        rgb, ow, oh = hashing.decode_canonical_rgb(jpg, draft_size=(64, 64))
        assert (ow, oh) == (80, 120)
        assert rgb.ndim == 3 and rgb.shape[2] == 3 and rgb.dtype == np.uint8
        assert max(rgb.shape[0], rgb.shape[1]) <= 64

        # Non-JPEG (PNG) RGBA -> converted to RGB & downsampled via thumbnail
        png = tmp_path / "alpha.png"
        Image.new("RGBA", (600, 400), (10, 20, 30, 255)).save(png, format="PNG")
        rgb_png, pw, ph = hashing.decode_canonical_rgb(str(png), draft_size=(256, 256))
        assert (pw, ph) == (600, 400)
        assert rgb_png.shape[2] == 3 and max(rgb_png.shape[:2]) <= 256

    def test_decode_rejects_oversized_bytes_and_pixels(self, tmp_path):
        jpg = _make_image(tmp_path / "big.jpg", size=(100, 100))
        with pytest.raises(ValueError, match="max_image_bytes"):
            hashing.decode_canonical_rgb(jpg, max_bytes=10)
        with pytest.raises(ValueError, match="max_image_pixels"):
            hashing.decode_canonical_rgb(jpg, max_pixels=500)

    def test_normalize_pdq_hex_variants(self):
        hex64 = "a" * 64
        assert hashing.normalize_pdq_hex(hex64.upper()) == hex64
        bits_str = "1" * 256
        assert hashing.normalize_pdq_hex(bits_str) == "f" * 64
        bits_arr = np.array([1 if i < 4 else 0 for i in range(256)], dtype=np.uint8)
        assert hashing.normalize_pdq_hex(bits_arr) == "f" + "0" * 63
        with pytest.raises(ValueError):
            hashing.normalize_pdq_hex("abcd")
        with pytest.raises(ValueError):
            hashing.normalize_pdq_hex([0, 1, 0])

    def test_compute_pdq_with_and_without_library(self, tmp_path, monkeypatch):
        jpg = _make_image(tmp_path / "a.jpg", size=(80, 60))

        # Without pdqhash installed -> graceful None + real dimensions
        monkeypatch.setitem(sys.modules, "pdqhash", None)
        res_no = hashing.compute_pdq(jpg)
        assert res_no == {"pdq_hex": None, "pdq_quality": 0, "width": 80, "height": 60}

        # With mocked pdqhash module
        fake_pdq = types.ModuleType("pdqhash")
        fake_pdq.compute = lambda arr: (np.ones(256, dtype=np.uint8), 87.6)
        monkeypatch.setitem(sys.modules, "pdqhash", fake_pdq)
        res_ok = hashing.compute_pdq(jpg)
        assert res_ok == {"pdq_hex": "f" * 64, "pdq_quality": 88, "width": 80, "height": 60}


# ---------------------------------------------------------------------------
# EXIF Forensics
# ---------------------------------------------------------------------------

class _Ratio:
    def __init__(self, num, den):
        self.num, self.den = num, den


class _Tag:
    def __init__(self, values, text=""):
        self.values = values
        self._text = text or str(values)

    def __str__(self):
        return self._text


class TestExifForensics:
    def test_dms_to_decimal_hemispheres_and_errors(self):
        lat = exif_forensics._dms_to_decimal(
            _Tag([_Ratio(4, 1), _Ratio(36, 1), _Ratio(35, 1)]), _Tag("N")
        )
        lon = exif_forensics._dms_to_decimal(
            _Tag([_Ratio(74, 1), _Ratio(4, 1), _Ratio(54, 1)]), _Tag("W")
        )
        assert lat == pytest.approx(4.609722, abs=1e-5)
        assert lon == pytest.approx(-74.081667, abs=1e-5)
        assert exif_forensics._dms_to_decimal(_Tag([_Ratio(1, 0), 0, 0]), _Tag("N")) is None
        assert exif_forensics._dms_to_decimal(_Tag([1, 2]), _Tag("N")) is None
        assert exif_forensics._ratio_to_float("bad") is None

    def test_extract_and_emit_exif_evidence(self, tmp_path, monkeypatch):
        img_path = tmp_path / "gps.jpg"
        img_path.write_bytes(b"fake-jpeg")
        tags = {
            "Image Make": _Tag("Apple", "Apple"),
            "Image Model": _Tag("iPhone 15 Pro", "iPhone 15 Pro"),
            "Image Software": _Tag("17.4", "17.4"),
            "Image Artist": _Tag("Jane Doe", "Jane Doe"),
            "Image ImageDescription": _Tag("Contact jane@acme.test", "Contact jane@acme.test"),
            "EXIF DateTimeOriginal": _Tag("2026:05:10 14:22:01", "2026:05:10 14:22:01"),
            "GPS GPSLatitude": _Tag([_Ratio(40, 1), _Ratio(42, 1), _Ratio(46, 1)]),
            "GPS GPSLatitudeRef": _Tag("N", "N"),
            "GPS GPSLongitude": _Tag([_Ratio(74, 1), _Ratio(0, 1), _Ratio(21, 1)]),
            "GPS GPSLongitudeRef": _Tag("W", "W"),
        }
        fake_exifread = types.ModuleType("exifread")
        fake_exifread.process_file = lambda fh, details=False: tags
        monkeypatch.setitem(sys.modules, "exifread", fake_exifread)

        hub = FindingsHub()
        monkeypatch.setattr(exif_forensics, "get_hub", lambda: hub)
        monkeypatch.setattr(state, "CURRENT_CASE", {"evidence": [], "results": [], "search_params": {}})

        meta = exif_forensics.extract_exif_metadata(str(img_path))
        assert meta["camera_model"] == "Apple iPhone 15 Pro"
        assert meta["exif_datetime"] == "2026:05:10 14:22:01"
        assert meta["gps_lat"] > 40.7 and meta["gps_lon"] < -74.0

        recs = exif_forensics.emit_exif_evidence(meta, "https://acme.test/p.jpg", content_sha256="abc")
        cats = {r["category"] for r in recs}
        assert {"gps_coordinates", "camera_model", "exif_author", "emails"} <= cats
        assert [f.value for f in hub.of_kind("email")] == ["jane@acme.test"]

    def test_extract_exif_missing_module_or_empty(self, tmp_path, monkeypatch):
        p = tmp_path / "plain.jpg"
        p.write_bytes(b"no-exif")
        monkeypatch.setitem(sys.modules, "exifread", None)
        assert exif_forensics.extract_exif_metadata(str(p))["gps_lat"] is None
        assert exif_forensics.emit_exif_evidence({}, "src") == []


# ---------------------------------------------------------------------------
# Video Keyframes
# ---------------------------------------------------------------------------

class TestKeyframes:
    def test_helpers_and_pts_parsing(self):
        assert keyframes.is_video_path("clip.MP4") is True
        assert keyframes.is_video_path("photo.jpg") is False
        stderr = "[Parsed_showinfo] n:0 pts:100 pts_time:1.250 pos:12\npts_time:5.5\n"
        assert keyframes._parse_pts_times_ms(stderr) == [1250, 5500]

    def test_extract_keyframes_scene_and_fallback(self, tmp_path, monkeypatch):
        vid = tmp_path / "clip.mp4"
        vid.write_bytes(b"video-data")
        store_dir = tmp_path / "store"

        # Without ffmpeg -> empty
        monkeypatch.setattr(keyframes.shutil, "which", lambda name: None)
        assert keyframes.extract_keyframes_to_store(str(vid), str(store_dir)) == []

        # Scene-change yields 0 frames -> falls back to fps=1/5 and writes frames
        monkeypatch.setattr(keyframes.shutil, "which", lambda name: "/usr/bin/ffmpeg")
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            out_pattern = cmd[-1]
            out_dir = os.path.dirname(out_pattern)
            if "fps=" in " ".join(cmd):
                _make_image(os.path.join(out_dir, "frame_0001.jpg"), size=(64, 48))
                _make_image(os.path.join(out_dir, "frame_0002.jpg"), size=(64, 48), color=(9, 9, 9))
                return SimpleNamespace(returncode=0, stderr="pts_time:0.0\npts_time:5.0\n")
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(keyframes.subprocess, "run", fake_run)
        frames = keyframes.extract_keyframes_to_store(str(vid), str(store_dir), max_keyframes=5)
        assert len(calls) == 2
        assert len(frames) == 2
        assert [f["timestamp_ms"] for f in frames] == [0, 5000]
        assert all(os.path.isfile(f["store_path"]) for f in frames)

        # Timeout handled gracefully
        def timeout_run(*args, **kwargs):
            raise subprocess.TimeoutExpired("ffmpeg", 10)

        monkeypatch.setattr(keyframes.subprocess, "run", timeout_run)
        assert keyframes.extract_keyframes_to_store(str(vid), str(store_dir)) == []


# ---------------------------------------------------------------------------
# MIH256 Pigeonhole Verification & Loose Scan
# ---------------------------------------------------------------------------

def _flip_bits(hex_str: str, positions: list[int]) -> str:
    val = int(hex_str, 16)
    for pos in positions:
        val ^= 1 << pos
    return f"{val:064x}"


class TestMIH256:
    def test_pigeonhole_guarantee_at_worst_case_distance_31(self):
        idx = MIH256()
        base = "0123456789abcdef" * 4
        # Distribute 31 bit flips across all 16 blocks: 15 blocks get 2 flips, 1 block gets 1 flip.
        flips_31: list[int] = []
        for blk in range(15):
            flips_31.extend([blk * 16 + 0, blk * 16 + 7])
        flips_31.append(15 * 16 + 3)
        assert len(flips_31) == 31
        h_31 = _flip_bits(base, flips_31)
        h_10 = _flip_bits(base, list(range(10)))
        h_40 = _flip_bits(base, [b * 16 + k for b in range(16) for k in (0, 1)] + [2, 18, 34, 50, 66, 82, 98, 114])

        assert hamming_distance_hex(base, h_31) == 31
        assert hamming_distance_hex(base, h_40) == 40

        loaded = idx.bulk_load([(1, base), (2, h_10), (3, h_31), (4, h_40), (5, "bad")])
        assert loaded == 4 and len(idx) == 4

        # Distance <= 31 MUST find 1 (0), 2 (10), and 3 (31) via pigeonhole MIH tables
        hits_31 = idx.query(base, max_distance=31)
        assert hits_31 == [(1, 0), (2, 10), (3, 31)]

        # Default cascade threshold 28 excludes 31
        assert idx.query(base, max_distance=28) == [(1, 0), (2, 10)]

        # Loose search (> 31) falls back to full vectorized NumPy scan and finds distance 40
        hits_42 = idx.query(base, max_distance=42)
        assert hits_42 == [(1, 0), (2, 10), (3, 31), (4, 40)]

        # Replace & remove work cleanly
        idx.insert(2, base)
        assert idx.query(base, max_distance=0) == [(1, 0), (2, 0)]
        assert idx.remove(2) is True
        assert idx.remove(999) is False
        assert idx.query(base, max_distance=0) == [(1, 0)]
        idx.clear()
        assert len(idx) == 0 and idx.query(base) == []

    def test_scan_all_without_numpy(self, monkeypatch):
        idx = MIH256()
        base = "0" * 64
        h_35 = _flip_bits(base, list(range(35)))
        idx.insert(1, h_35)
        monkeypatch.setitem(sys.modules, "numpy", None)
        assert idx.query(base, max_distance=40) == [(1, 35)]


# ---------------------------------------------------------------------------
# Pinned Model Provisioning & SHA-256 Verification
# ---------------------------------------------------------------------------

class TestModelProvisioning:
    def _build_pack_zip(self, members: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, payload in members.items():
                zf.writestr(name, payload)
        return buf.getvalue()

    def test_download_verify_and_extract_whitelisted_onnx(self, tmp_path, monkeypatch):
        zip_bytes = self._build_pack_zip({
            "nested/det_500m.onnx": b"DET-MODEL",
            "../evil/w600k_mbf.onnx": b"REC-MODEL",
            "ignore.txt": b"junk",
        })
        digest = hashlib.sha256(zip_bytes).hexdigest()
        spec = models.ModelPackSpec(
            name="buffalo_sc",
            url="https://example.test/buffalo_sc.zip",
            sha256=digest,
            members=("det_500m.onnx", "w600k_mbf.onnx"),
        )

        class FakeResp:
            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size):
                yield zip_bytes

            def close(self):
                pass

        monkeypatch.setattr(models, "safe_requests_get", lambda *a, **k: FakeResp())
        extracted = models.download_and_verify_pack(spec, str(tmp_path))
        assert len(extracted) == 2
        assert all(os.path.dirname(p) == str(tmp_path / "buffalo_sc") for p in extracted)
        assert all(_mode(p) == 0o600 for p in extracted)
        assert not (tmp_path / "buffalo_sc" / "ignore.txt").exists()
        assert models.verify_sha256(extracted[0], hashlib.sha256(b"DET-MODEL").hexdigest()) is True

        # Second call uses cached files without hitting network
        monkeypatch.setattr(models, "safe_requests_get", lambda *a, **k: pytest.fail("should use cache"))
        assert len(models.download_and_verify_pack(spec, str(tmp_path))) == 2

        # ensure_face_models resolves cached paths
        det_p, rec_p = models.ensure_face_models(str(tmp_path), profile="fast", download=False)
        assert det_p.endswith("det_500m.onnx") and rec_p.endswith("w600k_mbf.onnx")

    def test_sha256_mismatch_raises_and_leaves_no_files(self, tmp_path, monkeypatch):
        spec = models.ModelPackSpec(
            name="buffalo_sc",
            url="https://example.test/bad.zip",
            sha256="0" * 64,
            members=("det_500m.onnx",),
        )

        class FakeResp:
            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size):
                yield b"corrupted"

            def close(self):
                pass

        monkeypatch.setattr(models, "safe_requests_get", lambda *a, **k: FakeResp())
        with pytest.raises(models.ModelIntegrityError, match="SHA-256 mismatch"):
            models.download_and_verify_pack(spec, str(tmp_path))
        assert list((tmp_path / "buffalo_sc").glob("*.zip")) == []

    def test_ensure_face_models_errors_and_pull_all(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="Unknown face_profile"):
            models.ensure_face_models(str(tmp_path), profile="nope")
        with pytest.raises(FileNotFoundError, match="Missing face ONNX"):
            models.ensure_face_models(str(tmp_path), profile="fast", download=False)

        monkeypatch.setattr(models, "download_and_verify_pack", lambda spec, d: [f"{d}/{spec.name}"])
        monkeypatch.setitem(sys.modules, "fastembed", None)
        cfg = VisionConfig(models_dir=str(tmp_path))
        out = models.pull_all_models(cfg, include_high_precision=True, include_clip=True)
        assert "buffalo_sc" in out and "buffalo_l" in out
        assert "skipped" in out["clip"]

        # With mocked fastembed installed
        fake_fe = types.ModuleType("fastembed")
        fake_fe.ImageEmbedding = lambda **kw: SimpleNamespace(**kw)
        fake_fe.TextEmbedding = lambda **kw: SimpleNamespace(**kw)
        monkeypatch.setitem(sys.modules, "fastembed", fake_fe)
        out2 = models.pull_all_models(cfg, include_high_precision=False, include_clip=True)
        assert isinstance(out2["clip"], list) and len(out2["clip"]) == 2

    def test_missing_member_and_oversized_archive_fail(self, tmp_path, monkeypatch):
        empty_zip = self._build_pack_zip({"other.txt": b"hi"})
        spec = models.ModelPackSpec(
            name="buffalo_sc",
            url="https://example.test/m.zip",
            sha256=hashlib.sha256(empty_zip).hexdigest(),
            members=("det_500m.onnx",),
        )

        class FakeResp:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size):
                yield self.payload

            def close(self):
                pass

        monkeypatch.setattr(models, "safe_requests_get", lambda *a, **k: FakeResp(empty_zip))
        with pytest.raises(models.ModelIntegrityError, match="missing expected ONNX"):
            models.download_and_verify_pack(spec, str(tmp_path))

        monkeypatch.setattr(models, "_MAX_ARCHIVE_BYTES", 5)
        monkeypatch.setattr(models, "safe_requests_get", lambda *a, **k: FakeResp(b"1234567890"))
        with pytest.raises(models.ModelIntegrityError, match="exceeded"):
            models.download_and_verify_pack(spec, str(tmp_path / "ov"))
        assert models.verify_sha256(str(tmp_path / "nope.bin"), "0" * 64) is False
