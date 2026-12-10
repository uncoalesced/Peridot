# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | TIER PLANNER (Python reference implementation)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
# Ideas credited: hot/warm/cold expert tiers (hottest experts in VRAM, remainder in a RAM tier, rest
# left in the file) from basalt (MIT) src/core/expert_tier.cpp; layer-ordered spill and sizing the
# tiers from free (not total) memory after a reserve from magnitude (Apache-2.0) docs/engine/scheduling.md.
# No code copied.
"""
plan(tensors, hardware, ctx, model) -> JSON-serialisable placement plan; plan_json(...) -> str.

A Rust port must match plan_json() byte for byte, so everything is integer arithmetic:
  * sizes are bytes unless a key ends in _mib; GiB inputs become MiB by floor(gb * 1024)
  * tensors are bucketed by name (see _GROUPS), never by order
  * divisions are floor, except per-expert slot size which is ceil

Inputs
  tensors   [{name, size_bytes, dtype}]  GGUF tensor directory (tiering.gguf_dir.read_tensor_dir)
  hardware  core_system.hardware.detect_hardware() dict (uses backend, vram_free_gb, ram_avail_gb)
  ctx       target context in tokens
  model     {name, family, n_experts, kv_bytes_per_token_f16}  (gguf_dir.read_model_meta)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from core_system import modelfit

SCHEMA = 1
MIB = 1 << 20
RAM_RESERVE_MIB = 1536                                # OS + embedder
VRAM_OVERHEAD_MIB = int(modelfit.OVERHEAD_GB * 1024)  # runtime context + buffers (MEM-F6: counted, not ignored)
MIN_CTX = 2048
KV_SHARE = (1, 4)                                     # KV may take at most 1/4 of the pool it lives in
KV_TYPES = (("f16", 1, 1), ("q8_0", 17, 32), ("q4_0", 9, 32))  # bytes factor vs f16 (n/d)
PLE_REGEX = "(ngram|engram|per_layer_token_embd)"
DEFAULT_KV_PER_TOKEN = 131072

# First match wins.
_GROUPS = (
    ("ple", re.compile(PLE_REGEX)),
    ("mtp", re.compile(r"^mtp\.|nextn")),
    ("experts", re.compile(r"ffn_(gate|up|down)_exps")),
    ("shared_expert", re.compile(r"shexp")),
    ("router", re.compile(r"ffn_gate_inp")),
    ("norms", re.compile(r"norm")),
    ("ssm", re.compile(r"ssm_|delta|linear_attn")),
    ("attention", re.compile(r"attn_")),
    ("embd_output", re.compile(r"^(token_embd|output)")),
    ("ffn", re.compile(r"ffn_")),
)
_BLK = re.compile(r"^blk\.(\d+)\.")


def _group(name: str) -> str:
    return next((g for g, rx in _GROUPS if rx.search(name)), "other")


def _pick_kv(kv_tok: int, ctx: int, cap: int) -> tuple[str, int, int]:
    """Largest-precision KV type that fits `cap`; halve ctx (floor MIN_CTX) before giving up on q4_0."""
    c = ctx
    while True:
        for kv_type, n, d in KV_TYPES:
            size = kv_tok * c * n // d
            if size <= cap:
                return kv_type, c, size
        if c // 2 < MIN_CTX:
            n, d = KV_TYPES[-1][1:]
            return KV_TYPES[-1][0], c, kv_tok * c * n // d
        c //= 2


def plan(tensors: list[dict], hardware: dict, ctx: int, model: dict | None = None) -> dict:
    model = model or {}
    always: dict[str, int] = {}
    layer_base: dict[int, int] = {}
    layer_exps: dict[int, int] = {}
    glob = ple_bytes = ple_count = 0
    for t in tensors:
        name, size, g = t["name"], int(t["size_bytes"]), _group(t["name"])
        m = _BLK.match(name)
        layer = int(m.group(1)) if m and g != "mtp" else None
        if g == "ple":
            ple_bytes, ple_count = ple_bytes + size, ple_count + 1
        elif g == "experts" and layer is not None:
            layer_exps[layer] = layer_exps.get(layer, 0) + size
        else:
            always[g] = always.get(g, 0) + size
            if layer is None:
                glob += size
            else:
                layer_base[layer] = layer_base.get(layer, 0) + size
    layers = sorted(set(layer_base) | set(layer_exps))
    n_layers = len(layers)
    base = [layer_base.get(i, 0) for i in layers]
    exps = [layer_exps.get(i, 0) for i in layers]
    n_experts = int(model.get("n_experts") or 0)
    is_moe = n_experts > 0 and sum(exps) > 0

    backend = hardware.get("backend", "cpu")
    gpu = backend != "cpu"
    vram_free_mib = int(hardware.get("vram_free_gb", 0) * 1024) if gpu else 0
    ram_avail_mib = int(hardware.get("ram_avail_gb", 0) * 1024)
    vram_avail = max(0, vram_free_mib - VRAM_OVERHEAD_MIB) * MIB if gpu else 0
    ram_avail = max(0, ram_avail_mib - RAM_RESERVE_MIB) * MIB

    kv_tok = int(model.get("kv_bytes_per_token_f16") or DEFAULT_KV_PER_TOKEN)
    kv_type, ctx_out, kv_bytes = _pick_kv(kv_tok, ctx, (vram_avail if gpu else ram_avail) * KV_SHARE[0] // KV_SHARE[1])

    always_total = glob + sum(base)
    if gpu and always_total + kv_bytes <= vram_avail:
        layers_gpu, exp_budget = n_layers, vram_avail - always_total - kv_bytes
    else:
        layers_gpu, exp_budget = 0, 0
        if gpu:  # attention/dense weights do not all fit: offload the last n layers (llama.cpp order)
            for n in range(n_layers - 1, 0, -1):
                if glob + sum(base[n_layers - n:]) + kv_bytes * n // n_layers <= vram_avail:
                    layers_gpu = n
                    break
    gpu_always = glob + sum(base[n_layers - layers_gpu:]) if layers_gpu else 0
    kv_cpu = kv_bytes - kv_bytes * layers_gpu // n_layers if n_layers else kv_bytes
    ram_need_base = always_total - gpu_always + kv_cpu
    ram_budget = max(0, ram_avail - ram_need_base)

    experts = {"hot_vram": 0, "warm_ram": 0, "cold_disk": 0, "per_expert_slot_bytes": 0,
               "llama_vram_layers": 0, "llama_n_cpu_moe": 0}
    exp_vram_used = exp_ram_used = 0
    if is_moe:
        slot = sum(-(-e // n_experts) for e in exps)  # bytes of one expert index across all layers
        hot = min(n_experts, exp_budget // slot)
        warm = min(n_experts - hot, ram_budget // slot)
        m_layers = 0
        while m_layers < n_layers and sum(exps[n_layers - m_layers - 1:]) <= exp_budget:
            m_layers += 1
        experts = {"hot_vram": hot, "warm_ram": warm, "cold_disk": n_experts - hot - warm,
                   "per_expert_slot_bytes": slot, "llama_vram_layers": m_layers,
                   "llama_n_cpu_moe": n_layers - m_layers}
        exp_vram_used, exp_ram_used = hot * slot, warm * slot
    # hot/warm/cold are experts PER LAYER (the same count in every layer; strata picks which ones
    # from its expert profile); cold experts stay in the GGUF file and page in through mmap.

    flags = ["-ngl", "0" if not gpu else "999" if layers_gpu == n_layers else str(layers_gpu)]
    if is_moe and gpu and layers_gpu == n_layers and experts["llama_n_cpu_moe"]:
        flags += ["--n-cpu-moe", str(experts["llama_n_cpu_moe"])]
    if ple_count:  # in-file PLE tensors stay mmapped on CPU; llama-server's --ple means "extra shard FILE"
        flags += ["--override-tensor", PLE_REGEX + "=CPU"]
    flags += ["-fa", "on"]
    if kv_type != "f16":
        flags += ["-ctk", kv_type, "-ctv", kv_type]
    flags += ["-c", str(ctx_out)]
    if always.get("mtp"):  # built-in MTP head; draft depth 2 per Unsloth's MTP notes, one slot
        flags += ["--spec-type", "draft-mtp", "--spec-draft-n-max", "2", "-np", "1"]
    # strata-poly's own CLI: --vram-pool is a switch (no MiB value); the family goes in plan.model.family
    strata = (["--expert-profile"] if is_moe else []) + (["--vram-pool"] if gpu else []) + \
             ["--kv", "fp16" if kv_type == "f16" else kv_type]  # strata-poly spells f16 "fp16"

    warnings = []
    if ram_need_base + exp_ram_used > ram_avail:
        warnings.append("ram_overcommit")
    if gpu and layers_gpu < n_layers:
        warnings.append("partial_gpu_offload")
    return {
        "schema": SCHEMA,
        "model": {"name": str(model.get("name") or ""), "family": str(model.get("family") or "generic"),
                  "n_layers": n_layers, "n_experts": n_experts if is_moe else 0, "moe": is_moe},
        "hardware": {"backend": backend, "vram_free_mib": vram_free_mib, "ram_avail_mib": ram_avail_mib,
                     "nvme": hardware.get("nvme")},
        "budget": {"vram_mib": vram_avail // MIB, "ram_mib": ram_avail // MIB,
                   "vram_overhead_mib": VRAM_OVERHEAD_MIB if gpu else 0, "ram_reserve_mib": RAM_RESERVE_MIB},
        "ctx": ctx_out, "ctx_requested": ctx,
        "kv_type": kv_type, "kv_bytes": kv_bytes,
        "always_vram": {"bytes": always_total, "groups": dict(sorted(always.items()))},
        "layers": {"gpu": layers_gpu, "cpu": n_layers - layers_gpu},
        "experts": experts,
        "ple": {"bytes": ple_bytes, "tensors": ple_count, "placement": "disk_mmap"} if ple_count else None,
        "usage": {"vram_mib": (gpu_always + (kv_bytes - kv_cpu) + exp_vram_used) // MIB,
                  "ram_mib": (ram_need_base + exp_ram_used) // MIB},
        "llama_flags": flags,
        "strata_flags": strata,
        "warnings": warnings,
    }


def plan_json(tensors: list[dict], hardware: dict, ctx: int, model: dict | None = None) -> str:
    return json.dumps(plan(tensors, hardware, ctx, model), sort_keys=True, indent=2) + "\n"


CTL_PATH = Path(__file__).resolve().parent.parent.parent / "tools" / ("peridot-ctl.exe" if os.name == "nt" else "peridot-ctl")


def run_plan_json(tensors: list[dict], hardware: dict, ctx: int, model: dict | None = None) -> str:
    """plan_json() from the Rust sidecar (B8) when it is installed and `tiering.rust_ctl` is on.

    The Rust port is golden-tested to give the same bytes; any failure (missing exe, bad exit,
    timeout, non-plan output) falls back to the Python planner, so nothing hard-depends on Rust.
    """
    try:
        from core_system import settings
        use_ctl = settings.get("tiering.rust_ctl") is not False
    except Exception:
        use_ctl = True
    if use_ctl and CTL_PATH.is_file():
        try:
            req = json.dumps({"tensors": tensors, "hardware": hardware, "ctx": ctx, "model": model or {}})
            out = subprocess.run([str(CTL_PATH), "plan"], input=req, capture_output=True, text=True,
                                 encoding="utf-8", timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0 and json.loads(out.stdout).get("schema") == SCHEMA:
                return out.stdout
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
            pass
    return plan_json(tensors, hardware, ctx, model)
