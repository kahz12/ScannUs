"""
analysis/vision/clustering.py — Pure-NumPy two-band biometric calibration and
centroid-guarded Union-Find face clustering (anti-transitive-chaining).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

from analysis.vision.store import VECTOR_DIM, VisionStore, serialize_f32


def l2_normalize(vec: Sequence[float] | np.ndarray) -> np.ndarray:
    """Return a 512D L2-normalized ``float32`` vector (zero-safe)."""
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.size != VECTOR_DIM:
        raise ValueError(f"Expected {VECTOR_DIM}D vector, got {arr.size}D")
    norm = float(np.linalg.norm(arr))
    if norm > 0.0:
        arr = arr / norm
    return arr.astype(np.float32, copy=False)


def bytes_to_vec(blob: bytes) -> np.ndarray:
    """Decode little-endian float32 BLOB into a 512D float32 vector."""
    arr = np.frombuffer(blob, dtype="<f4")
    if arr.size != VECTOR_DIM:
        raise ValueError(f"Expected {VECTOR_DIM}D blob, got {arr.size}D")
    return arr.astype(np.float32, copy=True)


def cosine_similarity(a: Sequence[float] | np.ndarray, b: Sequence[float] | np.ndarray) -> float:
    """Cosine similarity in ``[-1, 1]`` between two 512D vectors."""
    va = l2_normalize(a)
    vb = l2_normalize(b)
    return float(np.clip(np.dot(va, vb), -1.0, 1.0))


def classify_face_similarity(
    similarity: float,
    *,
    high_sim: float = 0.50,
    medium_sim: float = 0.38,
) -> tuple[str, bool]:
    """
    Map an ArcFace cosine similarity score to ``(confidence_band, review_required)``:
      - ``>= high_sim`` (default 0.50): ``("high", False)``
      - ``>= medium_sim`` (default 0.38): ``("medium", True)``
      - otherwise: ``("low", True)``
    """
    if similarity >= high_sim:
        return "high", False
    if similarity >= medium_sim:
        return "medium", True
    return "low", True


def compute_centroid(vectors: Sequence[np.ndarray]) -> np.ndarray:
    """Compute the L2-normalized centroid of one or more 512D embeddings."""
    if not vectors:
        raise ValueError("Cannot compute centroid of empty vector sequence")
    mat = np.vstack([l2_normalize(v) for v in vectors])
    mean_vec = mat.mean(axis=0, dtype=np.float64).astype(np.float32)
    return l2_normalize(mean_vec)


def assign_face_to_cluster(
    store: VisionStore,
    face_id: int,
    embedding: Sequence[float] | np.ndarray,
    det_score: float,
    *,
    high_sim: float = 0.50,
    medium_sim: float = 0.38,
    centroid_sim: float = 0.45,
) -> int:
    """
    Assign *face_id* to an existing ``face_clusters`` entry or create a new
    singleton cluster using a two-stage anti-chaining guard:
      1. Pairwise match against at least one indexed member ``>= high_sim`` (0.50).
      2. Similarity against the candidate cluster's L2-normalized centroid
         ``>= centroid_sim`` (0.45) to prevent transitive chaining drift.
    """
    vec = l2_normalize(embedding)
    neighbors = store.search_faces_knn(
        vec,
        top_k=20,
        exclude_face_id=face_id,
        high_sim=high_sim,
        medium_sim=medium_sim,
    )

    cannot_link = store.get_cannot_link_pairs() if hasattr(store, "get_cannot_link_pairs") else set()

    def _pair_blocked(fa: int, fb: int) -> bool:
        if not cannot_link:
            return False
        return (min(fa, fb), max(fa, fb)) in cannot_link

    def _cluster_blocked(cid_a: int, member_ids: Sequence[int]) -> bool:
        if not cannot_link:
            return False
        c_members = [fid for fid, _, _ in store.get_cluster_face_embeddings(cid_a)]
        return any(_pair_blocked(m1, m2) for m1 in c_members for m2 in member_ids)

    candidate_clusters: dict[int, float] = {}
    for hit in neighbors:
        if hit["similarity"] < high_sim:
            continue
        cid = hit.get("cluster_id")
        if cid is None:
            continue
        if _cluster_blocked(int(cid), [face_id]):
            continue
        cluster = store.get_cluster(int(cid))
        if not cluster:
            continue
        c_vec = bytes_to_vec(bytes(cluster["centroid"]))
        c_sim = cosine_similarity(vec, c_vec)
        if c_sim >= centroid_sim:
            prev = candidate_clusters.get(int(cid), -1.0)
            if c_sim > prev:
                candidate_clusters[int(cid)] = c_sim

    if not candidate_clusters:
        new_cid = store.create_cluster(
            representative_face_id=face_id,
            centroid=serialize_f32(vec),
            member_count=1,
        )
        store.update_face_cluster(face_id, new_cid)
        return new_cid

    # Pick the cluster with the highest centroid similarity.
    ranked = sorted(candidate_clusters.items(), key=lambda item: (-item[1], item[0]))
    best_cid = ranked[0][0]
    store.update_face_cluster(face_id, best_cid)

    # Recompute exact centroid & best representative for best_cid.
    members = store.get_cluster_face_embeddings(best_cid)
    vecs = [bytes_to_vec(blob) for _, _, blob in members]
    new_centroid = compute_centroid(vecs)
    best_rep = max(members, key=lambda m: (m[1], -m[0]))[0]
    store.update_cluster(
        best_cid,
        centroid=serialize_f32(new_centroid),
        member_count=len(members),
        representative_face_id=best_rep,
    )

    # Safely merge any other candidate cluster ONLY if its centroid also agrees
    # and no CANNOT_LINK constraint forbids merging the two components.
    for other_cid, _ in ranked[1:]:
        other = store.get_cluster(other_cid)
        if not other:
            continue
        if _cluster_blocked(other_cid, [m[0] for m in members]):
            continue
        other_centroid = bytes_to_vec(bytes(other["centroid"]))
        if cosine_similarity(new_centroid, other_centroid) >= centroid_sim:
            other_members = store.get_cluster_face_embeddings(other_cid)
            combined = members + other_members
            combined_vecs = [bytes_to_vec(blob) for _, _, blob in combined]
            new_centroid = compute_centroid(combined_vecs)
            best_rep = max(combined, key=lambda m: (m[1], -m[0]))[0]
            store.merge_clusters(
                best_cid,
                other_cid,
                centroid=serialize_f32(new_centroid),
                member_count=len(combined),
                representative_face_id=best_rep,
            )
            members = combined

    return best_cid


def recluster_all_faces(
    store: VisionStore,
    *,
    high_sim: float = 0.50,
    centroid_sim: float = 0.45,
) -> dict[str, int]:
    """
    Recompute all face clusters from scratch using descending-similarity
    Union-Find with L2 centroid validation to guarantee anti-chaining stability.
    """
    rows = store.get_all_face_embeddings()
    store.reset_clusters()
    if not rows:
        return {"faces": 0, "clusters": 0, "recurring_clusters": 0}

    n = len(rows)
    face_ids = [r[0] for r in rows]
    det_scores = [r[2] for r in rows]
    mat = np.vstack([l2_normalize(bytes_to_vec(r[4])) for r in rows])

    # Pairwise cosine matrix in pure NumPy.
    sim_mat = mat @ mat.T
    tri_i, tri_j = np.triu_indices(n, k=1)
    pair_sims = sim_mat[tri_i, tri_j]
    strong_idx = np.flatnonzero(pair_sims >= high_sim)

    # Sort descending so the strongest identity edges merge first.
    order = strong_idx[np.argsort(-pair_sims[strong_idx])]

    parent = list(range(n))
    comp_members: dict[int, list[int]] = {i: [i] for i in range(n)}
    comp_centroid: dict[int, np.ndarray] = {i: mat[i] for i in range(n)}
    cannot_link = store.get_cannot_link_pairs() if hasattr(store, "get_cannot_link_pairs") else set()

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _comps_blocked(ca: list[int], cb: list[int]) -> bool:
        if not cannot_link:
            return False
        for ia in ca:
            fa = face_ids[ia]
            for ib in cb:
                fb = face_ids[ib]
                if (min(fa, fb), max(fa, fb)) in cannot_link:
                    return True
        return False

    for idx in order:
        ra = _find(int(tri_i[idx]))
        rb = _find(int(tri_j[idx]))
        if ra == rb:
            continue
        # Anti-chaining guard: both component centroids must still agree.
        if float(np.dot(comp_centroid[ra], comp_centroid[rb])) < centroid_sim:
            continue
        if _comps_blocked(comp_members[ra], comp_members[rb]):
            continue
        if len(comp_members[ra]) < len(comp_members[rb]):
            ra, rb = rb, ra
        parent[rb] = ra
        merged = comp_members[ra] + comp_members.pop(rb)
        comp_members[ra] = merged
        comp_centroid.pop(rb)
        comp_centroid[ra] = compute_centroid([mat[m] for m in merged])

    clusters_created = 0
    recurring = 0
    for root, members in sorted(comp_members.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        rep_idx = max(members, key=lambda m: (det_scores[m], -face_ids[m]))
        cid = store.create_cluster(
            representative_face_id=face_ids[rep_idx],
            centroid=serialize_f32(comp_centroid[root]),
            member_count=len(members),
        )
        for m in members:
            store.update_face_cluster(face_ids[m], cid)
        clusters_created += 1
        if len(members) >= 2:
            recurring += 1

    return {
        "faces":              n,
        "clusters":           clusters_created,
        "recurring_clusters": recurring,
    }
