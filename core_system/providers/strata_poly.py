# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | STRATA-POLY (POLYSTRATA) PROVIDER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
GGUF inference through PolyStrata's `strata-poly` engine (MIT, simplexai-labs/PolyStrata).

Supervision (spawn, /health probe, SSE streaming, lock, idle unload, job-object lifeline) is
inherited from LlamaServerProvider; only the command differs.

IMPORTANT: `strata-poly --serve` is PolyStrata's internal line protocol, not HTTP. The OpenAI API
is PolyStrata's own Python front end (terminal/serve/server.py, `--engine strata --config X.json`),
which launches strata-poly itself. So the command is that server, bound to 127.0.0.1 on a random
port, with a generated run config {exe, args, tokenizer, model_name}. All paths are overridable:

    STRATA_POLY_HOME       folder holding strata-poly(.exe) [+ terminal/]   (default tools/strata-poly)
    STRATA_POLY_BIN        the engine binary
    STRATA_POLY_SERVER     terminal/serve/server.py
    STRATA_POLY_TOKENIZER  the model's tokenizer folder (default: extracted from the GGUF on first load)
    STRATA_POLY_PYTHON     interpreter for the server

Memory: Peridot never passes --lock-experts / mlock flags; PolyStrata's own RAM admission decides.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from core_system.providers.base import ProviderLoadError
from core_system.providers.llama_server import LlamaServerProvider, _contain, _kill_tree

logger = logging.getLogger("Peridot-Provider-StrataPoly")

from core_system.paths import DATA_DIR  # noqa: E402
ROOT = DATA_DIR  # tools/ and storage/ live in the data dir
STORAGE = ROOT / "storage"
SUPPORTED_FAMILIES = {"qwen4", "qwen4exp"}
_NEVER = ("--lock-experts", "--mlock", "--no-mmap")  # RAM-pinning flags we refuse to forward
_EXE = "strata-poly.exe" if os.name == "nt" else "strata-poly"


def home() -> Path:
    return Path(os.environ.get("STRATA_POLY_HOME") or ROOT / "tools" / "strata-poly")


def exe_path() -> Path:
    return Path(os.environ.get("STRATA_POLY_BIN") or home() / _EXE)


def server_path() -> Path:
    return Path(os.environ.get("STRATA_POLY_SERVER") or home() / "terminal" / "serve" / "server.py")


def _stem(model_path: Path | str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(model_path).stem)


def tokenizer_dir(model_path: Path | str | None = None) -> Path:
    """STRATA_POLY_TOKENIZER, else one folder per model (a tokenizer from another model would be wrong)."""
    env = os.environ.get("STRATA_POLY_TOKENIZER")
    if env:
        return Path(env)
    if model_path is None:
        return home() / "tokenizer"
    return home() / "tokenizers" / _stem(model_path) / "tokenizer"


def ensure_tokenizer(model_path: Path | str, timeout: float = 600.0) -> Path:
    """The model's tokenizer folder, extracted from the GGUF's own metadata on first use.

    Uses PolyStrata's terminal/tools/strata_tokenizer.py (shipped with the front end); local only.
    vocab.json is written last by that tool, so it marks a complete folder.
    """
    tok = tokenizer_dir(model_path)
    if (tok / "vocab.json").is_file():
        return tok
    if os.environ.get("STRATA_POLY_TOKENIZER"):
        raise ProviderLoadError(f"strata-poly tokenizer folder is incomplete: {tok} (no vocab.json).")
    tool = server_path().parents[1] / "tools" / "strata_tokenizer.py"
    if not tool.is_file():
        raise ProviderLoadError(f"strata-poly needs the model's tokenizer, and the extractor is missing: {tool} "
                                "(reinstall the engine, or set STRATA_POLY_TOKENIZER).")
    creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        done = subprocess.run([python_path(), str(tool), "--gguf", str(model_path), "--out", str(tok.parent)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, creationflags=creation)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProviderLoadError(f"strata-poly tokenizer extraction failed: {e}") from e
    if done.returncode != 0 or not (tok / "vocab.json").is_file():
        raise ProviderLoadError(f"strata-poly tokenizer extraction failed (code {done.returncode}): "
                                f"{(done.stderr or done.stdout)[-400:]}")
    return tok


def python_path() -> str:
    env = os.environ.get("STRATA_POLY_PYTHON")
    if env:
        return env
    venv = home() / "terminal" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(venv) if venv.is_file() else sys.executable


def status() -> tuple[bool, str]:
    """(usable, human reason). Usable needs the engine binary AND PolyStrata's server front end."""
    if not exe_path().is_file():
        return False, f"missing: {exe_path()} (use Install engine)"
    if not server_path().is_file():
        return False, (f"engine installed, but the OpenAI front end is missing: {server_path()} "
                       "(PolyStrata's terminal/serve/server.py; set STRATA_POLY_SERVER or STRATA_POLY_HOME)")
    return True, f"installed: {exe_path()}"


def profile_path(model_path: Path | str) -> Path:
    return STORAGE / f"expert-profile-{_stem(model_path)}.bin"


def translate_flags(flags: list[str], profile: Path | None) -> tuple[list[str], str | None]:
    """Planner `strata_flags` -> real strata-poly flags (+ the family they named).

    The planner emits installer-style flags that the engine rejects ("unknown option"): `--family X`
    is setup.py's, and `--vram-pool` takes no value. A bare `--expert-profile` gets our storage path.
    """
    out: list[str] = []
    family = None
    it = iter([str(f) for f in flags])
    for f in it:
        if f == "--family":
            family = next(it, None)
        elif f == "--vram-pool":
            out.append(f)  # a MiB value after it (planner style) is dropped below
        elif f in _NEVER:
            continue
        elif f == "--expert-profile":
            if profile is not None:
                out += [f, str(profile)]
        elif out and out[-1] == "--vram-pool" and f.isdigit():
            continue
        else:
            out.append(f)
    return out, family


_TURN = re.compile(r"<\|im_start\|>(system|user|assistant|tool)\n(.*?)<\|im_end\|>\n?", re.S)


def chatml_to_messages(prompt: str) -> tuple[list[dict], bool | None]:
    """Peridot renders ChatML itself; PolyStrata's server has no raw /v1/completions, only messages.

    Returns (messages, thinking): thinking is False for an empty `<think></think>` seed after the
    open assistant turn, True for an open `<think>`, None when the prompt says nothing.
    shortcut: any other text the seed pre-fills into the assistant turn is dropped; upgrade if a
    builder ever relies on a partial answer.
    """
    msgs, end = [], 0
    for m in _TURN.finditer(prompt):
        msgs.append({"role": m.group(1), "content": m.group(2)})
        end = m.end()
    if not msgs:
        return [{"role": "user", "content": prompt}], None
    seed = prompt[end:]
    if not seed.startswith("<|im_start|>assistant\n"):
        return msgs, None
    seed = seed[len("<|im_start|>assistant\n"):]
    if "<think>" not in seed:
        return msgs, None
    after = seed.split("<think>", 1)[1]
    if "</think>" in after:
        return msgs, False if not after.split("</think>", 1)[0].strip() else None
    return msgs, True


class StrataPolyProvider(LlamaServerProvider):
    """strata-poly behind PolyStrata's OpenAI server, supervised like llama-server."""

    ENGINE = "strata-poly"

    def __init__(self, model_path, flags=None, n_ctx: int = 8192, family: str = "qwen4",
                 startup_timeout: float = 900.0, **kw):
        super().__init__(model_path, flags=flags, n_ctx=n_ctx, startup_timeout=startup_timeout, **kw)
        self.family = family
        self._cfg: Path | None = None
        self._tok = None

    def tokenize(self, text: str) -> list[int]:
        """Local: PolyStrata's server has no /tokenize. Same BPE the engine uses (the model's own folder)."""
        if self._tok is None:
            tools = str(server_path().parents[1] / "tools")
            if tools not in sys.path:
                sys.path.insert(0, tools)
            try:
                from strata_tokenizer import Tokenizer
            except ImportError as e:
                raise ProviderLoadError(f"strata-poly tokenizer module missing under {tools}: {e}") from e
            self._tok = Tokenizer.from_dir(ensure_tokenizer(self.model_path))
        return list(self._tok.encode(text))

    def build_payload(self, prompt: str, **params) -> dict:
        if not params.get("messages"):
            msgs, thinking = chatml_to_messages(prompt)
            params = {**params, "messages": msgs}
            if thinking is False and params.get("reasoning_effort") is None:
                params["reasoning_effort"] = "off"  # parent maps it to enable_thinking=false
        return super().build_payload(prompt, **params)

    @property
    def profile_path(self) -> Path:
        return profile_path(self.model_path)

    def engine_args(self, with_profile: bool = True) -> list[str]:
        flags, fam = translate_flags(self.flags, self.profile_path if with_profile else None)
        self.family = fam or self.family
        return ["--model", str(self.model_path), "--max-context", str(self.n_ctx), *flags]

    def build_command(self, port: int) -> list[str]:
        if self._command:  # tests inject a fake server
            return super().build_command(port)
        ok, why = status()
        if not ok:
            raise ProviderLoadError(f"strata-poly is not available: {why}")
        tok = ensure_tokenizer(self.model_path)
        STORAGE.mkdir(parents=True, exist_ok=True)
        self._cfg = STORAGE / f"strata-poly-run-{port}.json"
        self._cfg.write_text(json.dumps({
            "exe": str(exe_path()), "args": self.engine_args(), "cwd": str(home()),
            "tokenizer": str(tok), "model_name": self.model_path.stem,
            "host": "127.0.0.1", "port": port,
        }, indent=2), encoding="utf-8")
        # --host/--port last and ours, as in llama-server: nothing the planner says can expose it.
        return [python_path(), str(server_path()), "--engine", "strata", "--config", str(self._cfg),
                "--host", "127.0.0.1", "--port", str(port)]

    def _cleanup_locked(self) -> None:
        super()._cleanup_locked()
        if self._cfg is not None:
            self._cfg.unlink(missing_ok=True)
            self._cfg = None

    # --- first-run expert profiling -------------------------------------------

    def profile_experts(self, progress: Callable[[str], None] | None = None, timeout: float = 3600.0,
                        max_new: int = 256) -> Path:
        """One-shot engine run that records which experts the model routes to, so the VRAM tier can
        start with the right ones. Writes storage/expert-profile-<model>.bin; skipped if it exists.

        shortcut: drives the engine with a fixed synthetic token prompt (`--tokens`), not real chats;
        upgrade by replaying a typical conversation (strata-poly --dump-routing + tools/make_profile.py).
        """
        say = progress or (lambda _t: None)
        final = self.profile_path
        if final.is_file():
            say(f"expert profile already present: {final.name}")
            return final
        _, why = status()
        if not exe_path().is_file():
            raise ProviderLoadError(f"strata-poly is not available: {why}")
        if not self.model_path.exists():
            raise ProviderLoadError(f"Model file not found: {self.model_path}")
        self.unload()  # the profiling run needs the VRAM the server would hold
        STORAGE.mkdir(parents=True, exist_ok=True)
        part = final.with_name(final.name + ".part")
        part.unlink(missing_ok=True)
        flags, _ = translate_flags(self.flags, None)
        cmd = [str(exe_path()), "--model", str(self.model_path), "--max-context", "1024", *flags,
               "--tokens", ",".join(str(i) for i in range(1000, 1128)), "--max-new", str(max_new),
               "--expert-profile", str(part)]
        say("profiling experts (first run only)...")
        creation = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, creationflags=creation)
        except OSError as e:
            raise ProviderLoadError(f"Could not start strata-poly for profiling: {e}") from e
        _contain(proc)
        timer = threading.Timer(timeout, _kill_tree, args=(proc.pid,))
        timer.daemon = True
        timer.start()
        tail: list[str] = []
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                tail = (tail + [line])[-20:]
                if line:
                    say(line)
            rc = proc.wait()
        finally:
            timer.cancel()
            _kill_tree(proc.pid)
        if rc != 0 or not part.is_file() or part.stat().st_size == 0:
            part.unlink(missing_ok=True)
            raise ProviderLoadError(f"expert profiling failed (code {rc}).\n" + "\n".join(tail))
        os.replace(part, final)
        say(f"expert profile written: {final.name}")
        return final
