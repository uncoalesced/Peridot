<div align="center">

# PERIDOT | MEDICAL RESEARCH INTEGRATION

*Inference first. Distributed compute second.*

</div>

When the GPU is idle, Peridot can hand it to the Folding@Home (FAH) v8 client to donate compute to disease research (cancer, Alzheimer's, Parkinson's). It is off until you enable it. Peridot works the same without it.

Inference always wins. The kernel talks to the FAH client over its local websocket, `127.0.0.1` port `7396`, and pauses folding the moment a prompt arrives. We measured about 21ms to dispatch the pause and under 510ms for the full VRAM handoff.

## Controls

Enable and disable it from the chat box:

```text
/research enable
/research disable
/research status
```

The commands call `POST /research/enable`, `POST /research/disable` and `GET /research/status` on the local server. `status` reports whether research is enabled, whether the kernel is currently folding, and free VRAM.

## How the handoff works

The VRAM state machine lives in `server.py`, to avoid IPC latency. It sends one JSON message, `{"cmd": "state", "state": "pause"}` or `"fold"`, over a minimal built-in websocket client (no `websocket-client` package since v1.6.1). It checks the socket table first, so it adds no delay when the FAH client is not running.

- **Idle to folding.** With research enabled and no activity for `RESEARCH_IDLE_THRESHOLD` seconds (default 30, set in `.env`), the server sends `fold` and the kernel enters `FAH_ACTIVE`.
- **Prompt to inference.** A prompt moves the kernel to `INTERRUPT_WAIT`, then `VRAM_PURGE`. The server sends `pause` and polls VRAM every 100ms for up to 2.0 seconds. The handoff succeeds once more than 10MB has been reclaimed or more than 200MB is free, and generation starts.
- **Failure.** If VRAM is not released in time, the kernel enters `PANIC`, the prompt is discarded and the request returns `503`. The diagrams are in [`failure_states.md`](../architecture/failure_states.md).
- **Boot and disable.** The server sends `pause` at boot and whenever you disable research.

The handoff reads VRAM through NVML, so it applies to NVIDIA GPUs only. Without NVML, Peridot runs without VRAM arbitration.

## Troubleshooting

**Pause or fold commands have no effect.** Check that the FAH v8 client is installed, running and listening on port `7396`. If the port is not listening, Peridot skips the websocket call without raising an error.

**CUDA out of memory during inference.** The FAH client did not release VRAM before the model tried to allocate. The wait is a fixed 2.0 seconds in `server.py`; there is no setting for it. Check that the FAH client is the v8 client and that nothing else is holding the GPU.

<div align="center">

**Engineered by uncoalesced**

</div>
