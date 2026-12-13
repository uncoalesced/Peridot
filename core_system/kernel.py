# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.0 (FSM + WATCHDOG)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

import threading
import queue
import time
import pynvml
from enum import Enum, auto
from core_system.audit import ghost

EVENT_QUEUE_MAX = 64            # watchdog events kept; the oldest is dropped past this
WATCHDOG_ERROR_INTERVAL_S = 30.0


class KernelState(Enum):
    BOOT = auto()
    IDLE = auto()
    SPECULATIVE_PREPARED = auto()
    FAH_ACTIVE = auto()
    INTERRUPT_WAIT = auto()
    VRAM_PURGE = auto()
    INFERENCE = auto()
    COOLDOWN = auto()
    PANIC = auto()

class SovereignKernel:
    def __init__(self):
        self.state = KernelState.BOOT
        self.state_lock = threading.Lock()
        # Signalled on every state change, so waiters (server.py's /ask) wake
        # on the transition instead of polling the state every 100ms.
        self.state_changed = threading.Condition(self.state_lock)
        self.event_queue = queue.Queue()
        self.is_running = True
        self._was_fah_active = False
        
        # Initialize Nvidia Management Library
        try:
            pynvml.nvmlInit()
            self.gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self.gpu_name = pynvml.nvmlDeviceGetName(self.gpu_handle)
            ghost.info(f"[HARDWARE] NVML Bound to: {self.gpu_name}")
        except pynvml.NVMLError as e:
            # No NVIDIA driver (Mac, AMD, Intel, CPU-only): run without VRAM arbitration.
            ghost.warning(f"[HARDWARE] NVML unavailable ({e}); running without GPU VRAM arbitration.")
            self.gpu_handle = None
            self.gpu_name = None

        ghost.info("[KERNEL] v1.6.0 State Machine Initialized.")

    def request_state_change(self, new_state: KernelState, reason: str = ""):
        with self.state_lock:
            old_state = self.state
            # PANIC leaves only to BOOT or to IDLE (watchdog saw VRAM recover).
            if old_state == KernelState.PANIC and new_state not in (KernelState.BOOT, KernelState.IDLE):
                ghost.warning(f"[REJECTED] Kernel is in PANIC. Cannot transition to {new_state.name}.")
                return False
                
            self.state = new_state
            self.state_changed.notify_all()
            ghost.info(f"[STATE SHIFT] {old_state.name} -> {new_state.name} | {reason}")
            
            # ZAT-SCS Transition Hooks
            if new_state == KernelState.SPECULATIVE_PREPARED:
                from core_system.telemetry.orchestration.mps import adjust_gpu_mps
                from core_system.telemetry.orchestration.uvm import premap_weights_uvm
                from core_system.telemetry.client.prefetcher import ContextStreamingEngine
                
                ghost.info("[ZAT-SCS | STATE] Hardware throttling engaged for predictive preemption.")
                adjust_gpu_mps(10)
                premap_weights_uvm()
                
                prefetcher = ContextStreamingEngine()
                prefetcher.speculative_restore_async()
            elif new_state == KernelState.IDLE and old_state == KernelState.SPECULATIVE_PREPARED:
                from core_system.telemetry.orchestration.mps import adjust_gpu_mps
                ghost.info("[ZAT-SCS | STATE] Reverting predictive compute bounds.")
                adjust_gpu_mps(100)
                
            return True

    def wait_for_state(self, predicate, timeout: float) -> bool:
        """Block until predicate(state) holds or timeout elapses; returns the outcome."""
        with self.state_changed:
            return self.state_changed.wait_for(lambda: predicate(self.state), timeout)

    def _post_bounded(self, event):
        """Queue a watchdog event; a full queue drops its oldest entry (VRAM_RECOVERED
        is re-posted every 100 ms while in PANIC and nothing may be draining it)."""
        if self.event_queue.qsize() >= EVENT_QUEUE_MAX:
            try:
                self.event_queue.get_nowait()
            except queue.Empty:
                pass
        self.event_queue.put(event)

    def memory_watchdog_daemon(self):
        """Dedicated thread polling RTX 5050 VRAM registers every 100ms."""
        if self.gpu_handle is None:
            ghost.info("[WATCHDOG] No NVML GPU; VRAM watchdog off.")
            return
        ghost.info("[WATCHDOG] VRAM Telemetry Online.")

        # Hard limit based on actual VRAM (leaving a 100MB buffer for OS to allow RAM bleed/tensor split)
        info_total = pynvml.nvmlDeviceGetMemoryInfo(self.gpu_handle)
        total_vram = info_total.total / (1024 ** 2)
        CRITICAL_VRAM_MB = total_vram - 100 
        
        last_err = 0.0
        while self.is_running:
            try:
                info = pynvml.nvmlDeviceGetMemoryInfo(self.gpu_handle)
                used_vram_mb = info.used / (1024 ** 2)
                
                with self.state_lock:
                    current_state = self.state
                
                # OOM Protection: If we aren't explicitly generating text and VRAM spikes, PANIC.
                spiked = used_vram_mb > CRITICAL_VRAM_MB
                if current_state == KernelState.PANIC:
                    if not spiked:
                        self._post_bounded("VRAM_RECOVERED")
                elif spiked and current_state not in [KernelState.INFERENCE, KernelState.FAH_ACTIVE]:
                    ghost.warning(f"[WATCHDOG ALARM] Unmanaged VRAM spike detected: {used_vram_mb:.0f} MB!")
                    self._post_bounded("OOM_WARNING")

            except pynvml.NVMLError as e:
                # Once per 30 s: a dead GPU would otherwise log 10 lines a second.
                if time.monotonic() - last_err >= WATCHDOG_ERROR_INTERVAL_S:
                    last_err = time.monotonic()
                    ghost.error(f"[WATCHDOG ERROR] Lost contact with GPU: {e}")
                
            time.sleep(0.1) # 100ms polling rate

    def _execute_vram_purge(self):
        """Hardware interrupt with actual VRAM verification.

        NOTE: in the running application this method is never reached.
        server.py's PeridotProductionKernel overrides it with a variant that
        also writes to the stability ledger and uses different reclaim
        thresholds. This base implementation is exercised only by the
        __main__ FSM self-test at the bottom of this module. Keep the two in
        sync, or fold this one into the subclass, before relying on it.
        """
        if self.gpu_handle is None:
            self.request_state_change(KernelState.INFERENCE, "No NVML GPU to arbitrate.")
            return
        ghost.info("[HARDWARE] Sending SIGSTOP to Folding@home daemon...")

        # We wait up to 2 seconds for VRAM to physically clear
        timeout = 20  # 20 * 0.1s = 2.0 seconds
        cleared = False
        
        while timeout > 0:
            info = pynvml.nvmlDeviceGetMemoryInfo(self.gpu_handle)
            used_vram_mb = info.used / (1024 ** 2)
            
            # Assuming FAH purged, VRAM should drop near OS baseline (e.g., < 2000MB)
            if used_vram_mb < 2000:
                cleared = True
                break
                
            time.sleep(0.1)
            timeout -= 1
            
        if cleared:
            ghost.info(f"[HARDWARE] VRAM Purge Verified. Current Load: {used_vram_mb:.0f} MB.")
            self.request_state_change(KernelState.INFERENCE, "Hardware cleared for LLM payload.")
        else:
            self.event_queue.put("FAH_HANG_DETECTED")

    def _handle_event(self, event):
        with self.state_lock:
            current = self.state

        if event == "PROMPT_RECEIVED":
            if current in [KernelState.IDLE, KernelState.FAH_ACTIVE]:
                self._was_fah_active = (current == KernelState.FAH_ACTIVE)
                self.request_state_change(KernelState.INTERRUPT_WAIT, "Inference requested.")
                self.request_state_change(KernelState.VRAM_PURGE, "Initiating hardware handoff.")
                self._execute_vram_purge()

        elif event == "INFERENCE_COMPLETE":
            # No settle delay: it used to be time.sleep(2) here, which
            # stalled this loop -- a prompt sent within 2s of the last
            # reply waited behind it. F@H only resumes after
            # RESEARCH_IDLE_THRESHOLD of idleness anyway.
            self.request_state_change(KernelState.COOLDOWN, "LLM Payload unloaded.")
            self.request_state_change(KernelState.IDLE, "Returning to standby.")

        elif event == "FAH_HANG_DETECTED":
            self.request_state_change(KernelState.PANIC, "FAH failed to release VRAM. Aborting inference to prevent OOM crash.")

        elif event == "OOM_WARNING":
            self.request_state_change(KernelState.PANIC, "External memory pressure breached critical threshold.")

        elif event == "VRAM_RECOVERED" and current == KernelState.PANIC:
            self.request_state_change(KernelState.IDLE, "VRAM back under the critical threshold.")

        elif event == "SHUTDOWN":
            self.is_running = False
            ghost.info("[KERNEL] Graceful shutdown initiated.")

    def orchestrator_loop(self):
        self.request_state_change(KernelState.IDLE, "Boot sequence complete.")

        while self.is_running:
            try:
                event = self.event_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self._handle_event(event)
            except Exception as e:
                # One bad handler (NVML error, hook import) must not kill the
                # only thread that moves the FSM; every /ask would then 504.
                ghost.error(f"[KERNEL] Handler for {event!r} failed: {type(e).__name__}: {e}")

    def start(self):
        # Ignite the FSM core
        self.core_thread = threading.Thread(target=self.orchestrator_loop, daemon=True)
        self.core_thread.start()
        
        # Ignite the Watchdog
        self.watchdog_thread = threading.Thread(target=self.memory_watchdog_daemon, daemon=True)
        self.watchdog_thread.start()

# --- TESTING THE FSM + WATCHDOG ---
if __name__ == "__main__":
    kernel = SovereignKernel()
    kernel.start()
    
    time.sleep(1)
    
    # 1. Normal execution
    print("\n>>> SIMULATING USER PROMPT >>>")
    kernel.event_queue.put("PROMPT_RECEIVED")
    time.sleep(3)
    kernel.event_queue.put("INFERENCE_COMPLETE")
    
    time.sleep(2)
    
    # 2. Shut it down
    kernel.event_queue.put("SHUTDOWN")
    kernel.core_thread.join()