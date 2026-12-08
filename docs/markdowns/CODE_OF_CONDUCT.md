<div align="center">

# PERIDOT COMMUNITY PROTOCOL

*Conduct for contributors, researchers, auditors and operators.*

</div>

## Purpose

Peridot is a local AI kernel built around operator control, transparent execution, hardware ownership and auditable behavior. This repository is for people who believe intelligence should stay under the direct control of the user. Taking part means being professional, technically honest, and respectful of other contributors and operators.

The principle behind every rule here:

```text
The user owns the machine.
Therefore the user controls the intelligence running on it.
```

## Expected conduct

Act in good faith and keep the discussion technically serious. We value:

- honest technical discussion and respectful disagreement
- transparent benchmarking and reproducible research
- constructive code review
- accurate documentation and verifiable performance claims
- responsible security disclosure
- attribution of external work and dependencies

Experiments, optimization, architectural disagreement, performance competition, independent forks and subsystem replacement are all welcome, as long as they stay technically honest and professionally conducted.

## Unacceptable conduct

**Security violations:** malicious code injection, credential harvesting, intentional backdoors, exploits deployed against contributors, unauthorized access attempts, tampering with audit infrastructure, and bypassing permission systems without disclosure.

**Technical dishonesty:** fabricated benchmarks, manipulated telemetry, falsified performance claims, misleading hardware disclosures, plagiarism, deliberately deceptive documentation, and presenting AI-generated code as human-authored core runtime logic. Peridot is built around verifiability, and false claims damage that.

**Community abuse:** harassment, intimidation, personal attacks, hate speech, discrimination, doxxing, sustained hostile conduct, and trolling meant to derail technical discussion. Disagreement is fine. Hostility is not.

**Sovereignty violations:** hidden telemetry, undisclosed cloud routing, deceptive data collection, covert analytics and deliberately obscured execution behavior. Contributors who try to introduce these without explicit disclosure may be removed from the project permanently.

## Contributor expectations

Contributors who change core systems should keep the code readable and auditable, behavior deterministic where practical, dependencies transparent, and security in mind.

A change that affects inference behavior, telemetry, permission handling, authentication, logging, benchmarking or orchestration should document what changed, why, and its operational, security and hardware implications.

## Benchmarking integrity

Benchmarks must reflect real-world execution. We do not accept cherry-picked synthetic runs, hidden overclock profiles, misleading token-throughput numbers, falsified latency measurements, undisclosed hardware acceleration or manipulated VRAM reporting.

When you publish results, disclose the hardware, quantization level, runtime backend, operating system, relevant optimization flags, and any thermal or power limits. The ARPM suite (see [`BENCHMARKING.md`](../../benchmarking/BENCHMARKING.md)) exists to make runs reproducible.

## Security disclosure

Security research is welcome. If you find a privilege escalation path, authentication weakness, remote execution vector, sandbox escape, audit bypass, permission-layer flaw or inference isolation failure, report it privately before disclosing it publicly:

```text
uncoalesced@gmail.com
```

Do not publish active exploits that target users before a fix is available. [`SECURITY.md`](../../SECURITY.md) has the full policy.

## Enforcement

Maintainers may reject contributions, remove discussions, revoke collaboration access, block malicious actors, remove deceptive benchmark submissions and permanently ban hostile participants when behavior is malicious, deceptive, destructive, abusive or intentionally destabilizing. Enforcement decisions put ecosystem integrity, contributor safety, technical trustworthiness and operational security ahead of visibility or contributor status.

Peridot is not a sanitized corporate discussion space. Strong technical disagreement, direct criticism and architectural disputes are acceptable, and evidence-driven argument is encouraged. Bad-faith hostility, deception, harassment, ideological spam, performative outrage and malicious disruption are not.

## Open architecture

Peridot supports independent forks, subsystem replacement, custom constitutions, modified safety boundaries, alternative inference backends and experimental orchestration layers. You can disagree with an implementation decision without being treated as an adversary.

## AI usage

AI-assisted tooling is allowed. Core runtime architecture, security systems, orchestration logic and benchmark claims must stay understandable and reviewable by humans. Disclose it when AI-generated code materially contributes to infrastructure, benchmarking, orchestration, automation or security-sensitive functionality. Generating code you do not understand is discouraged.

## License

By taking part you acknowledge that the project is MIT licensed, and that forks, derivative work and commercial use are permitted unless an individual component says otherwise.

<div align="center">

**Engineered by uncoalesced**

</div>
