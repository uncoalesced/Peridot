# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | HARDWARE / BACKEND DETECTION
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
"""
One probe, one dict:  detect_hardware(refresh=False) ->
    {vendor, name, vram_total_gb, vram_free_gb, backend, ram_total_gb, ram_avail_gb,
     nvme, compute_cap}

backend is "cuda" | "rocm" | "vulkan" | "cpu". Every probe is wrapped: a missing NVML,
nvidia-smi, PowerShell or vulkaninfo degrades to the next probe and finally to "cpu".
Units are GiB. Stdlib only (settings is imported lazily).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from core_system import modelfit as _mf

GIB = 1024 ** 3
_IS_WIN = os.name == "nt"
_CC_RE = re.compile(r"^\d+\.\d+$")


def _vendor(name: str) -> str:
    low = name.lower()
    if any(w in low for w in ("nvidia", "geforce", "rtx", "quadro")):
        return "NVIDIA"
    if any(w in low for w in ("amd", "radeon", "advanced micro")):
        return "AMD"
    return "Intel" if "intel" in low else "Unknown"


def _nvml() -> dict:
    import pynvml  # nvidia-ml-py; ImportError when absent
    pynvml.nvmlInit()
    try:
        h = pynvml.nvmlDeviceGetHandleByIndex(0)  # shortcut: GPU 0 only, no multi-GPU pooling
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        name = pynvml.nvmlDeviceGetName(h)
        try:
            cc = "%d.%d" % tuple(pynvml.nvmlDeviceGetCudaComputeCapability(h))
        except Exception:
            cc = None
        return {"name": name.decode() if isinstance(name, bytes) else str(name),
                "vram_total_gb": mem.total / GIB, "vram_free_gb": mem.free / GIB, "compute_cap": cc}
    finally:
        pynvml.nvmlShutdown()


def _smi() -> dict | None:
    for exe in _mf._nvidia_smi_candidates():
        gpus = _mf.parse_nvidia_smi(_mf._run([exe, "--query-gpu=memory.total,memory.free,name",
                                               "--format=csv,noheader,nounits"]))
        if gpus:
            name, total, free = max(gpus, key=lambda g: g[1])
            cc = _mf._run([exe, "--query-gpu=compute_cap", "--format=csv,noheader"]).strip().splitlines()
            cc = cc[0].strip() if cc and _CC_RE.match(cc[0].strip()) else None
            return {"name": name, "vram_total_gb": total, "vram_free_gb": free, "compute_cap": cc}
    return None


def probe_nvidia() -> dict | None:
    """NVML first (~0.1 s vs ~1.7 s for nvidia-smi), nvidia-smi as fallback. None when neither works."""
    for probe in (_nvml, _smi):
        try:
            got = probe()
            if got:
                return got
        except Exception:
            continue
    return None


def parse_vulkaninfo(text: str) -> list[tuple[str, str]]:
    """`vulkaninfo --summary` -> [(deviceName, deviceType)] for real GPUs (software rasterisers dropped)."""
    out, name = [], None
    for line in text.splitlines():
        k, _, v = line.strip().partition("=")
        k, v = k.strip(), v.strip()
        if k == "deviceName":
            name = v
        elif k == "deviceType" and name:
            if "CPU" not in v and "llvmpipe" not in name.lower():
                out.append((name, v))
            name = None
    return out


def _amd_vram_sysfs() -> list[tuple[str, float]]:
    out = []
    for dev in Path("/sys/class/drm").glob("card[0-9]*/device"):
        try:
            if (dev / "vendor").read_text().strip() != "0x1002":
                continue
            out.append(("AMD Radeon", int((dev / "mem_info_vram_total").read_text()) / GIB))
        except (OSError, ValueError):
            continue
    return out


def _other_gpu() -> dict | None:
    """AMD/Intel: Windows registry VRAM (qwMemorySize), Linux sysfs, names from vulkaninfo."""
    cards: list[tuple[str, float]] = []
    if _IS_WIN:
        cards = _mf.parse_windows_registry_vram(_mf._run(["powershell", "-NoProfile", "-Command",
                                                           _mf._WIN_VRAM_PS], 15))
    elif sys.platform.startswith("linux"):
        cards = _amd_vram_sysfs()
    cards = [c for c in cards if c[1] >= 1]  # <1 GiB = iGPU sharing RAM, same rule as modelfit.detect
    vk = []
    if shutil.which("vulkaninfo"):
        vk = parse_vulkaninfo(_mf._run(["vulkaninfo", "--summary"], 15))
    if cards:
        name, vram = max(cards, key=lambda c: c[1])
        return {"name": name, "vram_total_gb": vram, "vram_free_gb": vram}  # free not queryable: assume all
    if vk:
        vk.sort(key=lambda d: "DISCRETE" not in d[1])
        return {"name": vk[0][0], "vram_total_gb": 0.0, "vram_free_gb": 0.0}  # Vulkan device, VRAM unknown
    return None


def _probe_nvme():
    """True/False when known, None when it cannot be told. Never raises."""
    try:
        if _IS_WIN:
            out = _mf._run(["powershell", "-NoProfile", "-Command",
                            "(Get-PhysicalDisk | Where-Object BusType -eq 'NVMe' | Measure-Object).Count"], 15).strip()
            return int(out) > 0 if out.isdigit() else None
        if sys.platform.startswith("linux"):
            return any(Path("/sys/block").glob("nvme*"))
    except Exception:
        pass
    return None


def _store_backend(backend: str) -> None:
    try:
        from core_system import settings
        if settings.get("hardware.backend") != backend:
            settings.update({"hardware.backend": backend})
    except Exception:
        pass


def _detect() -> dict:
    hw = {"vendor": "none", "name": "", "vram_total_gb": 0.0, "vram_free_gb": 0.0, "backend": "cpu",
          "ram_total_gb": 0.0, "ram_avail_gb": 0.0, "nvme": None, "compute_cap": None}
    try:
        legacy = _mf.Hardware()
        _mf._ram(legacy)
        hw["ram_total_gb"], hw["ram_avail_gb"] = legacy.ram_gb, legacy.ram_avail_gb
    except Exception:
        pass
    gpu, cuda = None, False
    try:
        gpu = probe_nvidia()
        cuda = gpu is not None
        if gpu is None:
            gpu = _other_gpu()
    except Exception:
        gpu = None
    if gpu:
        hw.update(name=gpu["name"], vram_total_gb=gpu["vram_total_gb"], vram_free_gb=gpu["vram_free_gb"],
                  compute_cap=gpu.get("compute_cap"), vendor=_vendor(gpu["name"]))
        if cuda:
            hw["backend"] = "cuda"
        elif hw["vendor"] == "AMD" and sys.platform.startswith("linux") and shutil.which("rocm-smi"):
            hw["backend"] = "rocm"
        else:
            hw["backend"] = "vulkan"
    hw["nvme"] = _probe_nvme()
    _store_backend(hw["backend"])
    return hw


@lru_cache(maxsize=1)
def _cached() -> dict:
    return _detect()


def detect_hardware(refresh: bool = False) -> dict:
    """Cached hardware dict (a copy). refresh=True re-probes, e.g. to re-read free VRAM."""
    if refresh:
        _cached.cache_clear()
    return dict(_cached())
