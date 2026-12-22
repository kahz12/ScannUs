"""
analysis/vision/keyframes.py — Optional ffmpeg scene-change video keyframe
extractor feeding video frames into the Tier 1 -> 3 visual cascade.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import Any

from analysis.vision.hashing import persist_to_content_store
from core.logging_setup import get_logger

_log = get_logger(__name__)

_PTS_TIME_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")

VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv", ".flv", ".ts",
})


def has_ffmpeg() -> bool:
    """Return True when ``ffmpeg`` is discoverable on ``PATH``."""
    return shutil.which("ffmpeg") is not None


def is_video_path(path: str) -> bool:
    """Return True when *path* has a recognised video file extension."""
    return os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS


def _parse_pts_times_ms(stderr_text: str) -> list[int]:
    """Extract frame presentation timestamps (in milliseconds) from ffmpeg ``showinfo`` output."""
    out: list[int] = []
    for match in _PTS_TIME_RE.finditer(stderr_text or ""):
        try:
            out.append(max(0, int(round(float(match.group(1)) * 1000.0))))
        except ValueError:
            continue
    return out


def _run_ffmpeg_extract(
    video_path: str,
    out_dir: str,
    vf_expr: str,
    max_keyframes: int,
    timeout: int,
) -> tuple[list[str], list[int]]:
    pattern = os.path.join(out_dir, "frame_%04d.jpg")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "info",
        "-i", video_path,
        "-vf", vf_expr,
        "-vsync", "vfr",
        "-frames:v", str(max(1, max_keyframes)),
        "-q:v", "3",
        pattern,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        _log.debug("ffmpeg keyframe extraction failed for %s: %s", video_path, exc)
        return [], []

    frames = sorted(
        os.path.join(out_dir, name)
        for name in os.listdir(out_dir)
        if name.startswith("frame_") and name.endswith(".jpg")
    )
    timestamps = _parse_pts_times_ms(proc.stderr)
    return frames, timestamps


def extract_keyframes_to_store(
    video_path: str,
    store_dir: str,
    *,
    max_keyframes: int = 25,
    scene_threshold: float = 0.35,
    fallback_interval_s: int = 5,
    max_height: int = 720,
    timeout: int = 120,
) -> list[dict[str, Any]]:
    """
    Extract bounded scene-change keyframes from *video_path* via ``ffmpeg`` and
    persist each frame into *store_dir* (content-addressed).

    Falls back to uniform ``1 / fallback_interval_s`` sampling when scene-change
    detection produces zero frames (e.g., static camera footage). Returns an
    empty list cleanly when ``ffmpeg`` is absent or extraction fails.
    """
    if not has_ffmpeg():
        _log.info("ffmpeg not found on PATH — skipping keyframe sampling for %s", video_path)
        return []
    if not os.path.isfile(video_path):
        return []

    scale = f"scale=-2:'min({int(max_height)},ih)'"
    with tempfile.TemporaryDirectory(prefix="scannus_kf_") as tmp_dir:
        scene_vf = f"select='eq(n,0)+gt(scene,{scene_threshold:.2f})',showinfo,{scale}"
        frames, pts_ms = _run_ffmpeg_extract(
            video_path, tmp_dir, scene_vf, max_keyframes, timeout
        )
        if not frames:
            interval = max(1, int(fallback_interval_s))
            fallback_vf = f"fps=1/{interval},showinfo,{scale}"
            frames, pts_ms = _run_ffmpeg_extract(
                video_path, tmp_dir, fallback_vf, max_keyframes, timeout
            )

        extracted: list[dict[str, Any]] = []
        for idx, frame_path in enumerate(frames):
            ts_ms = (
                pts_ms[idx]
                if idx < len(pts_ms)
                else idx * max(1, int(fallback_interval_s)) * 1000
            )
            sha, stored_path, file_size = persist_to_content_store(
                frame_path, store_dir, ext=".jpg"
            )
            extracted.append({
                "sha256":       sha,
                "store_path":   stored_path,
                "file_size":    file_size,
                "timestamp_ms": ts_ms,
            })
        return extracted
