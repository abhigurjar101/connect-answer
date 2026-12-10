"""A local embedding and an in-memory vector index. No outside call.

`HashingEmbedding` turns words (and word pairs) into a fixed-size vector by hashing: close
enough for search over short facts and record labels, and the same on every machine.
`MemoryVectorIndex` keeps vectors per organization and collection and answers by cosine
similarity. Both are safe to share between threads.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from collections.abc import Sequence
from threading import Lock
from uuid import UUID

from connect.integrations.ports import VectorHit

_WORD = re.compile(r"[a-z0-9]+")


def _bucket(token: str, size: int) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % size, 1.0 if (value >> 63) & 1 else -1.0


def normalize(vector: Sequence[float]) -> list[float]:
    length = math.sqrt(sum(v * v for v in vector))
    return [v / length for v in vector] if length else [0.0 for _ in vector]


class HashingEmbedding:
    def __init__(self, dimensions: int = 256) -> None:
        self._size = dimensions

    @property
    def dimensions(self) -> int:
        return self._size

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        found: list[list[float]] = []
        for text in texts:
            words = _WORD.findall(text.lower())
            vector = [0.0] * self._size
            tokens = words + [f"{a} {b}" for a, b in itertools.pairwise(words)]
            for token in tokens:
                index, sign = _bucket(token, self._size)
                vector[index] += sign
            found.append(normalize(vector))
        return found


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


class MemoryVectorIndex:
    def __init__(self) -> None:
        self._lock = Lock()
        self._rows: dict[tuple[UUID, str], dict[str, list[float]]] = {}

    def upsert(
        self, tenant_id: UUID, collection: str, items: Sequence[tuple[str, Sequence[float]]]
    ) -> None:
        with self._lock:
            kept = self._rows.setdefault((tenant_id, collection), {})
            for key, vector in items:
                kept[key] = normalize(vector)

    def remove(self, tenant_id: UUID, collection: str, keys: Sequence[str]) -> None:
        with self._lock:
            kept = self._rows.get((tenant_id, collection), {})
            for key in keys:
                kept.pop(key, None)

    def keys(self, tenant_id: UUID, collection: str) -> set[str]:
        with self._lock:
            return set(self._rows.get((tenant_id, collection), {}))

    def search(
        self, tenant_id: UUID, collection: str, vector: Sequence[float], limit: int
    ) -> list[VectorHit]:
        wanted = normalize(vector)
        with self._lock:
            kept = dict(self._rows.get((tenant_id, collection), {}))
        hits = [VectorHit(key, cosine(wanted, stored)) for key, stored in kept.items()]
        hits.sort(key=lambda hit: (-hit.score, hit.key))
        return hits[: max(0, limit)]
