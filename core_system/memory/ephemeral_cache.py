# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | L1 EPHEMERAL CACHE (TURBOVEC)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
"""
Layer 1 Ephemeral RAM Cache using TurboVec

Replaces FAISS IndexFlatIP with TurboVec IdMapIndex for:
- Consistent vector storage backend across L1/L2
- Better memory efficiency with 4-bit quantization
- No pickle serialization

Note: L1 cache is VOLATILE - it is not persisted to disk.
"""

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Optional

import numpy as np
from core_system.audit import ghost
from core_system.memory.embedder import embedder
from core_system.memory.turbovec_index import IdMapIndex

MAX_ENTRIES = 256


def system_prompt_hash(system_prompt: str) -> str:
    """Short stable digest callers pass as `system_hash`."""
    return hashlib.sha256((system_prompt or "").encode("utf-8")).hexdigest()[:16]


class EphemeralCache:
    """
    Volatile RAM cache for recent query-response pairs.

    A hit needs score = 1 / (1 + L2) >= threshold on unit-normalised vectors,
    where L2^2 = 2 - 2*cos. The default 0.90 therefore means L2 <= 0.111, i.e.
    cosine >= 0.994: near-identical wording only, not "90% similar".
    Entries are keyed by (model, date, system-prompt hash) so an answer is never
    replayed for another model, another day or another system prompt.
    Eviction is true LRU (MAX_ENTRIES). All data is lost on shutdown - intentional.
    """

    def __init__(self, threshold: float = 0.90, dim: int = 384, bit_width: int = 4):
        """
        Args:
            threshold: minimum score = 1/(1+L2) for a hit (0.90 ~ cosine 0.994)
            dim: Vector dimension (384 for all-MiniLM-L6-v2)
            bit_width: Quantization bits (4 for memory efficiency)
        """
        self.threshold = threshold
        self._lock = threading.RLock()
        self._next_id = 0
        self._dead = 0
        # cache_id -> (query, response, key, embedding); order = recency (oldest first)
        self._entries: "OrderedDict[str, tuple]" = OrderedDict()
        self.index = IdMapIndex(dim=dim, bit_width=bit_width)
        ghost.info(f"CACHE | L1 Ephemeral Cache initialised (threshold={threshold}, dim={dim})")

    @property
    def queries(self):
        return [e[0] for e in self._entries.values()]

    @property
    def responses(self):
        return [e[1] for e in self._entries.values()]

    @staticmethod
    def _key(model: str, system_hash: str) -> str:
        return f"{model}|{time.strftime('%Y-%m-%d')}|{system_hash}"

    def _get_normalized_embedding(self, text: str) -> np.ndarray:
        """Unit-normalised embedding: ||a-b||^2 = 2 - 2*cos(a,b)."""
        emb = embedder.embed_query(text)[0]
        norm = np.linalg.norm(emb)
        if norm > 0:
            emb = emb / norm
        return np.ascontiguousarray([emb], dtype=np.float32)

    def _drop(self, cache_id: str) -> None:
        self._entries.pop(cache_id, None)
        self.index.delete_by_id(cache_id)
        self._dead += 1
        if self._dead >= MAX_ENTRIES:
            # The index only masks deleted rows; rebuild so RAM stays bounded.
            self.index = IdMapIndex(dim=self.index.dim, bit_width=self.index.bit_width)
            for cid, entry in self._entries.items():
                self.index.add_with_ids(entry[3], [cid])
            self._dead = 0

    def add(self, query: str, response: str, model: str = "", system_hash: str = "") -> None:
        """Add a pair. `model` and `system_hash` (see system_prompt_hash) scope the entry."""
        emb = self._get_normalized_embedding(query)
        key = self._key(model, system_hash)
        with self._lock:
            for cid, entry in list(self._entries.items()):
                if entry[0] == query and entry[2] == key:
                    self._drop(cid)  # replace, don't duplicate
            while len(self._entries) >= MAX_ENTRIES:
                self._drop(next(iter(self._entries)))  # least recently used
            cache_id = f"cache_{self._next_id}"
            self._next_id += 1
            self.index.add_with_ids(emb, [cache_id])
            self._entries[cache_id] = (query, response, key, emb)
        ghost.info(f"CACHE_WRITE | L1_Ephemeral | Query: {query[:64]}...")

    def search(self, query: str, model: str = "", system_hash: str = "") -> Optional[str]:
        """Cached response if score >= threshold for the same model/date/system prompt."""
        emb = self._get_normalized_embedding(query)
        key = self._key(model, system_hash)
        with self._lock:
            allowed = [cid for cid, e in self._entries.items() if e[2] == key]
            if not allowed:
                return None
            distances, ids, _ = self.index.search(emb, k=1, allowlist=allowed)
            if len(distances) == 0:
                return None
            best_score = 1.0 / (1.0 + float(distances[0]))
            if best_score >= self.threshold and ids[0] in self._entries:
                self._entries.move_to_end(ids[0])  # mark as recently used
                ghost.info(f"CACHE_HIT | L1_Ephemeral | Score: {best_score:.3f} | Query: {query[:64]}...")
                return self._entries[ids[0]][1]
        ghost.info(f"CACHE_MISS | L1_Ephemeral | Score: {best_score:.3f} | Query: {query[:64]}...")
        return None

    def clear(self) -> None:
        """Clear all cached entries."""
        with self._lock:
            self._entries.clear()
            self._dead = 0
            self.index = IdMapIndex(dim=self.index.dim, bit_width=self.index.bit_width)
        ghost.info("CACHE | L1 cache cleared.")
