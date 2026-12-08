# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | L2 PERSISTENT VAULT (TURBOVEC)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
"""
Layer 2 Persistent Vector Storage using TurboVec

TurboVec is a Rust-based vector index utilizing TurboQuant algorithms
for extreme memory compression (up to 16x reduction vs. FAISS).

Key features:
- IdMapIndex for stable chunk identifiers that survive deletions
- 4-bit quantization for memory efficiency
- 384-dimensional vectors (matching all-MiniLM-L6-v2 embedder)
- No pickle - uses safetensors for security
"""

import json
import os
import threading
import time
import shutil
import gc
from pathlib import Path
from typing import Dict, List, Optional

import config as _config
from core_system.audit import ghost
from core_system.memory.embedder import embedder
from core_system.memory.turbovec_index import IdMapIndex
from config import INPUT_PATH, PROCESSED_PATH, STORAGE_PATH

DEFAULT_CHUNK_WORDS = 150
DEFAULT_CHUNK_OVERLAP = 30
_TOKENS_PER_WORD = 1.7  # conservative for tables/numbers: 256 tokens -> 150 words


def _max_distance() -> float:
    return float(getattr(_config, "VAULT_MAX_DISTANCE", 1.1))


class PersistentVault:
    """
    Persistent vector storage layer using TurboVec IdMapIndex.

    Replaces FAISS-based implementation from v1.5.x with:
    - Stable chunk identifiers ([SOURCE DOC] tags) that survive deletions
    - 4-bit quantization for 16x memory compression
    - safetensors serialization (no pickle/RCE risk)
    """

    _lock = threading.RLock()  # guards ingest/search/delete/save across threads
    _recovery_pending = False
    reingest_needed = False

    def __init__(self, dim: int = 384, bit_width: int = 4):
        """
        Initialize the PersistentVault.

        Args:
            dim: Vector dimension (384 for all-MiniLM-L6-v2)
            bit_width: Quantization bits (4 for extreme compression)
        """
        self.vault_path = STORAGE_PATH / "vector_db"
        self.vault_path.mkdir(parents=True, exist_ok=True)

        self.index_dir = self.vault_path / "turbovec_index"
        self.meta_file = self.vault_path / "vault_metadata.json"

        self.dimension = dim
        self.bit_width = bit_width

        # Initialize TurboVec IdMapIndex
        self.index = IdMapIndex(dim=dim, bit_width=bit_width)
        self.metadata: Dict[str, Dict[str, str]] = {}

        self._load_vault()

    # ------------------------------------------------------------------ load
    @staticmethod
    def _quarantine(path: Path, stamp: str) -> None:
        try:
            if path.exists():
                path.rename(path.with_name(f"{path.name}.corrupt-{stamp}"))
        except OSError:
            pass

    def _chunk_params(self):
        """(words, overlap) sized so a chunk fits the embedder's max_seq_length."""
        msl = getattr(embedder, "max_seq_length", None)
        if isinstance(msl, (int, float)) and msl > 0:
            words = max(40, int(msl / _TOKENS_PER_WORD))
            return words, max(1, words // 5)
        return DEFAULT_CHUNK_WORDS, DEFAULT_CHUNK_OVERLAP

    def _load_vault(self) -> None:
        """Load the vault; if index and metadata disagree, re-embed from the metadata text."""
        if not (self.index_dir.exists() or self.meta_file.exists()):
            ghost.info("VAULT | TurboVec Layer 2 Initialised (Empty).")
            return

        stamp = time.strftime("%Y%m%d-%H%M%S")
        metadata = None
        if self.meta_file.exists():
            try:
                with open(self.meta_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                metadata = loaded if isinstance(loaded, dict) else None
            except Exception as e:
                ghost.error(f"VAULT | Metadata unreadable: {e}")
            if metadata is None:  # keep the bad file aside instead of overwriting it
                self._quarantine(self.meta_file, stamp)

        consistent = False
        try:
            if self.index_dir.exists():
                self.index.load(str(self.index_dir))
            consistent = metadata is not None and set(self.index.list_ids()) == set(metadata)
        except Exception as e:
            ghost.error(f"VAULT | Index unreadable: {e}")

        if consistent:
            self.metadata = metadata
            stale = any(
                isinstance(m, dict) and m.get("chunk_words") != self._chunk_params()[0]
                for m in metadata.values()
            )
            if stale:
                self.reingest_needed = True
                ghost.warning(
                    "VAULT | Stored chunks use a different chunk size than this embedder wants. "
                    "Re-ingest your documents (delete and re-add the PDFs) for best retrieval."
                )
            ghost.info(f"VAULT | TurboVec Layer 2 Online. {self.index.size} sectors secured.")
            return

        # Index and metadata disagree (torn write / corruption): keep the old index
        # aside and rebuild it from the surviving metadata text instead of going empty.
        self._quarantine(self.index_dir, stamp)
        self.index = IdMapIndex(dim=self.dimension, bit_width=self.bit_width)
        self.metadata = metadata or {}
        ghost.error(f"VAULT | Index/metadata mismatch. Old index kept as *.corrupt-{stamp}; "
                    f"re-embedding {len(self.metadata)} chunks from metadata.")
        self._recovery_pending = bool(self.metadata)
        self._recover()

    def _recover(self) -> None:
        """Re-embed the kept metadata text into a fresh index. Retried if the embedder is offline."""
        if not self._recovery_pending:
            return
        try:
            self.metadata = {
                cid: m for cid, m in self.metadata.items()
                if isinstance(m, dict) and m.get("text")
            }
            ids = list(self.metadata)
            index = IdMapIndex(dim=self.dimension, bit_width=self.bit_width)
            for i in range(0, len(ids), 64):
                batch = ids[i:i + 64]
                index.add_with_ids(embedder.embed_documents([self.metadata[c]["text"] for c in batch]), batch)
            self.index = index
            self._recovery_pending = False
            self.save_vault()
            ghost.info(f"VAULT | Recovered {len(ids)} chunks from metadata.")
        except Exception as e:
            ghost.error(f"VAULT | Recovery deferred (embedder unavailable?): {e}")

    # ------------------------------------------------------------------- add
    def _chunk_ids_for_source(self, source: str, count: int) -> List[str]:
        existing_ids = set(self.index.list_ids()) if hasattr(self.index, "list_ids") else set()
        prefix = f"[SOURCE DOC: {source}]_chunk_"
        chunk_ids = []
        chunk_number = 0
        while len(chunk_ids) < count:
            chunk_id = f"{prefix}{chunk_number}"
            if chunk_id not in existing_ids:
                chunk_ids.append(chunk_id)
            chunk_number += 1
        return chunk_ids

    def add_documents(self, documents: List[str], source: str, chunk_words: Optional[int] = None) -> int:
        prefix = f"[SOURCE DOC: {source}]\n"
        tagged_documents = [
            document if document.startswith(prefix) else f"{prefix}{document.strip()}"
            for document in documents
            if document.strip()
        ]
        if not tagged_documents:
            return 0

        with self._lock:
            self._recover()
            chunk_ids = self._chunk_ids_for_source(source, len(tagged_documents))
            embeddings = embedder.embed_documents(tagged_documents)
            self.index.add_with_ids(embeddings, chunk_ids)
            self._last_added = chunk_ids

            if not isinstance(self.metadata, dict):
                self.metadata = {}
            for chunk_id, tagged_document in zip(chunk_ids, tagged_documents):
                entry = {"source": source, "text": tagged_document}
                if chunk_words:
                    entry["chunk_words"] = chunk_words
                self.metadata[chunk_id] = entry
            return len(chunk_ids)

    def _remove_ids(self, chunk_ids: List[str]) -> None:
        for chunk_id in chunk_ids:
            try:
                self.index.delete_by_id(chunk_id)
            except Exception:
                pass
            if isinstance(self.metadata, dict):
                self.metadata.pop(chunk_id, None)

    def save_vault(self) -> None:
        """Persist vault state. Index first, metadata last (each via .tmp + os.replace),
        so a crash between them is detected on load (id sets differ) and repaired.
        Raises on failure, so callers never report success for unsaved data."""
        with self._lock:
            try:
                self.index.save(str(self.index_dir))

                tmp = self.meta_file.with_name(self.meta_file.name + ".tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.metadata, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.meta_file)

                ghost.info("VAULT | State committed to disk (safetensors format).")
            except Exception as e:
                ghost.error(f"VAULT | Save failed: {e}")
                raise

    def chunk_and_tag_text(self, text: str, filename: str,
                            chunk_size: Optional[int] = None, overlap: Optional[int] = None) -> List[str]:
        """
        Split text into overlapping chunks with source provenance tags.

        Args:
            text: Raw document text
            filename: Source filename for provenance tagging
            chunk_size: Words per chunk (default: sized from the embedder's max_seq_length)
            overlap: Overlapping words between chunks

        Returns:
            List of tagged chunks with [SOURCE DOC: filename] prefix
        """
        default_size, default_overlap = self._chunk_params()
        chunk_size = chunk_size or default_size
        overlap = default_overlap if overlap is None else overlap
        step = max(1, chunk_size - overlap)
        words = text.split()
        chunks = []
        for i in range(0, len(words), step):
            raw_chunk = " ".join(words[i:i + chunk_size])
            if raw_chunk.strip():
                # Burn the source filename into the chunk for provenance
                chunks.append(f"[SOURCE DOC: {filename}]\n{raw_chunk}")
        return chunks

    def _park(self, pdf_path: Path, subdir: Optional[str] = None) -> None:
        """Move a handled PDF out of input/. os.replace; timestamp suffix on a name collision."""
        dest_dir = PROCESSED_PATH / subdir if subdir else PROCESSED_PATH
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / pdf_path.name
        if dest.exists():
            dest = dest_dir / f"{pdf_path.stem}-{time.strftime('%Y%m%d-%H%M%S')}{pdf_path.suffix}"
        try:
            os.replace(pdf_path, dest)
        except OSError:
            shutil.move(str(pdf_path), str(dest))  # cross-device

    def ingest_file(self, pdf_path: Path) -> int:
        """
        Ingest a single PDF file into the vault (replacing any earlier copy of it).

        Returns:
            Number of chunks ingested
        """
        with self._lock:
            self._last_added = []
            try:
                from core_system import pdftext
                # join, not +=: repeated concatenation is quadratic.
                full_text = "".join(t + "\n" for t in pdftext.page_texts(pdf_path))

                words, overlap = self._chunk_params()
                chunks = self.chunk_and_tag_text(full_text, pdf_path.name, words, overlap)
                if not chunks:
                    # Scanned/empty PDF: park it so it is not rescanned on every start.
                    self._park(pdf_path, "no_text")
                    ghost.warning(f"VAULT | {pdf_path.name} has no extractable text; moved to processed/no_text.")
                    return 0

                self.delete_by_source(pdf_path.name)  # re-ingest replaces, never duplicates
                count = self.add_documents(chunks, source=pdf_path.name, chunk_words=words)
                if count == 0:
                    return 0

                gc.collect()
                try:
                    self.save_vault()
                except Exception:
                    self._remove_ids(self._last_added)  # do not keep unsaved ids around
                    raise

                try:
                    self._park(pdf_path)
                except Exception as e:  # saved already; a re-run replaces the copy
                    ghost.warning(f"VAULT | Ingested but could not move {pdf_path.name}: {e}")

                ghost.info(f"VAULT | Ingested & Tagged: {pdf_path.name} ({count} chunks)")
                return count

            except Exception as e:
                ghost.error(f"VAULT | Ingestion failed for {pdf_path.name}: {e}")
                return 0

    def ingest_directory(self) -> None:
        """Ingest all PDF files from the INPUT_PATH directory."""
        if not INPUT_PATH.exists():
            INPUT_PATH.mkdir(parents=True, exist_ok=True)

        pdf_files = list(INPUT_PATH.glob("*.pdf"))
        if not pdf_files:
            ghost.info("VAULT | No new PDFs found in input directory.")
            return

        ghost.info(f"VAULT | Scanning {len(pdf_files)} documents for ingestion...")
        for pdf_path in pdf_files:
            self.ingest_file(pdf_path)  # saves per file

    def search(
        self,
        query_vector,
        top_k: int = 6,
        allowlist: Optional[List[str]] = None,
    ) -> Optional[List[str]]:
        """
        Search for semantically relevant chunks.

        Each hit farther than VAULT_MAX_DISTANCE (L2) is dropped individually.

        Returns:
            List of relevant chunk texts, or None if nothing is close enough
        """
        with self._lock:
            self._recover()
            if self.index.size == 0:
                return None

            try:
                distances, chunk_ids, scores = self.index.search(
                    query_vector,
                    k=top_k,
                    allowlist=allowlist,
                )

                cutoff = _max_distance()
                kept = [(cid, sc) for d, cid, sc in zip(distances, chunk_ids, scores) if d <= cutoff]
                if not kept:
                    return None

                results = []
                for chunk_id, _score in kept:
                    metadata = self.metadata.get(str(chunk_id)) if isinstance(self.metadata, dict) else None
                    text = metadata.get("text") if isinstance(metadata, dict) else metadata
                    if text:
                        results.append(text)

                ghost.info(f"VAULT | Retrieved {len(results)} chunks (best score: {kept[0][1]:.4f})")
                return results if results else None

            except Exception as e:
                ghost.error(f"VAULT | Search failed: {e}")
                return None

    def delete_by_source(self, filename: str) -> int:
        """
        Delete all chunks from a specific source document.

        Returns:
            Number of chunks deleted
        """
        with self._lock:
            deleted = 0
            available_ids = self.index.list_ids() if hasattr(self.index, "list_ids") else []
            ids_to_delete = [
                chunk_id
                for chunk_id in available_ids
                if f"[SOURCE DOC: {filename}]" in chunk_id
            ]

            for chunk_id in ids_to_delete:
                if self.index.delete_by_id(chunk_id):
                    deleted += 1

            if deleted > 0:
                if isinstance(self.metadata, dict):
                    for chunk_id in ids_to_delete:
                        self.metadata.pop(chunk_id, None)
                else:
                    self.metadata = [
                        meta for meta in self.metadata
                        if f"[SOURCE DOC: {filename}]" not in meta
                    ]
                self.save_vault()
                ghost.info(f"VAULT | Deleted {deleted} chunks from {filename}")

            return deleted
