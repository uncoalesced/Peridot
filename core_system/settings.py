# -----------------------------------------------------------------------------
# PERIDOT SETTINGS STORE | Persistent Runtime Preferences (v1.6.0)
# Copyright (C) 2026 uncoalesced
#
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
# Flat dotted keys in storage/settings.json. Every key must exist in DEFAULTS
# and keep the default's type; a missing or corrupt file degrades to defaults.

import copy
import contextlib
import json
import os
import threading
import time
from pathlib import Path

from config import STORAGE_PATH

from core_system.audit import ghost

DEFAULTS = {
    "extensions.model_invoke": True,
    "web.enabled": True,
    "web.searxng_url": "",
    "allow.folders": [],
    "invocation.idle_unload_s": 300,
    "invocation.review_timeout_s": 120,
    # /invoke privacy gates (v1.6.1): the server never returns a raw answer for
    # return_mode "full" unless allow_full, and never lets a delegated job
    # write files unless allow_writes.
    "invoke.allow_full": False,
    "invoke.allow_writes": False,
    "plugins.approved": {},
    "model.active": "",
    # Detected by core_system.hardware ("cuda" | "rocm" | "vulkan" | "cpu"); "" until first probe.
    "hardware.backend": "",
    # Engine selector (core_system.providers.provider_for): auto | llama.cpp | llama-server | strata-poly | basalt.
    # auto = strata-poly for supported families once the B0 benchmark sets strata_gate_passed and the binary
    # is installed; else in-process llama.cpp, or llama-server for tier plans. basalt needs a .basalt pack.
    "engine.selector": "auto",
    "engine.strata_gate_passed": False,
    "engine.basalt_pack": "",
    # Qwen4 sampling presets (B6): thinking 1.0/0.95/top_k 20, plain 0.7/0.8 + presence 1.5, tool steps 0.2.
    # Applied only when the loaded model's file name says Qwen4; off = the config.py TEMPERATURE/TOP_P values.
    "sampling.qwen4_presets": True,
    # Model picker (modelfit.recommend): offer non-commercial / unknown-licence models (e.g. cc-by-nc).
    "models.allow_noncommercial": False,
    # Tier planner (B8): use tools/peridot-ctl(.exe) when present; any failure falls back to the Python planner.
    "tiering.rust_ctl": True,
    # Interactive '/' slash command autocomplete popup in the UI chat box.
    "ui.slash_menu": True,
    # Computer use (core_system/computer): scaffold only in v1.6.0, off.
    "computer.enabled": False,
    "computer.require_approval": True,
    "computer.allowed_apps": [],
    "computer.max_actions_per_turn": 25,
}

_path = Path(STORAGE_PATH) / "settings.json"
_lock = threading.Lock()
_cache = {"mtime": None, "data": {}}


def _warn(msg):
    try:
        ghost.warning(msg)
    except Exception:
        pass


def set_path(path):
    """Point the store at another file (tests)."""
    global _path
    with _lock:
        _path = Path(path)
        _cache["mtime"] = None
        _cache["data"] = {}


def _load():
    """Return the on-disk dict, re-reading only when mtime changes."""
    try:
        mtime = _path.stat().st_mtime_ns
    except OSError:
        return {}
    if mtime == _cache["mtime"]:
        return _cache["data"]
    try:
        data = json.loads(_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings root is not an object")
    except Exception as e:
        _warn(f"[SETTINGS] Unreadable {_path.name}, using defaults: {e}")
        data = {}
    # Drop unknown or mistyped keys so a hand-edited file cannot poison callers.
    data = {k: v for k, v in data.items() if k in DEFAULTS and _type_ok(k, v)}
    _cache["mtime"], _cache["data"] = mtime, data
    return data


def _type_ok(key, value):
    want = type(DEFAULTS[key])
    # bool is a subclass of int; keep them distinct both ways.
    if isinstance(value, bool) != (want is bool):
        return False
    return isinstance(value, want)


def all():  # shadows the builtin by contract; callers use settings.all()
    with _lock:
        merged = copy.deepcopy(DEFAULTS)
        merged.update(copy.deepcopy(_load()))
        return merged


def get(key):
    if key not in DEFAULTS:
        raise ValueError(f"Unknown setting: {key}")
    with _lock:
        return copy.deepcopy(_load().get(key, DEFAULTS[key]))


@contextlib.contextmanager
def _cross_process_lock(timeout_s: float = 5.0):
    """Serialize settings.json writes across UI and server processes via O_EXCL."""
    lock_path = _path.with_suffix(_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    fd = None
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            lock_path.unlink(missing_ok=True)
            deadline = time.monotonic() + timeout_s
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        lock_path.unlink(missing_ok=True)


def update(changes):
    if not isinstance(changes, dict):
        raise ValueError("Settings update must be an object")
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError(f"Unknown setting: {key}")
        if not _type_ok(key, value):
            raise ValueError(f"Setting {key} expects {type(DEFAULTS[key]).__name__}")
    with _lock:
        with _cross_process_lock():
            _cache["mtime"] = None
            data = dict(_load())
            data.update(changes)
            _path.parent.mkdir(parents=True, exist_ok=True)
            tmp = _path.with_suffix(_path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, _path)
            _cache["mtime"] = None  # force a re-read on next access
    return all()
