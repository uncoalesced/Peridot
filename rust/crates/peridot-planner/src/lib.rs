// -----------------------------------------------------------------------------
// PERIDOT SOVEREIGN KERNEL v1.6.1 | TIER PLANNER (Rust port)
// Copyright (C) 2026 uncoalesced
// Licensed under the MIT License.
// -----------------------------------------------------------------------------
//! Port of `core_system/tiering/planner.py`. `plan_json()` must equal the Python `plan_json()`
//! byte for byte (golden files in `tests/fixtures/tier/`), so every step below mirrors the
//! Python line it came from: integer arithmetic, floor division, ceil only for the expert slot.

pub mod json;

use json::{obj, strs, Value};
use std::collections::BTreeMap;

pub const SCHEMA: i64 = 1;
pub const MIB: i64 = 1 << 20;
pub const RAM_RESERVE_MIB: i64 = 1536;
/// int(modelfit.OVERHEAD_GB * 1024); keep in step with core_system/modelfit.py.
pub const VRAM_OVERHEAD_MIB: i64 = 512;
pub const MIN_CTX: i64 = 2048;
pub const KV_SHARE: (i64, i64) = (1, 4);
pub const KV_TYPES: [(&str, i64, i64); 3] = [("f16", 1, 1), ("q8_0", 17, 32), ("q4_0", 9, 32)];
pub const PLE_REGEX: &str = "(ngram|engram|per_layer_token_embd)";
pub const DEFAULT_KV_PER_TOKEN: i64 = 131072;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Tensor {
    pub name: String,
    pub size_bytes: i64,
    pub dtype: String,
}

/// planner._GROUPS without a regex engine; first match wins, same order.
pub fn group(name: &str) -> &'static str {
    let has = |s: &str| name.contains(s);
    if has("ngram") || has("per_layer_token_embd") {
        "ple" // "engram" contains "ngram"
    } else if name.starts_with("mtp.") || has("nextn") {
        "mtp"
    } else if has("ffn_gate_exps") || has("ffn_up_exps") || has("ffn_down_exps") {
        "experts"
    } else if has("shexp") {
        "shared_expert"
    } else if has("ffn_gate_inp") {
        "router"
    } else if has("norm") {
        "norms"
    } else if has("ssm_") || has("delta") || has("linear_attn") {
        "ssm"
    } else if has("attn_") {
        "attention"
    } else if name.starts_with("token_embd") || name.starts_with("output") {
        "embd_output"
    } else if has("ffn_") {
        "ffn"
    } else {
        "other"
    }
}

/// planner._BLK: `^blk\.(\d+)\.`
pub fn block_index(name: &str) -> Option<i64> {
    let rest = name.strip_prefix("blk.")?;
    let digits = rest.bytes().take_while(u8::is_ascii_digit).count();
    if digits == 0 || rest.as_bytes().get(digits) != Some(&b'.') {
        return None;
    }
    rest[..digits].parse().ok()
}

/// planner._pick_kv
pub fn pick_kv(kv_tok: i64, ctx: i64, cap: i64) -> (&'static str, i64, i64) {
    let mut c = ctx;
    loop {
        for (kv_type, n, d) in KV_TYPES {
            let size = (kv_tok * c * n).div_euclid(d);
            if size <= cap {
                return (kv_type, c, size);
            }
        }
        if c.div_euclid(2) < MIN_CTX {
            let (t, n, d) = KV_TYPES[2];
            return (t, c, (kv_tok * c * n).div_euclid(d));
        }
        c = c.div_euclid(2);
    }
}

fn gib_to_mib(v: Option<&Value>) -> i64 {
    // int(gb * 1024): truncation toward zero, as Python int()
    match v {
        Some(Value::Int(i)) => i * 1024,
        Some(x) => x.as_f64().map(|f| (f * 1024.0).trunc() as i64).unwrap_or(0),
        None => 0,
    }
}

fn ints(v: &[i64]) -> i64 {
    v.iter().sum()
}

pub fn plan(tensors: &[Tensor], hardware: &Value, ctx: i64, model: &Value) -> Value {
    let mut always: BTreeMap<String, i64> = BTreeMap::new();
    let mut layer_base: BTreeMap<i64, i64> = BTreeMap::new();
    let mut layer_exps: BTreeMap<i64, i64> = BTreeMap::new();
    let (mut glob, mut ple_bytes, mut ple_count) = (0i64, 0i64, 0i64);
    for t in tensors {
        let g = group(&t.name);
        let layer = if g != "mtp" { block_index(&t.name) } else { None };
        match (g, layer) {
            ("ple", _) => {
                ple_bytes += t.size_bytes;
                ple_count += 1;
            }
            ("experts", Some(l)) => *layer_exps.entry(l).or_insert(0) += t.size_bytes,
            _ => {
                *always.entry(g.to_string()).or_insert(0) += t.size_bytes;
                match layer {
                    None => glob += t.size_bytes,
                    Some(l) => *layer_base.entry(l).or_insert(0) += t.size_bytes,
                }
            }
        }
    }
    let mut layers: Vec<i64> = layer_base.keys().chain(layer_exps.keys()).copied().collect();
    layers.sort_unstable();
    layers.dedup();
    let n_layers = layers.len() as i64;
    let base: Vec<i64> = layers.iter().map(|i| *layer_base.get(i).unwrap_or(&0)).collect();
    let exps: Vec<i64> = layers.iter().map(|i| *layer_exps.get(i).unwrap_or(&0)).collect();
    let n_experts = model.get("n_experts").filter(|v| v.truthy()).and_then(Value::as_int).unwrap_or(0);
    let is_moe = n_experts > 0 && ints(&exps) > 0;

    let backend = hardware.get("backend").cloned().unwrap_or_else(|| "cpu".into());
    let gpu = backend != Value::Str("cpu".into());
    let vram_free_mib = if gpu { gib_to_mib(hardware.get("vram_free_gb")) } else { 0 };
    let ram_avail_mib = gib_to_mib(hardware.get("ram_avail_gb"));
    let vram_avail = if gpu { (vram_free_mib - VRAM_OVERHEAD_MIB).max(0) * MIB } else { 0 };
    let ram_avail = (ram_avail_mib - RAM_RESERVE_MIB).max(0) * MIB;

    let kv_tok = model
        .get("kv_bytes_per_token_f16")
        .filter(|v| v.truthy())
        .and_then(Value::as_int)
        .unwrap_or(DEFAULT_KV_PER_TOKEN);
    let cap = (if gpu { vram_avail } else { ram_avail }) * KV_SHARE.0 / KV_SHARE.1;
    let (kv_type, ctx_out, kv_bytes) = pick_kv(kv_tok, ctx, cap);

    let always_total = glob + ints(&base);
    let tail = |n: i64| ints(&base[(n_layers - n) as usize..]);
    let (mut layers_gpu, mut exp_budget) = (0i64, 0i64);
    if gpu && always_total + kv_bytes <= vram_avail {
        layers_gpu = n_layers;
        exp_budget = vram_avail - always_total - kv_bytes;
    } else if gpu {
        // attention/dense weights do not all fit: offload the last n layers (llama.cpp order)
        let mut n = n_layers - 1;
        while n > 0 {
            if glob + tail(n) + kv_bytes * n / n_layers <= vram_avail {
                layers_gpu = n;
                break;
            }
            n -= 1;
        }
    }
    let gpu_always = if layers_gpu != 0 { glob + tail(layers_gpu) } else { 0 };
    let kv_cpu = if n_layers != 0 { kv_bytes - kv_bytes * layers_gpu / n_layers } else { kv_bytes };
    let ram_need_base = always_total - gpu_always + kv_cpu;
    let ram_budget = (ram_avail - ram_need_base).max(0);

    let (mut hot, mut warm, mut cold, mut slot, mut m_layers, mut n_cpu_moe) = (0, 0, 0, 0, 0, 0);
    let (mut exp_vram_used, mut exp_ram_used) = (0i64, 0i64);
    if is_moe {
        slot = exps.iter().map(|e| (e + n_experts - 1) / n_experts).sum::<i64>();
        hot = n_experts.min(exp_budget / slot);
        warm = (n_experts - hot).min(ram_budget / slot);
        cold = n_experts - hot - warm;
        while m_layers < n_layers && ints(&exps[(n_layers - m_layers - 1) as usize..]) <= exp_budget {
            m_layers += 1;
        }
        n_cpu_moe = n_layers - m_layers;
        exp_vram_used = hot * slot;
        exp_ram_used = warm * slot;
    }
    let experts = obj([
        ("hot_vram", hot.into()),
        ("warm_ram", warm.into()),
        ("cold_disk", cold.into()),
        ("per_expert_slot_bytes", slot.into()),
        ("llama_vram_layers", m_layers.into()),
        ("llama_n_cpu_moe", n_cpu_moe.into()),
    ]);

    let ngl = if !gpu {
        "0".to_string()
    } else if layers_gpu == n_layers {
        "999".to_string()
    } else {
        layers_gpu.to_string()
    };
    let mut flags: Vec<String> = vec!["-ngl".into(), ngl];
    if is_moe && gpu && layers_gpu == n_layers && n_cpu_moe != 0 {
        flags.extend(["--n-cpu-moe".into(), n_cpu_moe.to_string()]);
    }
    if ple_count != 0 {
        flags.extend(["--override-tensor".into(), format!("{PLE_REGEX}=CPU")]);
    }
    flags.extend(["-fa".into(), "on".into()]);
    if kv_type != "f16" {
        flags.extend(["-ctk".into(), kv_type.into(), "-ctv".into(), kv_type.into()]);
    }
    flags.extend(["-c".into(), ctx_out.to_string()]);
    if always.get("mtp").copied().unwrap_or(0) != 0 {
        flags.extend(["--spec-type", "draft-mtp", "--spec-draft-n-max", "2", "-np", "1"].map(String::from));
    }
    let mut strata: Vec<String> = Vec::new();
    if is_moe {
        strata.push("--expert-profile".into());
    }
    if gpu {
        strata.push("--vram-pool".into());
    }
    strata.extend(["--kv".into(), if kv_type == "f16" { "fp16".into() } else { kv_type.to_string() }]);

    let mut warnings: Vec<String> = Vec::new();
    if ram_need_base + exp_ram_used > ram_avail {
        warnings.push("ram_overcommit".into());
    }
    if gpu && layers_gpu < n_layers {
        warnings.push("partial_gpu_offload".into());
    }

    // shortcut: a non-string name/family becomes ""/"generic" (Python would str() it); callers pass strings.
    let name = model.get("name").filter(|v| v.truthy()).and_then(Value::as_str).unwrap_or("");
    let family = model.get("family").filter(|v| v.truthy()).and_then(Value::as_str).unwrap_or("generic");
    let groups = Value::Obj(always.into_iter().map(|(k, v)| (k, Value::Int(v))).collect());
    let ple = if ple_count != 0 {
        obj([("bytes", ple_bytes.into()), ("tensors", ple_count.into()), ("placement", "disk_mmap".into())])
    } else {
        Value::Null
    };
    obj([
        ("schema", SCHEMA.into()),
        (
            "model",
            obj([
                ("name", name.into()),
                ("family", family.into()),
                ("n_layers", n_layers.into()),
                ("n_experts", (if is_moe { n_experts } else { 0 }).into()),
                ("moe", is_moe.into()),
            ]),
        ),
        (
            "hardware",
            obj([
                ("backend", backend),
                ("vram_free_mib", vram_free_mib.into()),
                ("ram_avail_mib", ram_avail_mib.into()),
                ("nvme", hardware.get("nvme").cloned().unwrap_or(Value::Null)),
            ]),
        ),
        (
            "budget",
            obj([
                ("vram_mib", (vram_avail / MIB).into()),
                ("ram_mib", (ram_avail / MIB).into()),
                ("vram_overhead_mib", (if gpu { VRAM_OVERHEAD_MIB } else { 0 }).into()),
                ("ram_reserve_mib", RAM_RESERVE_MIB.into()),
            ]),
        ),
        ("ctx", ctx_out.into()),
        ("ctx_requested", ctx.into()),
        ("kv_type", kv_type.into()),
        ("kv_bytes", kv_bytes.into()),
        ("always_vram", obj([("bytes", always_total.into()), ("groups", groups)])),
        ("layers", obj([("gpu", layers_gpu.into()), ("cpu", (n_layers - layers_gpu).into())])),
        ("experts", experts),
        ("ple", ple),
        (
            "usage",
            obj([
                ("vram_mib", ((gpu_always + (kv_bytes - kv_cpu) + exp_vram_used) / MIB).into()),
                ("ram_mib", ((ram_need_base + exp_ram_used) / MIB).into()),
            ]),
        ),
        ("llama_flags", strs(&flags)),
        ("strata_flags", strs(&strata)),
        ("warnings", strs(&warnings)),
    ])
}

pub fn plan_json(tensors: &[Tensor], hardware: &Value, ctx: i64, model: &Value) -> String {
    json::dumps_pretty(&plan(tensors, hardware, ctx, model)) + "\n"
}

/// `[{name, size_bytes, dtype}]` JSON array -> tensors.
pub fn tensors_from_json(v: &Value) -> Result<Vec<Tensor>, String> {
    let Value::Arr(items) = v else { return Err("tensors must be a list".into()) };
    items
        .iter()
        .map(|t| {
            let size = t.get("size_bytes").and_then(Value::as_int).ok_or("tensor without size_bytes")?;
            if size < 0 {
                return Err("tensor size_bytes is negative".to_string());
            }
            Ok(Tensor {
                name: t.get("name").and_then(Value::as_str).ok_or("tensor without a name")?.to_string(),
                size_bytes: size,
                dtype: t.get("dtype").and_then(Value::as_str).unwrap_or("").to_string(),
            })
        })
        .collect()
}

/// The `peridot-ctl plan` request: `{tensors, hardware, ctx, model}` -> plan_json text.
pub fn plan_request(req: &Value) -> Result<String, String> {
    let tensors = tensors_from_json(req.get("tensors").ok_or("request has no tensors")?)?;
    let hardware = req.get("hardware").cloned().unwrap_or(Value::Obj(BTreeMap::new()));
    let ctx = req.get("ctx").and_then(Value::as_int).ok_or("request has no ctx")?;
    if ctx <= 0 {
        return Err("ctx must be positive".into());
    }
    let model = req.get("model").cloned().unwrap_or(Value::Null);
    Ok(plan_json(&tensors, &hardware, ctx, &model))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn groups_follow_python_order() {
        assert_eq!(group("blk.3.ffn_gate_exps.weight"), "experts");
        assert_eq!(group("blk.3.ffn_gate_inp.weight"), "router");
        assert_eq!(group("blk.3.ffn_up_shexp.weight"), "shared_expert");
        assert_eq!(group("blk.3.attn_q_norm.weight"), "norms");
        assert_eq!(group("blk.3.ssm_norm.weight"), "norms");
        assert_eq!(group("engram_embd.weight"), "ple");
        assert_eq!(group("blk.40.nextn.eh_proj.weight"), "mtp");
        assert_eq!(group("output.weight"), "embd_output");
        assert_eq!(group("blk.1.ffn_down.weight"), "ffn");
        assert_eq!(group("rope_freqs.weight"), "other");
    }

    #[test]
    fn block_index_needs_digits_and_dot() {
        assert_eq!(block_index("blk.12.attn_q.weight"), Some(12));
        assert_eq!(block_index("blk.x.attn"), None);
        assert_eq!(block_index("blk.12"), None);
    }

    #[test]
    fn kv_halves_ctx_before_giving_up() {
        assert_eq!(pick_kv(1000, 8192, 8192 * 1000), ("f16", 8192, 8192 * 1000));
        let (t, c, _) = pick_kv(1000, 8192, 10);
        assert_eq!((t, c), ("q4_0", 2048));
    }

    #[test]
    fn request_rejects_bad_input() {
        let r = |s: &str| plan_request(&json::parse(s).unwrap());
        assert!(r(r#"{"ctx": 8}"#).is_err());
        assert!(r(r#"{"tensors": [], "ctx": 0}"#).is_err());
        assert!(r(r#"{"tensors": [{"name": "a", "size_bytes": -1}], "ctx": 8}"#).is_err());
        assert!(r(r#"{"tensors": [], "ctx": 4096}"#).is_ok());
    }
}
