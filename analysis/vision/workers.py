"""
analysis/vision/workers.py — Sequential, hardware-safe neural workers for
Tier 3A (pure-ONNX Face Biometrics) and Tier 3B (CLIP ViT-B/32 INT8 Vision/Text).

When ``config.use_subprocesses`` is True, each neural inference worker runs in
its own ephemeral ``multiprocessing`` (``spawn``) child process so that 100% of
C++/ONNX heap memory is reclaimed by the OS kernel before the next model loads.
"""

from __future__ import annotations

import ctypes
import gc
import multiprocessing
import os
from typing import Any

import numpy as np

from analysis.vision.clustering import assign_face_to_cluster, l2_normalize
from analysis.vision.config import VisionConfig, ensure_private_dir
from analysis.vision.face_onnx import PureOnnxFaceEngine, save_face_crop
from analysis.vision.hashing import decode_canonical_rgb
from analysis.vision.store import VisionStore
from core.logging_setup import get_logger

_log = get_logger(__name__)


def trim_native_memory() -> None:
    """Release Python GC cycles and ask glibc to return freed C++/ONNX pages to the OS."""
    gc.collect()
    if os.name == "posix":
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass


def _apply_worker_nice(nice_increment: int) -> None:
    if nice_increment <= 0 or not hasattr(os, "nice"):
        return
    try:
        os.nice(int(nice_increment))
    except (PermissionError, OSError):
        pass


def run_face_batch_in_process(
    config_dict: dict[str, Any],
    *,
    engine: Any = None,
) -> dict[str, int]:
    """
    Drain ``PENDING_FACE`` rows in bounded batches, extracting ALL faces per
    image, persisting aligned ``112x112`` crops, assigning anti-chaining
    clusters, and transitioning canonical images to ``PENDING_CLIP`` (or
    ``DONE`` when CLIP is disabled).
    """
    cfg = VisionConfig.from_dict(config_dict)
    cfg.ensure_dirs()
    _apply_worker_nice(cfg.nice_increment)

    store = VisionStore(cfg.db_path, config=cfg)
    summary = {"processed": 0, "faces_found": 0, "errors": 0, "watchlist_alerts": 0}
    new_face_records: list[dict[str, Any]] = []

    first_batch = store.fetch_queue("PENDING_FACE", limit=cfg.batch_size)
    if not first_batch:
        return summary

    owned_engine = engine is None
    if owned_engine:
        engine = PureOnnxFaceEngine(
            models_dir=cfg.models_dir,
            profile=cfg.face_profile,
            det_size=cfg.det_size,
            det_score_min=cfg.det_score_min,
            nms_iou=cfg.nms_iou,
            intra_op_threads=cfg.intra_op_threads,
            inter_op_threads=cfg.inter_op_threads,
        )

    try:
        batch = first_batch
        while batch:
            for item in batch:
                mid = int(item["id"])
                path = item["store_path"]
                try:
                    rgb, _, _ = decode_canonical_rgb(
                        path,
                        max_bytes=cfg.max_image_bytes,
                        max_pixels=cfg.max_image_pixels,
                    )
                    extracted = engine.extract_faces(rgb)
                except Exception as exc:
                    _log.debug("Tier 3A failed on media #%d (%s): %s", mid, path, exc)
                    store.update_ai_status(mid, "ERROR_IO")
                    summary["errors"] += 1
                    continue

                for idx, face in enumerate(extracted):
                    crop_name = f"m{mid}_f{idx}.jpg"
                    crop_path = os.path.join(cfg.crops_dir, crop_name)
                    save_face_crop(face["aligned_rgb"], crop_path)
                    face_id = store.insert_face(
                        mid,
                        crop_path=crop_path,
                        bbox=face["bbox"],
                        landmarks=face["landmarks"],
                        det_score=face["det_score"],
                        embedding=face["embedding"],
                    )
                    assign_face_to_cluster(
                        store,
                        face_id,
                        face["embedding"],
                        face["det_score"],
                        high_sim=cfg.face_high_sim,
                        medium_sim=cfg.face_medium_sim,
                        centroid_sim=cfg.cluster_centroid_sim,
                    )
                    summary["faces_found"] += 1
                    new_face_records.append({
                        "face_id":      face_id,
                        "media_id":     mid,
                        "media_sha256": item.get("sha256", ""),
                        "embedding":    face["embedding"],
                        "source_url":   item.get("store_path", ""),
                    })

                # By default ALL canonical images proceed to CLIP so photos with
                # faces remain discoverable via semantic search_text queries.
                need_clip = cfg.enable_clip and not store.has_clip_embedding(mid)
                store.update_ai_status(mid, "PENDING_CLIP" if need_clip else "DONE")
                summary["processed"] += 1

            batch = store.fetch_queue("PENDING_FACE", limit=cfg.batch_size)
        if new_face_records:
            try:
                from analysis.vision.watchlist import evaluate_watchlist_hits
                wl_hits = evaluate_watchlist_hits(store, new_face_records, config=cfg)
                summary["watchlist_alerts"] = len(wl_hits)
            except Exception as exc:
                _log.debug("Watchlist evaluation skipped: %s", exc)
    finally:
        if owned_engine and engine is not None and hasattr(engine, "close"):
            engine.close()
        del engine
        store.close()
        trim_native_memory()
    return summary


def _build_clip_vision_embedder(cfg: VisionConfig) -> Any:
    from fastembed import ImageEmbedding  # type: ignore

    cache_dir = ensure_private_dir(os.path.join(cfg.models_dir, "fastembed"))
    return ImageEmbedding(
        model_name=cfg.clip_vision_model,
        cache_dir=cache_dir,
        threads=cfg.intra_op_threads,
        providers=["CPUExecutionProvider"],
    )


def _build_clip_text_embedder(cfg: VisionConfig) -> Any:
    from fastembed import TextEmbedding  # type: ignore

    cache_dir = ensure_private_dir(os.path.join(cfg.models_dir, "fastembed"))
    return TextEmbedding(
        model_name=cfg.clip_text_model,
        cache_dir=cache_dir,
        threads=cfg.intra_op_threads,
        providers=["CPUExecutionProvider"],
    )


def run_clip_batch_in_process(
    config_dict: dict[str, Any],
    *,
    embedder: Any = None,
) -> dict[str, int]:
    """
    Drain ``PENDING_CLIP`` rows in bounded batches using quantized CLIP
    ViT-B/32 (INT8), storing L2-normalized 512D embeddings in ``vec_clip`` and
    marking processed media ``DONE``.
    """
    cfg = VisionConfig.from_dict(config_dict)
    cfg.ensure_dirs()
    _apply_worker_nice(cfg.nice_increment)

    store = VisionStore(cfg.db_path, config=cfg)
    summary = {"processed": 0, "errors": 0}

    first_batch = store.fetch_queue("PENDING_CLIP", limit=cfg.batch_size)
    if not first_batch:
        return summary

    owned = embedder is None
    if owned:
        embedder = _build_clip_vision_embedder(cfg)

    try:
        batch = first_batch
        while batch:
            valid_items: list[dict[str, Any]] = []
            valid_paths: list[str] = []
            for item in batch:
                mid = int(item["id"])
                path = item["store_path"]
                if not os.path.isfile(path):
                    store.update_ai_status(mid, "ERROR_IO")
                    summary["errors"] += 1
                    continue
                valid_items.append(item)
                valid_paths.append(path)

            if valid_paths:
                try:
                    vectors = list(embedder.embed(valid_paths, batch_size=cfg.batch_size))
                except TypeError:
                    vectors = list(embedder.embed(valid_paths))
                except Exception as exc:
                    _log.debug("Batch CLIP failed (%s); falling back per-image", exc)
                    vectors = []
                    for item in valid_items:
                        mid = int(item["id"])
                        try:
                            vec = next(iter(embedder.embed([item["store_path"]])))
                            store.upsert_clip_embedding(mid, l2_normalize(vec))
                            store.update_ai_status(mid, "DONE")
                            summary["processed"] += 1
                        except Exception:
                            store.update_ai_status(mid, "ERROR_IO")
                            summary["errors"] += 1
                    batch = store.fetch_queue("PENDING_CLIP", limit=cfg.batch_size)
                    continue

                for item, vec in zip(valid_items, vectors, strict=True):
                    mid = int(item["id"])
                    store.upsert_clip_embedding(mid, l2_normalize(vec))
                    store.update_ai_status(mid, "DONE")
                    summary["processed"] += 1

            batch = store.fetch_queue("PENDING_CLIP", limit=cfg.batch_size)
    finally:
        del embedder
        store.close()
        trim_native_memory()
    return summary


def _subprocess_entry(fn_name: str, config_dict: dict[str, Any], result_queue: Any) -> None:
    """Top-level spawn target executed in an isolated worker process."""
    try:
        if fn_name == "face":
            out = run_face_batch_in_process(config_dict)
        elif fn_name == "clip":
            out = run_clip_batch_in_process(config_dict)
        else:
            raise ValueError(f"Unknown worker task: {fn_name}")
        result_queue.put(("ok", out))
    except Exception as exc:
        result_queue.put(("error", f"{type(exc).__name__}: {exc}"))


def _run_phase_in_spawn(fn_name: str, cfg: VisionConfig) -> dict[str, int]:
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_subprocess_entry, args=(fn_name, cfg.to_dict(), q))
    proc.start()
    proc.join()
    status, payload = ("error", f"Worker '{fn_name}' exited with code {proc.exitcode}")
    if not q.empty():
        status, payload = q.get_nowait()
    if status != "ok":
        raise RuntimeError(str(payload))
    return dict(payload)


def process_face_queue(cfg: VisionConfig, *, engine: Any = None) -> dict[str, int]:
    """Process Tier 3A ``PENDING_FACE`` queue (isolated subprocess by default)."""
    store = VisionStore(cfg.db_path, config=cfg)
    if not store.fetch_queue("PENDING_FACE", limit=1):
        return {"processed": 0, "faces_found": 0, "errors": 0}
    if engine is not None or not cfg.use_subprocesses:
        return run_face_batch_in_process(cfg.to_dict(), engine=engine)
    return _run_phase_in_spawn("face", cfg)


def process_clip_queue(cfg: VisionConfig, *, embedder: Any = None) -> dict[str, int]:
    """Process Tier 3B ``PENDING_CLIP`` queue (isolated subprocess by default)."""
    store = VisionStore(cfg.db_path, config=cfg)
    if not store.fetch_queue("PENDING_CLIP", limit=1):
        return {"processed": 0, "errors": 0}
    if embedder is not None or not cfg.use_subprocesses:
        return run_clip_batch_in_process(cfg.to_dict(), embedder=embedder)
    return _run_phase_in_spawn("clip", cfg)


def encode_clip_text_query(
    query: str,
    cfg: VisionConfig,
    *,
    embedder: Any = None,
) -> np.ndarray:
    """Lazily encode a natural-language *query* into the shared 512D CLIP space."""
    text = (query or "").strip()
    if not text:
        raise ValueError("Search query cannot be empty")
    owned = embedder is None
    if owned:
        embedder = _build_clip_text_embedder(cfg)
    try:
        vec = next(iter(embedder.embed([text])))
        return l2_normalize(vec)
    finally:
        if owned:
            del embedder
            trim_native_memory()


def encode_clip_image_query(
    image_path: str,
    cfg: VisionConfig,
    *,
    embedder: Any = None,
) -> np.ndarray:
    """Lazily encode a single query image into the shared 512D CLIP space."""
    return encode_clip_images([image_path], cfg, embedder=embedder)[0]


def encode_clip_images(
    image_paths: list[str],
    cfg: VisionConfig,
    *,
    embedder: Any = None,
) -> list[np.ndarray]:
    """
    Lazily encode a bounded list of image paths into L2-normalized 512D CLIP
    embeddings and release native memory immediately when done.
    """
    if not image_paths:
        return []
    owned = embedder is None
    if owned:
        embedder = _build_clip_vision_embedder(cfg)
    try:
        return [l2_normalize(v) for v in embedder.embed(image_paths)]
    finally:
        if owned:
            del embedder
            trim_native_memory()
