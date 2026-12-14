# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.1 | GGUF TENSOR DIRECTORY READER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------
"""
Header-only GGUF reads for the tier planner (the vendored llama.cpp/gguf-py reader
memmaps the file, but only the header pages are touched; the mmap is closed like
prompting.constitution._read_gguf_metadata does).

    shard_paths(path)       -> [Path, ...]   all shards of a split GGUF, in order
    read_tensor_dir(path)   -> [{name, size_bytes, dtype}, ...]  across all shards
    read_model_meta(path)   -> {name, family, n_layers, n_experts, kv_bytes_per_token_f16}
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
SPLIT_RE = re.compile(r"^(.*)-(\d+)-of-(\d+)\.gguf$", re.I)


def shard_paths(path) -> list[Path]:
    """Every shard of a split GGUF (-00001-of-0000N or -01-of-0N), or [path]. Raises ValueError if one is missing."""
    p = Path(path)
    m = SPLIT_RE.match(p.name)
    if not m:
        return [p]
    stem, width, total = m.group(1), len(m.group(2)), int(m.group(3))
    shards = [p.with_name(f"{stem}-{i:0{width}d}-of-{total:0{width}d}.gguf") for i in range(1, total + 1)]
    missing = [s.name for s in shards if not s.is_file()]
    if missing:
        raise ValueError(f"Split GGUF is missing shard(s): {missing}")
    return shards


def _gguf():
    p = str(_ROOT / "llama.cpp" / "gguf-py")
    # A wheel has no vendored copy; fall back to an installed gguf package.
    if p not in sys.path and Path(p).is_dir():
        sys.path.insert(0, p)
    import gguf
    return gguf


def _close(reader) -> None:
    mm = getattr(reader, "data", None)
    mm = getattr(mm, "_mmap", mm)
    try:
        mm.close()
    except Exception:
        pass


def _field(reader, key):
    f = reader.fields.get(key)
    if f is None:
        return None
    v = f.parts[f.data[0]]
    try:
        return bytes(v).decode("utf-8", errors="ignore") if f.types and f.types[0].name == "STRING" else v[0].item()
    except Exception:
        return None


def read_tensor_dir(path) -> list[dict]:
    gguf = _gguf()
    out = []
    for shard in shard_paths(path):
        reader = None
        try:
            reader = gguf.GGUFReader(str(shard), mode="r")
            out += [{"name": t.name, "size_bytes": int(t.n_bytes), "dtype": t.tensor_type.name}
                    for t in reader.tensors]
        finally:
            _close(reader)
    return out


def read_model_meta(path) -> dict:
    """Planner meta from the first shard's KV header. Missing keys degrade to 0 / None."""
    gguf = _gguf()
    reader = None
    try:
        reader = gguf.GGUFReader(str(shard_paths(path)[0]), mode="r")
        arch = _field(reader, "general.architecture") or ""
        g = lambda k: _field(reader, f"{arch}.{k}")  # noqa: E731
        layers, heads, kv_heads = g("block_count") or 0, g("attention.head_count") or 0, g("attention.head_count_kv") or 0
        head_dim = g("attention.key_length") or ((g("embedding_length") or 0) // heads if heads else 0)
        # shortcut: hybrid (DeltaNet) models keep KV only on every full_attention_interval-th layer.
        attn_layers = layers // g("full_attention_interval") if g("full_attention_interval") else layers
        return {"name": _field(reader, "general.name") or Path(path).stem, "family": arch,
                "n_layers": layers, "n_experts": g("expert_count") or 0,
                "kv_bytes_per_token_f16": 2 * (kv_heads or heads) * head_dim * 2 * attn_layers}
    finally:
        _close(reader)
