# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | CENTRAL EMBEDDER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

import time
import os
import warnings
import logging
import threading

import numpy as np

os.environ["TOKENIZERS_PARALLELISM"] = "false"
logging.getLogger("sentence_transformers").setLevel(logging.ERROR)

from sentence_transformers import SentenceTransformer
from core_system.audit import ghost

# Sovereign embedder resolution (v1.5.4).
# The kernel runs with HF_HUB_OFFLINE=1, so passing a bare hub name only works
# if some earlier run happened to warm the HF cache. Prefer a vendored copy
# inside the repo so the embedder is genuinely operator-owned and air-gapped.
EMBEDDER_REPO = "sentence-transformers/all-MiniLM-L6-v2"
LOCAL_EMBEDDER_DIR = __import__("core_system.paths", fromlist=["DATA_DIR"]).DATA_DIR / "models" / "embeddings" / "all-MiniLM-L6-v2"

class EmbeddingEngine:
    """Singleton CPU-bound embedding generator."""
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(EmbeddingEngine, cls).__new__(cls)
            cls._instance._initialise()
        return cls._instance

    def _initialise(self):
        start_time = time.time()
        ghost.info("EMBEDDER | Initialising isolated CPU embedding matrix...")

        # Vendored copy first; fall back to the hub name for a warm HF cache.
        source = str(LOCAL_EMBEDDER_DIR) if LOCAL_EMBEDDER_DIR.is_dir() else "all-MiniLM-L6-v2"

        try:
            # Hardcode to CPU. Do not allow PyTorch to autodetect the GPU.
            with warnings.catch_warnings():  # scoped: never silence the whole process
                warnings.simplefilter("ignore")
                self.model = SentenceTransformer(source, device='cpu')
        except Exception as e:
            # Offline mode is not the bug -- a missing local model is. Fail with
            # an instruction instead of an SSL stack trace, and let the caller
            # degrade to pure LLM mode rather than taking the kernel down.
            ghost.warning(
                f"EMBEDDER | Model unavailable offline ({e.__class__.__name__}). "
                f"RAG requires a local copy. Fetch it once via the isolated path: "
                f"python -m core_system.model_fetch --snapshot {EMBEDDER_REPO} "
                f"\"{LOCAL_EMBEDDER_DIR}\""
            )
            # Degrade, never raise at import: embed_* raise on use, callers fall back.
            self.model = None
            self._load_error = e
            return

        elapsed = (time.time() - start_time) * 1000
        ghost.info(f"EMBEDDER | all-MiniLM-L6-v2 loaded from '{source}' in {elapsed:.2f}ms.")

    # One /ask embeds the same query up to three times (L1 cache lookup, vault
    # search, L1 cache write). A tiny memo of recent queries makes the repeats
    # free for every caller without threading vectors through their APIs.
    _QUERY_MEMO_SIZE = 8
    _memo_lock = threading.Lock()

    @property
    def available(self) -> bool:
        return getattr(self, "model", None) is not None

    @property
    def max_seq_length(self):
        """Model token limit (256 for MiniLM) or None when the model is missing."""
        return getattr(getattr(self, "model", None), "max_seq_length", None)

    def _require_model(self):
        if not self.available:
            raise RuntimeError(
                "Embedding model not available offline. Run: "
                f"python -m core_system.model_fetch --snapshot {EMBEDDER_REPO} \"{LOCAL_EMBEDDER_DIR}\""
            )

    def embed_query(self, text: str) -> np.ndarray:
        """Embeds a single user prompt. Returns a 2D float32 numpy array."""
        self._require_model()
        memo = self.__dict__.setdefault("_query_memo", {})
        with self._memo_lock:
            cached = memo.get(text)
        if cached is not None:
            return cached.copy()  # callers may normalise in place

        start_time = time.time()
        vector = self.model.encode(text, convert_to_numpy=True, show_progress_bar=False)
        vector_2d = np.array(vector, dtype=np.float32).reshape(1, -1)
        elapsed = (time.time() - start_time) * 1000
        ghost.info(f"EMBEDDER | Query vectorised in {elapsed:.2f}ms.")

        with self._memo_lock:
            if len(memo) >= self._QUERY_MEMO_SIZE:
                memo.pop(next(iter(memo)))  # oldest insertion
            memo[text] = vector_2d
        return vector_2d.copy()

    def embed_documents(self, texts: list) -> np.ndarray:
        """Batch embed document chunks for the Layer 2 Persistent Vault."""
        self._require_model()
        start_time = time.time()
        vectors = self.model.encode(texts, convert_to_numpy=True, show_progress_bar=False)
        vectors_2d = np.array(vectors, dtype=np.float32)
        elapsed = (time.time() - start_time) * 1000
        ghost.info(f"EMBEDDER | Batch vectorised {len(texts)} chunks in {elapsed:.2f}ms.")
        return vectors_2d

# Global instance for seamless imports
embedder = EmbeddingEngine()