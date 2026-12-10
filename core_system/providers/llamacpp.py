# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.x | TURBOQUANT / LLAMA-CPP-PYTHON PROVIDER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
The permanent default inference path.

This provider wraps llama-cpp-python with exactly the call signature server.py
has always used, so moving the kernel onto the provider abstraction is a
refactor rather than a behaviour change.

It runs the model IN-PROCESS. That is deliberate for the default single-model
case and for benchmarking, but it carries a known ceiling: llama-cpp-python's
CUDA context does not reliably release VRAM without a process exit, so unload()
cannot fully guarantee reclamation. The child-process provider exists for model
swapping, where that guarantee is required.
"""

from __future__ import annotations

import gc
import logging
import threading
from pathlib import Path
from typing import Any, Iterator

from core_system.providers.base import (
    BaseInferenceProvider,
    GenerationResult,
    ProviderCapabilities,
    ProviderLoadError,
)

logger = logging.getLogger("Peridot-Provider-LlamaCpp")

try:
    from core_system.audit import ghost
except Exception:  # pragma: no cover - audit is optional at import time
    ghost = None


def _audit(level: str, message: str) -> None:
    """GhostLogger is mandatory for new subsystems, but must never be fatal."""
    if ghost is None:
        return
    try:
        getattr(ghost, level)(message)
    except Exception:
        pass


class LlamaCppProvider(BaseInferenceProvider):
    """GGUF inference via llama-cpp-python (cuBLAS build)."""

    ENGINE = "llama-cpp-python"

    def __init__(
        self,
        model_path: Path | str,
        n_ctx: int = 4096,
        n_gpu_layers: int = 0,
        n_threads: int = 8,
        n_batch: int = 1024,
        flash_attn: bool = True,
        verbose: bool = False,
        n_ubatch: int | None = None,
        n_threads_batch: int | None = None,
        kv_cache_type: str | None = None,
        use_mlock: bool = False,
        supports_thinking: bool = False,
        supports_vision: bool = False,
        **engine_options: Any,
    ):
        super().__init__(model_path, **engine_options)
        self.n_ctx = n_ctx
        self.n_gpu_layers = n_gpu_layers
        self.n_threads = n_threads
        self.n_batch = n_batch
        self.flash_attn = flash_attn
        self.verbose = verbose
        self.n_ubatch = n_ubatch
        self.n_threads_batch = n_threads_batch
        # "f16" / "q8_0" / "q4_0"; None keeps llama.cpp's default (f16).
        self.kv_cache_type = kv_cache_type
        self.use_mlock = use_mlock
        self._supports_thinking = supports_thinking
        self._supports_vision = supports_vision
        self._llm: Any = None
        self._last_finish_reason: str | None = None
        # Serializes generate/unload: unload mid-stream would free the model under the decoder.
        self._lock = threading.Lock()

    # --- lifecycle -----------------------------------------------------------

    def load(self) -> None:
        if self._loaded:
            return

        if not self.model_path.exists():
            raise ProviderLoadError(f"Model file not found: {self.model_path}")

        try:
            from llama_cpp import Llama
        except Exception as e:
            raise ProviderLoadError(f"llama-cpp-python unavailable: {e}") from e

        _audit("info", f"PROVIDER | Loading {self.model_path.name} via {self.ENGINE}.")
        logger.info(
            "Loading %s (n_gpu_layers=%s, n_ctx=%s, n_batch=%s, n_ubatch=%s, kv=%s, threads=%s/%s)",
            self.model_path.name, self.n_gpu_layers, self.n_ctx, self.n_batch, self.n_ubatch,
            self.kv_cache_type or "f16", self.n_threads, self.n_threads_batch,
        )

        # Only pass knobs that were set, so an older llama-cpp-python that lacks
        # one of them keeps loading with its own default.
        tuning: dict[str, Any] = {}
        if self.n_ubatch:
            tuning["n_ubatch"] = self.n_ubatch
        if self.n_threads_batch:
            tuning["n_threads_batch"] = self.n_threads_batch
        if self.use_mlock:
            tuning["use_mlock"] = True
        if self.kv_cache_type and self.kv_cache_type.lower() != "f16":
            import llama_cpp
            ggml_type = getattr(llama_cpp, f"GGML_TYPE_{self.kv_cache_type.upper()}", None)
            if ggml_type is None:
                raise ProviderLoadError(f"Unknown KV cache type: {self.kv_cache_type!r}")
            tuning["type_k"] = ggml_type
            tuning["type_v"] = ggml_type
            # Quantized V cache requires flash attention in llama.cpp (audit MEM-F13).
            if not self.flash_attn:
                logger.warning("kv_cache_type=%s needs flash_attn; enabling it.", self.kv_cache_type)
                self.flash_attn = True

        try:
            self._llm = Llama(
                model_path=str(self.model_path),
                n_ctx=self.n_ctx,
                n_threads=self.n_threads,
                n_gpu_layers=self.n_gpu_layers,
                n_batch=self.n_batch,
                flash_attn=self.flash_attn,
                verbose=self.verbose,
                **tuning,
            )
        except Exception as e:
            # Surfaced as a recoverable error so the kernel stays up. A malformed
            # or unsupported GGUF (e.g. an MTP head the runtime cannot build)
            # must never terminate the server.
            self._llm = None
            _audit("error", f"PROVIDER | Load FAILED for {self.model_path.name}: {e}")
            raise ProviderLoadError(f"Failed to load {self.model_path.name}: {e}") from e

        self._loaded = True
        _audit("info", f"PROVIDER | {self.model_path.name} online.")

    def unload(self) -> None:
        with self._lock:
            self._unload_locked()

    def _unload_locked(self) -> None:
        if not self._loaded:
            return

        _audit("info", f"PROVIDER | Unloading {self.model_path.name}.")
        try:
            if self._llm is not None and hasattr(self._llm, "close"):
                self._llm.close()
        except Exception as e:
            logger.warning("close() failed during unload: %s", e)

        self._llm = None
        self._loaded = False
        gc.collect()
        # ponytail: in-process unload cannot guarantee VRAM reclamation --
        # llama.cpp's CUDA context outlives the Python object. Use the
        # child-process provider when a hard guarantee is required.

    def reset(self) -> None:
        if self._llm is not None and hasattr(self._llm, "reset"):
            try:
                self._llm.reset()
            except Exception as e:
                logger.warning("reset() failed: %s", e)

    # --- inference -----------------------------------------------------------

    def tokenize(self, text: str) -> list[int]:
        if not self._loaded or self._llm is None:
            raise ProviderLoadError("tokenize() called before load().")
        return list(self._llm.tokenize(text.encode("utf-8")))

    def generate_stream(self, prompt: str, **params: Any) -> Iterator[str]:
        if not self._loaded or self._llm is None:
            raise ProviderLoadError("generate_stream() called before load().")

        call_params: dict[str, Any] = {
            "max_tokens": params.get("max_tokens", 512),
            "temperature": params.get("temperature", 0.1),
            "top_p": params.get("top_p", 0.9),
            "top_k": params.get("top_k", 40),
            # Code/tool turns must not be penalised for repeating identifiers or JSON keys.
            "repeat_penalty": params.get("repeat_penalty", 1.0 if params.get("tools") else 1.1),
            "echo": False,
            "stream": True,
        }
        stop = params.get("stop")
        if stop:
            call_params["stop"] = stop
        if params.get("presence_penalty") is not None:
            call_params["presence_penalty"] = params["presence_penalty"]

        with self._lock:
            if not self._loaded or self._llm is None:
                raise ProviderLoadError("generate_stream() called after unload().")
            self._last_finish_reason = None
            for piece in self._llm(prompt, **call_params):
                choice = piece.get("choices", [{}])[0]
                reason = choice.get("finish_reason")
                if reason:
                    self._last_finish_reason = reason
                text = choice.get("text", "")
                if text:
                    yield text

    def generate(self, prompt: str, **params: Any) -> GenerationResult:
        """
        One-shot generation with the engine's real finish_reason attached.

        The base implementation already drives generate_stream() and times
        prefill vs. decode correctly -- reused as-is rather than duplicated.
        generate_stream()'s plain-text yield contract is shared by every
        provider, so it has no way to hand finish_reason back through the
        loop; _last_finish_reason is the side channel, patched onto the
        result here. Without a real reason, callers can't tell "the model
        produced a full answer" apart from "it was cut off," which is exactly
        the distinction the empty-response bug needed to be diagnosed.
        """
        result = super().generate(prompt, **params)
        if self._last_finish_reason:
            result.finish_reason = self._last_finish_reason
        return result

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            engine=self.ENGINE,
            context_window=self.n_ctx,
            supports_thinking=self._supports_thinking,
            supports_vision=self._supports_vision,
            supports_streaming=True,
        )
