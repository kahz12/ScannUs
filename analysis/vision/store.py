"""
analysis/vision/store.py — SQLite WAL + sqlite-vec repository for ScannUs
visual intelligence (media assets, multi-case sightings, EXIF/GPS metadata,
faces, anti-chaining clusters, and 512D cosine vector indices).

Enforces ``0o700`` parent directories and ``0o600`` database/WAL/SHM file
permissions. Uses ``sqlite-vec`` ``vec0`` virtual tables when installed and
transparently falls back to exact NumPy cosine search over BLOB tables when
``sqlite-vec`` is absent.
"""

from __future__ import annotations

import json
import os
import sqlite3
import struct
import threading
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Sequence

from analysis.vision.config import VisionConfig, chmod_private_file, ensure_private_dir
from core.logging_setup import get_logger

_log = get_logger(__name__)

VECTOR_DIM = 512
_PACK_FMT = f"<{VECTOR_DIM}f"


def serialize_f32(vec: Sequence[float] | bytes) -> bytes:
    """Pack a 512D float sequence into little-endian float32 bytes (compatible with sqlite-vec)."""
    if isinstance(vec, (bytes, bytearray, memoryview)):
        raw = bytes(vec)
        if len(raw) != VECTOR_DIM * 4:
            raise ValueError(f"Expected {VECTOR_DIM * 4} bytes, got {len(raw)}")
        return raw
    try:
        import numpy as np
        arr = np.asarray(vec, dtype="<f4").reshape(-1)
        if arr.size != VECTOR_DIM:
            raise ValueError(f"Expected {VECTOR_DIM}D vector, got {arr.size}D")
        return arr.tobytes()
    except ImportError:
        vals = list(vec)
        if len(vals) != VECTOR_DIM:
            raise ValueError(f"Expected {VECTOR_DIM}D vector, got {len(vals)}D") from None
        return struct.pack(_PACK_FMT, *(float(x) for x in vals))


def deserialize_f32(blob: bytes) -> list[float]:
    """Unpack little-endian float32 bytes into a 512-element float list."""
    if len(blob) != VECTOR_DIM * 4:
        raise ValueError(f"Expected {VECTOR_DIM * 4} bytes, got {len(blob)}")
    return list(struct.unpack(_PACK_FMT, blob))


def _cosine_distance_blobs(query_blob: bytes, rows: list[tuple[int, bytes]], top_k: int) -> list[tuple[int, float]]:
    """Exact cosine distance (1 - dot) fallback over L2-normalized 512D BLOBs."""
    if not rows or top_k <= 0:
        return []
    try:
        import numpy as np
        q = np.frombuffer(query_blob, dtype="<f4")
        q_norm = float(np.linalg.norm(q))
        if q_norm > 0.0:
            q = q / q_norm
        ids = [r[0] for r in rows]
        mat = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), VECTOR_DIM)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms = np.where(norms > 0.0, norms, 1.0)
        sims = (mat / norms) @ q
        dists = np.clip(1.0 - sims, 0.0, 2.0)
        order = np.argsort(dists)[:top_k]
        return [(ids[int(i)], float(dists[int(i)])) for i in order]
    except ImportError:
        q = deserialize_f32(query_blob)
        q_norm = sum(x * x for x in q) ** 0.5 or 1.0
        scored: list[tuple[int, float]] = []
        for row_id, blob in rows:
            v = deserialize_f32(blob)
            v_norm = sum(x * x for x in v) ** 0.5 or 1.0
            dot = sum(a * b for a, b in zip(q, v, strict=True)) / (q_norm * v_norm)
            scored.append((row_id, max(0.0, min(2.0, 1.0 - dot))))
        scored.sort(key=lambda item: item[1])
        return scored[:top_k]


_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256          TEXT UNIQUE NOT NULL,
    store_path      TEXT NOT NULL,
    media_kind      TEXT NOT NULL DEFAULT 'image',
    mime_type       TEXT,
    file_size       INTEGER NOT NULL DEFAULT 0,
    width           INTEGER NOT NULL DEFAULT 0,
    height          INTEGER NOT NULL DEFAULT 0,
    pdq_hex         TEXT,
    pdq_quality     INTEGER NOT NULL DEFAULT 0,
    parent_id       INTEGER REFERENCES media(id) ON DELETE SET NULL,
    exif_datetime   TEXT,
    gps_lat         REAL,
    gps_lon         REAL,
    camera_model    TEXT,
    exif_json       TEXT,
    ai_status       TEXT NOT NULL DEFAULT 'PENDING_FACE',
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_media_ai_status ON media(ai_status);
CREATE INDEX IF NOT EXISTS idx_media_parent_id ON media(parent_id);
CREATE INDEX IF NOT EXISTS idx_media_gps
    ON media(gps_lat, gps_lon) WHERE gps_lat IS NOT NULL;

CREATE TABLE IF NOT EXISTS media_sightings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id        INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    case_name       TEXT NOT NULL DEFAULT '',
    source_url      TEXT NOT NULL DEFAULT '',
    source_handle   TEXT NOT NULL DEFAULT '',
    origin_path     TEXT NOT NULL DEFAULT '',
    source_video_id INTEGER REFERENCES media(id) ON DELETE SET NULL,
    timestamp_ms    INTEGER NOT NULL DEFAULT -1,
    seen_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (media_id, case_name, source_url, source_handle, origin_path, timestamp_ms)
);

CREATE INDEX IF NOT EXISTS idx_sightings_media  ON media_sightings(media_id);
CREATE INDEX IF NOT EXISTS idx_sightings_case   ON media_sightings(case_name);
CREATE INDEX IF NOT EXISTS idx_sightings_handle ON media_sightings(source_handle);

CREATE TABLE IF NOT EXISTS face_clusters (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    label                  TEXT NOT NULL DEFAULT '',
    member_count           INTEGER NOT NULL DEFAULT 1,
    representative_face_id INTEGER,
    centroid               BLOB NOT NULL,
    updated_at             TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS faces (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    media_id        INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    cluster_id      INTEGER REFERENCES face_clusters(id) ON DELETE SET NULL,
    crop_path       TEXT NOT NULL DEFAULT '',
    bbox_json       TEXT NOT NULL,
    landmarks_json  TEXT,
    det_score       REAL NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_faces_media_id   ON faces(media_id);
CREATE INDEX IF NOT EXISTS idx_faces_cluster_id ON faces(cluster_id);

-- Exact BLOB backing tables (also kept in sync for clustering centroids and fallback search)
CREATE TABLE IF NOT EXISTS face_embeddings (
    face_id   INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS clip_embeddings (
    media_id  INTEGER PRIMARY KEY REFERENCES media(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS checked_web_images (
    url_sha256   TEXT PRIMARY KEY,
    image_url    TEXT NOT NULL,
    page_url     TEXT NOT NULL DEFAULT '',
    media_id     INTEGER REFERENCES media(id) ON DELETE SET NULL,
    has_face     INTEGER NOT NULL DEFAULT 0,
    face_count   INTEGER NOT NULL DEFAULT 0,
    pdq_hex      TEXT,
    checked_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watchlist_targets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    label        TEXT NOT NULL,
    notes        TEXT NOT NULL DEFAULT '',
    centroid     BLOB NOT NULL,
    gallery_json TEXT NOT NULL DEFAULT '[]',
    pdq_json     TEXT NOT NULL DEFAULT '[]',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watchlist_hits (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id     INTEGER NOT NULL REFERENCES watchlist_targets(id) ON DELETE CASCADE,
    media_id      INTEGER REFERENCES media(id) ON DELETE SET NULL,
    media_sha256  TEXT NOT NULL,
    face_id       INTEGER REFERENCES faces(id) ON DELETE SET NULL,
    similarity    REAL NOT NULL,
    match_band    TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'UNREVIEWED',
    source_url    TEXT NOT NULL DEFAULT '',
    case_name     TEXT NOT NULL DEFAULT '',
    detected_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (target_id, media_sha256)
);

CREATE INDEX IF NOT EXISTS idx_watchlist_hits_target ON watchlist_hits(target_id);
CREATE INDEX IF NOT EXISTS idx_watchlist_hits_status ON watchlist_hits(review_status);

CREATE TABLE IF NOT EXISTS face_cluster_constraints (
    face_id_a       INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
    face_id_b       INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
    constraint_type TEXT NOT NULL DEFAULT 'CANNOT_LINK',
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (face_id_a, face_id_b)
);
"""

_VEC0_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS vec_faces USING vec0(
    face_id INTEGER PRIMARY KEY,
    embedding float[512] distance_metric=cosine
);

CREATE VIRTUAL TABLE IF NOT EXISTS vec_clip USING vec0(
    media_id INTEGER PRIMARY KEY,
    embedding float[512] distance_metric=cosine
);

CREATE TRIGGER IF NOT EXISTS trg_faces_vec_delete
AFTER DELETE ON faces
BEGIN
    DELETE FROM vec_faces WHERE face_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS trg_media_vec_delete
AFTER DELETE ON media
BEGIN
    DELETE FROM vec_clip WHERE media_id = OLD.id;
END;
"""


class VisionStore:
    """SQLite WAL + optional sqlite-vec DAO for ScannUs visual intelligence."""

    def __init__(self, db_path: str | None = None, *, config: VisionConfig | None = None) -> None:
        cfg = config or VisionConfig()
        self.db_path = db_path or cfg.db_path
        self.vec_enabled = False
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._initialize_db()

    def _try_load_vec(self, conn: sqlite3.Connection) -> bool:
        try:
            import sqlite_vec  # type: ignore
        except ImportError:
            return False
        if not hasattr(conn, "enable_load_extension"):
            return False
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            return True
        except Exception as exc:
            _log.debug("sqlite-vec extension could not be loaded: %s", exc)
            try:
                conn.enable_load_extension(False)
            except Exception:
                pass
            return False

    def _tighten_permissions(self) -> None:
        chmod_private_file(self.db_path)
        chmod_private_file(f"{self.db_path}-wal")
        chmod_private_file(f"{self.db_path}-shm")

    def _get_connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        self.vec_enabled = self._try_load_vec(conn)
        self._local.conn = conn
        with self._lock:
            self._conns.append(conn)
        return conn

    def close(self) -> None:
        """Close all open SQLite connections held by this store instance."""
        with self._lock:
            conns = list(self._conns)
            self._conns.clear()
        self._local.conn = None
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass
        self._tighten_permissions()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _initialize_db(self) -> None:
        ensure_private_dir(os.path.dirname(os.path.abspath(self.db_path)))
        with self._connect() as conn:
            conn.executescript(_BASE_SCHEMA)
            if self.vec_enabled:
                conn.executescript(_VEC0_SCHEMA)
        self._tighten_permissions()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = self._get_connection()
        with conn:
            yield conn

    # ------------------------------------------------------------------
    # Media & Sightings
    # ------------------------------------------------------------------

    def get_media_by_sha256(self, sha256_hex: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM media WHERE sha256 = ?", (sha256_hex.lower(),)
            ).fetchone()
            return dict(row) if row else None

    def get_media_by_id(self, media_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
            return dict(row) if row else None

    def insert_media(
        self,
        *,
        sha256: str,
        store_path: str,
        media_kind: str = "image",
        mime_type: str = "",
        file_size: int = 0,
        width: int = 0,
        height: int = 0,
        pdq_hex: str | None = None,
        pdq_quality: int = 0,
        parent_id: int | None = None,
        exif_datetime: str | None = None,
        gps_lat: float | None = None,
        gps_lon: float | None = None,
        camera_model: str | None = None,
        exif_json: str | None = None,
        ai_status: str = "PENDING_FACE",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO media (
                    sha256, store_path, media_kind, mime_type, file_size,
                    width, height, pdq_hex, pdq_quality, parent_id,
                    exif_datetime, gps_lat, gps_lon, camera_model, exif_json,
                    ai_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sha256.lower(), store_path, media_kind, mime_type, int(file_size),
                    int(width), int(height), pdq_hex, int(pdq_quality), parent_id,
                    exif_datetime, gps_lat, gps_lon, camera_model, exif_json,
                    ai_status,
                ),
            )
            return int(cur.lastrowid)

    def record_sighting(
        self,
        media_id: int,
        *,
        case_name: str = "",
        source_url: str = "",
        source_handle: str = "",
        origin_path: str = "",
        source_video_id: int | None = None,
        timestamp_ms: int | None = None,
    ) -> int:
        ts_val = -1 if timestamp_ms is None else int(timestamp_ms)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO media_sightings (
                    media_id, case_name, source_url, source_handle,
                    origin_path, source_video_id, timestamp_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    media_id,
                    (case_name or "").strip(),
                    (source_url or "").strip(),
                    (source_handle or "").strip().lstrip("@"),
                    (origin_path or "").strip(),
                    source_video_id,
                    ts_val,
                ),
            )
            if cur.lastrowid:
                return int(cur.lastrowid)
            row = conn.execute(
                """
                SELECT id FROM media_sightings
                WHERE media_id = ? AND case_name = ? AND source_url = ?
                  AND source_handle = ? AND origin_path = ? AND timestamp_ms = ?
                """,
                (
                    media_id,
                    (case_name or "").strip(),
                    (source_url or "").strip(),
                    (source_handle or "").strip().lstrip("@"),
                    (origin_path or "").strip(),
                    ts_val,
                ),
            ).fetchone()
            return int(row["id"]) if row else 0

    def get_sightings(self, media_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM media_sightings WHERE media_id = ? ORDER BY id ASC",
                (media_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                if d.get("timestamp_ms") == -1:
                    d["timestamp_ms"] = None
                out.append(d)
            return out

    def get_family_media_ids(self, canonical_id: int) -> list[int]:
        """Return ``canonical_id`` plus all ``LINKED_BY_PDQ`` child media IDs."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM media WHERE id = ? OR parent_id = ? ORDER BY id ASC",
                (canonical_id, canonical_id),
            ).fetchall()
            return [int(r["id"]) for r in rows]

    def get_family_sightings(self, media_id: int) -> list[dict[str, Any]]:
        """Return sightings attached to *media_id* and its PDQ parent/children."""
        item = self.get_media_by_id(media_id)
        if not item:
            return []
        root_id = int(item["parent_id"]) if item.get("parent_id") else int(item["id"])
        ids = self.get_family_media_ids(root_id)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM media_sightings WHERE media_id IN ({placeholders}) ORDER BY id ASC",
                ids,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if d.get("timestamp_ms") == -1:
                    d["timestamp_ms"] = None
                out.append(d)
            return out

    def load_pdq_candidates(self, min_quality: int = 50) -> list[tuple[int, str]]:
        """Hydrate canonical PDQ hashes for ``MIH256``."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, pdq_hex FROM media
                WHERE pdq_hex IS NOT NULL AND pdq_quality >= ? AND parent_id IS NULL
                ORDER BY id ASC
                """,
                (int(min_quality),),
            ).fetchall()
            return [(int(r["id"]), str(r["pdq_hex"])) for r in rows]

    def fetch_queue(self, ai_status: str, limit: int = 16) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM media WHERE ai_status = ? ORDER BY id ASC LIMIT ?",
                (ai_status, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_ai_status(self, media_id: int, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE media SET ai_status = ? WHERE id = ?",
                (status, int(media_id)),
            )

    def promote_highres_parent(self, old_parent_id: int, new_canonical_id: int) -> None:
        """
        Promote *new_canonical_id* to canonical parent over *old_parent_id* and
        re-point existing PDQ children so the highest-resolution photo anchors
        the perceptual group.
        """
        with self._connect() as conn:
            conn.execute(
                "UPDATE media SET parent_id = NULL WHERE id = ?",
                (int(new_canonical_id),),
            )
            conn.execute(
                "UPDATE media SET parent_id = ? WHERE id = ? OR parent_id = ?",
                (int(new_canonical_id), int(old_parent_id), int(old_parent_id)),
            )

    def delete_media(self, media_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM media WHERE id = ?", (int(media_id),))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Faces, Embeddings & Vector Search
    # ------------------------------------------------------------------

    def insert_face(
        self,
        media_id: int,
        *,
        crop_path: str,
        bbox: Sequence[float],
        det_score: float,
        embedding: Sequence[float] | bytes,
        landmarks: Sequence[Sequence[float]] | None = None,
        cluster_id: int | None = None,
    ) -> int:
        blob = serialize_f32(embedding)
        bbox_json = json.dumps([round(float(v), 2) for v in bbox])
        lm_json = (
            json.dumps([[round(float(x), 2), round(float(y), 2)] for x, y in landmarks])
            if landmarks is not None
            else None
        )
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO faces (media_id, cluster_id, crop_path, bbox_json, landmarks_json, det_score)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (int(media_id), cluster_id, crop_path, bbox_json, lm_json, float(det_score)),
            )
            face_id = int(cur.lastrowid)
            conn.execute(
                "INSERT OR REPLACE INTO face_embeddings (face_id, embedding) VALUES (?, ?)",
                (face_id, blob),
            )
            if self.vec_enabled:
                conn.execute(
                    "INSERT INTO vec_faces (face_id, embedding) VALUES (?, ?)",
                    (face_id, blob),
                )
            return face_id

    def get_face(self, face_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM faces WHERE id = ?", (int(face_id),)).fetchone()
            return dict(row) if row else None

    def get_faces_for_media(self, media_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM faces WHERE media_id = ? ORDER BY det_score DESC",
                (int(media_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_face_cluster(self, face_id: int, cluster_id: int | None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE faces SET cluster_id = ? WHERE id = ?",
                (cluster_id, int(face_id)),
            )

    def get_all_face_embeddings(self) -> list[tuple[int, int, float, int | None, bytes]]:
        """Return ``(face_id, media_id, det_score, cluster_id, embedding_bytes)``."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.id, f.media_id, f.det_score, f.cluster_id, e.embedding
                FROM faces f
                JOIN face_embeddings e ON e.face_id = f.id
                ORDER BY f.id ASC
                """
            ).fetchall()
            return [
                (int(r["id"]), int(r["media_id"]), float(r["det_score"]),
                 r["cluster_id"], bytes(r["embedding"]))
                for r in rows
            ]

    def get_cluster_face_embeddings(self, cluster_id: int) -> list[tuple[int, float, bytes]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.id, f.det_score, e.embedding
                FROM faces f
                JOIN face_embeddings e ON e.face_id = f.id
                WHERE f.cluster_id = ?
                ORDER BY f.det_score DESC
                """,
                (int(cluster_id),),
            ).fetchall()
            return [(int(r["id"]), float(r["det_score"]), bytes(r["embedding"])) for r in rows]

    def upsert_clip_embedding(self, media_id: int, embedding: Sequence[float] | bytes) -> None:
        blob = serialize_f32(embedding)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO clip_embeddings (media_id, embedding) VALUES (?, ?)",
                (int(media_id), blob),
            )
            if self.vec_enabled:
                conn.execute("DELETE FROM vec_clip WHERE media_id = ?", (int(media_id),))
                conn.execute(
                    "INSERT INTO vec_clip (media_id, embedding) VALUES (?, ?)",
                    (int(media_id), blob),
                )

    def has_clip_embedding(self, media_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM clip_embeddings WHERE media_id = ?", (int(media_id),)
            ).fetchone()
            return row is not None

    def search_faces_knn(
        self,
        query_embedding: Sequence[float] | bytes,
        *,
        top_k: int = 10,
        exclude_face_id: int | None = None,
        case_name: str = "",
        high_sim: float = 0.50,
        medium_sim: float = 0.38,
    ) -> list[dict[str, Any]]:
        """Cosine KNN search over indexed face embeddings with two-band labels."""
        blob = serialize_f32(query_embedding)
        fetch_k = max(int(top_k) * 3, 25)
        with self._connect() as conn:
            if self.vec_enabled:
                raw_hits = conn.execute(
                    "SELECT face_id, distance FROM vec_faces WHERE embedding MATCH ? AND k = ?",
                    (blob, fetch_k),
                ).fetchall()
                pairs = [(int(r["face_id"]), float(r["distance"])) for r in raw_hits]
            else:
                all_rows = conn.execute(
                    "SELECT face_id, embedding FROM face_embeddings"
                ).fetchall()
                pairs = _cosine_distance_blobs(
                    blob, [(int(r["face_id"]), bytes(r["embedding"])) for r in all_rows], fetch_k
                )

        results: list[dict[str, Any]] = []
        target_case = (case_name or "").strip()
        for face_id, dist in pairs:
            if exclude_face_id is not None and face_id == exclude_face_id:
                continue
            face = self.get_face(face_id)
            if not face:
                continue
            media = self.get_media_by_id(int(face["media_id"]))
            if not media:
                continue
            sightings = self.get_family_sightings(int(media["id"]))
            if target_case and not any(s.get("case_name") == target_case for s in sightings):
                continue
            sim = round(max(-1.0, min(1.0, 1.0 - float(dist))), 4)
            if sim >= high_sim:
                band, review = "high", False
            elif sim >= medium_sim:
                band, review = "medium", True
            else:
                band, review = "low", True
            results.append({
                "face_id":         face_id,
                "media_id":        int(media["id"]),
                "cluster_id":      face.get("cluster_id"),
                "crop_path":       face.get("crop_path", ""),
                "bbox":            json.loads(face["bbox_json"]) if face.get("bbox_json") else [],
                "det_score":       float(face["det_score"]),
                "distance":        round(float(dist), 4),
                "similarity":      sim,
                "confidence":      band,
                "review_required": review,
                "store_path":      media["store_path"],
                "sha256":          media["sha256"],
                "sightings":       sightings,
            })
            if len(results) >= top_k:
                break
        return results

    def search_clip_knn(
        self,
        query_embedding: Sequence[float] | bytes,
        *,
        top_k: int = 10,
        case_name: str = "",
    ) -> list[dict[str, Any]]:
        """Cosine KNN search over indexed CLIP visual embeddings."""
        blob = serialize_f32(query_embedding)
        fetch_k = max(int(top_k) * 3, 25)
        with self._connect() as conn:
            if self.vec_enabled:
                raw_hits = conn.execute(
                    "SELECT media_id, distance FROM vec_clip WHERE embedding MATCH ? AND k = ?",
                    (blob, fetch_k),
                ).fetchall()
                pairs = [(int(r["media_id"]), float(r["distance"])) for r in raw_hits]
            else:
                all_rows = conn.execute(
                    "SELECT media_id, embedding FROM clip_embeddings"
                ).fetchall()
                pairs = _cosine_distance_blobs(
                    blob, [(int(r["media_id"]), bytes(r["embedding"])) for r in all_rows], fetch_k
                )

        target_case = (case_name or "").strip()
        results: list[dict[str, Any]] = []
        for media_id, dist in pairs:
            media = self.get_media_by_id(media_id)
            if not media:
                continue
            sightings = self.get_family_sightings(media_id)
            if target_case and not any(s.get("case_name") == target_case for s in sightings):
                continue
            sim = round(max(-1.0, min(1.0, 1.0 - float(dist))), 4)
            results.append({
                "media_id":      media_id,
                "sha256":        media["sha256"],
                "store_path":    media["store_path"],
                "width":         media["width"],
                "height":        media["height"],
                "distance":      round(float(dist), 4),
                "similarity":    sim,
                "exif_datetime": media.get("exif_datetime"),
                "gps_lat":       media.get("gps_lat"),
                "gps_lon":       media.get("gps_lon"),
                "camera_model":  media.get("camera_model"),
                "sightings":     sightings,
            })
            if len(results) >= top_k:
                break
        return results

    # ------------------------------------------------------------------
    # Face Clusters
    # ------------------------------------------------------------------

    def create_cluster(
        self,
        representative_face_id: int,
        centroid: Sequence[float] | bytes,
        *,
        label: str = "",
        member_count: int = 1,
    ) -> int:
        blob = serialize_f32(centroid)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO face_clusters (label, member_count, representative_face_id, centroid)
                VALUES (?, ?, ?, ?)
                """,
                (label, int(member_count), int(representative_face_id), blob),
            )
            return int(cur.lastrowid)

    def get_cluster(self, cluster_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM face_clusters WHERE id = ?", (int(cluster_id),)
            ).fetchone()
            return dict(row) if row else None

    def update_cluster(
        self,
        cluster_id: int,
        *,
        centroid: Sequence[float] | bytes,
        member_count: int,
        representative_face_id: int,
    ) -> None:
        blob = serialize_f32(centroid)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE face_clusters
                SET centroid = ?, member_count = ?, representative_face_id = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (blob, int(member_count), int(representative_face_id), int(cluster_id)),
            )

    def merge_clusters(
        self,
        keep_id: int,
        drop_id: int,
        *,
        centroid: Sequence[float] | bytes,
        member_count: int,
        representative_face_id: int,
    ) -> None:
        if keep_id == drop_id:
            return
        blob = serialize_f32(centroid)
        with self._connect() as conn:
            conn.execute(
                "UPDATE faces SET cluster_id = ? WHERE cluster_id = ?",
                (int(keep_id), int(drop_id)),
            )
            conn.execute("DELETE FROM face_clusters WHERE id = ?", (int(drop_id),))
            conn.execute(
                """
                UPDATE face_clusters
                SET centroid = ?, member_count = ?, representative_face_id = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (blob, int(member_count), int(representative_face_id), int(keep_id)),
            )

    def reset_clusters(self) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE faces SET cluster_id = NULL")
            conn.execute("DELETE FROM face_clusters")

    def list_clusters(
        self, *, case_name: str = "", min_members: int = 1
    ) -> list[dict[str, Any]]:
        target_case = (case_name or "").strip()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, label, member_count, representative_face_id, updated_at "
                "FROM face_clusters WHERE member_count >= ? ORDER BY member_count DESC, id ASC",
                (int(min_members),),
            ).fetchall()
            clusters: list[dict[str, Any]] = []
            for r in rows:
                cid = int(r["id"])
                face_rows = conn.execute(
                    "SELECT id, media_id, crop_path, det_score FROM faces "
                    "WHERE cluster_id = ? ORDER BY det_score DESC",
                    (cid,),
                ).fetchall()
                faces = [dict(fr) for fr in face_rows]
                cases: set[str] = set()
                handles: set[str] = set()
                urls: list[str] = []
                for f in faces:
                    m_mid = int(f["media_id"])
                    s_rows = conn.execute(
                        """
                        SELECT s.case_name, s.source_url, s.source_handle, s.origin_path
                        FROM media_sightings s
                        JOIN media m ON m.id = s.media_id
                        WHERE m.id = ? OR m.parent_id = ?
                        """,
                        (m_mid, m_mid),
                    ).fetchall()
                    for sr in s_rows:
                        if sr["case_name"]:
                            cases.add(sr["case_name"])
                        if sr["source_handle"]:
                            handles.add(sr["source_handle"])
                        src_label = sr["source_url"] or (
                            os.path.basename(sr["origin_path"]) if sr["origin_path"] else ""
                        )
                        if src_label and src_label not in urls:
                            urls.append(src_label)
                if target_case and target_case not in cases:
                    continue
                rep = next(
                    (f for f in faces if f["id"] == r["representative_face_id"]),
                    faces[0] if faces else None,
                )
                clusters.append({
                    "cluster_id":             cid,
                    "label":                  r["label"] or f"Person #{cid}",
                    "member_count":           len(faces),
                    "representative_face_id": r["representative_face_id"],
                    "representative_crop":    rep["crop_path"] if rep else "",
                    "cases":                  sorted(cases),
                    "handles":                sorted(handles),
                    "sample_urls":            urls[:8],
                    "faces":                  faces,
                })
            return clusters

    def get_cluster_handles(self, cluster_id: int) -> list[str]:
        """Return distinct normalized ``source_handle`` values linked to *cluster_id*."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT s.source_handle
                FROM faces f
                JOIN media m ON m.id = f.media_id
                JOIN media_sightings s ON (s.media_id = m.id OR s.media_id = m.parent_id)
                WHERE f.cluster_id = ? AND s.source_handle != ''
                """,
                (int(cluster_id),),
            ).fetchall()
            return sorted({str(r["source_handle"]).strip().lstrip("@") for r in rows if r["source_handle"]})

    def get_cooccurring_faces_with_context(
        self,
        media_ids: Sequence[int],
        *,
        case_name: str = "",
    ) -> dict[str, Any]:
        """
        Fetch all faces (with embeddings & bboxes), media rows, and family
        sightings across *media_ids* for sociometric co-occurrence analysis.
        """
        ids = [int(m) for m in dict.fromkeys(media_ids)]
        if not ids:
            return {"faces": [], "media": {}, "sightings": {}}
        ph = ",".join("?" for _ in ids)
        target_case = (case_name or "").strip()
        with self._connect() as conn:
            m_rows = conn.execute(
                f"SELECT * FROM media WHERE id IN ({ph})", ids
            ).fetchall()
            media_map: dict[int, dict[str, Any]] = {}
            sightings_map: dict[int, list[dict[str, Any]]] = {}
            kept_ids: list[int] = []
            for mr in m_rows:
                mid = int(mr["id"])
                sights = self.get_family_sightings(mid)
                if target_case and not any(s.get("case_name") == target_case for s in sights):
                    continue
                media_map[mid] = dict(mr)
                sightings_map[mid] = sights
                kept_ids.append(mid)

            if not kept_ids:
                return {"faces": [], "media": {}, "sightings": {}}
            kph = ",".join("?" for _ in kept_ids)
            f_rows = conn.execute(
                f"""
                SELECT f.id AS face_id, f.media_id, f.cluster_id, f.crop_path,
                       f.bbox_json, f.det_score, e.embedding
                FROM faces f
                JOIN face_embeddings e ON e.face_id = f.id
                WHERE f.media_id IN ({kph})
                ORDER BY f.media_id ASC, f.det_score DESC
                """,
                kept_ids,
            ).fetchall()
            faces_out = [
                {
                    "face_id":        int(fr["face_id"]),
                    "media_id":       int(fr["media_id"]),
                    "cluster_id":     int(fr["cluster_id"]) if fr["cluster_id"] is not None else None,
                    "crop_path":      fr["crop_path"] or "",
                    "bbox":           json.loads(fr["bbox_json"]) if fr["bbox_json"] else [],
                    "det_score":      float(fr["det_score"]),
                    "embedding_blob": bytes(fr["embedding"]),
                }
                for fr in f_rows
            ]
            return {"faces": faces_out, "media": media_map, "sightings": sightings_map}

    def get_handle_cooccurrence_pairs(
        self,
        handles: Sequence[str],
    ) -> list[dict[str, Any]]:
        """
        Return distinct ``(handle_a, handle_b, shared_events, sample_source)``
        pairs where a cluster tied to any handle in *handles* shares an indexed
        multi-face photo with another cluster tied to a distinct handle.
        """
        cleaned = {h.strip().lstrip("@").lower() for h in handles if h and h.strip()}
        if not cleaned:
            return []
        with self._connect() as conn:
            # Map cluster_id -> handles from sightings
            rows = conn.execute(
                """
                SELECT DISTINCT f.cluster_id, s.source_handle
                FROM faces f
                JOIN media m ON m.id = f.media_id
                JOIN media_sightings s ON (s.media_id = m.id OR s.media_id = m.parent_id)
                WHERE f.cluster_id IS NOT NULL AND s.source_handle != ''
                """
            ).fetchall()
            cluster_handles: dict[int, set[str]] = {}
            for r in rows:
                h = str(r["source_handle"]).strip().lstrip("@")
                if h:
                    cluster_handles.setdefault(int(r["cluster_id"]), set()).add(h)

            seed_cids = {
                cid for cid, hs in cluster_handles.items()
                if any(h.lower() in cleaned for h in hs)
            }
            if not seed_cids:
                return []

            ph = ",".join("?" for _ in seed_cids)
            co_rows = conn.execute(
                f"""
                SELECT f1.cluster_id AS c1, f2.cluster_id AS c2,
                       f1.media_id, COALESCE(s.source_video_id, -f1.media_id) AS event_id,
                       COALESCE(NULLIF(s.source_url, ''), s.origin_path, 'vision.db') AS src
                FROM faces f1
                JOIN faces f2 ON f1.media_id = f2.media_id AND f1.cluster_id != f2.cluster_id
                LEFT JOIN media_sightings s ON s.media_id = f1.media_id
                WHERE f1.cluster_id IN ({ph}) AND f2.cluster_id IS NOT NULL
                """,
                list(seed_cids),
            ).fetchall()

            pair_events: dict[tuple[str, str], set[int]] = {}
            pair_labels: dict[tuple[str, str], tuple[str, str, str]] = {}
            for r in co_rows:
                hs1 = cluster_handles.get(int(r["c1"])) or set()
                hs2 = cluster_handles.get(int(r["c2"])) or set()
                for ha in hs1:
                    for hb in hs2:
                        if ha.lower() == hb.lower():
                            continue
                        key = tuple(sorted((ha.lower(), hb.lower())))
                        pair_events.setdefault(key, set()).add(int(r["event_id"]))
                        pair_labels.setdefault(key, (ha, hb, str(r["src"])))

            return [
                {
                    "handle_a":      pair_labels[k][0],
                    "handle_b":      pair_labels[k][1],
                    "shared_events": len(ev_set),
                    "sample_source": pair_labels[k][2],
                }
                for k, ev_set in pair_events.items()
            ]

    # ------------------------------------------------------------------
    # Checked Web Images Cache (14-day TTL for has_face=0 skipping)
    # ------------------------------------------------------------------

    @staticmethod
    def _url_sha256(url: str) -> str:
        import hashlib
        return hashlib.sha256((url or "").strip().encode("utf-8")).hexdigest()

    def get_checked_web_image(
        self,
        image_url: str,
        *,
        ttl_days: int = 14,
    ) -> dict[str, Any] | None:
        """
        Look up *image_url* in ``checked_web_images``, attaching ``within_ttl``
        based on ``ttl_days`` (default 14 days).
        """
        key = self._url_sha256(image_url)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT *,
                       CASE
                         WHEN julianday('now') - julianday(checked_at) <= ? THEN 1
                         ELSE 0
                       END AS within_ttl
                FROM checked_web_images
                WHERE url_sha256 = ?
                """,
                (float(ttl_days), key),
            ).fetchone()
            if not row:
                return None
            out = dict(row)
            out["within_ttl"] = bool(out.get("within_ttl"))
            out["has_face"] = bool(out.get("has_face"))
            return out

    def upsert_checked_web_image(
        self,
        image_url: str,
        *,
        page_url: str = "",
        media_id: int | None = None,
        has_face: bool = False,
        face_count: int = 0,
        pdq_hex: str | None = None,
        checked_at: str | None = None,
    ) -> None:
        key = self._url_sha256(image_url)
        with self._connect() as conn:
            if checked_at:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO checked_web_images
                        (url_sha256, image_url, page_url, media_id, has_face, face_count, pdq_hex, checked_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key, image_url, page_url, media_id,
                        1 if has_face else 0, int(face_count), pdq_hex, checked_at,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO checked_web_images
                        (url_sha256, image_url, page_url, media_id, has_face, face_count, pdq_hex, checked_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (
                        key, image_url, page_url, media_id,
                        1 if has_face else 0, int(face_count), pdq_hex,
                    ),
                )

    def get_media_face_embeddings(self, media_id: int) -> list[dict[str, Any]]:
        """Return persisted faces + raw 512D embedding blobs for *media_id*."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.id AS face_id, f.media_id, f.cluster_id, f.crop_path,
                       f.det_score, e.embedding
                FROM faces f
                JOIN face_embeddings e ON e.face_id = f.id
                WHERE f.media_id = ?
                ORDER BY f.det_score DESC
                """,
                (int(media_id),),
            ).fetchall()
            return [
                {
                    "face_id":        int(r["face_id"]),
                    "media_id":       int(r["media_id"]),
                    "cluster_id":     int(r["cluster_id"]) if r["cluster_id"] is not None else None,
                    "crop_path":      r["crop_path"] or "",
                    "det_score":      float(r["det_score"]),
                    "embedding_blob": bytes(r["embedding"]),
                }
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Cluster Curation & CANNOT_LINK Constraints
    # ------------------------------------------------------------------

    def set_cluster_label(self, cluster_id: int, label: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE face_clusters SET label = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                ((label or "").strip(), int(cluster_id)),
            )
            return cur.rowcount > 0

    def delete_cluster(self, cluster_id: int) -> bool:
        with self._connect() as conn:
            conn.execute("UPDATE faces SET cluster_id = NULL WHERE cluster_id = ?", (int(cluster_id),))
            cur = conn.execute("DELETE FROM face_clusters WHERE id = ?", (int(cluster_id),))
            return cur.rowcount > 0

    def add_cannot_link(self, face_id_a: int, face_id_b: int) -> None:
        a, b = int(face_id_a), int(face_id_b)
        if a == b:
            return
        lo, hi = (a, b) if a < b else (b, a)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO face_cluster_constraints
                    (face_id_a, face_id_b, constraint_type)
                VALUES (?, ?, 'CANNOT_LINK')
                """,
                (lo, hi),
            )

    def get_cannot_link_pairs(self) -> set[tuple[int, int]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT face_id_a, face_id_b FROM face_cluster_constraints "
                "WHERE constraint_type = 'CANNOT_LINK'"
            ).fetchall()
            return {(int(r["face_id_a"]), int(r["face_id_b"])) for r in rows}

    # ------------------------------------------------------------------
    # Persistent Biometric Watchlist (immune to reset_clusters)
    # ------------------------------------------------------------------

    def create_watchlist_target(
        self,
        label: str,
        centroid: Sequence[float] | bytes,
        *,
        gallery_embeddings: Sequence[Sequence[float]] = (),
        pdq_hexes: Sequence[str] = (),
        notes: str = "",
    ) -> int:
        blob = serialize_f32(centroid)
        gal_json = json.dumps([[round(float(x), 6) for x in v] for v in gallery_embeddings])
        pdq_json = json.dumps([str(h) for h in pdq_hexes if h])
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO watchlist_targets (label, notes, centroid, gallery_json, pdq_json, active)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                ((label or "Target").strip(), (notes or "").strip(), blob, gal_json, pdq_json),
            )
            return int(cur.lastrowid)

    def list_watchlist_targets(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM watchlist_targets"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["centroid"] = bytes(r["centroid"])
                d["gallery_embeddings"] = json.loads(r["gallery_json"] or "[]")
                d["pdq_hexes"] = json.loads(r["pdq_json"] or "[]")
                d["active"] = bool(r["active"])
                out.append(d)
            return out

    def get_watchlist_target(self, target_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM watchlist_targets WHERE id = ?", (int(target_id),)
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["centroid"] = bytes(row["centroid"])
            d["gallery_embeddings"] = json.loads(row["gallery_json"] or "[]")
            d["pdq_hexes"] = json.loads(row["pdq_json"] or "[]")
            d["active"] = bool(row["active"])
            return d

    def remove_watchlist_target(self, target_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM watchlist_targets WHERE id = ?", (int(target_id),)
            )
            return cur.rowcount > 0

    def record_watchlist_hit(
        self,
        target_id: int,
        media_sha256: str,
        *,
        media_id: int | None = None,
        face_id: int | None = None,
        similarity: float,
        match_band: str,
        source_url: str = "",
        case_name: str = "",
    ) -> dict[str, Any]:
        """
        Insert or update a ``watchlist_hits`` entry. If the pair
        ``(target_id, media_sha256)`` was previously marked ``DISMISSED``,
        suppress the alert and return ``{"suppressed": True}``.
        """
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, review_status, similarity FROM watchlist_hits "
                "WHERE target_id = ? AND media_sha256 = ?",
                (int(target_id), media_sha256),
            ).fetchone()
            if existing is not None:
                if existing["review_status"] == "DISMISSED":
                    return {"id": int(existing["id"]), "suppressed": True, "review_status": "DISMISSED"}
                if float(similarity) > float(existing["similarity"]):
                    conn.execute(
                        "UPDATE watchlist_hits SET similarity = ?, match_band = ?, detected_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (round(float(similarity), 4), match_band, int(existing["id"])),
                    )
                return {
                    "id": int(existing["id"]),
                    "suppressed": False,
                    "is_new": False,
                    "review_status": existing["review_status"],
                }

            cur = conn.execute(
                """
                INSERT INTO watchlist_hits
                    (target_id, media_id, media_sha256, face_id, similarity,
                     match_band, review_status, source_url, case_name)
                VALUES (?, ?, ?, ?, ?, ?, 'UNREVIEWED', ?, ?)
                """,
                (
                    int(target_id), media_id, media_sha256, face_id,
                    round(float(similarity), 4), match_band, source_url, case_name,
                ),
            )
            return {"id": int(cur.lastrowid), "suppressed": False, "is_new": True, "review_status": "UNREVIEWED"}

    def list_watchlist_hits(
        self,
        *,
        status: str = "",
        target_id: int | None = None,
        include_dismissed: bool = False,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("h.review_status = ?")
            params.append(status.upper())
        elif not include_dismissed:
            clauses.append("h.review_status != 'DISMISSED'")
        if target_id is not None:
            clauses.append("h.target_id = ?")
            params.append(int(target_id))
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT h.*, t.label AS target_label
                FROM watchlist_hits h
                JOIN watchlist_targets t ON t.id = h.target_id
                {where}
                ORDER BY h.detected_at DESC, h.id DESC
                """,
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def review_watchlist_hit(self, hit_id: int, status: str) -> bool:
        norm = (status or "").strip().upper()
        if norm in ("CONFIRM", "CONFIRMED"):
            norm = "CONFIRMED"
        elif norm in ("DISMISS", "DISMISSED", "IGNORE"):
            norm = "DISMISSED"
        elif norm == "UNREVIEWED":
            norm = "UNREVIEWED"
        else:
            raise ValueError(f"Unsupported review status: {status}")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE watchlist_hits SET review_status = ? WHERE id = ?",
                (norm, int(hit_id)),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Cross-Case Queries & Forensic Digests
    # ------------------------------------------------------------------

    def find_cross_case_visual_matches(
        self,
        *,
        sha256s: Iterable[str] = (),
        pdq_hexes: Iterable[str] = (),
        face_embeddings: Iterable[Sequence[float] | bytes] = (),
        exclude_case: str = "",
        pdq_threshold: int = 28,
        face_high_sim: float = 0.50,
        face_medium_sim: float = 0.38,
    ) -> list[dict[str, Any]]:
        """
        Check ``vision.db`` for exact SHA-256, perceptual PDQ, or facial
        embedding overlaps appearing in other saved cases.
        """
        excluded = (exclude_case or "").strip()
        matches: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()

        def _record(case_name: str, kind: str, value: str, detail: str = "") -> None:
            if not case_name or (excluded and case_name == excluded):
                return
            key = (case_name, kind, value.lower())
            if key not in seen:
                seen.add(key)
                matches.append({
                    "case_name": case_name,
                    "kind":      kind,
                    "value":     value,
                    "detail":    detail,
                })

        # 1. Exact SHA-256 sightings
        for sha in sha256s or ():
            if not sha:
                continue
            item = self.get_media_by_sha256(sha)
            if not item:
                continue
            for s in self.get_family_sightings(int(item["id"])):
                _record(s.get("case_name", ""), "vision_exact", sha[:16],
                        s.get("source_url") or s.get("origin_path") or "")

        # 2. Perceptual PDQ distance <= pdq_threshold (MIH256 sub-linear lookup)
        valid_pdqs = [h.strip().lower() for h in (pdq_hexes or ()) if h and len(h.strip()) == 64]
        if valid_pdqs:
            from analysis.vision.mih import MIH256

            stored_pdqs = self.load_pdq_candidates(min_quality=50)
            mih = MIH256()
            mih.bulk_load(stored_pdqs)
            hex_by_mid = {mid: s_pdq for mid, s_pdq in stored_pdqs}
            for q_pdq in valid_pdqs:
                for mid, dist in mih.query(q_pdq, max_distance=pdq_threshold):
                    s_pdq = hex_by_mid.get(mid, "")
                    for s in self.get_family_sightings(mid):
                        _record(
                            s.get("case_name", ""), "vision_pdq", s_pdq[:16],
                            f"PDQ distance {dist}/256",
                        )

        # 3. Facial embedding matches
        for emb in face_embeddings or ():
            hits = self.search_faces_knn(
                emb, top_k=10, high_sim=face_high_sim, medium_sim=face_medium_sim
            )
            for hit in hits:
                if hit["similarity"] < face_medium_sim:
                    continue
                kind = "vision_face_high" if hit["confidence"] == "high" else "vision_face_medium"
                label = (
                    f"cluster #{hit['cluster_id']}"
                    if hit.get("cluster_id")
                    else f"face #{hit['face_id']}"
                )
                for s in hit.get("sightings") or []:
                    _record(
                        s.get("case_name", ""),
                        kind,
                        label,
                        f"similarity {hit['similarity']:.0%}"
                        + (" [review required]" if hit["review_required"] else ""),
                    )

        return matches

    def list_gps_media(self, case_name: str = "") -> list[dict[str, Any]]:
        target_case = (case_name or "").strip()
        with self._connect() as conn:
            if target_case:
                rows = conn.execute(
                    """
                    SELECT DISTINCT m.* FROM media m
                    JOIN media_sightings s ON s.media_id = m.id
                    WHERE m.gps_lat IS NOT NULL AND m.gps_lon IS NOT NULL
                      AND s.case_name = ?
                    ORDER BY m.id ASC
                    """,
                    (target_case,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM media WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL "
                    "ORDER BY id ASC"
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["sightings"] = self.get_sightings(int(r["id"]))
                out.append(d)
            return out

    def stats(self, case_name: str = "") -> dict[str, Any]:
        target_case = (case_name or "").strip()
        with self._connect() as conn:
            if target_case:
                media_rows = conn.execute(
                    """
                    SELECT DISTINCT m.id, m.ai_status, m.gps_lat
                    FROM media m
                    JOIN media_sightings s ON s.media_id = m.id
                    WHERE s.case_name = ?
                    """,
                    (target_case,),
                ).fetchall()
                media_ids = [int(r["id"]) for r in media_rows]
                status_counts: dict[str, int] = {}
                gps_count = 0
                for r in media_rows:
                    status_counts[r["ai_status"]] = status_counts.get(r["ai_status"], 0) + 1
                    if r["gps_lat"] is not None:
                        gps_count += 1
                sightings_count = int(conn.execute(
                    "SELECT COUNT(*) FROM media_sightings WHERE case_name = ?",
                    (target_case,),
                ).fetchone()[0])
                if media_ids:
                    ph = ",".join("?" for _ in media_ids)
                    faces_count = int(conn.execute(
                        f"SELECT COUNT(*) FROM faces WHERE media_id IN ({ph})", media_ids
                    ).fetchone()[0])
                else:
                    faces_count = 0
                clusters = self.list_clusters(case_name=target_case, min_members=1)
                recurring = [c for c in clusters if c["member_count"] >= 2]
                return {
                    "case_name":          target_case,
                    "media_total":        len(media_ids),
                    "sightings_total":    sightings_count,
                    "faces_total":        faces_count,
                    "clusters_total":     len(clusters),
                    "recurring_clusters": len(recurring),
                    "gps_tagged_media":   gps_count,
                    "status_counts":      status_counts,
                    "vec_enabled":        self.vec_enabled,
                }

            media_total = int(conn.execute("SELECT COUNT(*) FROM media").fetchone()[0])
            sightings_total = int(conn.execute("SELECT COUNT(*) FROM media_sightings").fetchone()[0])
            faces_total = int(conn.execute("SELECT COUNT(*) FROM faces").fetchone()[0])
            clusters_total = int(conn.execute("SELECT COUNT(*) FROM face_clusters").fetchone()[0])
            recurring_total = int(conn.execute(
                "SELECT COUNT(*) FROM face_clusters WHERE member_count >= 2"
            ).fetchone()[0])
            gps_count = int(conn.execute(
                "SELECT COUNT(*) FROM media WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL"
            ).fetchone()[0])
            status_rows = conn.execute(
                "SELECT ai_status, COUNT(*) AS cnt FROM media GROUP BY ai_status"
            ).fetchall()
            return {
                "case_name":          "",
                "media_total":        media_total,
                "sightings_total":    sightings_total,
                "faces_total":        faces_total,
                "clusters_total":     clusters_total,
                "recurring_clusters": recurring_total,
                "gps_tagged_media":   gps_count,
                "status_counts":      {r["ai_status"]: int(r["cnt"]) for r in status_rows},
                "vec_enabled":        self.vec_enabled,
            }

    # ------------------------------------------------------------------
    # Perceptual Listing, Orphan Pruning & Portable DB Merging
    # ------------------------------------------------------------------

    def list_pdq_media(
        self,
        *,
        min_quality: int = 50,
        case_name: str = "",
    ) -> list[dict[str, Any]]:
        """Return media rows with valid 64-char PDQ hashes above *min_quality*."""
        target_case = (case_name or "").strip()
        with self._connect() as conn:
            if target_case:
                rows = conn.execute(
                    """
                    SELECT DISTINCT m.*
                    FROM media m
                    JOIN media_sightings s ON s.media_id = m.id
                    WHERE m.pdq_hex IS NOT NULL AND length(m.pdq_hex) = 64
                      AND m.pdq_quality >= ? AND s.case_name = ?
                    ORDER BY m.id ASC
                    """,
                    (int(min_quality), target_case),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM media
                    WHERE pdq_hex IS NOT NULL AND length(pdq_hex) = 64
                      AND pdq_quality >= ?
                    ORDER BY id ASC
                    """,
                    (int(min_quality),),
                ).fetchall()
            return [dict(r) for r in rows]

    def prune_missing_media(self) -> dict[str, int]:
        """
        Remove orphaned ``media`` rows whose ``store_path`` no longer exists on
        disk (cascading ``faces`` / ``vec_faces`` / ``vec_clip``), prune empty
        ``face_clusters``, and update ``member_count`` while preserving
        ``watchlist_targets`` intact.
        """
        media_removed = 0
        clusters_removed = 0
        clusters_updated = 0
        with self._connect() as conn:
            rows = conn.execute("SELECT id, store_path FROM media").fetchall()
            missing_ids = [
                int(r["id"])
                for r in rows
                if not r["store_path"] or not os.path.isfile(r["store_path"])
            ]
            for mid in missing_ids:
                conn.execute("DELETE FROM media WHERE id = ?", (mid,))
                media_removed += 1

            # Recalculate face_clusters member_count & drop now-empty clusters
            c_rows = conn.execute("SELECT id, member_count FROM face_clusters").fetchall()
            for cr in c_rows:
                cid = int(cr["id"])
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt, MAX(id) AS any_fid FROM faces WHERE cluster_id = ?",
                    (cid,),
                ).fetchone()
                cnt = int(cnt_row["cnt"])
                if cnt == 0:
                    conn.execute("DELETE FROM face_clusters WHERE id = ?", (cid,))
                    clusters_removed += 1
                elif cnt != int(cr["member_count"]):
                    best_f = conn.execute(
                        "SELECT id FROM faces WHERE cluster_id = ? ORDER BY det_score DESC, id ASC LIMIT 1",
                        (cid,),
                    ).fetchone()
                    conn.execute(
                        "UPDATE face_clusters SET member_count = ?, representative_face_id = ?, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (cnt, int(best_f["id"]) if best_f else None, cid),
                    )
                    clusters_updated += 1

        return {
            "media_removed":    media_removed,
            "clusters_removed": clusters_removed,
            "clusters_updated": clusters_updated,
        }

    @staticmethod
    def _materialize_blob(src_path: str, dest_dir: str, sha256_hex: str, ext: str = "") -> tuple[str, str]:
        """
        Place *src_path* into ``<dest_dir>/<sha[:2]>/<sha><ext>`` using an
        instant same-filesystem ``os.link`` hardlink when possible, falling
        back to an atomic ``0o600`` file copy across devices.

        Returns ``(dest_path, method)`` where method is ``"existing"``,
        ``"hardlink"``, or ``"copy"``.
        """
        import shutil

        digest = sha256_hex.lower()
        safe_ext = ext if (ext and ext.startswith(".")) else (os.path.splitext(src_path)[1].lower() or ".bin")
        bucket = ensure_private_dir(os.path.join(dest_dir, digest[:2]))
        dest = os.path.join(bucket, f"{digest}{safe_ext}")
        if os.path.isfile(dest):
            return dest, "existing"
        if not os.path.isfile(src_path):
            return src_path, "missing"
        try:
            os.link(src_path, dest)
            chmod_private_file(dest)
            return dest, "hardlink"
        except OSError:
            tmp = f"{dest}.{os.getpid()}.tmp"
            try:
                shutil.copyfile(src_path, tmp)
                chmod_private_file(tmp)
                os.replace(tmp, dest)
                chmod_private_file(dest)
                return dest, "copy"
            except BaseException:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                raise

    def merge_external_db(
        self,
        src_db_path: str,
        *,
        config: VisionConfig | None = None,
    ) -> dict[str, int]:
        """
        Read-only transactional merge of an external ``vision.db`` into this
        store: deduplicates media by ``sha256``, materializes missing files via
        hardlink (same filesystem) or atomic ``0o600`` copy, merges
        ``media_sightings``, ``faces``/embeddings, ``clip_embeddings``, and
        ``watchlist_targets`` without re-running ONNX inference.
        """
        if not src_db_path or not os.path.isfile(src_db_path):
            raise FileNotFoundError(f"External vision.db not found: {src_db_path}")
        if os.path.abspath(src_db_path) == os.path.abspath(self.db_path):
            raise ValueError("Cannot merge vision.db into itself.")

        cfg = config or VisionConfig()
        cfg.ensure_dirs()

        from urllib.parse import quote as _url_quote
        from analysis.vision.clustering import assign_face_to_cluster, bytes_to_vec

        uri = f"file:{_url_quote(os.path.abspath(src_db_path))}?mode=ro"
        src_conn = sqlite3.connect(uri, uri=True)
        src_conn.row_factory = sqlite3.Row

        summary = {
            "media_imported":    0,
            "media_deduplicated": 0,
            "hardlinks_used":    0,
            "copies_used":       0,
            "sightings_merged":  0,
            "faces_imported":    0,
            "clip_imported":     0,
            "watchlist_merged":  0,
        }
        try:
            src_tables = {
                r[0] for r in src_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "media" not in src_tables:
                raise ValueError(f"Not a valid ScannUs vision.db (missing 'media' table): {src_db_path}")

            old_to_new_mid: dict[int, int] = {}
            for m in src_conn.execute("SELECT * FROM media ORDER BY id ASC").fetchall():
                old_mid = int(m["id"])
                sha = str(m["sha256"]).lower()
                existing = self.get_media_by_sha256(sha)
                if existing is not None:
                    old_to_new_mid[old_mid] = int(existing["id"])
                    summary["media_deduplicated"] += 1
                    continue

                dest_path, method = self._materialize_blob(
                    str(m["store_path"] or ""), cfg.store_dir, sha
                )
                if method == "hardlink":
                    summary["hardlinks_used"] += 1
                elif method == "copy":
                    summary["copies_used"] += 1

                new_mid = self.insert_media(
                    sha256=sha,
                    store_path=dest_path,
                    media_kind=str(m["media_kind"] or "image"),
                    mime_type=m["mime_type"],
                    file_size=int(m["file_size"] or 0),
                    width=int(m["width"] or 0),
                    height=int(m["height"] or 0),
                    pdq_hex=m["pdq_hex"],
                    pdq_quality=int(m["pdq_quality"] or 0),
                    exif_datetime=m["exif_datetime"],
                    gps_lat=m["gps_lat"],
                    gps_lon=m["gps_lon"],
                    camera_model=m["camera_model"],
                    exif_json=m["exif_json"],
                    ai_status=str(m["ai_status"] or "DONE"),
                )
                old_to_new_mid[old_mid] = new_mid
                summary["media_imported"] += 1

            # Merge media_sightings
            if "media_sightings" in src_tables:
                for s in src_conn.execute("SELECT * FROM media_sightings").fetchall():
                    new_mid = old_to_new_mid.get(int(s["media_id"]))
                    if new_mid is None:
                        continue
                    src_vid = old_to_new_mid.get(int(s["source_video_id"])) if s["source_video_id"] is not None else None
                    self.record_sighting(
                        new_mid,
                        case_name=str(s["case_name"] or ""),
                        source_url=str(s["source_url"] or ""),
                        source_handle=str(s["source_handle"] or ""),
                        origin_path=str(s["origin_path"] or ""),
                        source_video_id=src_vid,
                        timestamp_ms=int(s["timestamp_ms"] if s["timestamp_ms"] is not None else -1),
                    )
                    summary["sightings_merged"] += 1

            # Merge faces & embeddings ONLY for newly imported media (avoid duplicating faces on deduped media)
            if "faces" in src_tables and "face_embeddings" in src_tables:
                for f in src_conn.execute(
                    """
                    SELECT f.*, e.embedding
                    FROM faces f
                    JOIN face_embeddings e ON e.face_id = f.id
                    ORDER BY f.id ASC
                    """
                ).fetchall():
                    new_mid = old_to_new_mid.get(int(f["media_id"]))
                    if new_mid is None:
                        continue
                    if self.get_media_face_embeddings(new_mid):
                        continue
                    crop_src = str(f["crop_path"] or "")
                    crop_dest = crop_src
                    if crop_src and os.path.isfile(crop_src):
                        crop_dest, _ = self._materialize_blob(
                            crop_src, cfg.crops_dir, self._url_sha256(crop_src), ext=".jpg"
                        )
                    bbox = json.loads(f["bbox_json"]) if f["bbox_json"] else [0, 0, 0, 0]
                    lm = json.loads(f["landmarks_json"]) if f["landmarks_json"] else None
                    emb_blob = bytes(f["embedding"])
                    new_fid = self.insert_face(
                        new_mid,
                        crop_path=crop_dest,
                        bbox=bbox,
                        landmarks=lm,
                        det_score=float(f["det_score"] or 0.0),
                        embedding=emb_blob,
                    )
                    assign_face_to_cluster(
                        self,
                        new_fid,
                        bytes_to_vec(emb_blob),
                        float(f["det_score"] or 0.0),
                        high_sim=cfg.face_high_sim,
                        medium_sim=cfg.face_medium_sim,
                        centroid_sim=cfg.cluster_centroid_sim,
                    )
                    summary["faces_imported"] += 1

            # Merge CLIP embeddings
            if "clip_embeddings" in src_tables:
                for c in src_conn.execute("SELECT media_id, embedding FROM clip_embeddings").fetchall():
                    new_mid = old_to_new_mid.get(int(c["media_id"]))
                    if new_mid is not None and not self.has_clip_embedding(new_mid):
                        self.upsert_clip_embedding(new_mid, bytes(c["embedding"]))
                        summary["clip_imported"] += 1

            # Merge Watchlist targets (dedup by label + centroid blob)
            if "watchlist_targets" in src_tables:
                existing_wl = {(t["label"], t["centroid"]) for t in self.list_watchlist_targets(active_only=False)}
                for wt in src_conn.execute("SELECT * FROM watchlist_targets").fetchall():
                    key = (str(wt["label"]), bytes(wt["centroid"]))
                    if key in existing_wl:
                        continue
                    self.create_watchlist_target(
                        str(wt["label"]),
                        bytes(wt["centroid"]),
                        gallery_embeddings=json.loads(wt["gallery_json"] or "[]"),
                        pdq_hexes=json.loads(wt["pdq_json"] or "[]"),
                        notes=str(wt["notes"] or ""),
                    )
                    existing_wl.add(key)
                    summary["watchlist_merged"] += 1
        finally:
            src_conn.close()

        return summary
