# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.x | INFERENCE PROVIDER REGISTRY
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
Provider selection.

Backend choice is automatic by file extension -- there is deliberately no manual
backend picker, per spec:

    .gguf -> llama-cpp-python (TurboQuant; permanent default path)
    .exl2 -> ExLlamaV2        (v1.6.x item 2, not yet implemented)
    HF folder (config.json + *.safetensors) -> transformers (v1.6.1)

An unknown or not-yet-implemented extension raises UnsupportedModelFormat, which
callers must treat as recoverable: a bad or unrecognised model file must never
take the kernel down.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from core_system.providers.base import (
    BaseInferenceProvider,
    GenerationResult,
    ProviderCapabilities,
    ProviderLoadError,
)
from core_system.providers import basalt, strata_poly
from core_system.providers.basalt import BasaltProvider
from core_system.providers.llama_server import LlamaServerProvider
from core_system.providers.llamacpp import LlamaCppProvider
from core_system.providers.strata_poly import StrataPolyProvider
from core_system.providers.transformers_hf import TransformersProvider

__all__ = [
    "BaseInferenceProvider",
    "GenerationResult",
    "ProviderCapabilities",
    "ProviderLoadError",
    "LlamaCppProvider",
    "LlamaServerProvider",
    "StrataPolyProvider",
    "BasaltProvider",
    "TransformersProvider",
    "UnsupportedModelFormat",
    "is_hf_model_dir",
    "provider_for",
    "supported_extensions",
    "EXTENSION_MAP",
]


logger = logging.getLogger("Peridot-Providers")


class UnsupportedModelFormat(ProviderLoadError):
    """No provider is registered for this model file's extension."""


# Engines that exist today. ExLlamaV2/vLLM register themselves here when built;
# until then .exl2 raises a clear "not implemented yet" rather than a KeyError.
EXTENSION_MAP: dict[str, type[BaseInferenceProvider]] = {
    ".gguf": LlamaCppProvider,
}

_PLANNED: dict[str, str] = {
    ".exl2": "ExLlamaV2 (v1.6.x item 2)",
}


def supported_extensions() -> tuple[str, ...]:
    return tuple(sorted(EXTENSION_MAP))


def is_hf_model_dir(path: Path | str) -> bool:
    """A Hugging Face model folder: config.json plus at least one *.safetensors."""
    path = Path(path)
    return (path / "config.json").is_file() and any(path.glob("*.safetensors"))


def _setting(key: str, default: Any) -> Any:
    try:
        from core_system import settings
        return settings.get(key)
    except Exception:
        return default


_TIER_ONLY_FLAGS = frozenset(("--n-cpu-moe", "--override-tensor", "--spec-type"))
_LLAMA_SERVER_ONLY_FAMILIES = frozenset(("qwen4exp",))


def _plan_needs_tiering(plan_get) -> bool:
    if plan_get("needs_tiering", False):
        return True
    experts = plan_get("experts") or {}
    if isinstance(experts, dict) and (experts.get("llama_n_cpu_moe") or 0) > 0:
        return True
    if plan_get("ple"):
        return True
    flags = plan_get("llama_flags") or ()
    if any(str(f) in _TIER_ONLY_FLAGS for f in flags):
        return True
    family = str((plan_get("model") or {}).get("family") or "").lower()
    return family in _LLAMA_SERVER_ONLY_FAMILIES


def _resolve_engine(path: Path, engine: str | None, plan_get, options: dict) -> str | None:
    """Engine name for a .gguf: explicit arg / env PERIDOT_ENGINE, else the "engine.selector" setting.

    "auto": strata-poly for a supported family when the gate passed and the binary is installed;
    llama-server for tier plans; None (in-process llama.cpp) otherwise.
    """
    engine = (engine or os.environ.get("PERIDOT_ENGINE") or _setting("engine.selector", "auto")).lower()
    family = str(options.pop("family", None) or (plan_get("model") or {}).get("family") or "").lower()
    if engine == "auto":
        family = family or ("qwen4" if "qwen4" in path.name.lower() else "")
        if (family in strata_poly.SUPPORTED_FAMILIES and _setting("engine.strata_gate_passed", False)
                and strata_poly.status()[0]):
            options["family"] = family
            return "strata-poly"
        return "llama-server" if _plan_needs_tiering(plan_get) else None
    if engine == "strata-poly" and family:
        options["family"] = family
    return None if engine in ("llama.cpp", "llamacpp") else engine


def provider_for(model_path: Path | str, **options: Any) -> BaseInferenceProvider:
    """
    Construct (but do not load) the right provider for this model file or folder.

    Raises UnsupportedModelFormat for unknown or planned-but-unbuilt formats.

    .gguf engine: `engine=` option, else env PERIDOT_ENGINE, else the "engine.selector" setting
    ("auto" | "llama.cpp" | "llama-server" | "strata-poly" | "basalt"); see _resolve_engine. A tier
    `plan` supplies the flags (llama_flags, or strata_flags for strata-poly). "basalt" (or a .basalt
    path) is only honoured when basalt.status() passes; otherwise it falls back to the auto choice.
    LlamaCppProvider stays the in-process default.
    """
    path = Path(model_path)
    plan = options.pop("plan", None)
    plan_get = (lambda k, d=None: d) if plan is None else (
        plan.get if isinstance(plan, dict) else (lambda k, d=None: getattr(plan, k, d)))
    wanted = options.pop("engine", None)
    if path.suffix.lower() == ".basalt":
        ok, why = basalt.status(path)
        if not ok:
            raise UnsupportedModelFormat(f"basalt pack {path.name} cannot run: {why}")
        return BasaltProvider(path, **options)
    engine = None
    if path.suffix.lower() == ".gguf":
        engine = _resolve_engine(path, wanted, plan_get, options)
        if engine == "basalt":
            pack = _setting("engine.basalt_pack", "")
            ok, why = basalt.status(pack)
            if ok:
                return BasaltProvider(pack, **options)
            logger.warning("basalt selected but unavailable (%s); using auto.", why)
            engine = _resolve_engine(path, "auto", plan_get, options)
        key = "strata_flags" if engine == "strata-poly" else "llama_flags"
        if plan_get(key) and "flags" not in options:
            options["flags"] = list(plan_get(key))
        if engine == "strata-poly" and "family" not in options and (plan_get("model") or {}).get("family"):
            options["family"] = plan_get("model")["family"]
    if engine != "strata-poly":
        options.pop("family", None)
    if engine == "strata-poly":
        return StrataPolyProvider(path, **options)
    if engine == "llama-server":
        return LlamaServerProvider(path, **options)
    if is_hf_model_dir(path):
        return TransformersProvider(path, **options)

    ext = path.suffix.lower()
    if ext == ".safetensors":
        raise UnsupportedModelFormat(
            f"{path.name} is one shard of a Hugging Face model. Select the model's "
            "folder (the one containing config.json), not the .safetensors file."
        )

    provider_cls = EXTENSION_MAP.get(ext)
    if provider_cls is not None:
        return provider_cls(path, **options)

    if ext in _PLANNED:
        raise UnsupportedModelFormat(
            f"{ext} requires {_PLANNED[ext]}, which is not implemented yet. "
            f"Supported now: {', '.join(supported_extensions())}"
        )

    raise UnsupportedModelFormat(
        f"No inference provider for '{ext or path.name}'. "
        f"Supported: {', '.join(supported_extensions())}"
    )
