<div align="center">

# PERIDOT | CORE PHILOSOPHY

*Build first. Ship code. No hype.*

</div>

## The cloud is the wrong default

Most AI today is built as a service. A query crosses continents to a centralized data center that burns power, bandwidth and hardware to process something your own machine could run. That is an engineering failure presented as a business model.

You already own the CPU and the GPU, and you already pay the electricity bill. Most consumer AI ignores that hardware and sells you inference by subscription, with telemetry attached, while your own GPU sits idle. Peridot uses the GPU you have.

## Local execution

Peridot runs inference, retrieval and chat history on your own machine. Nothing is sent to a cloud model, so a prompt costs no network round trip, your documents never leave the disk, and the kernel keeps working with the network cable pulled.

Local inference has been possible for years. What held it back was software built around dependency instead of efficiency.

## The user is sovereign

The person at the keyboard decides what the machine does, and the runtime is built around that.

**Zero telemetry.** Peridot does not phone home, send prompts anywhere or need a cloud account. The main process runs with `HF_HUB_OFFLINE=1`. Only two things go online, and only when you ask: the model picker, which checks and downloads models from Hugging Face, and web search, which is off by default.

**Authorization.** Every server route except `/health` needs the 256-bit key the setup wizard generates. Plugins run only after you approve them, and an approval is tied to a hash of the plugin's files, so any edit revokes it. Background work such as Folding@home has to hand the GPU back before a prompt runs.

**Mutable boundaries.** Peridot ships security defaults in `core_system/data/constitution.json` to protect the host. You may tighten them, loosen them, replace the constitution or remove the restrictions entirely. The kernel follows its operator. No remote policy team or moderation layer sits above you.

## The economic argument

Cloud AI companies do well when you believe that consumer hardware cannot run a useful model. That belief is wrong, and it is what keeps API quotas, subscription fees and usage restrictions in place.

## What local inference delivers

An 8GB laptop GPU such as the RTX 5050 can run quantized models approaching GPT-3.5-class capability with no network connection.

On the validated baseline, decode runs at 23.6 tokens/sec (see the [README](../../README.md#performance)), which is faster than people read. At that speed the bottleneck is software design, not inference.

The Aether-Route architecture exists to protect VRAM. Semantic retrieval and context assembly run on the CPU and in system RAM, so the whole 8GB stays free for the model.

The running cost is $0 a month beyond your electricity.

## Distributed compute

We would rather see AI run on thousands of personal machines than in a few data centers that each draw as much power as a city. Many independent machines are harder to take down, price-gouge or surveil than a handful of hyperscale providers. A personal GPU should wake when it is needed, run privately, release its memory cleanly when it is done, and answer only to its owner. Peridot is our attempt at the software that makes that work.

## Final principle

```text
Your hardware.
Your intelligence.
Your authority.
```

<div align="center">

**Engineered by uncoalesced**

</div>
