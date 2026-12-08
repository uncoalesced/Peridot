<div align="center">

# CONTRIBUTING TO PERIDOT

*Build first. Ship code. No hype.*

</div>

Peridot is an open-source local AI kernel. It runs fully local and air-gapped, with no hidden telemetry, remote inference or centralized dependency. We welcome contributions in local AI infrastructure, VRAM optimization, inference acceleration, security engineering and systems architecture, as long as they follow the directives below. For what the project is and how to install it, see the [README](../../README.md); for the reasoning behind the directives, see [`PHILOSOPHY.md`](PHILOSOPHY.md). Use of AI tooling is covered in the [code of conduct](CODE_OF_CONDUCT.md).

## Directives

A pull request that violates one of these will be rejected.

### 1. Zero cloud

Peridot does not phone home. We will not merge changes that add remote inference APIs, telemetry harvesting, cloud-dependent orchestration, hidden analytics, an external vector database dependency or non-transparent remote execution. That includes OpenAI or Anthropic integrations, telemetry SDKs, silent HuggingFace trackers and cloud-first middleware.

One exception, planned for v1.8.x: the optional, opt-in local WebUI may offer cloud inference backends (for example OpenAI or Anthropic) as an explicit user choice, disabled by default. This applies only to the WebUI. The core kernel, the Tkinter Glass Box app and all inference-provider and storage code beneath them stay zero-cloud with no exceptions. A cloud backend selected in the WebUI must never become reachable from, or silently default into, the native app or any headless or SSH-driven usage.

### 2. Security by design

Anything involving routing, execution control, file access, subprocess behavior, runtime permissions, authentication or external interaction must go through the security boundary in `core_system/security.py`. We reject changes that bypass sanitization, weaken authentication, circumvent permission validation, reduce audit visibility or add opaque execution behavior.

### 3. The VRAM state machine

VRAM is finite and inference always has priority. Changes to Folding@home integration, telemetry, background workers, RAG indexing, asynchronous pipelines or other auxiliary services must keep VRAM arbitration fast. The target handoff latency is:

```text
<500ms
```

Do not introduce persistent VRAM starvation, unnecessary CUDA initialization, blocking GPU synchronization or runaway memory allocation. The kernel has to stay responsive under sustained load.

### 4. Hardware agnosticism

Peridot is optimized for NVIDIA Blackwell-class hardware, but it must degrade gracefully. Detect unsupported hardware cleanly, fall back to CPU safely, avoid hard crashes when CUDA is missing, and keep behavior deterministic where practical. Do not break community support for ROCm, Vulkan, CPU-only execution, Intel Arc or AMD Radeon with assumptions tied to one architecture.

## Workflow

### 1. Fork and clone

Fork the repository, then:

```bash
git clone https://github.com/YOUR-USERNAME/Peridot.git
cd Peridot

python -m venv venv
```

Activate the environment.

Linux / macOS:

```bash
source venv/bin/activate
```

Windows PowerShell:

```powershell
.\venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt --upgrade
```

### 2. Environment

Never commit API keys, authentication tokens, runtime credentials or `.env` files. Create your local configuration and set `API_KEY` before launching:

```bash
cp .env.example .env
```

### 3. Branches

Do not commit to `main`. Create a branch for each piece of work:

```text
feat/your-feature-name       e.g. feat/fp4-turboquant
fix/issue-description        e.g. fix/l1-cache-collision
sec/vulnerability-patch      e.g. sec/auth-timing-attack
docs/update-name
```

```bash
git checkout -b feat/your-feature-name
```

## Submitting

### Commits

Make atomic commits with descriptive messages, following Conventional Commits:

```text
<type>: <description>
```

Good:

```text
feat: implement Aether-Route CPU semantic router
```

```text
fix: patch L1 cache type error during context injection
```

```text
sec: harden subprocess sanitization boundary
```

Bad:

```text
fixed stuff
```

```text
update server.py
```

```text
misc changes
```

### Pull requests

Say what the PR accomplishes, concisely and precisely. Describe its effect on VRAM usage, inference speed, memory pressure, telemetry behavior, runtime stability and security boundaries. State what you tested on: hardware, operating system, inference backend and any relevant runtime conditions. For example:

```text
Validated on RTX 5050 Laptop GPU
16GB DDR5 RAM
Windows 11
CUDA 12.1
Llama-3-8B Q4_K_M
```

## Review

We review pull requests for adherence to the directives above, security, runtime stability, preservation of the VRAM state machine, code clarity, Pythonic efficiency, auditability and deterministic behavior. A PR may be rejected if it weakens transparency, adds unnecessary abstraction, damages stability, reduces operator control or compromises local-first execution.

We prefer transparency, performance, security and deterministic local execution over hype-driven architecture, unnecessary frameworks, opaque automation, dependency bloat and cloud convenience. The project is built for operators, not consumers.

Peridot is not meant to become another surveillance platform wearing an AI interface. Every contribution should serve this: your hardware, your model, your authority.

<div align="center">

**Engineered by uncoalesced**

</div>
