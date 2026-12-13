<div align="center">

```
██████╗ ███████╗██████╗ ██╗██████╗  ██████╗ ████████╗
██╔══██╗██╔════╝██╔══██╗██║██╔══██╗██╔═══██╗╚══██╔══╝
██████╔╝█████╗  ██████╔╝██║██║  ██║██║   ██║   ██║   
██╔═══╝ ██╔══╝  ██╔══██╗██║██║  ██║██║   ██║   ██║   
██║     ███████╗██║  ██║██║██████╔╝╚██████╔╝   ██║   
╚═╝     ╚══════╝╚═╝  ╚═╝╚═╝╚═════╝  ╚═════╝    ╚═╝   
```

<div align="center">
  <img src="assets/logos/Peridot_LogoX2_transparent.svg" alt="Peridot" width="400">
</div>


### `SOVEREIGN LOCAL AI KERNEL — v1.6.2`

### `PERIDOT SOVEREIGN KERNEL v1.6.2 [AGENTIC]`

[![STATUS](https://img.shields.io/badge/STATUS-STABLE-00ff19?style=for-the-badge&labelColor=0a0a0a)](https://github.com/uncoalesced/Peridot/releases)
[![PLATFORM](https://img.shields.io/badge/PLATFORM-WINDOWS_%7C_LINUX-0078D4?style=for-the-badge&labelColor=0a0a0a)](docs/markdowns/COMMUNITY_INSTALL.md)
[![PRIVACY](https://img.shields.io/badge/PRIVACY_OFFLINE_BY_DEFAULT-ff4444?style=for-the-badge&labelColor=0a0a0a)](SECURITY.md)

<br>

[![LICENSE](https://img.shields.io/badge/LICENSE-MIT-ff5f25?style=for-the-badge&labelColor=0a0a0a)](LICENSE)
[![Python](https://img.shields.io/badge/PYTHON-3.11_%7C_3.12-4fc3f7?style=for-the-badge&labelColor=0a0a0a)](https://python.org)

<br>

**Engineered by [uncoalesced](https://github.com/uncoalesced)**

*A local AI runtime for GPU machines: no cloud, no telemetry, VRAM-aware scheduling.*

</div>

---

<div align="center">

### Watch the v1.6.0 launch video (70 s)

<a href="https://github.com/uncoalesced/Peridot/blob/main/assets/video/peridot-v1.6.0.mp4"><img src="assets/video/poster.jpg" alt="Peridot v1.6.0 launch video" width="720"></a>

<sub>Click the image to play it on GitHub. Prefer a file? <a href="https://github.com/uncoalesced/Peridot/releases/download/v1.6.0/peridot-v1.6.0.mp4">Download the MP4</a>.</sub>

</div>

---

Just want to run it? Go to [Installation](#installation).

## What Peridot is

Peridot runs language models entirely on hardware you own. Inference, retrieval, chat history and logs stay on the machine, and nothing in the execution path talks to a cloud service.

The default model is Qwen3.8-27B (UD-IQ1_S). A source-built `llama-cpp-python` with native CUDA kernels keeps it fully on an 8GB GPU, at 23.6 tokens/sec decode and about 500 tokens/sec prefill. The old 14B default managed 5.3 and 34. That install path has been validated on one machine (RTX 5050 Laptop, 8GB), so the 27B is still beta; see [`CHANGELOG.md`](CHANGELOG.md).

Since v1.6.0 Peridot is agentic:

- **Uncensored kernel.** Peridot no longer tells the model to refuse anything and no longer rejects prompts by keyword. What the model will say depends on the model you load.
- **Skills and plugins**, saved locally under `extensions/`. Call one with `/name`, or let the model call tools itself (Qwen `<tool_call>`, up to 8 steps). Plugins need your approval, run in a sandboxed child process, and lose their approval if their files change.
- **Web search (beta), on by default.** A bundled plugin uses DuckDuckGo or your own SearXNG, with a global WEB toggle and a per-message SEARCH button. Switch the WEB toggle off in Settings to stay fully offline. See [`core_system/extensions/bundled/web_search/README.md`](core_system/extensions/bundled/web_search/README.md).
- **Sovereign Invocation.** Claude Code, Codex, Gemini CLI or any MCP client can hand a job to Peridot through `mcp/peridot_mcp.py`. Your local model works on folders you allowlisted, and by default you approve a redacted summary before anything goes back. A tray Relay starts the engine on demand and frees the GPU when idle. Setup is in [`mcp/README.md`](mcp/README.md).
- **Faster UI** in the Peridot palette, with Extensions and Settings panels and file attach.

v1.6.1 makes delegated jobs private by default (`/invoke` returns a summary instead of the raw answer, and offers no file writing, unless you turn on the `invoke.allow_full` or `invoke.allow_writes` setting), starts on machines without an NVIDIA GPU, and requires a leading `/` for commands. The full list is in the changelog.

> **Disclosure:** Claude did the CI/CD and majority of benchmarking.

## Architecture

```text
+---------------------------------------------------------+
| USER INPUT                                              |
|    |                                                    |
|    v                                                    |
| SECURITY GATE                                           |
| - Input Sanitization                                    |
| - File Access Blacklist                                 |
| - Path Traversal Prevention                             |
|    |                                                    |
|    v                                                    |
| PERMISSION LAYER                                        |
| - constitution.json                                     |
| - Function Call Authorization                           |
|    |                                                    |
|    v                                                    |
| ZAT-SCS TELEMETRY LOOP                                  |
| - 10Hz Physical Telemetry Engine                        |
| - Keyboard f(C) + Acoustic RMS g(A)                     |
| - P(I_t) speculative probability                        |
|    |                                                    |
|    v                                                    |
| SPECULATIVE PREPARED STATE                              |
| - CUDA MPS 10 percent background throttle               |
| - UVM weight pre-mapping                                |
| - Async /slots/0/restore KV cache prefetch              |
|    |                                                    |
|    v                                                    |
| AETHER-ROUTE v1.6.0                                     |
| - Semantic Routing                                      |
| - Dynamic VRAM Arbitration                              |
| - CPU-Offloaded Embedding Pipeline                      |
| - Local RAG Pipeline                                    |
|    |                                                    |
|    v                                                    |
| /ask PREFILL BYPASS ROUTE                               |
| - Direct generation from prepared state                 |
| - Qwen3.8-27B-UD-IQ1_S (default)                        |
| - Fully GPU-resident on 8GB, streamed via /ask/stream   |
|    |                                                    |
|    v                                                    |
| GHOSTLOGGER AND STABILITY LEDGER                        |
+---------------------------------------------------------+
```

Each module can run on its own and be disabled without taking the kernel down. The design favours transparency, security and deterministic local execution over abstraction-heavy orchestration. Failure handling is in [`docs/architecture/`](docs/architecture/RUNTIME_GUARANTEES.md).

### Inference engine

```text
Primary Model:   Qwen3.8-27B-UD-IQ1_S (fallback: Qwen2.5-14B-Instruct-Q4_K_M)
Backend:         llama-cpp-python (source build, native CUDA)
Endpoint:        localhost:5000 (local-only)
Context:         8192 tokens (sliding window)
Temperature:     0.6 (top_p 0.95, top_k 20 -- Qwen's thinking-model defaults)
Execution:       Fully Local
```

The 14B fits only 28 of its 48 layers in 8GB, which capped it near 5 t/s. The 27B at UD-IQ1_S is 5.9GB and fits entirely, so v1.6.0 gets a larger model and 4.4x the decode speed on the same card. It needs the source-built engine; on the stock PyPI wheel, use the 14B or a smaller model. Models that do not fit in VRAM are split between VRAM and system RAM.

If the 27B is not downloaded (for example after a `git pull` on an older install), Peridot boots on the 14B or another local model instead of exiting.

### Retrieval (Aether-Route)

Embedding and indexing run on the CPU, so retrieval does not compete with the model for VRAM. The embedder is all-MiniLM-L6-v2.

- **Vault.** Documents are chunked, embedded and indexed with `/ingest` (or the ATTACH button). PDFs are read with `pypdf`. Each chunk carries a `[SOURCE DOC: filename]` tag, and chunk IDs stay stable across deletions, so removing a document does not force a full rebuild.
- **Search depth.** A query retrieves up to 6 chunks. If a search takes longer than 100ms, the depth drops by 2 (minimum 1), and it climbs back toward 6 while searches stay fast.
- **Answer cache.** The L1 cache lives in RAM only, holds at most 256 entries, evicts least-recently-used first, and answers only the first message of a chat. It is emptied after an ingest.
- **TurboVec / TurboQuant.** The index is TurboVec (`core_system/memory/turbovec_index.py`), Peridot's own Rust-backed vector index with a Python fallback when the native extension is missing. TurboQuant, the quantization scheme behind it since v1.4.0, stores vectors at 4-bit precision; the claimed saving is roughly 16x less memory than an uncompressed FAISS index at comparable retrieval accuracy. Persistence uses safetensors, with JSON for metadata; there is no `pickle` anywhere in the vault path. No external vector database is involved.

### Memory

`core_system/memory/chat_ledger.py` keeps a SQLite ledger of conversations: a `sessions` table and a `messages` table, with cascading delete. Each `/ask` request can carry a `session_id`. The server loads the last 6 turns (up to 12 messages, with consecutive duplicates dropped) and puts them in the prompt, which keeps follow-up questions coherent without letting the context grow without bound.

## ZAT-SCS (optional)

ZAT-SCS (Zero-Overhead Active Telemetry and Speculative Context Streaming, added in v1.5.3) guesses that you are about to send a prompt and prepares the GPU first. It is off by default. Set `ZAT_SCS_ENABLED=1` in `.env` to start it; until then no microphone stream or keyboard hook runs.

A 10Hz daemon thread combines two local signals: keystroke frequency f(C) from a `pynput` hook, and the microphone RMS envelope g(A) from a non-blocking `sounddevice` stream. It turns them into an interaction probability that decays while you are idle:

```text
P(I_t) = min(1.0, P(I_t-1) * e^(-lambda * dt) + w_key * f(C) + w_aud * g(A))
TELEMETRY_HZ = 10
SPECULATIVE_THRESHOLD = 0.65
LAMBDA_DECAY = 0.1
WEIGHT_KEY = 0.45
WEIGHT_AUD = 0.35
```

When P(I_t) reaches 0.65 the state machine enters `KernelState.SPECULATIVE_PREPARED` and, without blocking the telemetry loop:

1. throttles Folding@Home to 10 percent of SM capacity through CUDA MPS, where available;
2. exports `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1` so model weights can be pre-mapped through Unified Virtual Memory;
3. posts to the loopback `/slots/0/restore` endpoint to prefetch the session KV cache. If that endpoint is offline or slow, the failure is contained and the loop keeps running.

If you submit a prompt while the kernel is in that state, `/ask` skips the normal preemption and prefill wait and goes straight to generation.

Under Wayland, `pynput` cannot see global keyboard input, so the keyboard term drops to zero and ZAT-SCS runs on audio alone. [`COMMUNITY_INSTALL.md`](docs/markdowns/COMMUNITY_INSTALL.md) has the details.

## Performance

Measured on an RTX 5050 Laptop GPU (8GB) with a Ryzen 7 250 AI, no overclocking.

```text
GPU:          RTX 5050 Laptop (8GB)
CPU:          Ryzen 7 250 AI
Model:        Qwen3.8-27B-UD-IQ1_S, all layers on GPU, 8k context, f16 KV
Engine:       llama-cpp-python ea3b56bd, source-built, CUDA 13.1, sm_120
Decode:       23.6 tokens/sec (was 5.3 on Qwen2.5-14B, 28/48 layers on GPU)
Prefill:      ~500 tokens/sec on a 1.7k-token prompt (was ~34)
Execution:    Fully Local
```

Decode was measured with `benchmarking/benchmark_decode_rate.py` (isolated decode, no HTTP, no cache). An earlier figure of about 39 tokens/sec was retracted: it measured semantic-cache hits, not inference. Other v1.6.0 changes:

```text
/ask turn 1:         18.8s -> 2.2s
per-request handoff: ~2000ms -> 0-4ms
vector search 100k:  258ms -> 8.4ms per query
server cold start:   33.7s -> 24.1s
```

To run the benchmarks yourself, see [`benchmarking/BENCHMARKING.md`](benchmarking/BENCHMARKING.md).

### VRAM arbitration with Folding@Home

When a query enters the inference queue, Peridot sends a WebSocket pause signal, Folding@Home releases VRAM, the kernel checks that the memory was reclaimed, and generation starts. We measured about 21ms to dispatch the interrupt and under 510ms for the full purge and handoff. Inference always wins.

The state machine requires 200MB of free VRAM on 8GB cards. If a background workload cannot yield that before the timeout, Peridot aborts the request instead of risking a display-driver crash. The thresholds and panic paths are in [`docs/architecture/failure_states.md`](docs/architecture/failure_states.md).

## Security

Details and the disclosure policy are in [`SECURITY.md`](SECURITY.md). The parts that matter day to day:

- **Input.** Prompts are capped at 24,000 characters and have null bytes stripped. Since v1.6.0 there is no content filtering: prompt text is never executed, and keyword blocking only refused legitimate questions (anything mentioning `subprocess.run`, for example). Execution boundaries live where execution happens: the plugin sandbox, the file allowlist for Sovereign Invocation, and the path blacklist.
- **Authentication.** The setup wizard generates a 256-bit API key (`secrets.token_hex(32)`) into `.env`. The API sends no CORS headers, so browsers block cross-origin reads. No key files are committed.
- **Offline.** The wizard writes `HF_HUB_OFFLINE=1`, and `config.py` forces it, along with `TRANSFORMERS_OFFLINE=1`, after `.env` loads, so a stale `.env` cannot reopen outbound traffic. Model downloads go through a separate child process, the only part of the system that is allowed network access.
- **GhostLogger.** An asynchronous audit logger writes security events (authentication failures, blocked file access, constitution failures, blocked subprocess calls, kernel panics, VRAM arbitration faults) to `logs/ghost_audit.log` without interrupting inference.

## Interface

The Glass Box UI shows runtime state instead of hiding it. It has these tabs:

- **CHAT MATRIX:** generation, conversation history, Markdown rendering. `CTRL + F` searches the conversation.
- **KERNEL VAULT:** document ingestion and the chunks retrieved for each answer.
- **EXTENSIONS:** skills, plugins and their approval state.
- **SETTINGS:** model selection, allowlisted folders, web search, invocation and research controls, so you rarely edit config files by hand.

The status bar shows RESEARCH and WEB state. The console behind it reads `/telemetry/stability`: kernel state, health score, active model, VRAM use, memory pressure, panic count and research status.

The model swapper scans `models/` for `.gguf` files, estimates their memory needs against your hardware, and refuses models that will not fit before anything loads. Chat scrolling is kinetic, with inertia.

## Folding@Home

When the GPU is idle, Peridot can lend it to Folding@Home for disease research. It is optional, off until you enable it, and Peridot works the same without it.

```text
research enable
research disable
research status
```

These are the `/research` commands in the chat box; the server also exposes `/research/enable`, `/research/disable` and `/research/status`. See [`docs/markdowns/MEDICAL_RESEARCH_INTEGRATION.md`](docs/markdowns/MEDICAL_RESEARCH_INTEGRATION.md).

## Hardware

| Tier | Hardware | Configuration | Expected Performance |
|:-----|:---------|:--------------|:--------------------:|
| Validated Baseline | NVIDIA RTX 5050 (8GB) + Ryzen 7 250 AI | Qwen3.8-27B, full GPU offload | 23.6 t/s |
| Full Support | NVIDIA RTX 4050+ (8GB+) | Split-Tensor Allocation | High |
| Full Support | NVIDIA RTX 5060 / 5070 / 5080 | Split-Tensor Allocation | Very High |
| CPU Fallback | Modern x64 CPUs | CPU Only | 10–20 t/s |
| Lite Mode | AMD Radeon 680M / 780M | Lite | 8–15 t/s |
| Lite Mode | Intel Iris Xe | Lite | 5–10 t/s |
| Community | AMD RX 6000 / 7000 Series | ROCm (Linux) | Experimental |
| Community | Intel Arc A750 / A770 | Vulkan | Experimental |

Only the first row has been validated: RTX 5050 8GB, Ryzen 7 250 AI, Qwen3.8-27B-UD-IQ1_S, source-built `llama-cpp-python` (CUDA 13.1). Every other row is an estimate. A desktop display also takes VRAM, so an 8GB card driving a monitor may not fit the 27B; the installer falls back to a smaller model.

Linux (Debian 12, Ubuntu 22.04+, Arch) is supported since v1.5.4. The code path is covered by automated tests, but GPU inference has not been run on real Linux hardware, because none was available during that release cycle. Treat Linux GPU inference as untested, not unsupported. Community builds for other GPUs are in [`COMMUNITY_INSTALL.md`](docs/markdowns/COMMUNITY_INSTALL.md) and may lag behind the stable runtime.

## Installation

Prerequisites:

```text
OS:      Windows 10/11 (64-bit), or Debian 12 / Ubuntu 22.04+ / Arch (Linux)
GPU:     NVIDIA RTX Series Recommended
Python:  3.11 or 3.12
Storage: ~10GB Free (SSD Recommended)
RAM:     16GB Recommended
```

Linux users: read [`COMMUNITY_INSTALL.md`](docs/markdowns/COMMUNITY_INSTALL.md) before running setup. It lists the system dependencies (including `portaudio19-dev`, which the acoustic sensor needs) and what degrades under Wayland.

`mcp/` (the invocation MCP server and its approval helper) is not packaged in the wheel, so use it from a source checkout.

### 1. Clone the repository

```bash
git clone https://github.com/uncoalesced/Peridot.git
cd Peridot
```

### 2. Create a virtual environment

```bash
python -m venv venv
.\venv\Scripts\activate
```

### 3. Run the setup wizard

```bash
python install_wizard.py
```

The wizard refuses to run on Python versions other than 3.11 and 3.12. It then:

- detects your OS, CPU, RAM, GPU vendor, VRAM and CUDA availability, and picks a deployment path;
- generates the API key and writes the offline flags to `.env`;
- installs dependencies;
- on NVIDIA + Windows, offers to build the native engine for the 27B (about 20-25 minutes; needs Visual Studio Build Tools and CUDA Toolkit 13.1 or earlier, not 13.2);
- downloads the model, falling back to Qwen2.5-3B if you decline the build or it fails;
- writes `ACTIVE_MODEL_NAME` to `.env`.

The manual override lets you pick any available profile instead of the recommended one, which is useful for testing, benchmarking and unusual hardware.

### 4. Launch

```bash
python launcher.py
```

## Roadmap

```text
[████████████████████] v1.2 BETA      Security Hardening + Benchmarking
[████████████████████] v1.3 BETA      RAG Engine (Document Analysis)
[████████████████████] v1.4.0 STABLE  TurboQuant Architecture
[████████████████████] v1.5.4 STABLE  Linux Support (code-complete; GPU unvalidated on Linux)
[██████████░░░░░░░░░░] v1.6.x         Native engine + 27B default (v1.6.0 beta), FreeThink, model swap, episodic memory
[░░░░░░░░░░░░░░░░░░░░] v1.7.x         Sandboxed REPL, image input, RAG rebuild, web gateway
[░░░░░░░░░░░░░░░░░░░░] v1.8.x         Optional local WebUI, artifact system
```

The native engine and FreeThink part 1 (native `<think>` detection, no scaffold mandate for thinking models) are in. Still to come in v1.6.x point releases:

- FreeThink part 2: a separate reasoning budget, a per-message "show reasoning" toggle, and a `reasoning` column in the ledger.
- One child process per model with `POST /model/swap`, because llama-cpp-python's CUDA context does not reliably release VRAM without a process exit.
- Episodic self-improvement memory on the same TurboVec index as the RAG vault.

TurboQuant and `llama-cpp-python` stay the default underneath; ExLlamaV2 and vLLM remain optional additions.

## Philosophy

Peridot exists because the AI industry assumes your data belongs to it. We think the user is sovereign:

- no telemetry without explicit consent
- no autonomous action without permission
- no hidden cloud inference
- no unremovable execution boundaries
- no ethical guardrails the operator cannot modify

`core_system/data/constitution.json` ships with sensible defaults. You can make them stricter, looser, or remove them. That decision belongs to the user, not the developer. The longer argument is in [`PHILOSOPHY.md`](docs/markdowns/PHILOSOPHY.md).

## License and disclaimer

MIT. Clone it, fork it, modify it, sell it. See [`LICENSE`](LICENSE).

Peridot is experimental software. The operator is responsible for the commands it runs, the hardware it uses and the content it generates. It is provided as is, without warranty of any kind.

Contributing: [`CONTRIBUTING.md`](docs/markdowns/CONTRIBUTING.md).

---

<div align="center">

`PERIDOT` · `SOVEREIGN AI KERNEL` · `v1.6.2`

**Engineered by [uncoalesced](https://github.com/uncoalesced)**

*Your hardware. Your model. Your rules.*

</div>
