"""
analysis/vision/face_onnx.py — Pure-ONNX SCRFD face detector, 5-point Umeyama
112x112 aligner, and MobileFaceNet/ArcFace recognizer directly on onnxruntime.

Does NOT import or require the ``insightface`` PyPI package (which forces
non-headless ``opencv-python``, ``scipy``, and ``scikit-image``).
"""

from __future__ import annotations

import os
from typing import Any, Sequence

import numpy as np

from analysis.vision.clustering import l2_normalize
from analysis.vision.config import chmod_private_file, ensure_private_dir
from analysis.vision.models import ensure_face_models

# Standard ArcFace 112x112 5-point facial landmark reference template (RGB).
ARCFACE_DST = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)

_SCRFD_STRIDES = (8, 16, 32)
_SCRFD_NUM_ANCHORS = 2


def build_ort_session(
    model_path: str,
    *,
    intra_op_threads: int = 2,
    inter_op_threads: int = 1,
) -> Any:
    """Create a CPU-throttled, arena-disabled ONNX Runtime session."""
    import onnxruntime as ort  # type: ignore

    opts = ort.SessionOptions()
    opts.enable_cpu_mem_arena = False
    opts.intra_op_num_threads = max(1, int(intra_op_threads))
    opts.inter_op_num_threads = max(1, int(inter_op_threads))
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(
        model_path,
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )


def preprocess_scrfd(
    rgb_img: np.ndarray,
    det_size: tuple[int, int] = (640, 640),
) -> tuple[np.ndarray, float]:
    """
    Aspect-preserving letterbox resize of an RGB ``uint8`` image onto
    ``(det_w, det_h)`` followed by SCRFD normalization ``(x - 127.5) / 128.0``.

    Returns ``(nchw_float32_blob, det_scale)``.
    """
    orig_h, orig_w = rgb_img.shape[:2]
    det_w, det_h = int(det_size[0]), int(det_size[1])
    im_ratio = orig_h / float(orig_w)
    model_ratio = det_h / float(det_w)
    if im_ratio > model_ratio:
        new_h = det_h
        new_w = max(1, int(round(new_h / im_ratio)))
    else:
        new_w = det_w
        new_h = max(1, int(round(new_w * im_ratio)))
    det_scale = new_h / float(orig_h)

    try:
        import cv2  # type: ignore
        resized = cv2.resize(rgb_img, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    except ImportError:
        from PIL import Image
        resized = np.asarray(
            Image.fromarray(rgb_img).resize((new_w, new_h), Image.Resampling.BILINEAR),
            dtype=np.uint8,
        )

    canvas = np.zeros((det_h, det_w, 3), dtype=np.uint8)
    canvas[:new_h, :new_w, :] = resized
    blob = (canvas.astype(np.float32) - 127.5) / 128.0
    blob = np.transpose(blob, (2, 0, 1))[None, ...]
    return np.ascontiguousarray(blob, dtype=np.float32), det_scale


def nms_boxes(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.40) -> list[int]:
    """Pure-NumPy greedy Non-Maximum Suppression over ``[x1, y1, x2, y2]`` boxes."""
    if boxes.size == 0:
        return []
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1 + 1.0) * np.maximum(0.0, y2 - y1 + 1.0)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        w = np.maximum(0.0, xx2 - xx1 + 1.0)
        h = np.maximum(0.0, yy2 - yy1 + 1.0)
        inter = w * h
        iou = inter / np.maximum(1e-6, areas[i] + areas[rest] - inter)
        order = rest[iou <= iou_thresh]
    return keep


def _anchor_centers(height: int, width: int, stride: int, num_anchors: int) -> np.ndarray:
    grid_y, grid_x = np.mgrid[:height, :width]
    centers = np.stack([grid_x, grid_y], axis=-1).astype(np.float32) * float(stride)
    centers = centers.reshape(-1, 2)
    if num_anchors > 1:
        centers = np.stack([centers] * num_anchors, axis=1).reshape(-1, 2)
    return centers


def decode_scrfd_outputs(
    outputs: Sequence[np.ndarray],
    *,
    det_size: tuple[int, int] = (640, 640),
    det_scale: float = 1.0,
    score_thresh: float = 0.55,
    nms_iou: float = 0.40,
) -> list[dict[str, Any]]:
    """
    Decode the 9 multi-scale output tensors of InsightFace SCRFD (``det_500m`` /
    ``det_10g``) across strides ``(8, 16, 32)`` into NMS-filtered faces.
    """
    if len(outputs) < 9:
        raise ValueError(f"Expected 9 SCRFD output tensors, got {len(outputs)}")

    det_w, det_h = int(det_size[0]), int(det_size[1])
    fmc = len(_SCRFD_STRIDES)
    scores_list: list[np.ndarray] = []
    bboxes_list: list[np.ndarray] = []
    kpss_list: list[np.ndarray] = []

    for idx, stride in enumerate(_SCRFD_STRIDES):
        raw_scores = np.asarray(outputs[idx], dtype=np.float32).reshape(-1)
        raw_bboxes = np.asarray(outputs[idx + fmc], dtype=np.float32).reshape(-1, 4) * stride
        raw_kpss = np.asarray(outputs[idx + fmc * 2], dtype=np.float32).reshape(-1, 10) * stride

        fh = det_h // stride
        fw = det_w // stride
        centers = _anchor_centers(fh, fw, stride, _SCRFD_NUM_ANCHORS)
        if centers.shape[0] != raw_scores.shape[0]:
            continue

        pos = np.flatnonzero(raw_scores >= score_thresh)
        if pos.size == 0:
            continue

        c_pos = centers[pos]
        b_pos = raw_bboxes[pos]
        k_pos = raw_kpss[pos]

        x1 = c_pos[:, 0] - b_pos[:, 0]
        y1 = c_pos[:, 1] - b_pos[:, 1]
        x2 = c_pos[:, 0] + b_pos[:, 2]
        y2 = c_pos[:, 1] + b_pos[:, 3]
        boxes = np.stack([x1, y1, x2, y2], axis=-1)

        kps = np.empty((pos.size, 5, 2), dtype=np.float32)
        for p in range(5):
            kps[:, p, 0] = c_pos[:, 0] + k_pos[:, 2 * p]
            kps[:, p, 1] = c_pos[:, 1] + k_pos[:, 2 * p + 1]

        scores_list.append(raw_scores[pos])
        bboxes_list.append(boxes)
        kpss_list.append(kps)

    if not scores_list:
        return []

    all_scores = np.concatenate(scores_list, axis=0)
    all_boxes = np.concatenate(bboxes_list, axis=0) / float(det_scale)
    all_kpss = np.concatenate(kpss_list, axis=0) / float(det_scale)

    keep = nms_boxes(all_boxes, all_scores, iou_thresh=nms_iou)
    detections: list[dict[str, Any]] = []
    for idx in keep:
        detections.append({
            "bbox":      [float(v) for v in all_boxes[idx].tolist()],
            "det_score": float(all_scores[idx]),
            "landmarks": [[float(x), float(y)] for x, y in all_kpss[idx].tolist()],
        })
    detections.sort(key=lambda d: -d["det_score"])
    return detections


def estimate_similarity_matrix(src_pts: np.ndarray, dst_pts: np.ndarray = ARCFACE_DST) -> np.ndarray:
    """
    Closed-form 2D Umeyama similarity transform (scale + rotation + translation)
    mapping 5 facial landmarks ``src_pts`` onto ``dst_pts`` (returns ``2x3`` float32).
    """
    src = np.asarray(src_pts, dtype=np.float64).reshape(-1, 2)
    dst = np.asarray(dst_pts, dtype=np.float64).reshape(-1, 2)
    num = src.shape[0]
    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_demean = src - src_mean
    dst_demean = dst - dst_mean

    cov = (dst_demean.T @ src_demean) / float(num)
    u, s, vt = np.linalg.svd(cov)
    d = np.ones(2, dtype=np.float64)
    if np.linalg.det(cov) < 0:
        d[-1] = -1.0
    rot = u @ np.diag(d) @ vt
    var_src = float(np.sum(src_demean ** 2) / float(num))
    scale = float(np.sum(s * d) / var_src) if var_src > 1e-12 else 1.0
    trans = dst_mean - scale * (rot @ src_mean)

    mat = np.zeros((2, 3), dtype=np.float32)
    mat[:, :2] = (scale * rot).astype(np.float32)
    mat[:, 2] = trans.astype(np.float32)
    return mat


def align_face_112(rgb_img: np.ndarray, landmarks: Sequence[Sequence[float]]) -> np.ndarray:
    """Warp *rgb_img* into an aligned ``112x112x3`` ``uint8`` RGB ArcFace crop."""
    mat = estimate_similarity_matrix(np.asarray(landmarks, dtype=np.float32), ARCFACE_DST)
    try:
        import cv2  # type: ignore
        return cv2.warpAffine(rgb_img, mat, (112, 112), borderValue=(0, 0, 0))
    except ImportError:
        from PIL import Image
        # Pillow Image.transform expects the inverse affine matrix (dst -> src).
        full = np.vstack([mat.astype(np.float64), [0.0, 0.0, 1.0]])
        inv = np.linalg.inv(full)
        coeffs = (inv[0, 0], inv[0, 1], inv[0, 2], inv[1, 0], inv[1, 1], inv[1, 2])
        warped = Image.fromarray(rgb_img).transform(
            (112, 112), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BILINEAR
        )
        return np.asarray(warped, dtype=np.uint8)


def preprocess_arcface(aligned_rgb_112: np.ndarray) -> np.ndarray:
    """Normalize an aligned ``112x112x3`` RGB crop into ``(1, 3, 112, 112)`` float32."""
    blob = (aligned_rgb_112.astype(np.float32) - 127.5) / 127.5
    blob = np.transpose(blob, (2, 0, 1))[None, ...]
    return np.ascontiguousarray(blob, dtype=np.float32)


def save_face_crop(aligned_rgb_112: np.ndarray, crop_path: str) -> str:
    """Persist an aligned ``112x112`` RGB crop as a private ``0o600`` JPEG."""
    from PIL import Image

    ensure_private_dir(os.path.dirname(os.path.abspath(crop_path)))
    Image.fromarray(aligned_rgb_112, mode="RGB").save(crop_path, format="JPEG", quality=85)
    chmod_private_file(crop_path)
    return crop_path


class PureOnnxFaceEngine:
    """
    Lightweight pure-ONNX multi-face detector + recognizer combining SCRFD
    (``det_500m.onnx``) and MobileFaceNet/ArcFace (``w600k_mbf.onnx`` /
    ``w600k_r50.onnx``).
    """

    def __init__(
        self,
        *,
        det_session: Any = None,
        rec_session: Any = None,
        models_dir: str = "",
        profile: str = "fast",
        det_size: tuple[int, int] = (640, 640),
        det_score_min: float = 0.55,
        nms_iou: float = 0.40,
        intra_op_threads: int = 2,
        inter_op_threads: int = 1,
    ) -> None:
        self.det_size = (int(det_size[0]), int(det_size[1]))
        self.det_score_min = float(det_score_min)
        self.nms_iou = float(nms_iou)

        if det_session is None or rec_session is None:
            det_path, rec_path = ensure_face_models(models_dir, profile=profile, download=True)
            if det_session is None:
                det_session = build_ort_session(
                    det_path,
                    intra_op_threads=intra_op_threads,
                    inter_op_threads=inter_op_threads,
                )
            if rec_session is None:
                rec_session = build_ort_session(
                    rec_path,
                    intra_op_threads=intra_op_threads,
                    inter_op_threads=inter_op_threads,
                )

        self.det_session = det_session
        self.rec_session = rec_session
        self._det_input = self.det_session.get_inputs()[0].name
        self._rec_input = self.rec_session.get_inputs()[0].name

    def extract_faces(self, rgb_img: np.ndarray) -> list[dict[str, Any]]:
        """
        Detect ALL faces above ``det_score_min``, align each to ``112x112`` RGB,
        and compute its L2-normalized 512D ``float32`` biometric embedding.
        """
        blob, scale = preprocess_scrfd(rgb_img, self.det_size)
        raw_outs = self.det_session.run(None, {self._det_input: blob})
        detections = decode_scrfd_outputs(
            raw_outs,
            det_size=self.det_size,
            det_scale=scale,
            score_thresh=self.det_score_min,
            nms_iou=self.nms_iou,
        )
        results: list[dict[str, Any]] = []
        for det in detections:
            aligned = align_face_112(rgb_img, det["landmarks"])
            emb = self.embed_aligned_crop(aligned)
            results.append({
                "bbox":        det["bbox"],
                "det_score":   det["det_score"],
                "landmarks":   det["landmarks"],
                "aligned_rgb": aligned,
                "embedding":   emb,
            })
        return results

    def embed_aligned_crop(self, aligned_rgb_112: np.ndarray) -> np.ndarray:
        """Compute L2-normalized 512D embedding from an aligned ``112x112`` RGB face crop."""
        rec_blob = preprocess_arcface(aligned_rgb_112)
        emb_raw = self.rec_session.run(None, {self._rec_input: rec_blob})[0]
        return l2_normalize(np.asarray(emb_raw, dtype=np.float32).reshape(-1))

    def close(self) -> None:
        """Release ONNX session references."""
        self.det_session = None
        self.rec_session = None
