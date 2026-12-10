# Runtime guarantees

Target hardware: constrained consumer machines (8GB VRAM, 16GB RAM).

This page lists the limits, degradation rules and failure isolation the kernel's state machine (FSM) enforces. Peridot treats system stability as more important than inference throughput. The state diagrams are in [`failure_states.md`](failure_states.md).

## 1. VRAM arbitration

Background GPU work such as Folding@home must not collide with the model and cause a CUDA out-of-memory crash.

- **VRAM ceiling.** A watchdog thread polls VRAM through NVML every 100ms. If usage passes the total VRAM minus 100MB while the kernel is neither in `INFERENCE` nor `FAH_ACTIVE`, the kernel panics.
- **Handoff.** Background tasks are paused with a websocket message (the log line calls it SIGSTOP). The kernel targets a 500ms handoff.
- **Timeout.** If the GPU is not freed within 2.0 seconds, the FSM enters `PANIC`, discards the prompt and returns a 503. After a VRAM spike the kernel returns to `IDLE` by itself once VRAM drops.

## 2. Retrieval degradation

Two things bound memory use during retrieval.

- **Answer cache.** The L1 cache lives in RAM, holds at most 256 entries and evicts the least recently used. It is lost on shutdown.
- **Search depth.** Each search is timed. If it takes more than 100ms, the router cuts the retrieval depth by 2 (minimum 1) to ease disk I/O, and raises it by 0.5 per fast search back up to 6. Retrieval keeps working at lower depth.

## 3. Failure isolation

The API layer and the hardware FSM are separate, connected by an asynchronous event queue.

- **Deadlock protection.** If the `llama.cpp` inference thread hangs, it does not freeze the Flask orchestration server. The API times out and returns an error, and the background idle-monitor loop keeps running.
- **Phantom VRAM.** The kernel does not trust the OS's "free memory" figure. It asks the NVIDIA driver (`nvidia-ml-py`) for physical byte allocation before every inference cycle.

## 4. Audit and offline guarantees

- **Audit log.** GhostLogger records purges, panics and RAG hits in `logs/ghost_audit.log`. It is append-only text. At 1MB the file rotates to a single `.old` backup, and the previous backup is deleted.
- **Offline.** `config.py` sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` in the process environment, whatever `.env` says, so the Hugging Face libraries send no outbound traffic.
