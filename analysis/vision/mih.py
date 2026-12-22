"""
analysis/vision/mih.py — In-memory 256-bit Multi-Index Hashing (MIH256) engine
for fast perceptual PDQ lookup with pigeonhole recall guarantee up to Hamming
distance 31 and a vectorized NumPy fallback for loose search thresholds (>31).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

_NUM_BLOCKS = 16
_BLOCK_BITS = 16
_BLOCK_MASK = (1 << _BLOCK_BITS) - 1
_BIT_MASKS = tuple(1 << b for b in range(_BLOCK_BITS))
_PIGEONHOLE_MAX_DIST = 31

# Precomputed 8-bit popcount lookup table for fast NumPy scans (>31 distance).
_POPCOUNT_LUT = tuple(bin(i).count("1") for i in range(256))


def _parse_pdq_int(pdq_hex: str) -> int:
    cleaned = (pdq_hex or "").strip().lower()
    if len(cleaned) != 64:
        raise ValueError(f"PDQ hash must be 64 hex chars, got len={len(cleaned)}")
    return int(cleaned, 16)


def hamming_distance_hex(hex_a: str, hex_b: str) -> int:
    """Bitwise Hamming distance between two 256-bit PDQ hex strings."""
    return (_parse_pdq_int(hex_a) ^ _parse_pdq_int(hex_b)).bit_count()


def _split_blocks(value: int) -> tuple[int, ...]:
    return tuple((value >> (i * _BLOCK_BITS)) & _BLOCK_MASK for i in range(_NUM_BLOCKS))


class MIH256:
    """
    256-bit Multi-Index Hashing index partitioning each hash into 16 blocks of
    16 bits (``uint16``).

    Pigeonhole guarantee: for any query at Hamming distance ``D <= 31``, at
    least one of the 16 blocks has ``<= 1`` differing bit (since ``16 * 2 = 32``).
    Probing exact matches (0 flips) plus all 16 single-bit flips in every table
    (``16 * 17 = 272`` lookups) guarantees 100% recall for ``D <= 31``.
    """

    def __init__(self) -> None:
        self._tables: list[dict[int, list[int]]] = [
            defaultdict(list) for _ in range(_NUM_BLOCKS)
        ]
        self._hashes: dict[int, int] = {}

    def __len__(self) -> int:
        return len(self._hashes)

    def clear(self) -> None:
        """Remove all indexed entries."""
        self._hashes.clear()
        for tbl in self._tables:
            tbl.clear()

    def insert(self, media_id: int, pdq_hex: str) -> None:
        """Insert (or replace) *media_id* with its 64-char hex *pdq_hex*."""
        val = _parse_pdq_int(pdq_hex)
        if media_id in self._hashes:
            if self._hashes[media_id] == val:
                return
            self.remove(media_id)
        self._hashes[media_id] = val
        for idx, block in enumerate(_split_blocks(val)):
            self._tables[idx][block].append(media_id)

    def remove(self, media_id: int) -> bool:
        """Remove *media_id* from all 16 hash tables. Returns True if present."""
        old = self._hashes.pop(media_id, None)
        if old is None:
            return False
        for idx, block in enumerate(_split_blocks(old)):
            bucket = self._tables[idx].get(block)
            if bucket is not None:
                try:
                    bucket.remove(media_id)
                except ValueError:
                    pass
                if not bucket:
                    del self._tables[idx][block]
        return True

    def bulk_load(self, rows: Iterable[tuple[int, str]]) -> int:
        """Hydrate the index from an iterable of ``(media_id, pdq_hex)`` pairs."""
        loaded = 0
        for media_id, pdq_hex in rows:
            if not pdq_hex or len(pdq_hex.strip()) != 64:
                continue
            try:
                self.insert(int(media_id), pdq_hex)
                loaded += 1
            except ValueError:
                continue
        return loaded

    def query(self, pdq_hex: str, max_distance: int = 28) -> list[tuple[int, int]]:
        """
        Return all indexed ``(media_id, hamming_distance)`` pairs within
        *max_distance* of *pdq_hex*, sorted by ascending ``(distance, media_id)``.
        """
        if not self._hashes or max_distance < 0:
            return []
        q_val = _parse_pdq_int(pdq_hex)

        if max_distance <= _PIGEONHOLE_MAX_DIST:
            candidates: set[int] = set()
            q_blocks = _split_blocks(q_val)
            for idx, block in enumerate(q_blocks):
                tbl = self._tables[idx]
                exact = tbl.get(block)
                if exact:
                    candidates.update(exact)
                for bit_mask in _BIT_MASKS:
                    flipped = tbl.get(block ^ bit_mask)
                    if flipped:
                        candidates.update(flipped)
            matches: list[tuple[int, int]] = []
            for mid in candidates:
                dist = (q_val ^ self._hashes[mid]).bit_count()
                if dist <= max_distance:
                    matches.append((mid, dist))
            matches.sort(key=lambda item: (item[1], item[0]))
            return matches

        # Loose search (>31 bits): 1-bit pigeonhole no longer guarantees 100%
        # recall, so scan all indexed hashes (vectorized with NumPy if available).
        return self._scan_all(q_val, max_distance)

    def _scan_all(self, q_val: int, max_distance: int) -> list[tuple[int, int]]:
        try:
            import numpy as np
        except ImportError:
            matches = [
                (mid, (q_val ^ h_val).bit_count())
                for mid, h_val in self._hashes.items()
                if (q_val ^ h_val).bit_count() <= max_distance
            ]
            matches.sort(key=lambda item: (item[1], item[0]))
            return matches

        mids = list(self._hashes.keys())
        mat = np.frombuffer(
            b"".join(self._hashes[m].to_bytes(32, "big") for m in mids),
            dtype=np.uint8,
        ).reshape(len(mids), 32)
        q_bytes = np.frombuffer(q_val.to_bytes(32, "big"), dtype=np.uint8)
        lut = np.asarray(_POPCOUNT_LUT, dtype=np.uint8)
        dists = lut[np.bitwise_xor(mat, q_bytes)].sum(axis=1)
        hit_indices = np.flatnonzero(dists <= max_distance)
        matches = [(mids[int(i)], int(dists[int(i)])) for i in hit_indices]
        matches.sort(key=lambda item: (item[1], item[0]))
        return matches
