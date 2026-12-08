<div align="center">

# PERIDOT KERNEL | SECURITY POLICY

### Threat Model & Defense Architecture — v1.6.1b0

</div>

## Threat model

Peridot runs on local hardware and assumes the following.

- **The host OS is trusted.** The machine and its operating system are under the operator's control. Peridot does not depend on remote infrastructure.
- **The user is the administrator.** The person at the terminal sets policy. Peridot adds no remote policy enforcement, hidden moderation or cloud-managed restrictions.
- **Other local processes may be hostile.** Malware, unauthorized scripts and compromised browser tabs may try to hijack the inference API, drain VRAM, read context memory, abuse subprocess execution or interfere with orchestration. The defenses below are built for that case.

## Active defenses

### Local-only API

The inference server binds to `127.0.0.1` by default (`SERVER_HOST` in `config.py`) and does not accept outside traffic. It sends no CORS headers, so browsers block cross-origin reads.

### Offline libraries

`config.py` sets `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` to `1` after `.env` loads, so a stale or hand-edited `.env` cannot reopen outbound traffic. Model downloads run in a separate child process, the only part of the system allowed network access. Peridot does not phone home.

### API authentication

`server.py` reads an API key from the untracked `.env` file and returns `403` for any request without a matching `Authorization: Bearer` header. The setup wizard generates the key with `secrets.token_hex(32)`.

### Volatile answer cache

The L1 cache (`l1_cache`) lives in RAM only and is lost on shutdown. Context memory reaches disk only when you ingest documents into the vault.

### Input handling

`core_system/security.py` caps prompts at 24,000 characters and strips null bytes. It does not filter content: prompt text is never executed, and keyword blocking refused legitimate questions. Execution is restricted where it happens, by the plugin sandbox, the allowlist for delegated file access, and the path blacklist.

### Folding@Home commands

The research module only sends a fixed set of Folding@Home commands: `pause`, `unpause`, `finish` and `shutdown`. Anything else is rejected and logged as a security block.

### Path blacklist

Core routing refuses sensitive system paths before touching the filesystem. Examples are `/etc/` and `C:\Windows\`; the full list is `SENSITIVE_DIRS` in `core_system/security.py`.

## Reporting a vulnerability

Do **not** open a public GitHub issue for any of these:

- arbitrary code execution
- VRAM hijacking
- authentication bypass
- unauthorized API access
- telemetry leakage
- sandbox escape
- privilege escalation

Report it privately to:

```text
uncoalesced@gmail.com
```

Include reproduction steps, the affected subsystem, proof-of-concept details and your environment. We will acknowledge reports within 48 hours, validate the finding, coordinate a fix, and prepare patches before public disclosure. Please keep the report private until then.

---

<div align="center">

`PERIDOT SECURITY POLICY` · `v1.6.1b0`

**Engineered by uncoalesced**

</div>
