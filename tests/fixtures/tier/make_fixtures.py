"""Regenerates the tier-planner golden fixtures. SYNTHETIC tensor directories: real numbers come from B0.

    venv\Scripts\python.exe tests\fixtures\tier\make_fixtures.py

Writes <model>.model.json, <hw>.hw.json and expected_<model>__<hw>.json next to this file. The expected
files are planner.plan_json() output (the reference a Rust port must match byte for byte), so review the
diff by eye before committing.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent.parent))
from core_system.tiering.planner import plan_json  # noqa: E402

MIB, GIB = 1 << 20, 1 << 30


def t(name, size, dtype):
    return {"name": name, "size_bytes": int(size), "dtype": dtype}


def qwen4():
    ts = [t("token_embd.weight", 300 * MIB, "Q4_K"), t("output.weight", 300 * MIB, "Q6_K"),
          t("output_norm.weight", 8192, "F32")]
    for i in range(40):
        p = f"blk.{i}."
        ts += [t(p + "attn_norm.weight", 8192, "F32"), t(p + "post_attention_norm.weight", 8192, "F32")]
        if i % 4 == 3:  # sparse attention layer
            ts += [t(p + "attn_q.weight", 12 * MIB, "Q4_K"), t(p + "attn_k.weight", 3 * MIB, "Q4_K"),
                   t(p + "attn_v.weight", 3 * MIB, "Q6_K"), t(p + "attn_output.weight", 12 * MIB, "Q4_K"),
                   t(p + "attn_q_norm.weight", 512, "F32"), t(p + "attn_k_norm.weight", 512, "F32")]
        else:  # Gated-DeltaNet layer
            ts += [t(p + "ssm_in.weight", 20 * MIB, "Q4_K"), t(p + "ssm_out.weight", 10 * MIB, "Q4_K"),
                   t(p + "ssm_conv1d.weight", 65536, "F32"), t(p + "ssm_a", 512, "F32"),
                   t(p + "ssm_norm.weight", 512, "F32")]
        ts += [t(p + "ffn_gate_inp.weight", 2 * MIB, "F32")]
        ts += [t(p + f"ffn_{k}_shexp.weight", 3 * MIB, "IQ2_XS") for k in ("gate", "up", "down")]
    ts += [t("mtp.eh_proj.weight", 16 * MIB, "Q4_K"), t("mtp.attn_qkv.weight", 24 * MIB, "Q4_K"),
           t("mtp.ffn_shexp.weight", 9 * MIB, "IQ2_XS"), t("mtp.norm.weight", 8192, "F32")]
    experts_total = int(12.06 * GIB) - sum(x["size_bytes"] for x in ts)  # shard 1 = 12.06 GiB
    per, rem = divmod(experts_total, 40)
    for i in range(40):
        e = per + (rem if i == 39 else 0)
        third = e // 3
        ts += [t(f"blk.{i}.ffn_gate_exps.weight", third, "IQ2_XS"), t(f"blk.{i}.ffn_up_exps.weight", third, "IQ2_XS"),
               t(f"blk.{i}.ffn_down_exps.weight", e - 2 * third, "IQ2_XS")]
    ts.append(t("ngram_embd.weight", int(10.73 * GIB), "Q4_0"))  # shard 2: the n-gram (PLE) table
    return {"model": {"name": "Qwen4-35B-A3B UD-IQ2_XS", "family": "qwen4", "n_experts": 256,
                      "kv_bytes_per_token_f16": 20971}, "ctx_target": 32768, "tensors": ts}


def qwen3_8b():
    bpw = {"Q4_K": 4.5, "Q6_K": 6.5625}

    def w(name, n_params, dtype):
        return t(name, int(n_params * bpw[dtype] / 8), dtype)
    ts = [w("token_embd.weight", 151936 * 4096, "Q4_K"), w("output.weight", 151936 * 4096, "Q6_K"),
          t("output_norm.weight", 16384, "F32")]
    for i in range(36):
        p = f"blk.{i}."
        ts += [t(p + "attn_norm.weight", 16384, "F32"), t(p + "ffn_norm.weight", 16384, "F32"),
               t(p + "attn_q_norm.weight", 512, "F32"), t(p + "attn_k_norm.weight", 512, "F32"),
               w(p + "attn_q.weight", 4096 * 4096, "Q4_K"), w(p + "attn_k.weight", 4096 * 1024, "Q4_K"),
               w(p + "attn_v.weight", 4096 * 1024, "Q6_K"), w(p + "attn_output.weight", 4096 * 4096, "Q4_K"),
               w(p + "ffn_gate.weight", 4096 * 12288, "Q4_K"), w(p + "ffn_up.weight", 4096 * 12288, "Q4_K"),
               w(p + "ffn_down.weight", 4096 * 12288, "Q6_K")]
    return {"model": {"name": "Qwen3-8B Q4_K_M", "family": "qwen3", "n_experts": 0,
                      "kv_bytes_per_token_f16": 147456}, "ctx_target": 8192, "tensors": ts}


def hw(name, vram, free, ram, avail, cc):
    return {"vendor": "NVIDIA", "name": name, "vram_total_gb": vram, "vram_free_gb": free, "backend": "cuda",
            "ram_total_gb": ram, "ram_avail_gb": avail, "nvme": True, "compute_cap": cc}


MODELS = {"qwen4_35b_a3b": qwen4(), "qwen3_8b_q4km": qwen3_8b()}
HARDWARE = {"hw_8g_15g": hw("NVIDIA GeForce RTX 5050 Laptop GPU", 8.0, 7.5, 15.5, 11.5, "12.0"),
            "hw_8g_32g": hw("NVIDIA GeForce RTX 5050 Laptop GPU", 8.0, 7.5, 32.0, 26.0, "12.0"),
            "hw_12g_64g": hw("NVIDIA GeForce RTX 4070", 12.0, 11.5, 64.0, 56.0, "8.9"),
            "hw_4g_8g": hw("NVIDIA GeForce GTX 1650", 4.0, 3.5, 8.0, 5.5, "7.5")}


def dump(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    for mname, m in MODELS.items():
        dump(HERE / f"{mname}.model.json", {"synthetic": True, **m})
    for hname, h in HARDWARE.items():
        dump(HERE / f"{hname}.hw.json", h)
    for mname, m in MODELS.items():
        for hname, h in HARDWARE.items():
            (HERE / f"expected_{mname}__{hname}.json").write_text(
                plan_json(m["tensors"], h, m["ctx_target"], m["model"]), encoding="utf-8", newline="\n")
