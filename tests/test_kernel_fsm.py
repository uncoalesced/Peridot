"""SovereignKernel FSM: state-change signalling and the cooldown path.

NVML is stubbed so this runs without a GPU (CI is ubuntu, no CUDA).
"""
import threading
import types
import time

import pytest

from core_system import kernel as kernel_mod
from core_system.kernel import KernelState, SovereignKernel


@pytest.fixture
def kernel(monkeypatch):
    monkeypatch.setattr(kernel_mod.pynvml, "nvmlInit", lambda: None)
    monkeypatch.setattr(kernel_mod.pynvml, "nvmlDeviceGetHandleByIndex", lambda i: object())
    monkeypatch.setattr(kernel_mod.pynvml, "nvmlDeviceGetName", lambda h: "stub-gpu")
    k = SovereignKernel()
    yield k
    k.is_running = False


def test_starts_without_nvml(monkeypatch):
    """No NVIDIA driver (Mac/AMD/CPU): the kernel must start, not sys.exit."""
    def no_driver():
        raise kernel_mod.pynvml.NVMLError(kernel_mod.pynvml.NVML_ERROR_LIBRARY_NOT_FOUND)
    monkeypatch.setattr(kernel_mod.pynvml, "nvmlInit", no_driver)
    k = SovereignKernel()
    assert k.gpu_handle is None
    k.memory_watchdog_daemon()  # returns at once instead of polling a missing GPU
    k.request_state_change(KernelState.IDLE, "test")
    k._execute_vram_purge()  # nothing to hand over: straight to INFERENCE
    assert k.state == KernelState.INFERENCE


def test_panic_recovers_when_vram_drops(kernel):
    kernel.request_state_change(KernelState.PANIC, "spike")
    assert not kernel.request_state_change(KernelState.INFERENCE, "test")  # still guarded
    loop = threading.Thread(target=kernel.orchestrator_loop, daemon=True)
    loop.start()
    # orchestrator boot moves PANIC -> IDLE too; force PANIC again, then signal recovery
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=1.0)
    kernel.request_state_change(KernelState.PANIC, "spike")
    kernel.event_queue.put("VRAM_RECOVERED")
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=2.0)


def test_wait_for_state_wakes_on_transition(kernel):
    kernel.request_state_change(KernelState.IDLE, "test")
    threading.Timer(0.05, kernel.request_state_change, (KernelState.INFERENCE, "test")).start()

    start = time.perf_counter()
    assert kernel.wait_for_state(lambda s: s == KernelState.INFERENCE, timeout=2.0)
    # Woken by the notify, not a poll interval: well under the old 100ms tick.
    assert time.perf_counter() - start < 0.5


def test_wait_for_state_times_out(kernel):
    kernel.request_state_change(KernelState.IDLE, "test")
    assert not kernel.wait_for_state(lambda s: s == KernelState.INFERENCE, timeout=0.05)


def test_inference_complete_returns_to_idle_without_delay(kernel):
    kernel.request_state_change(KernelState.INFERENCE, "test")
    loop = threading.Thread(target=kernel.orchestrator_loop, daemon=True)
    loop.start()
    # orchestrator_loop first moves to IDLE (boot); wait for that, then re-enter INFERENCE.
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=1.0)
    kernel.request_state_change(KernelState.INFERENCE, "test")

    start = time.perf_counter()
    kernel.event_queue.put("INFERENCE_COMPLETE")
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=3.0)
    # Used to include a fixed time.sleep(2) in COOLDOWN.
    assert time.perf_counter() - start < 0.5


def _start_loop(kernel):
    loop = threading.Thread(target=kernel.orchestrator_loop, daemon=True)
    loop.start()
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=1.0)
    return loop


def test_raising_handler_does_not_stop_loop(kernel, monkeypatch):
    ran = threading.Event()

    def boom():
        ran.set()
        raise RuntimeError("nvml blew up")

    monkeypatch.setattr(kernel, "_execute_vram_purge", boom)
    loop = _start_loop(kernel)
    kernel.event_queue.put("PROMPT_RECEIVED")
    assert ran.wait(2.0)
    assert kernel.wait_for_state(lambda s: s == KernelState.VRAM_PURGE, timeout=1.0)
    assert loop.is_alive()
    # The next state change still works: the loop is serving events.
    kernel.event_queue.put("INFERENCE_COMPLETE")
    assert kernel.wait_for_state(lambda s: s == KernelState.IDLE, timeout=2.0)
    assert loop.is_alive()


def test_event_queue_is_bounded_by_dropping_oldest(kernel):
    for i in range(kernel_mod.EVENT_QUEUE_MAX * 3):
        kernel._post_bounded(i)
    assert kernel.event_queue.qsize() == kernel_mod.EVENT_QUEUE_MAX
    assert kernel.event_queue.get_nowait() == kernel_mod.EVENT_QUEUE_MAX * 2  # oldest went first


def test_watchdog_error_is_rate_limited(kernel, monkeypatch):
    calls = []

    def mem(_handle):
        calls.append(1)
        if len(calls) == 1:
            return types.SimpleNamespace(total=8 * 1024 ** 3, used=0, free=8 * 1024 ** 3)
        raise kernel_mod.pynvml.NVMLError(kernel_mod.pynvml.NVML_ERROR_UNKNOWN)

    logged = []
    monkeypatch.setattr(kernel_mod.pynvml, "nvmlDeviceGetMemoryInfo", mem)
    monkeypatch.setattr(kernel_mod.ghost, "error", lambda m, *a, **k: logged.append(m))
    t = threading.Thread(target=kernel.memory_watchdog_daemon, daemon=True)
    t.start()
    time.sleep(0.5)  # ~5 polls, all failing
    kernel.is_running = False
    t.join(2.0)
    assert len(calls) > 2 and len(logged) == 1
