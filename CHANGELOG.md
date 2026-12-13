# Changelog

Engineered by uncoalesced

All notable changes to the Peridot Sovereign Kernel are documented in this file.

---

## [1.6.2] - Unreleased

### Added
- Dynamic recursive model discovery (`discover_models()`), multi-shard GGUF and safetensors validation/sizing, and standby boot when `models/` has no active weights.
- Interactive `/` command and skill autocomplete palette in the UI (`ui.slash_menu` setting), plus `python ui.py` entrypoint guard.

### Changed
- Web search is on by default (`web.enabled` is true) and the bundled `web_search` plugin works without an approved copy in `extensions/`. Turn WEB off in Settings to stay offline.

### Fixed
- Tiered/MoE/PLE GGUF routing (including `qwen4exp` split models) now computes the placement plan at boot so `provider_for()` selects `llama-server` or `strata-poly` instead of falling back to in-process `llama-cpp-python`.
- Dead-server model swap recovery in `ui.py` (no longer fails with `WinError 10061` when restarting from a crashed engine).
- `KERNEL PANIC: Hardware failed to yield` false trigger on low-headroom 8 GB GPUs when Folding@home is inactive or not running, plus fast `503` from `/ingest` when the offline embedder is missing.
- Cross-process lock around `settings.update()` and chat-template detection for HF `.safetensors` folders (`gemma`, `phi`, `granite`, `llama3`, `mistral`, `chatml`).

## [1.6.1] - 2026-12-10

Release Summary: Delegated jobs stay private, Peridot starts on machines without an NVIDIA GPU, and commands now need a leading slash.

### Breaking changes

- Commands need a leading `/`. `/help`, `/clear`, `/status`, `/ingest`, `/vault <query>`, `/research ...` and `/exit` still work. A message that only starts with one of those words now goes to the model. Before, "exit strategy for my startup?" shut the engine down and "help me debug this" showed the menu.

### Added

- agent-wire web engine. The installer can pull agent-wire into `tools/agent-wire`. When it is present, `web_search`, `web_fetch` and `wire_cite` run through it (`core_system/extensions/wire_runner.py`); without it, the bundled plugin is used as before. `wire_research` was removed in v1.6.1 because agent-wire has no SSRF hook for it.
- Starts without an NVIDIA driver. If NVML is missing (Mac, AMD, Intel, CPU-only), the kernel logs a warning and runs without VRAM arbitration instead of exiting.

### Security

- Sovereign Invocation no longer offers network tools. A delegated `/invoke` job reads your files, so its tool list now drops every plugin with network access, whatever the web setting. Before, a file with hidden instructions could get its contents sent to a URL through `web_fetch` before review mode ran.
- agent-wire cannot be turned into a file writer. The model's text is always passed after `--`, so a query like `-o<path>` can no longer become a CLI option.
- agent-wire `web_fetch` blocks private addresses (localhost, LAN, link-local, cloud metadata, non-http schemes), using the same check as the bundled plugin. Redirects inside agent-wire are not re-checked yet.
- agent-wire gets a trimmed environment. It no longer inherits `API_KEY` or `PERIDOT_AUTH_TOKEN`. Only the copy in `tools/agent-wire` is used; a `wire` found on PATH is ignored.
- File tools never reach Peridot's own folder. Even when an allowlisted folder contains the Peridot install, its settings, code and ledger are refused, so the model cannot widen its own allowlist.

### Phase A hardening

Safety, data integrity and correctness changes from commit 5c6cd36.

- Prompt-injection neutralisation for RAG, history and tool text (`prompting/sanitize.py`).
- `/invoke` privacy gate: `full` return mode and writes are off by default; review tokens and `/invoke/release`.
- SSRF guard on every wire path, with a redirect walk.
- File tools refuse executables, secrets and Windows aliases; `overwrite=true` keeps a `.bak`.
- Plugin sandbox integrity checks, wire subprocess tree-kill and a tool audit trail.
- The kernel survives handler errors; lock waits are bounded; input is validated; routes were swept.
- Launcher and relay lifecycle fixes; UI confirmations for data-loss actions.
- Client: errors are never stored in history; new `/vault/search` endpoint; environment precedence fixed.
- Vault integrity: cutoff 1.1, atomic saves with recovery, LRU cache, `secure_delete`.
- Hugging Face downloads are verified by size and sha256; the constitution is validated.
- Computer use is guarded off by default.
- PyMuPDF (AGPL) replaced by pypdf; hashed `requirements.lock`; licence table.
- CI: permissions, SHA pins, version sync, wheel smoke test; PyPI job disabled.
- Data files moved to `core_system/data/`.

### Phase B: engines, model picker, expert tiering

- Hardware probe in one place (`core_system/hardware.py`): backend `cuda`, `rocm`, `vulkan` or `cpu`, free VRAM, free RAM and NVMe. Nothing raises when a driver or tool is missing.
- Tier planner (`core_system/tiering/`): reads the GGUF tensor directory and puts each MoE expert in VRAM, RAM or on disk, then emits `llama-server` and `strata-poly` flags. Golden files in `tests/fixtures/tier/` (synthetic tensor lists until the Qwen4 numbers are measured).
- Optional engines: `llama-server` (b13071, child process on 127.0.0.1) and `strata-poly`, both fetched on demand with sha256 pins and never bundled; a user-built basalt can be selected too. Setting `engine.selector`, default `auto`.
- `strata-poly` install also fetches PolyStrata's own OpenAI front end (`terminal/` from the release's tag commit, sha256-pinned). On first load the model's tokenizer is extracted from its GGUF into `tools/strata-poly/tokenizers/<model>/`. PolyStrata's server has no `/v1/completions` or `/tokenize`, so Peridot's rendered ChatML prompt is sent as chat messages and token counts come from PolyStrata's own tokenizer.
- Measured on an RTX 5050 Laptop (8 GB VRAM, 15 GB RAM, about 1 GB free) with Qwen4-35B-A3B UD-IQ2_XS:
  - `llama-server` with the planner's flags: 33.2 tok/s decode, 451 tok/s on an 8K prompt, 6.5 GB of RAM.
  - `strata-poly`: 42.5 tok/s decode, 815 tok/s on an 8K prompt, 2.3 GB of RAM.
  - Speculative decoding with the built-in MTP head made both engines slower.
  - `strata-poly` is 1.28x faster at decode, under the 1.3x needed to make it the default, so it stays an option you select.
  - UD-Q2_K_XL is slower on both engines: 22.9 tok/s with `llama-server`, 26.5 with `strata-poly`.
  - The default model, Qwen3.8-27B-UD-IQ1_S, runs at 22.8 tok/s in-process with all layers on the GPU.
- `llama-server` gets the prompt Peridot already rendered through `/v1/completions`. Before, it went through `/v1/chat/completions` and was wrapped in a second chat template.
- Model picker: Qwen4-35B-A3B ranks first from 4 GB of VRAM (experts split across VRAM, RAM and disk). Base, math, guard, reward, embedding and rerank models are dropped, as are repos from unknown quantizers, models older than 18 months and non-commercial licences (setting `models.allow_noncommercial`). Vetted models live in `core_system/data/model_pins.json`. AMD cards without a matching backend build get a CPU verdict instead of a false GPU fit.
- Chat format comes from the GGUF's own chat template; Gemma, Phi and Granite turns are now written correctly.
- Qwen4 sampling presets (setting `sampling.qwen4_presets`, on): thinking 1.0 / 0.95 / top_k 20, plain answers 0.7 / 0.8 with presence penalty 1.5, tool steps 0.2.
- ZAT keyboard telemetry is opt-in, cannot saturate and ignores keystrokes older than 2 s.
- Rust sidecar `rust/` (crates `peridot-gguf`, `peridot-probe`, `peridot-planner`, `peridot-ctl`, no crates.io dependencies). `peridot-ctl plan` gives the same bytes as the Python planner on all 8 golden files. Python uses `tools/peridot-ctl.exe` when it is there (setting `tiering.rust_ctl`) and falls back to the Python planner on any failure. `peridot-gguf` is adapted from PolyStrata's MIT `strata-gguf-preflight`. Release exe: 437 KB.

### Fixed

- `/exit` closes the window. Before, it left the input stuck on STOP.
- PANIC recovers on its own. After a VRAM spike (for example a game opened while Peridot idled), the kernel returns to IDLE once VRAM drops. Before, every request answered 503 until a restart.
- Deleting the active chat starts a fresh one instead of failing the next message with "FOREIGN KEY constraint failed".
- Switching chats mid-reply saves the answer in the chat it was asked in.
- Answer cache: only used for the first message of a chat (follow-ups like "summarize the above" no longer get another chat's answer), capped at 256 entries, and emptied after ingest.
- PDF ingest no longer loses documents. The vault is saved after each PDF, before the PDF moves to `processed/`. A failed save is reported as an error. A corrupt index is kept as `*.corrupt-<time>` instead of being overwritten.
- `write_file` is atomic (temp file + replace), and `/shutdown` waits up to 30 s for a running job before exiting.
- `/ingest` and VRAM reclaim wait for a running reply instead of changing the index or the KV state under it.
- SearXNG with agent-wire: the URL is passed through `WIRE_SEARXNG_URL`. Before, any SearXNG setting made every search fail.
- Windows install (issue #62): CUDA wheels for Python 3.11, 3.12 and 3.13, and more `nvidia-smi` locations checked.
- Model swap dropdown: fixed a `KeyError` crash in the popdown check.
- Model downloads no longer fail when `HF_HUB_ENABLE_HF_TRANSFER=1` is set but the `hf_transfer` package is not installed.
- `benchmark_decode_rate --model` sizes GPU layers for the model it is given. Before, it reused the active model's count, and when the active model was missing on disk that meant 20 layers (2.95 tok/s instead of 22.8 for IQ1_S).

### Testing

- 904 passed, 3 skipped. `cargo test` in `rust/`: 18 passed.
- New tests for the `/invoke` tool list, CLI-argument handling, private-address refusal, the wire environment, starting without NVML, PANIC recovery, the slash rule, `/exit`, session handling, install-folder blocking and atomic writes. `tests/test_wire_runner.py` now runs on temporary settings and no longer changes the real install.

### Known limitations

- Starting without NVML was tested with a simulated missing driver, not on a real Mac, AMD or Intel machine.
- The vector index file itself is not written atomically yet; only its metadata is.
- The tier fixtures are synthetic. The picker's MoE-tier speed factor stays at 0.6: Qwen4 measured 0.30 (llama-server) and 0.39 (strata-poly), but the MoE-offload factor it ranks against (0.8) is still unmeasured. All numbers come from one machine with little free RAM.
- `strata-poly` chat runs through PolyStrata's Python front end on Peridot's venv (numpy 1.26, while PolyStrata pins 2.x). Tested end to end with Qwen4 only. Assistant text pre-filled into the prompt, other than an empty `<think>` block, is dropped when the prompt is turned into messages.
- `peridot-ctl probe` only sees NVIDIA GPUs; AMD and Intel machines still rely on the Python probe.

---

## [v1.6.1-beta] - 2026-10-03

Release Summary: Know what your machine can run before you download it, and the first step toward Hugging Face safetensors models.

### Added

- Model fit checker and recommender (`core_system/modelfit.py`, ported from [LLMFit](https://github.com/AlexsJones/llmfit), MIT). It detects GPU, VRAM, RAM and CPU (NVIDIA via `nvidia-smi`; other Windows GPUs via the registry; Linux and macOS memory). For each model it estimates memory, fit (Perfect/Good/Marginal/Too tight), run mode (GPU / CPU offload / MoE offload / CPU) and speed, and it ranks a bundled catalog of about 2,200 GGUF-ready models (`config/model_catalog.json`, built by `scripts/build_model_catalog.py`).
  - Top 3 for this machine: chat-tuned models from their original publishers, one per family, with the exact GGUF file resolved live from Hugging Face.
  - Check any repo: paste a Hugging Face repo id to see every GGUF (or the safetensors weights) rated against your hardware.
  - Resumable downloads straight into `models/`; an interrupted download keeps its `.part` file and continues next time.
  - CLI: `python -m core_system.modelfit [--use-case coding] [--resolve]` and `--check <repo>`.
- Installer: the model step now shows your hardware, the top 3 picks, a repo check and the built-in list. Qwen3.5+ picks route to the native engine build automatically.
- App: a GET MODELS section in Settings (FIND TOP 3, CHECK REPO, DOWNLOAD/CANCEL); downloaded models appear in the swap list.
- Safetensors models (beta scaffold): a Hugging Face model folder (`config.json` + `*.safetensors`) in `models/` can be selected and loaded through a new transformers provider. Chat format and thinking support are read from the folder's config and chat template. Unquantized only.

### Changed

- Removed four dependencies by replacing them with a few lines of standard-library code: `python-dotenv` (`core_system/envfile.py`, atomic `.env` writes), `websocket-client` (built-in Folding@home websocket client), `Pillow` (icons load with `tk.PhotoImage`) and `flask-cors` (the API had no browser client; without CORS headers browsers block cross-origin reads).
- Clean reinstall of the development environment; requirements pins now match the installed set.
- PyTorch 2.6 (CUDA 12.4) to 2.11 (CUDA 12.8) on Windows. This adds RTX 50-series (sm_120) support, so safetensors models run on those GPUs. It needs NVIDIA driver 570 or newer; older cards keep working. Linux/macOS: `torch==2.11.0` CPU wheels.

### Known limitations

- Safetensors models load on one device with no quantization or offload; a model larger than VRAM (or RAM on CPU) fails to load with a clear error.
- Speed estimates for laptop GPUs use a generic CUDA constant, as upstream LLMFit does.

---

## [v1.6.0] - 2026-10-02

Release Summary: Peridot Goes Agentic: Extensions, Model Tool Use, Web Search (Beta), Sovereign Invocation, and an Uncensored Kernel

### Overview

v1.6.0 is the stable release of the v1.6.0-BETA engine work (native CUDA engine, Qwen3.8-27B default, token streaming) and adds Peridot's first agentic layer. The local model can use skills and sandboxed plugins, optionally search the web, and act as a private worker for cloud coding agents such as Claude Code, Codex CLI and Gemini CLI. Inference runs on your machine, extensions live in a local folder, web access is off until you turn it on, and delegated jobs read your files locally and return only a result you can review first.

### Added

#### Extensions (skills and plugins)

- Skills: folders at `extensions/skills/<name>/SKILL.md` with `name` and `description` frontmatter. Invoke one with `/<name> task` in the chat box; the skill body is prepended to that turn. `/skills` and `/plugins` list what is installed.
- Plugins: folders at `extensions/plugins/<name>/` containing a `plugin.json` manifest (tools, parameters, and `network` / `files` permissions) and a Python entry file.
- Approval: a plugin is unavailable until you approve it in the Extensions tab, which shows its requested permissions first. Approval is tied to a SHA-256 hash of the plugin's files, so any change to the plugin revokes it.
- Sandboxed execution: every plugin call runs in a short-lived, isolated child interpreter with resource limits and a file/network policy (see Security).

#### Model tool use

- Setting "Let the model use skills and plugins" (on by default): approved tools are described to the model, which can call them during a turn, up to 8 steps per turn. Skills are exposed through a `use_skill` tool.
- Tool-call formats: Qwen3.x's native XML `<tool_call>` format is parsed; the earlier JSON form is still accepted. Malformed calls or unknown tool names are treated as plain text, never executed.
- Each tool result fed back to the model is capped at 8,000 characters.
- Tool runs appear in `/ask/stream` as `tool` events and in the chat as compact activity chips. Tool markup is withheld from the visible answer.

#### Web search (beta)

- Bundled `web_search` plugin with two tools, `web_search` and `web_fetch`. It uses DuckDuckGo's HTML endpoint by default, or the JSON API of a SearXNG URL you set in Settings.
- Off by default. A global WEB toggle in the status bar enables it, and a per-message SEARCH button runs a search before the model answers. With WEB off, Peridot makes no web requests.
- Web tools are hidden from the model while WEB is off, so it is not offered tools it cannot use. A per-message search with WEB off returns a short notice explaining why no search ran.
- Fetch limits: downloads are capped at 2 MB and extracted text at 6,000 characters.
- Installer opt-in: `install_wizard.py` asks whether to install the plugin. Declining installs nothing; it can be added later from the Extensions tab.

#### Sovereign Invocation

- MCP bridge (`mcp/peridot_mcp.py`): a stdio MCP server built on the Python standard library only. It exposes one tool, `peridot_invoke(task, paths, return_mode)`, that any MCP client (Claude Code, Codex CLI, Gemini CLI and others) can call. Peridot's local model does the work on your machine. Setup snippets for each client are in `mcp/README.md`.
- Return modes:
  - `review` (default): Peridot writes a redacted summary that you approve, edit or deny in an always-on-top dialog. Denying, closing the window or letting the 120-second timer expire shares nothing.
  - `full`: the final answer is returned. Raw file contents are never sent, only the answer.
  - `status_only`: only "completed" or "failed" is returned.
  - Tasks that only perform an action (a successful file write with a short answer) return status only, regardless of the requested mode.
- File tools for delegated tasks: `read_file`, `list_dir` and `write_file`, confined to folders you allowlist in Settings. Folders are read-only unless you flag them as writable.
- Invocation Relay (`core_system/invocation/relay.py`): a background process (about 50 MB of memory) with a system-tray icon on Windows and headless mode on Linux. It starts the Peridot server when a delegated task arrives and stops it after 5 idle minutes (configurable), returning the GPU's VRAM to other workloads such as Folding@home. It never stops a server it did not start. Tray menu: Open Peridot, Unload model now, Quit.

#### Chat experience

- Message queue: messages sent while a reply is streaming wait as chips in the chat and run in order; click a chip to cancel it.
- STOP: the SEND button becomes STOP while a reply streams. Stopping keeps the partial answer, marks it as stopped, and starts the next queued message.
- Reasoning toggle: for thinking models, the reasoning is kept out of the answer and shown as a collapsed `[+]` line you can expand.
- ATTACH: PDFs are ingested into the Vault for retrieval; text and code files up to 20,000 characters are inlined into the message.
- Redesigned input row: ATTACH | SEARCH | MIC | SEND, with hover states and the SEND/STOP switch.

#### Settings and model management

- Settings store: user settings live in `storage/settings.json`, written atomically by the server only. New settings cover model tool use, web search and the SearXNG URL, allowlisted folders (with a per-folder write flag), invocation idle and review timeouts, and plugin approvals.
- Settings UI: Extensions tab (list, approve, reload, model tool-use toggle), allowlisted folders, SearXNG URL, Invocation timeouts, and a COPY MCP SETUP button for the `claude mcp add` command.
- Model swap: the model list shows only `.gguf` files, each with its size and a VRAM fit estimate (fits in VRAM, partial offload, and so on). Selecting a model saves it, restarts the engine, and waits for `/health` before reporting success. The status bar shows the model that is actually loaded.

#### Computer use (scaffold, not yet active)

- `core_system/computer/` defines the action model (screenshot, click, move, drag, type, key, scroll, wait) with strict validation, a backend interface, and a safety policy: off by default, approval required, app allowlist, per-turn action cap, and blocked system key combinations such as Win+R and Ctrl+Alt+Del. No backend is implemented and the model is never offered these tools in v1.6.0. A Windows backend and tool-loop integration are planned for v1.6.1-beta, with full support in v1.6.1.

#### API

All endpoints except `/health` require `Authorization: Bearer <API_KEY>`.

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /settings` | API key | Return all settings. |
| `POST /settings` | API key, 30/min | Update settings. Setting `model.active` validates the file in `models/`, writes `ACTIVE_MODEL_NAME` to `.env`, and returns `restart_required: true`. |
| `POST /invoke` | API key, 60/min | Run a delegated task with the file tools. Body: `task`, `paths`, `return_mode` (`full` / `review` / `status_only`), `model` (accepted, not yet used). Returns `answer`, `summary`, `action_only`, `model_used`, `steps`. Returns 403 if no folders are allowlisted or a path is outside them. |
| `POST /ask/cancel` | API key | Stop the running `/ask` or `/ask/stream` generation. Returns `{"cancelled": true}`, or `false` if nothing was running. |
| `POST /ask`, `POST /ask/stream` | API key, 60/min | New request field `web` (run a web search first). New response fields `reasoning` (the model's thinking, separated from the answer), `cancelled`, and `notice` (for example, why a requested search did not run). `/ask/stream` also emits `{"tool": name, "status": "start" \| "ok" \| "error"}` events. |
| `GET /health` | None | New fields `idle_s`, `inflight`, `pid` and `model`, used by the Relay and the model swap. |

### Changed

- Uncensored kernel. Peridot no longer adds refusals of its own. `config/constitution.json` dropped the `refusal_topics` list, the `[KERNEL PANIC]` refusal rule, the "sterile runtime" identity and the English/ASCII-only rule. The input keyword filter in `core_system/security.py`, which rejected any prompt that mentioned strings such as `subprocess.`, `eval(` or `os.system`, was removed; prompt text is never executed. This only removes Peridot's own layer: any alignment trained into a model's weights still applies (see Known limitations).
- Rewritten constitution. The system prompt now gives the model its identity, the loaded model's name and today's date, and an accurate per-turn statement of what it can do (available tools, whether web access is on). Guidelines are in plain language: answer the latest message directly, be honest about capabilities, never claim to have searched or read something without a tool result, and match the user's language and tone. Tool and reasoning tags no longer appear in the instructions.
- Reasoning handling. For thinking models, prompts open the reasoning block themselves and the parser takes the answer from after the last `</think>`, so reasoning does not leak into answers.
- Sampling. Repeat penalty defaults to 1.0 for thinking models (1.1 otherwise), overridable with `REPEAT_PENALTY`.
- Input limit raised from 10,000 to 24,000 characters, shared by the UI and server. Over-length input is reported as too long instead of being labelled malicious.
- UI design system. The PeridotDZN brand palette (Lime `#00FF19`, Black, Dusty Grape, Mint Cream, Dusty Taupe) is defined in one place; Segoe UI / DejaVu Sans for interface text and Consolas for code; consistent spacing; themed scrollbars and tabs.
- UI performance. Streaming appends only new text instead of redrawing the whole reply on every update; auto-scroll happens only when already at the bottom; telemetry uses one background worker instead of a new thread every 1.5 seconds; kinetic scrolling runs at 16 ms frames (was 5 ms); the spellcheck dictionary loads after the window appears.
- Installer. `install_wizard.py` installs requirements without replacing a source-built engine, uses the CUDA 12.4 wheel index for the stock `llama-cpp-python`, warns when run outside a virtual environment, offers web search as an opt-in step, and ends with a v1.6.0 summary that includes the MCP setup command.
- Repository. Launch video added under `assets/video/`; `.gitignore` covers the user `extensions/` folder (`storage/`, which holds `settings.json`, was already ignored).

### Fixed

- Model swap did nothing. The previous implementation reported success without changing the model. Swaps now persist the choice, restart the engine and confirm the new model is loaded.
- Reasoning text leaked into answers when a model quoted reasoning tags or produced more than one reasoning block.
- Tool calls in Qwen's native XML format were ignored, which could leave the model repeating "let me look that up" without ever searching.
- Empty-answer retries no longer re-insert the legacy analysis scaffold for thinking models and no longer store tool-call fragments as answers.
- Chat history never stores tool-call-only or placeholder answers, and such entries from older sessions are filtered out so the model does not imitate them.
- First-boot API key race: the server and UI could generate different keys, causing 403 errors. Key creation is now serialised with an exclusive lock file.
- Fresh installs failed on torch: the wheel URL in `requirements.txt` contained a raw `+`, which download.pytorch.org rejects with 403. It is now encoded as `%2B`.
- UI stability: Tk calls from background threads (telemetry, voice, system messages) now run on the main thread; blocking requests (VRAM reclaim, research toggle) no longer freeze the window.
- Smaller UI fixes: the `clear` command crashed; the window icon path pointed at a missing file; the status bar was clipped on scaled displays; the research toggle changed state even when the server refused.
- `/skill` turns appeared twice in the history sent to the model.

### Security

- Plugin sandbox (defense in depth). Each plugin call runs in a fresh `python -I` child process with a 30-second timeout. On Windows the child joins a Job Object (512 MB memory cap, kill-on-close, no child processes); on Linux it uses `setrlimit`. A Python audit-hook policy limits file access to the plugin's own folder and your allowlisted folders, allows network access only if the manifest requests it, and blocks subprocess creation, `os.system` and `ctypes`. Installation-time approval, bound to a hash of the plugin's files, is the primary control.
- Allowlisted folders. Delegated tasks can only touch folders you list in Settings. Paths are fully resolved (symlinks followed, `..` collapsed) before the containment check, writes require a per-folder write flag, and errors never include file contents.
- SSRF guard. `web_fetch` refuses private, loopback, link-local and reserved addresses, including when reached through a redirect. The SearXNG URL can only come from Settings; a URL supplied by the model is discarded.
- Authentication. API key comparison is constant-time (`hmac.compare_digest`).
- Keyword filter removal. The removed input filter matched words in chat messages, which are only ever sent to the model and never executed, so it blocked legitimate questions without protecting anything. The controls that do protect the system are unchanged: API key authentication, rate limits, file path blacklists and model download validation.
- The plugin sandbox is not kernel-enforced: a deliberately hostile plugin can bypass audit hooks (for example through native extension modules). Only approve plugins you trust. Kernel-level isolation (AppContainer on Windows, Landlock on Linux) is planned.

### Known limitations

- Removing Peridot's own refusals does not remove refusals trained into a model's weights. For fully uncensored output, use an uncensored or abliterated GGUF.
- Tool-use quality depends on the model. The 1.6-bit 27B default can produce malformed tool calls; these are ignored safely.
- DuckDuckGo's HTML page is not a stable API and may change; SearXNG is the more reliable option.
- `/invoke` accepts but ignores the `model` field; delegated tasks use the loaded model. Per-request model selection is planned for v1.6.1-beta.
- Plugins can only use the standard library and Peridot's own dependencies; per-plugin dependencies are planned for v1.6.1-beta.
- Running `pip install -r requirements.txt` on a machine with the native engine build replaces it with the stock `llama-cpp-python==0.3.23`, which cannot run the 27B model.

### Upgrade notes

From v1.5.4 or v1.6.0-BETA:

1. Update dependencies inside the project venv by running `python install_wizard.py`, or rebuild the engine with `scripts/build_llama_cpp_python.ps1`. Do not run `pip install -r requirements.txt` over a native engine build.
2. Settings are now stored in `storage/settings.json` and managed through the UI or `/settings`. `ACTIVE_MODEL_NAME` in `.env` is still the model loaded at boot, and a swap from the UI updates it.
3. Extensions go in `extensions/skills/` and `extensions/plugins/` at the project root. The folder is ignored by git.
4. Web search: install the bundled plugin from the installer or the Extensions tab, approve it, then switch WEB on. Optionally set a SearXNG URL in Settings.
5. MCP server: allowlist at least one folder in Settings, then use COPY MCP SETUP or run `claude mcp add peridot -- <venv python> <Peridot>\mcp\peridot_mcp.py`. Codex CLI and Gemini CLI configurations are in `mcp/README.md`.
6. Constitution: `config/constitution.json` was rewritten. If you customised it, re-apply your changes to the new file.

### Testing

- New suites: settings, extensions, sandbox, tool loop, web search, `/invoke`, Relay, MCP bridge, UI static checks, UI panels, and fix-pass regressions for core and UI (`tests/test_v160_*.py`).
- Full suite under the project venv: 473 passed, 1 skipped (the live-server authentication check, which needs a running engine); ruff clean.
- Live UI tests share one window per session (`tests/conftest.py`) because Tcl on Windows cannot start a second interpreter in one process.

---

## [v1.6.0-BETA] - 2026-09-27

Release Summary: Native CUDA Engine, Qwen3.8-27B Default, Streaming and Request-Path Latency

This is a beta because the 27B install path (source-built engine) has been validated on one machine only: RTX 5050 Laptop 8GB (sm_120), Ryzen 7 250 AI, Windows 11. Every number below was measured there; results files are under `benchmarking/results/`.

### Performance

| Metric | v1.5.4 | v1.6.0 |
|---|---|---|
| Default model | Qwen2.5-14B Q4_K_M (28/48 layers on GPU) | Qwen3.8-27B UD-IQ1_S (all layers on GPU) |
| Decode | 5.31 t/s | 23.61 t/s |
| Prefill, ~1.7k-token prompt | ~34 t/s | ~500 t/s |
| Per-request F@H handoff | 2005-2015 ms | 0-4 ms |
| `/ask` turn 1 | 18.81 s | 2.23 s |
| Empty-answer retries (27B, 6 turns) | 4/6 | 0/6 |
| Server cold start | 33.67 s | 24.09 s |
| Vector search, 100k chunks | 258 ms/query | 8.4 ms/query |

### Added

- Native engine build: `scripts/build_llama_cpp_python.ps1` builds `llama-cpp-python` ea3b56bd (llama.cpp fb34fc262) from a long-path-safe clone, auto-detects the GPU architecture, sets up MSVC + Ninja, and keeps the built wheel under `%LOCALAPPDATA%\peridot\wheels`. It takes about 20-25 minutes.
- Qwen3.8-27B-UD-IQ1_S is the default model. The post-v1.5.4 revert conditions are met: it loads, and a real benchmark exists (`decode_rate_20260925_224748.json`). f16 KV cache, 8k context from a measured per-model table.
- Token streaming: `POST /ask/stream` (NDJSON deltas, then one final response). `/ask` is unchanged. The UI renders a dim `>> reasoning...` while the model thinks, then streams the answer.
- FreeThink part 1: a thinking registry (`model_supports_thinking()`, vocab-pre `qwen35`) and a scaffold bypass. Native `<think>` models no longer get the `[ANALYSIS]`/`[KERNEL_RESPONSE]` mandate, which caused the empty-answer retries.
- Installer runs the new default: `install_wizard.py` recommends the 27B on 8GB+ NVIDIA, offers the native build on Windows, and falls back to the stock wheel + Qwen2.5-3B if the build is declined or fails. It writes `ACTIVE_MODEL_NAME` to `.env`.
- Provider knobs: `n_ubatch`, `n_threads_batch`, `kv_cache_type`, `use_mlock`, streaming `on_chunk`; config `THREADS` (physical cores), `THREADS_BATCH` (logical), `UBATCH_SIZE=512`, `KV_CACHE_TYPE=f16`.
- Benchmarks: `benchmark_turn_latency.py`; `benchmark_decode_rate.py --sweep` with a long-prompt prefill probe.

### Fixed

- 2 s tax on every request: the F@H websocket was contacted even when F@H wasn't running, and a refused localhost connect on Windows takes about 2 s. `fah_listening()` now checks the socket table first (0.4 ms).
- `/shutdown` did nothing: it relied on `werkzeug.server.shutdown`, removed in Werkzeug 2.1, so the engine kept running and holding VRAM.
- Duplicated user turn: the server re-read the just-written question from the ledger and appended it again.
- Upgrade crash: a v1.5.4 install updated with `git pull` has no 27B file and no `ACTIVE_MODEL_NAME`, and the server exited on boot. It now falls back to Qwen2.5-14B or another local GGUF, with a warning.
- New PDFs were invisible to RAG until restart: UI-side ingest now goes through the server.
- Voice input was dead on fresh installs: `PyAudio` is back in requirements (the refactor dropped it; `speech_recognition.Microphone` imports it at runtime).
- Latent turbovec crash: the native path is only used when the installed turbovec exposes the API it calls. 0.7.1 doesn't, so it is refused and the requirements pin dropped.
- UI freezes: the VRAM bar used `nvidia-smi` on the Tk thread (about 1.7 s per call); it now uses NVML (<1 ms). The UI process no longer imports torch.
- `>> >>` double prefix on some UI system messages.

### Changed

- ZAT-SCS is opt-in (`ZAT_SCS_ENABLED=1`); no microphone stream or keyboard hook starts by default.
- `/ask` waits on a `threading.Condition` instead of 100 ms polling; the 2 s `COOLDOWN` sleep and per-request `llm.reset()` are gone.
- Vector search fallback vectorised (contiguous matrix + mat-vec + argpartition); embedder query memo (one embed per request, was three); chat ledger in WAL mode.
- Refactor audit (2026-09-14/15) closed out: dead code removed across `audit.py`, `security.py`, `constitution.py`, telemetry and the FSM.

### Known limitations

- CUDA 13.2 miscompiles llama.cpp's IQ-quant kernels on sm_120 (garbage output, no error). The build script skips 13.2; use 13.1.
- The stock PyPI `llama-cpp-python` cannot run the 27B. Without the native build, use Qwen2.5-14B or smaller.
- Linux GPU inference and non-Blackwell GPUs remain unvalidated.
- `MAX_TOKENS=1024` is still shared by the `<think>` block and the answer (no truncation observed yet).
- Deferred to v1.6.x: FreeThink part 2 (reasoning budget, show-reasoning toggle, ledger column), child process per model + `POST /model/swap`, episodic memory, a quality check for `--sweep`, and routing Tk updates from background threads through `root.after`.

### Testing

- 188 tests (1 skipped: live-server auth), ruff clean. New: kernel FSM, stream route, history dedupe, `stream_visible_body`, scaffold bypass, vector-search brute-force equivalence, missing-model fallback.

---

## [post-v1.5.4f] - 2026-08-20

Release Summary: Chat Ledger Degenerate Feedback Loop Remediation & Response Contract Alignment

### Root cause analysis

- The generation failures were not quantization degradation. `[post-v1.5.4e]` treated empty or `<think>`-only completions as instruction-following loss in `Qwen3.8-27B-UD-IQ1_S` (~1.56 bits/weight). Session audit logs contradict this: failing turns logged premature stops (`Tokens: 0` to `Tokens: 3`) against a 1024-token budget. A model broken by extreme quantization emits random or ungrounded tokens; stopping immediately points to a stop-condition signal. Consistent `MEMORY MISS` and `L1 MISS` events on failing turns, with zero `[ZAT-SCS] Predictive preemption hit!` entries, also ruled out speculative KV prefetching and semantic cache corruption.
- A feedback loop through the persisted ledger. In `storage/chat_ledger.db`, failing turns were those where the model generated a complete `[ANALYSIS]` block ending at an empty `[KERNEL_RESPONSE]` header (~50 tokens matching system prompt boilerplate). `core.py` stored this raw output, reasoning scaffolding included, in the ledger. `server.py` then re-injected the trailing 6 turns into the next prompt, and a history of turns ending at an empty header led the model to repeat the pattern deterministically. This explains why failures did not track query complexity (basic arithmetic failed while complex physics succeeded) and why outcomes shifted as the 12-message sliding window advanced.
- The formatting fallback hid the defect. `server.py` wrapped missing `[ANALYSIS]` tags in boilerplate headers (`[ANALYSIS]\nEnforced kernel formatting fallback.\n\n[KERNEL_RESPONSE]\n{final_response}`). Given an unclosed `<think>` fragment, this produced a valid structure with an empty body. Downstream code could not tell valid responses from empty ones, and `ui.py` split on `[KERNEL_RESPONSE]` and rendered empty chat turns without an error.

### Fixed

- Unified response contract in `constitution.py`: added `strip_reasoning()`, `parse_kernel_response()` and `format_kernel_response()` next to the kernel prompt definitions. `server.py` and `core.py` now share one parser, which also strips unclosed `<think>` tails before storage.
- Empty-response detection and retries in `server.py`: completions are parsed structurally instead of matched as strings. If an assistant turn is empty, the request is retried once with the scaffolding pre-seeded into the assistant turn (`<think>\n\n</think>\n\n[ANALYSIS]\n...\n\n[KERNEL_RESPONSE]\n`) so generation cannot stop on the header token. If it is still empty, the engine returns an explicit `[KERNEL FAULT]` instead of silent whitespace.
- Structured output logging in `server.py`: `RAW_OUTPUT | <tag> | finish=<reason> | prompt_tokens=N | budget=N | text=<repr>`. Recording `finish_reason` with token counts separates context budget exhaustion from premature stop tokens.
- Scaffolding isolation in `core.py`: chat persistence stores only the parsed answer body. `[ANALYSIS]` blocks and `<think>` chains are kept out of `storage/chat_ledger.db`, so they no longer re-enter the prompt.
- History sanitization in `chat_ledger.py`: `get_history()` drops historical assistant turns with empty bodies, together with their user turns, which keeps strict user/assistant alternation. This neutralizes the 135 corrupted rows already stored without truncating the database.
- Sampling defaults in `config.py` now suit thinking models: `TEMPERATURE` 0.1 -> 0.6, `TOP_P` 0.9 -> 0.95, `TOP_K` = 20, passed through `server.py`. Near-greedy sampling had made the loop deterministic by removing the entropy needed to escape repetition. All remain configurable through environment variables.
- FAISS property compatibility in `command_router.py`: aliased `ntotal` to `size` on `IdMapIndex`. This fixes `'IdMapIndex' object has no attribute 'ntotal'` crashes in the `status` and `ingest` commands.
- Session resumption bounds in `server.py`: `_ensure_active_session()` now respects `SESSION_RESUME_WINDOW_S` (default 6 hours). Before, it always resumed the most recent session from `list_sessions(limit=1)`, which locked restarts into a single June development session (`55a71b3f`). `_autotitle_session()` names new sessions from their first user prompt.
- Explicit failure reporting in `ui.py`: a blank parse result now renders a `[KERNEL FAULT]` notice pointing to `RAW_OUTPUT` in the console logs.
- Model selector in `ui.py`: a `<FocusOut>` binding withdraws the `ttk::combobox::PopdownWindow` toplevel when the main window loses focus, so the dropdown no longer floats over other windows during Alt-Tab.

### Changed

- Metrics clarification: `Kernel Panics: 1` and `Avg Handoff Latency: 1483.37ms` in `logs/stability_metrics.json` are lifetime aggregate counters over 280 handoffs and 218 inferences, not session regressions. `ghost_audit.log` shows zero panic events, and the ~2000ms handoff latencies come from polling for the external Folding@home client reaching the 20-iteration/100ms timeout in `server.py`.

### Testing

- Added `tests/test_response_contract.py` with 7 cases covering response parsing against corrupted strings taken from historical databases, plus the history sanitization filters. All pass alongside `tests/test_turbovec_index.py` and `tests/test_vault.py`.

### Known limitations

- The changes are validated against recorded failure data, historical ledger entries and unit tests, but not yet in a fresh physical hardware session.
- `scripts/build_llama_cpp_python.ps1` has not been run; testing used the packaged `llama_cpp_python==0.3.23` wheel and `IQ1_S` quantization.

---

## [post-v1.5.4e] - 2026-08-20

Release Summary: Model Support Audit — Metadata-Driven Chat Template Resolution

### Changed

- GGUF metadata inspection: replaced filename heuristics with direct inspection of GGUF headers (`general.architecture` and `tokenizer.ggml.pre`) using `llama.cpp/gguf-py`. All 8 local models were audited; 4 Llama-family models (`arch=llama, vocab_pre=llama-bpe`) and 2 Qwen2.5 models (`arch=qwen2, vocab_pre=qwen2`) map to the expected templates.
- Chat template dispatch in `constitution.py`: `get_model_format()` reads `tokenizer.ggml.pre` via `_read_gguf_metadata()` (cached by path) and resolves it against `_VOCAB_PRE_TO_FORMAT`. Substring matching (`"llama"` / `"mistral"`) remains only as a fallback when headers cannot be read.

### Fixed

- Mistral-Nemo chat template: `Mistral-Nemo-Instruct-2407-Q4_K_M.gguf` defaulted to ChatML (`<|im_start|>` / `<|im_end|>`) because its filename lacked `"llama"` or `"qwen"`. The model specifies `arch=llama, vocab_pre=tekken`, which needs Mistral V3-Tekken formatting (`[INST] ... [/INST]`). Mistral formatting is now supported in `constitution.py` (`get_chat_template`), in context compilation in `builder.py` (`build_full_context`), and in the stop tokens in `server.py`.
- Template resolution was checked against all 8 on-disk GGUF files: `Mistral-Nemo-Instruct-2407-Q4_K_M.gguf` returns `mistral` and the other formats are unchanged.

### Known limitations

- Mistral template syntax and stop tokens (`</s>`) match the official V3-Tekken specification but have not been validated in live inference on hardware.
- Native `<think>` handling for Qwen3.5 is still missing from the prompt builders.
- `get_assistant_start()` and `get_stop_tokens()` are still unused in `server.py` and `builder.py`, which define tokens inline.

---

## [post-v1.5.4d] - 2026-08-20

Release Summary: Multi-Token Prediction (MTP) Build Infrastructure for Qwen3.8-27B

### Root cause analysis

- The `missing tensor 'blk.64.ssm_conv1d.weight'` error when loading `Qwen3.8-27B-UD-Q2_K_XL.gguf` was neither a truncated download nor a VRAM allocation failure. The vendored `llama.cpp` checkout (`commit 715b86a3`) supports the `qwen35` architecture and its Multi-Token Prediction (MTP) head (`src/models/qwen35.cpp`), loading block 64 through `load_block_mtp()` without `ssm_conv1d`. The installed pre-built `llama_cpp_python==0.3.23` wheel predates upstream qwen35 support and does not recognize MTP layers.

### Added

- `scripts/build_llama_cpp_python.ps1`: clones `abetlen/llama-cpp-python`, replaces the bundled `vendor/llama.cpp` submodule with the repository's updated checkout, and compiles locally with `GGML_CUDA=on`.
- Documented the `llama_cpp_python==0.3.23` entry in `requirements.txt` as a temporary PyPI fallback until local CUDA compilation is available.

### Known limitations

- The script needs Visual Studio Build Tools and the CUDA Toolkit. It has not been run on the host yet, so hardware validation and VRAM layer derivation for Qwen3.8-27B are pending.

---

## [post-v1.5.4c] - 2026-08-20

Release Summary: Documentation Version Synchronization and Repository Cleanup

### Changed

- Version alignment: stale v1.5.3 references became v1.5.4 in `README.md`, `SECURITY.md`, `docs/architecture/RUNTIME_GUARANTEES.md`, `docs/architecture/v1.5_memory_flow.md`, `docs/markdowns/CONTRIBUTING.md`, `docs/markdowns/MEDICAL_RESEARCH_INTEGRATION.md`, `requirements.txt` and `cowork/PERIDOT_TRACKER.md`. Historical release records and fixed dependency pins (`joblib==1.5.3`) were left alone.
- `README.md` now presents ZAT-SCS as a core subsystem of v1.5.4 rather than a past milestone, and the roadmap section matches the Frontier Roadmap milestones (v1.6.x multi-engine providers and TurboVec memory, v1.7.x sandboxed REPL and sovereign web gateway, v1.8.x React WebUI).
- Replaced emoji glyphs in the Hardware Support matrix with standard markdown badges and text labels.
- Audited comments in the first-party source trees (`core_system/`, `config.py`, `server.py`, `setup.py`, `ui.py`, `benchmarking/`, `tests/`) to keep them technical and concise.

### Notes

- Historical `Co-Authored-By` commit trailers from past development cycles were reviewed in Git history. Changing them would need an interactive rebase and force push, so they were left as is to keep commit hashes intact.

---

## [post-v1.5.4b] - 2026-08-20

Release Summary: Benchmark Methodology Rectification & Inference Provider Abstraction

### Performance

- Corrected throughput for `Qwen2.5-14B-Instruct-Q4_K_M.gguf`. The 62.38 t/s reported earlier came from the benchmark design, not inference speed. `benchmark_inference.py` used static prompts across iterations, so after the first turn `server.py` served cached completions from the Layer 1 semantic cache. Logs showed 3 real GPU inferences and 30 cache hits. The actual decode rate on an RTX 5050 Laptop GPU is 4.00 t/s median (mean 4.03, stdev 0.21, range 3.81-4.27, prefill 23.83 t/s). The earlier 39 t/s baseline was measured under the same conditions and is retracted as an evaluation baseline too.
- New `benchmarking/benchmark_decode_rate.py` calls the provider interface directly, with no HTTP, caching or RAG layers, and uses tokenizer token counts and unique prompt sets to measure true decode speed.
- `benchmark_inference.py` documentation now says it measures end-to-end request turnaround latency, not raw generation throughput.

### Added

- Inference provider abstraction (`BaseInferenceProvider`): a provider contract defining `load()`, `unload()`, `generate_stream()`, `tokenize()` and `ProviderCapabilities` (`engine`, `context_window`, `supports_thinking`, `supports_vision`, `supports_streaming`). It is the base for later ExLlamaV2 and vLLM backends.
- `LlamaCppProvider` wraps `llama_cpp_python` in that abstraction, with recoverable `ProviderLoadError` handling, engine-agnostic prefill/decode timing metrics, and GhostLogger audit integration.
- Format-based engine registry: models are routed by file extension (`.gguf` goes to `LlamaCppProvider`; `.exl2` and `.safetensors` are stubs).

### Security

- Removed a legacy fallback API key (`08101954`) and a console print from `benchmarking/api_client.py`. The client now requires explicit environment configuration, with automated regression tests.

### Known limitations

- The 25 t/s target for default 27B models is out of reach on the 8GB RTX 5050 target hardware, where a 14B model reaches 4.00 t/s with 28 offloaded layers. The acceptance criteria will be revised in v1.6.x.
- `BaseInferenceProvider` is not yet wired into the `server.py` lifecycle or the `/model/swap` routes; that is scheduled for the next iteration.

---

## [post-v1.5.4] - 2026-08-19

Release Summary: Default Model Reversion to Qwen2.5-14B

### Changed

- `ACTIVE_MODEL_NAME` in `config.py` is back to `Qwen2.5-14B-Instruct-Q4_K_M.gguf`. Until the runtime supports MTP layers in the 27B model, the 14B is the fully validated baseline.
- The provisional 20-layer GPU allocation table for `Qwen3.8-27B-UD-Q2_K_XL.gguf` stays in `_PROVISIONAL_GPU_LAYERS` (`config.py`) for future runtime updates.

### Root cause analysis

- `Qwen3.8-27B-UD-Q2_K_XL.gguf` (9,828,981,664 bytes) was intact and matched upstream. The `missing tensor 'blk.64.ssm_conv1d.weight'` error comes from the runtime treating block 64 as a recurrent layer instead of an MTP layer.

### Benchmarks (RTX 5050 Laptop 8GB, AMD Ryzen 7 250 AI, Windows 11)

Measured on `Qwen2.5-14B-Instruct-Q4_K_M.gguf` with `GPU_LAYERS=28`, `CONTEXT_LENGTH=4096`, 10 iterations per workload:

| Workload | Avg Tokens | Avg Time | Throughput | Std Dev |
|---|---|---|---|---|
| Short | 28 | 3.65s | 7.57 t/s | +/- 0.37 |
| Medium | 79 | 3.65s | 21.34 t/s | +/- 1.07 |
| Long | 231 | 3.66s | 62.38 t/s (median)* | +/- 3.36 |

*The long-workload figure was later found to reflect L1 semantic cache hits, not GPU execution. See `[post-v1.5.4b]` for verified throughput.

### Known limitations

- The 27B model still cannot boot under `llama-cpp-python==0.3.23`. The model file is kept on disk as `Qwen3.8-27B-UD-Q2_K_XL.mtp-head.gguf.bak`.

---

## [v1.5.4-STABLE] - 2026-08-19

Release Summary: Linux System Support and Zero-Cloud Sovereignty Lock

### Added

- Desktop session detection (`native`, `x11`, `wayland`, `headless`) in `core_system/telemetry/keyboard.py`, using `sys.platform`, `XDG_SESSION_TYPE`, `$WAYLAND_DISPLAY` and `$DISPLAY`.
- Acoustic-only telemetry under Wayland. Where the display server blocks global keystroke interception through `pynput` (Wayland, headless), the telemetry engine sets the keystroke weight to zero (`w_key -> 0.00`) and interaction probability falls back to acoustic density:
  ```text
  P(I_t) = min(1.0, P(I_{t-1}) * e^(-lambda * dt) + w_aud * g(A))
  ```
  This stops missing sensors from reporting a false idle state.
- Subprocess-isolated model downloads: `core_system/model_fetch.py` fetches repositories in a short-lived subprocess, so network access exists only for the download and the parent process stays isolated.
- `is_model_download_safe()` in `core_system/security.py` checks repository and file strings against strict character whitelists to block path traversal, shell injection and extraction outside the target directory.
- Linux deployment guides for Debian 12, Ubuntu 22.04+ and Arch Linux in `docs/markdowns/COMMUNITY_INSTALL.md`.

### Security

- Offline network lock: `config.py` sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` right after loading configuration, so a modified `.env` cannot open external connections.
- Boot-time check: `assert_main_process_offline()` in `server.py` aborts boot with a critical security log if the network flags have been altered.
- Cross-platform path sanitization: `is_file_safe()` now checks normalized literal paths as well as resolved ones. This closes platform-specific traversal holes and extends protection to `/sys/`, `/proc/` and `.ssh/` on Windows and Linux.
- 39 new tests in `tests/test_v154_linux_sovereignty.py` cover session classification, telemetry degradation, network isolation and traversal blacklists (50 tests in the suite).

### Changed

- RAG embedding weights are resolved locally from `models/embeddings/all-MiniLM-L6-v2/` before any remote lookup (`core_system/memory/embedder.py`).
- If vector dependencies are missing, `server.py` now falls back to direct model inference instead of crashing.
- Path concatenation across core modules moved to `pathlib.Path`. Third-party directories such as Folding@home are resolved through environment variables.

### Known limitations

- Linux deployment paths and security boundaries are covered by automated tests, but live GPU inference is unverified on Linux hardware.
- The shipped default model `Qwen3.8-27B-UD-Q2_K_XL.gguf` fails to load under the pinned runtime (see `[post-v1.5.4]`).

---

## [v1.5.3-ZAT_SCS] - 2026-07-18

Release Summary: Zero-Overhead Active Telemetry (ZAT) & Speculative Context Streaming (SCS)

### Added

- Telemetry daemon: a 10Hz background loop tracks operator engagement and computes interaction probability `P(I_t)`.
- Keystroke cadence monitor: an isolated `pynput` listener with a 10-event sliding window measures typing interval acceleration `f(C)`.
- Acoustic envelope tracker: a `sounddevice.InputStream` monitor captures ambient sound and tracks RMS signal density `g(A)`.
- Engagement decay-acceleration model:
  ```text
  P(I_t) = min(1.0, P(I_{t-1}) * e^(-lambda * dt) + w_key * f(C) + w_aud * g(A))
  ```
  When the probability reaches 0.65, the finite state machine moves to `KernelState.SPECULATIVE_PREPARED`.
- Dynamic CUDA compute partitioning: when engagement is detected, background compute (Folding@home) is throttled to 10% of Streaming Multiprocessor (SM) capacity, and it is suspended entirely during inference.
- Unified memory weight pre-mapping: `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1` is set during speculative states so model weights are mapped into GPU page tables while you type, which removes the initial cold-start latency.
- Speculative KV cache prefetching: a background worker uses the local runtime slots through `/slots/0/restore` to stage KV cache contexts before the query is submitted.
- Prefill bypass: `/ask` in `server.py` detects pre-staged state, skips the VRAM purge check and generates immediately to cut Time-to-First-Token (TTFT).

### Changed

- `core_system/telemetry.py` is now a package (`core_system/telemetry/`) with separate configuration, orchestration and client modules.
- `StabilityLedger` is still exported from the package root (`__init__.py`) for backward compatibility.

---

## [v1.5.2-STABLE] - 2026-06-08

Release Summary: Dynamic VRAM Partitioning and Stability Enhancements

### Fixed

- Dynamic VRAM allocation: `_calculate_gpu_layers` in `config.py` now computes layer offloading dynamically and sends excess layers to system RAM when the model needs more than 75% of available VRAM. This prevents out-of-memory errors on 8GB hardware.
- FAISS ABI compatibility: updated `faiss-cpu` dependencies to remove `ValueError: input not a numpy array` caused by ABI differences between NumPy 2.x and SWIG bindings on Windows.
- Context window overflow: `server.py` now limits semantic context blocks to 8000 characters and trims conversational history when generation headroom drops below 128 tokens, which prevents runtime aborts on dense document retrievals.

### Changed

- Text rendering in `ui.py` uses dynamic height calculation and sub-pixel scrolling for high-refresh-rate displays.

---

## [v1.5.1-STABLE] - 2026-06-08

Release Summary: Security Perimeter Hardening, Dynamic VRAM Auto-Scaling, and Persistent Chat History

### Security

- API keys: removed the legacy static key (`08101954`). `config.py` now generates a 256-bit key (`secrets.token_hex(32)`) on first setup and stores it in the local `.env`.
- Pickle to JSON: `core_system/memory/vault.py` now serializes metadata with `json.load()` and `json.dump()` instead of `pickle.load()` and `pickle.dump()`, which removes a remote code execution vector through modified metadata files.
- Subprocess hardening: removed `shell=True` from every `subprocess.check_output()` call to `nvidia-smi` in `ui.py`. Commands are passed as argument lists with window suppression flags (`0x08000000`).
- CORS: `server.py` now accepts cross-origin requests only from `http://127.0.0.1:5000` and `http://localhost:5000`.

### Added

- Multi-session SQLite chat ledger (`core_system/chat_ledger.py`): persistent sessions, message logging and sliding-window history (`get_history(session_id, limit=6)`), wired into `/ask` so context carries across sessions.
- Dynamic VRAM discovery: `_detect_total_vram_mb()` in `config.py` queries the driver for GPU VRAM at boot.
- Dynamic layer and context scaling:
  - Layer offloading: models using <75% of total VRAM are fully offloaded (`GPU_LAYERS=99`); larger models are partially offloaded (`GPU_LAYERS=20`), with CPU execution (`GPU_LAYERS=0`) as the fallback.
  - Context: 8192 tokens for >10GB VRAM, 4096 tokens for <=10GB VRAM, 2048 tokens for CPU execution.
- Document provenance: `core_system/memory/vault.py` prefixes ingested chunks with `[SOURCE DOC: {filename}]` so the model can cite source documents.
- Structured PDF extraction: `core_system/memory/vault.py` now calls PyMuPDF's `fitz.get_text("text", sort=True)`, which keeps column layouts in tabular documents.

---

## [v1.5.0-STABLE] - 2026-06-03

Release Summary: Split-Tensor Allocation, FSM Hardware Watchdogs, and Multi-Sector Interface

### Added

- 14B model support: the primary weights are now `Qwen2.5-14B-Instruct-Q4_K_M.gguf`, with `GPU_LAYERS=20` to split tensor computation between 8GB of GPU memory and system RAM.
- Direct VRAM monitoring: `_execute_vram_purge` reads NVIDIA NVML through `pynvml` and queries the bytes the hardware actually reclaimed, not cached operating system metrics, before allocating tensors.
- FSM panic safeguards: a 7500MB VRAM ceiling prevents display driver resets. The purge threshold is lowered to 200MB, and a 2.0-second timeout moves the kernel to a safe panic state if resources do not clear.
- Multi-sector interface: the UI is a modular `ttk.Notebook` with three sectors:
  - Chat Matrix: conversation and generation.
  - Kernel Vault: live RAG ingestion and status.
  - Settings: runtime configuration and hardware parameters.
- Administrative console: a telemetry dashboard reading `/telemetry/stability` shows finite-state-machine state, health indicators, inference metrics and recovery counts.
- Background compute toggles: UI switches mapped to `/telemetry/enable` and `/research/disable` pause or resume background Folding@home.
- Hardware-aware model list: scanning the model directory compares local `.gguf` sizes to current VRAM and tags each model `[HIGH]`, `[MEDIUM]` or `[LOW/CRITICAL]`.
- CLI vault ingestion (`ingest_vault.py`): a standalone tool that parses, chunks, embeds and indexes documents into the FAISS index without the GUI.
- Binary PDF extraction through PyPDF2, and FAISS retrieval depth raised from `top_k=3` to `top_k=6`.
- Character-bounded sliding window chunking (<800 characters) replaces newline-based chunking to improve embedding density.
- Automated document staging: ingested files move from `input/` to `input/processed/` after indexing, to prevent duplicate processing.
- Interactive text search: an in-memory search overlay (`Ctrl+F`) with match highlighting and clipboard export.

### Changed

- `build_system_prompt` now sets strict operational constraints that restrict answers to the retrieved RAG context and stop ungrounded knowledge from leaking in.

### Fixed

- NumPy AVX2 crash: NumPy is pinned to a stable 1.x release to avoid binary ABI crashes during vector indexing.
- Kernel startup `NameError`: `PeridotProductionKernel()` is now instantiated in the global scope before engine initialization.
- `.gitignore` now excludes the transient FAISS index file (`aether_cold_storage.db`).

---

## [v1.4.0-STABLE] - 2026-05-14

Release Summary: TurboQuant Architecture & Sovereign Runtime Finalization

### Added

- Importance matrix quantization (I-Quants): support for `IQ3_XXS` and FP4 model architectures, cutting active VRAM overhead by ~1.5GB while improving reasoning throughput.
- Two runtime profiles:
  - Deep Thinker: `Llama-3-8B-Instruct (IQ3_XXS)` at 60.5 t/s and ~4.5GB VRAM.
  - Agile / Daily Driver: `Qwen 2.5 3B (Q4_K_M)` at 101.9 t/s and ~2.7GB VRAM.
- Interactive deployment wizard (`setup.py`): rebuilt to check host GPU VRAM and recommend an execution profile before initialization.
- Cryptographic environment setup: authentication now generates a local 16-byte hex `API_KEY` stored in `.env`.
- Network air-gap: setup injects offline flags (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`) so no telemetry leaves the machine.
- Licensing: distributed under the MIT License.

### Changed

- Standard `Q4_K_M` quantizations for 8B models are deprecated to remove memory bus bottlenecks on 8GB VRAM hardware.
- Context window ceiling set to 8192 tokens and generation temperature to 0.1, to maximize document retrieval fidelity.
- WebSocket background compute handoff finalized: pause signals go out in ~21ms and VRAM recovery completes in under 510ms.
- `RESEARCH_IDLE_THRESHOLD` reduced to 30 seconds so background scientific compute resumes soon after you stop interacting.
- Aether-Route: semantic embedding models (`all-MiniLM-L6-v2`) run entirely on the host CPU and system RAM, leaving GPU memory for generation and background workloads.
- Refreshed architecture diagrams, memory flow topologies and performance benchmarks across the project documentation.

---

## [v1.3.2-beta] - 2026-05-13

Release Summary: Memory Deduplication, Source Attribution & Air-Gapped Operation

### Added

- SHA-256 memory deduplication: `registry.json` tracking in `vector_store.py` records SHA-256 hashes of indexed files, so nothing is embedded twice.
- Source attribution: RAG context injection in `server.py` tags document blocks with `[SOURCE: filename]` and tells the model to cite sources.
- `index_all.py`: a batch script that processes files in `input/`, skips duplicates and indexes new content into FAISS.

### Security

- `API_KEY` moved from application source to `.env`, with a `.env.example` template and `.gitignore` entries.
- `core.py` sends `Authorization: Bearer` headers on generation requests and shutdown routines.

### Changed

- Strict offline mode: global environment variables `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` disable external network calls in HuggingFace libraries.
- Vector retrieval depth raised to `top_k=3`.
- `config.py` calls `load_dotenv()` before module imports so environment variables are consistent at startup.

### Fixed

- API key desynchronization: 403 Forbidden handshake errors came from independent processes generating different ephemeral keys. Keys are now read from `.env`.
- HTTP payload headers: `core.py` now sends `Content-Type: application/json` explicitly, fixing client-server communication errors.

---

## [v1.3.1-beta] - 2026-05-11

Release Summary: Aether-Route Architecture & RAG Synchronization

### Added

- Aether-Route CPU semantic router: embedding and intent classification run on CPU cores, which preserves VRAM on systems with 4GB to 6GB of GPU memory.
- Separate query and prompt payloads: `core.py` sends `server.py` an isolated query for vector search and the full prompt for generation, so conversational history no longer degrades search precision.
- Forensic auditing: RAG subsystem state is tracked in GhostLogger, including real-time VRAM usage, routing latency and generation speed.

### Changed

- The ephemeral L1 memory cache lives only in `server.py`; duplicate cache logic in `core.py` was removed to prevent state desynchronization.
- Retrieved document context goes inside the system instruction block instead of being appended to user prompts, which improves model compliance with source material.
- Vault CLI: `vault.py` has a standalone entry point for batch processing via `python core_system/memory/vault.py ingest`.

### Fixed

- Cache method signatures: corrected argument handling across `EphemeralCache.add()` and `EphemeralCache.search()` to resolve `TypeError` exceptions.
- GhostLogger audit routines crashed with `TypeError: not all arguments converted`; the logging format is fixed.
- Repetitive context loops: the semantic router vectorized the full conversation history instead of the current prompt, causing false-positive cache hits and repeated responses.
- Module imports: `vault.py` and `main.py` now resolve the project root (`sys.path.insert`) so they run from any working directory.
- Windows file handles: explicit context managers and garbage collection release PDF handles right after vectorization.

### Performance

- `all-MiniLM-L6-v2` embedding routines are tuned for multi-core AMD Ryzen processors, with embedding latencies below 30ms.

---

## [v1.3.0-beta] - 2026-03-30

Release Summary: Dual-Tier Memory Engine & Sterile RAG Architecture

### Added

- Two-tier memory: an ephemeral Layer 1 RAM cache for fast query matching and a persistent Layer 2 FAISS vector index for document search.
- Isolated RAG extraction (`_ask_ai_isolated`): a separate execution path in `core.py` that queries document context without conversational history, preventing hallucinations and context pollution.
- `CommandRouter` separates administrative operations from generation requests.
- `ingest` command in the router interface triggers document parsing and vectorization directly.
- GhostLogger background auditing: a non-blocking JSONL audit logger in `core_system/audit.py` with a 1MB rotating log file.
- Token authentication: `@require_auth` Bearer token validation on server routes.
- Stress-testing benchmarks for cold starts, VRAM handoffs, memory stability and FAISS search latency.

### Changed

- Document retrieval needs the explicit `vault [query]` syntax, which saves resources during ordinary chat.
- FAISS L2 search distance threshold raised from 1.5 to 1.85 to improve recall on concise search terms.
- Inference route moved from `/chat` to `/ask`, with a unified JSON payload.
- Version designation updated to v1.3.

### Fixed

- Conversational history leakage: document retrieval prompts are now isolated from conversational buffers.
- Windows file locking ([WinError 32]): file operations use `with fitz.open(...)` context managers, and garbage collection is scheduled to release OS file locks after ingestion.
- GPU architecture conflicts: the embedding model runs on CPU only, avoiding CUDA compilation and compute architecture conflicts.
- Benchmark cold start timeouts: runners pass authentication tokens and allow for initial model weight loading time.
- Logger compatibility: legacy `.record()` calls are aliased to `.info()` in `setup_ghost_logger`.

---

## [v1.2.2-beta] - 2026-03-14

Release Summary: Empirical Benchmarking and Security Hardening

### Security

- In-memory ephemeral authentication (CWE-312 mitigation): plaintext key storage (`auth.token`) is gone. Keys are generated in memory, held in `os.environ` and discarded on shutdown.
- Input validation: regex filters intercept command injection and script execution patterns before prompts reach inference.
- Path traversal rules: strict checks block system paths (`C:\Windows\System32`, `/etc/`) and sensitive files (`.ssh/id_rsa`, `.env`).
- Subprocess allowlist: WebSocket commands for the Folding@home integration are limited to `pause`, `unpause`, `finish` and `shutdown`.
- Constant-time authentication comparison with `secrets.compare_digest()` in `server.py` prevents timing attacks on token verification.
- Local API rate limit: 60 requests per minute per IP.
- Fail-safe configuration: if `constitution.json` is missing or unparseable, handling defaults to restrictive permissions (`allow_file_read: False`).

### Added

- `tests/security_tests.py` automates tests of containment boundaries and defensive controls against simulated attack payloads.
- Hardware benchmarking scripts `benchmarks/vram_test.py` and `benchmarks/inference_test.py` measure hardware metrics directly.
- `SECURITY.md` and `BENCHMARKING.md` guidelines.
- Structured audit logging: `logs/ghost_audit.jsonl` for telemetry events and `logs/security.log` for rejected requests and access violations.

### Performance

- Verified on an NVIDIA RTX 5050 Laptop GPU: 6.55ms VRAM swap latency and 45-55 t/s inference on Llama-3 8B.

---

## [v1.2.1-beta] - 2026-03-10

Release Summary: Security Perimeter, Memory Optimization, and Secured Command Routing

### Security

- Localhost Bearer authentication: local API token validation (`auth.token`) and Bearer token enforcement on all Flask endpoints.
- The core system prompts now set boundaries against arbitrary system file deletion and unauthorized data egress, while still allowing unrestricted processing of authorized developer tasks.

### Added

- Direct GPU telemetry: `pynvml` (via `nvidia-ml-py`) in the VRAM state machine monitors GPU memory use directly.
- `/health` route in `server.py` for startup polling.

### Changed

- Folding@home orchestration moved from subprocess CLI polling to local WebSocket communication (port 7396), with 21ms handoff latency.
- The background compute state manager moved into `server.py`, tying state transitions to the inference lifecycle.
- `command_router.py` now dispatches system commands through authenticated HTTP API calls.

### Fixed

- Unbounded chat history memory leak in `core.py`: a sliding context window now keeps the 10 most recent messages (5 turns).
- Subprocess module resolution: `main.py` sets `sys.path` so it no longer fails to import when launched from other directories.
- Startup race conditions: `launcher.py` polls the `/health` endpoint instead of sleeping with fixed `time.sleep()` intervals.
- Subprocess buffer deadlocks: server stdout and stderr go to `logs/server.log`, so pipe buffer saturation no longer stalls execution.
