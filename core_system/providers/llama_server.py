# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | LLAMA-SERVER CHILD-PROCESS PROVIDER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
GGUF inference through a `llama-server` child process.

Unlike LlamaCppProvider (in-process), unload() kills the whole process tree, so
VRAM is genuinely returned. Used for tiered models (partial offload flags come
from the tier planner) and for model swapping.

The child binds 127.0.0.1 on a random free port; we speak OpenAI
/v1/chat/completions (SSE) and /health. Child lifetime ideas are ported from
basalt (MIT): job-object lifeline, bounded output drain.
"""

from __future__ import annotations

import atexit
import collections
import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import requests

from core_system.providers.base import (
    BaseInferenceProvider,
    ProviderCapabilities,
    ProviderLoadError,
    GenerationResult,
)

logger = logging.getLogger("Peridot-Provider-LlamaServer")

from core_system.paths import DATA_DIR  # noqa: E402
ROOT = DATA_DIR  # tools/ and storage/ live in the data dir
DEFAULT_BIN = ROOT / "tools" / "llama-server" / "llama-server.exe"
_OFF = {"off", "none", "false", "0", "disabled"}

_live: set[int] = set()  # pids to reap at interpreter exit (non-Windows lifeline)


def _kill_tree(pid: int) -> bool:
    # Reuse the relay's psutil helper (lazy: relay imports config).
    from core_system.invocation.relay import kill_proc_tree
    return kill_proc_tree(pid)


@atexit.register
def _reap_all() -> None:
    for pid in list(_live):
        try:
            _kill_tree(pid)
        except Exception:
            pass


_job: Any = None
_job_lock = threading.Lock()


def _contain(proc: subprocess.Popen) -> bool:
    """Windows lifeline: kill-on-close job object, so the child dies if Peridot does.
    Idea from basalt serve/engine/lifeline.py. False (harmlessly) when unavailable."""
    global _job
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD), ("IoCounters", ctypes.c_ulonglong * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        with _job_lock:
            if _job is None:
                job = k32.CreateJobObjectW(None, None)
                if not job:
                    return False
                info = Limits()
                info.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                    return False
                _job = job
        return bool(k32.AssignProcessToJobObject(_job, int(proc._handle)))
    except (AttributeError, OSError, ValueError):
        return False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LlamaServerProvider(BaseInferenceProvider):
    """GGUF inference via a supervised llama-server child process."""

    ENGINE = "llama-server"

    def __init__(
        self,
        model_path: Path | str,
        flags: list[str] | None = None,
        n_ctx: int = 4096,
        command: list[str] | None = None,
        idle_minutes: float | None = None,
        startup_timeout: float = 180.0,
        supports_thinking: bool = False,
        supports_vision: bool = False,
        **engine_options: Any,
    ):
        super().__init__(model_path, **engine_options)  # llama-cpp-python-only knobs are ignored
        self.flags = [str(f) for f in (flags or [])]
        self.n_ctx = n_ctx
        # `command` replaces the binary (tests inject a fake server; flags are appended).
        self._command = list(command) if command else None
        if idle_minutes is None:
            idle_minutes = float(os.environ.get("LLAMA_SERVER_IDLE_MIN", "15"))
        self.idle_minutes = idle_minutes
        self.startup_timeout = startup_timeout
        self._supports_thinking = supports_thinking
        self._supports_vision = supports_vision
        self._proc: subprocess.Popen | None = None
        self._port: int | None = None
        self._lock = threading.Lock()  # serializes load/generate/unload
        self._timer: threading.Timer | None = None
        self._tail: collections.deque[str] = collections.deque(maxlen=60)
        self._last_finish_reason: str | None = None

    # --- command assembly ----------------------------------------------------

    def _binary(self) -> list[str]:
        if self._command:
            return self._command
        exe = Path(os.environ.get("LLAMA_SERVER_BIN") or DEFAULT_BIN)
        if not exe.is_file():
            raise ProviderLoadError(
                f"llama-server not found at {exe}. Install it: place llama-server.exe (a llama.cpp "
                f"release build) in {DEFAULT_BIN.parent}, or set LLAMA_SERVER_BIN to its full path."
            )
        return [str(exe)]

    def build_command(self, port: int) -> list[str]:
        cmd = [*self._binary(), "-m", str(self.model_path)]
        if not any(f in self.flags for f in ("-c", "--ctx-size")):
            cmd += ["-c", str(self.n_ctx)]
        # Host/port last and always ours: the planner cannot expose the server.
        cmd += [*self.flags, "--host", "127.0.0.1", "--port", str(port)]
        return cmd

    # --- lifecycle -----------------------------------------------------------

    def load(self) -> None:
        with self._lock:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._loaded and self._proc is not None and self._proc.poll() is None:
            return
        self._cleanup_locked()
        if not self.model_path.exists():
            raise ProviderLoadError(f"Model file not found: {self.model_path}")
        port = _free_port()
        cmd = self.build_command(port)
        logger.info("Starting llama-server: %s", " ".join(cmd))
        self._tail.clear()
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            raise ProviderLoadError(f"Could not start llama-server: {e}") from e
        _contain(proc)
        _live.add(proc.pid)
        self._proc, self._port = proc, port
        # Drain into a bounded ring so a chatty child can never block on a full pipe.
        threading.Thread(target=self._drain, args=(proc,), daemon=True, name="llama-server-drain").start()

        deadline = time.monotonic() + self.startup_timeout
        while True:
            if proc.poll() is not None:
                self._fail(f"llama-server exited during startup (code {proc.returncode})")
            try:
                if requests.get(self._url("/health"), timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                pass  # not listening yet / 503 while the model loads
            if time.monotonic() > deadline:
                self._fail(f"llama-server not healthy after {self.startup_timeout:.0f}s")
            time.sleep(0.1)
        self._loaded = True
        self._arm_idle()

    def _fail(self, msg: str) -> None:
        time.sleep(0.2)  # let the drain thread catch the last stderr lines
        tail = "\n".join(self._tail)
        self._cleanup_locked()
        raise ProviderLoadError(f"{msg}.\n--- last output ---\n{tail}" if tail else msg)

    def _drain(self, proc: subprocess.Popen) -> None:
        try:
            for line in iter(proc.stdout.readline, b""):
                self._tail.append(line.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass

    def _cleanup_locked(self) -> None:
        proc, self._proc, self._loaded = self._proc, None, False
        self._cancel_idle()
        if proc is None:
            return
        _kill_tree(proc.pid)
        _live.discard(proc.pid)
        try:
            proc.stdout.close()
        except Exception:
            pass

    def unload(self) -> None:
        with self._lock:
            self._cleanup_locked()

    # --- idle unload ---------------------------------------------------------

    def _cancel_idle(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _arm_idle(self) -> None:
        self._cancel_idle()
        if self.idle_minutes and self.idle_minutes > 0:
            self._timer = threading.Timer(self.idle_minutes * 60, self._idle_fire)
            self._timer.daemon = True
            self._timer.start()

    def _idle_fire(self) -> None:
        if not self._lock.acquire(blocking=False):  # mid-generation: not idle after all
            self._arm_idle()
            return
        try:
            logger.info("llama-server idle for %s min; unloading.", self.idle_minutes)
            self._cleanup_locked()
        finally:
            self._lock.release()

    # --- inference -----------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self._port}{path}"

    def tokenize(self, text: str) -> list[int]:
        if not self._loaded:
            raise ProviderLoadError("tokenize() called before load().")
        try:
            r = requests.post(self._url("/tokenize"), json={"content": text}, timeout=30)
            r.raise_for_status()
            return list(r.json()["tokens"])
        except (requests.RequestException, KeyError, ValueError) as e:
            raise ProviderLoadError(f"llama-server tokenize failed: {e}") from e

    def build_payload(self, prompt: str, **params: Any) -> dict[str, Any]:
        tools = params.get("tools")
        payload: dict[str, Any] = {
            "stream": True,
            "cache_prompt": True,
            "max_tokens": params.get("max_tokens", 512),
            "temperature": params.get("temperature", 0.1),
            "top_p": params.get("top_p", 0.9),
            "top_k": params.get("top_k", 40),
            "repeat_penalty": params.get("repeat_penalty", 1.0 if tools else 1.1),
        }
        if params.get("presence_penalty") is not None:
            payload["presence_penalty"] = params["presence_penalty"]
        if params.get("stop"):
            payload["stop"] = params["stop"]
        if not params.get("messages"):
            # server.py hands over a prompt already rendered by prompting/builder.py (ChatML + think
            # seed); /v1/completions sends it as-is, chat completions would template it a second time.
            payload["prompt"] = prompt
            return payload
        payload["messages"] = params["messages"]
        if tools:
            payload["tools"] = tools
        effort = params.get("reasoning_effort")
        if effort is not None:
            if effort is False or str(effort).lower() in _OFF:
                # A bare reasoning_effort="off" makes llama-server answer HTTP 500.
                payload["chat_template_kwargs"] = {"enable_thinking": False}
            else:
                payload["reasoning_effort"] = effort
        return payload

    def generate(self, prompt: str, **params: Any) -> GenerationResult:
        if not self._loaded or (self._proc is not None and self._proc.poll() is not None):
            self.load()  # transparent reload after idle unload / child death
        result = super().generate(prompt, **params)
        if self._last_finish_reason:
            result.finish_reason = self._last_finish_reason
        return result

    def generate_stream(self, prompt: str, **params: Any) -> Iterator[str]:
        payload = self.build_payload(prompt, **params)
        with self._lock:
            if not self._loaded or self._proc is None or self._proc.poll() is not None:
                self._start_locked()
            self._cancel_idle()
            self._last_finish_reason = None
            try:
                endpoint = "/v1/chat/completions" if "messages" in payload else "/v1/completions"
                with requests.post(self._url(endpoint), json=payload,
                                   stream=True, timeout=(5, 600)) as r:
                    if r.status_code != 200:
                        raise ProviderLoadError(f"llama-server HTTP {r.status_code}: {r.text[:300]}")
                    for line in r.iter_lines():
                        if not line.startswith(b"data:"):
                            continue
                        data = line[5:].strip()
                        if data == b"[DONE]":
                            break
                        choice = (json.loads(data).get("choices") or [{}])[0]
                        if choice.get("finish_reason"):
                            self._last_finish_reason = choice["finish_reason"]
                        text = (choice.get("delta") or {}).get("content") or choice.get("text")
                        if text:
                            yield text
            except requests.RequestException as e:
                tail = "\n".join(list(self._tail)[-10:])
                raise ProviderLoadError(f"llama-server request failed: {e}\n{tail}") from e
            finally:
                if self._loaded:
                    self._arm_idle()

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            engine=self.ENGINE,
            context_window=self.n_ctx,
            supports_thinking=self._supports_thinking,
            supports_vision=self._supports_vision,
            supports_streaming=True,
        )
