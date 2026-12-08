import sys
import types

import pytest

from core_system import hardware as hwmod
from core_system import modelfit as mf
from core_system import settings

SMI = "8151, 7827, NVIDIA GeForce RTX 5050 Laptop GPU\n"
REG = "Microsoft Basic Display Adapter|0\nAMD Radeon RX 7600|8573157376\n"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    old = settings._path
    settings.set_path(tmp_path / "settings.json")  # detect stores hardware.backend
    hwmod._cached.cache_clear()
    monkeypatch.setattr(hwmod, "_probe_nvme", lambda: None)
    monkeypatch.setattr(hwmod.shutil, "which", lambda *_: None)
    yield
    hwmod._cached.cache_clear()
    settings.set_path(old)


def no_nvml(monkeypatch):
    monkeypatch.setitem(sys.modules, "pynvml", None)  # `import pynvml` -> ImportError


def test_no_nvml_no_smi_falls_back_to_cpu(monkeypatch):
    no_nvml(monkeypatch)
    monkeypatch.setattr(hwmod._mf, "_run", lambda *a, **k: "")
    hw = hwmod.detect_hardware()
    assert hw["backend"] in ("vulkan", "cpu") and hw["backend"] == "cpu"
    assert hw["vram_total_gb"] == 0 and hw["compute_cap"] is None
    assert set(hw) == {"vendor", "name", "vram_total_gb", "vram_free_gb", "backend", "ram_total_gb",
                       "ram_avail_gb", "nvme", "compute_cap"}


def test_every_probe_raising_still_returns(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("probe exploded")
    no_nvml(monkeypatch)
    monkeypatch.setattr(hwmod._mf, "_run", boom)
    monkeypatch.setattr(hwmod._mf, "_ram", boom)
    assert hwmod.detect_hardware()["backend"] == "cpu"


def test_amd_registry_is_vulkan(monkeypatch):
    no_nvml(monkeypatch)
    monkeypatch.setattr(hwmod, "_IS_WIN", True)
    monkeypatch.setattr(hwmod._mf, "_run", lambda cmd, *a, **k: REG if cmd[0] == "powershell" else "")
    hw = hwmod.detect_hardware()
    assert hw["vendor"] == "AMD" and hw["backend"] == "vulkan"
    assert hw["vram_total_gb"] == pytest.approx(8573157376 / 1024 ** 3)
    assert settings.get("hardware.backend") == "vulkan"


def test_vulkaninfo_names_a_gpu_without_vram(monkeypatch):
    no_nvml(monkeypatch)
    monkeypatch.setattr(hwmod, "_IS_WIN", False)
    monkeypatch.setattr(hwmod.sys, "platform", "darwin")
    monkeypatch.setattr(hwmod.shutil, "which", lambda *_: "vulkaninfo")
    out = ("deviceName = llvmpipe\ndeviceType = PHYSICAL_DEVICE_TYPE_CPU\n"
           "deviceName = AMD Radeon RX 7600\ndeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n")
    monkeypatch.setattr(hwmod._mf, "_run", lambda cmd, *a, **k: out if cmd[0] == "vulkaninfo" else "")
    hw = hwmod.detect_hardware()
    assert hw["vendor"] == "AMD" and hw["backend"] == "vulkan" and hw["vram_total_gb"] == 0


def test_nvml_gives_cuda_and_compute_cap(monkeypatch):
    mem = types.SimpleNamespace(total=8 * 1024 ** 3, free=7 * 1024 ** 3)
    fake = types.SimpleNamespace(
        nvmlInit=lambda: None, nvmlShutdown=lambda: None, nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetMemoryInfo=lambda h: mem, nvmlDeviceGetName=lambda h: b"NVIDIA GeForce RTX 5050 Laptop GPU",
        nvmlDeviceGetCudaComputeCapability=lambda h: (12, 0))
    monkeypatch.setitem(sys.modules, "pynvml", fake)
    hw = hwmod.detect_hardware()
    assert (hw["vendor"], hw["backend"], hw["compute_cap"]) == ("NVIDIA", "cuda", "12.0")
    assert hw["vram_total_gb"] == 8 and hw["vram_free_gb"] == 7


def test_nvidia_smi_fallback_reads_compute_cap(monkeypatch):
    no_nvml(monkeypatch)
    monkeypatch.setattr(hwmod._mf, "_run",
                        lambda cmd, *a, **k: "12.0\n" if any("compute_cap" in c for c in cmd) else SMI)
    hw = hwmod.detect_hardware()
    assert hw["backend"] == "cuda" and hw["compute_cap"] == "12.0"
    assert hw["vram_free_gb"] == pytest.approx(7827 / 1024)


def test_cache_and_refresh(monkeypatch):
    no_nvml(monkeypatch)
    calls = []
    monkeypatch.setattr(hwmod, "_detect", lambda: calls.append(1) or {"backend": "cpu"})
    hwmod._cached.cache_clear()
    hwmod.detect_hardware(); hwmod.detect_hardware()
    assert len(calls) == 1
    hwmod.detect_hardware(refresh=True)
    assert len(calls) == 2


def test_modelfit_pools_use_free_vram():
    h = mf.Hardware(gpu_name="x", vram_gb=8.0, vram_free_gb=2.0, backend="cuda", ram_gb=16, ram_avail_gb=16)
    assert mf._pools(h)[0] == (mf.GPU, 2.0)
