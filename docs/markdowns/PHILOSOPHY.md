<div align="center">

# PERIDOT | CORE PHILOSOPHY

*Build first. Ship code. No hype.*

</div>

## The cloud is the wrong default

Most AI today is built as a service. A query crosses continents to a centralized data center that burns power, bandwidth and hardware to process something your own machine could run. That is an engineering failure presented as a business model.

You already own the CPU and the GPU, and you already pay the electricity bill. Most consumer AI ignores that hardware and sells you centralized inference, a permanent API dependency, telemetry, subscription lock-in and opaque execution, while your local compute sits idle. Peridot is the correction.

## Local execution

Peridot runs entirely on your own silicon: no cloud inference, no remote orchestration, no hidden dependency chain. That gives you:

- zero network latency
- deterministic runtime behavior
- full data privacy
- offline operation
- transparent execution
- hardware-level sovereignty

Local inference has been possible for years. What held it back was software built around dependency instead of efficiency.

## The user is sovereign

Everything in Peridot follows from that, and the runtime is built to keep operator authority over the machine.

**Zero telemetry.** The environment is air-gapped at the architectural level (`HF_HUB_OFFLINE=1`). Peridot does not phone home, transmit prompts, stream telemetry, synchronize hidden analytics or require cloud authorization.

**Cryptographic authorization.** No subsystem is trusted implicitly. Background processes and auxiliary modules cannot take hardware resources without explicit, authenticated handshakes. The system assumes all input is hostile until validated and denies privilege escalation by default.

**Mutable boundaries.** Peridot ships security defaults in `core_system/data/constitution.json` to protect the host. You may tighten them, loosen them, replace the constitution or remove the restrictions entirely. The kernel obeys the host operator, not a remote corporation, a cloud policy team or an external moderation layer.

## The economic argument

Cloud AI companies depend on you believing that local inference is impractical, consumer hardware is insufficient and centralized inference is mandatory. That belief is useful to them and technically wrong. The result is API quotas, subscription fees, lock-in, telemetry harvesting and usage restrictions. Peridot rejects that model.

## What local inference delivers

An 8GB laptop GPU such as the RTX 5050 can run quantized models approaching GPT-3.5-class capability entirely offline. No data center and no external orchestration.

On the validated baseline, decode runs at 23.6 tokens/sec (see the [README](../../README.md#performance)), which is faster than human reading speed. At that point the bottleneck is software design, not inference.

The Aether-Route architecture exists to protect VRAM. Semantic retrieval and context orchestration run on the CPU and in system RAM, so the GPU stays free for tensor execution, which keeps the system responsive and stable under tight VRAM limits.

The running cost is $0 a month: no API rent, no subscription, no mandatory cloud infrastructure.

## Distributed compute

The future of AI is not one facility drawing the power of a city. It is distributed, local and operator-controlled. Thousands of local machines processing information independently are more resilient than a few centralized monopolies on hyperscale infrastructure. Personal GPUs should wake when needed, run locally and privately, release resources cleanly and stay under their owner's authority. We think that is practical systems engineering.

The hardware exists, the models exist, and the infrastructure exists. Software built around sovereignty instead of dependency was the missing piece, and Peridot exists to fill that gap.

## Final principle

Modern AI increasingly normalizes surveillance, dependency, opacity and forced centralization. Peridot rejects that.

```text
Your hardware.
Your intelligence.
Your authority.
```

<div align="center">

**Engineered by uncoalesced**

</div>
