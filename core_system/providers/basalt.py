# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | BASALT EXTERNAL-ENGINE PROVIDER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
Optional external engine: basalt (MIT, Jesus Gulfo) running a `.basalt` pack.

`basalt serve PACK.basalt` starts basalt's own Python 3.12+ server (serve/) as a child of the
compiled engine and speaks the OpenAI API (/health, /v1/chat/completions SSE), so supervision is
inherited from LlamaServerProvider. Local only: we always pass `--host 127.0.0.1`, never an API
key, and refuse every flag that could widen exposure (host, allowed-host, cors-origin, api-key,
config files). Only a short allowlist of engine flags is forwarded.

    BASALT_BIN      the compiled `basalt` (default tools/basalt/build/basalt[.exe])
    BASALT_PYTHON   Python 3.12+ for the server, passed as `--python` (else basalt uses the .venv beside it)

Gate (provider_for never selects basalt unless all hold): GPU compute capability >= 12.0
(Blackwell), the binary exists, and a .basalt pack is configured (settings `engine.basalt_pack`).
Packs (e.g. jesdga/Qwen4-35B-A3B-Basalt, ~32 GB) are NOT downloaded by Peridot.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from core_system.providers.base import ProviderLoadError
from core_system.providers.llama_server import LlamaServerProvider

logger = logging.getLogger("Peridot-Provider-Basalt")

from core_system.paths import DATA_DIR  # noqa: E402
ROOT = DATA_DIR  # tools/ and storage/ live in the data dir
MIN_CC = 12.0
_EXE = "basalt.exe" if os.name == "nt" else "basalt"
# Flags taking a value / switches we forward (docs/configuration/index.md). Everything else is dropped.
_VALUE_FLAGS = {"--kv", "--max-context", "--ple-io", "--max-running", "--idle-unload"}
_SWITCHES = {"--fit-max-tokens"}


def bin_path() -> Path:
    return Path(os.environ.get("BASALT_BIN") or ROOT / "tools" / "basalt" / "build" / _EXE)


def compute_cap() -> float | None:
    try:
        from core_system import hardware
        cc = hardware.detect_hardware().get("compute_cap")
    except Exception:
        cc = None
    if cc is None:  # hardware module absent or blind: ask nvidia-smi directly
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            cc = out[0].strip() if out else None
        except (OSError, subprocess.SubprocessError):
            cc = None
    try:
        return float(cc)
    except (TypeError, ValueError):
        return None


def configured_pack() -> str:
    try:
        from core_system import settings
        return settings.get("engine.basalt_pack")
    except Exception:
        return ""


def status(pack: Path | str | None = None) -> tuple[bool, str]:
    """(usable, why). Order matters: the GPU gate is reported first so Settings explains it."""
    cc = compute_cap()
    if cc is None or cc < MIN_CC:
        return False, (f"not supported on this GPU (needs compute capability >= {MIN_CC}, Blackwell; "
                       f"found {cc if cc is not None else 'none'})")
    if not bin_path().is_file():
        return False, f"missing: {bin_path()} (build mirror/basalt, or set BASALT_BIN)"
    pack = str(pack or configured_pack() or "")
    if not pack.lower().endswith(".basalt"):
        return False, ("no .basalt pack configured (settings engine.basalt_pack). Peridot does not download "
                       "packs; e.g. jesdga/Qwen4-35B-A3B-Basalt is ~32 GB.")
    if not Path(pack).is_file():
        return False, f"pack file not found: {pack}"
    return True, f"ready: {bin_path()} with {Path(pack).name}"


def safe_flags(flags) -> list[str]:
    """Keep only allowlisted engine flags; anything touching host/keys/config is silently refused."""
    out, it = [], iter([str(f) for f in (flags or [])])
    for f in it:
        if f in _VALUE_FLAGS:
            v = next(it, None)
            if v is not None and not v.startswith("--"):
                out += [f, v]
        elif f in _SWITCHES:
            out.append(f)
        else:
            logger.warning("basalt: refusing flag %s", f)
    return out


class BasaltProvider(LlamaServerProvider):
    """`basalt serve PACK` on 127.0.0.1, supervised like llama-server."""

    ENGINE = "basalt"

    def __init__(self, model_path, flags=None, n_ctx: int = 8192, startup_timeout: float = 900.0, **kw):
        super().__init__(model_path, flags=safe_flags(flags), n_ctx=n_ctx,
                         startup_timeout=startup_timeout, **kw)

    def build_command(self, port: int) -> list[str]:
        if self._command:  # tests inject a fake server
            return super().build_command(port)
        ok, why = status(self.model_path)
        if not ok:
            raise ProviderLoadError(f"basalt is not available: {why}")
        cmd = [str(bin_path()), "serve", str(self.model_path)]
        if os.environ.get("BASALT_PYTHON"):
            cmd += ["--python", os.environ["BASALT_PYTHON"]]
        if "--max-context" not in self.flags:
            cmd += ["--max-context", str(self.n_ctx)]
        # Host/port last and always ours (loopback only, no API key).
        return cmd + [*self.flags, "--host", "127.0.0.1", "--port", str(port)]
