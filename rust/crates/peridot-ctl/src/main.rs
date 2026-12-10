// -----------------------------------------------------------------------------
// PERIDOT SOVEREIGN KERNEL v1.6.1 | peridot-ctl
// Copyright (C) 2026 uncoalesced
// Licensed under the MIT License.
// -----------------------------------------------------------------------------
//! peridot-ctl probe                 hardware dict (detect_hardware) as JSON
//! peridot-ctl plan  < request.json  plan_json() text; request {tensors | gguf, hardware?, ctx, model?}
//! peridot-ctl preflight FILE.gguf   {"protocol":1,"ok":...} (strata-gguf-preflight contract)
//! peridot-ctl serve                 one JSON request per stdin line -> one JSON reply per line:
//!                                   {"cmd":"probe"|"plan"|"preflight", ...} -> {"ok":true,"result":...}
//! Exit codes: 0 ok, 1 bad request / read error, 2 usage.

use peridot_gguf::{inspect_metadata, json_escape, read_model_meta, read_tensor_dir};
use peridot_planner::json::{self, obj, Value};
use peridot_planner::{plan, plan_request, tensors_from_json};
use std::io::{self, BufRead, Read, Write};
use std::path::Path;
use std::process;

const USAGE: &str = "usage: peridot-ctl probe | plan < request.json | preflight FILE.gguf | serve | --version";
const MAX_REQUEST_BYTES: u64 = 256 * 1024 * 1024;

/// A request may name a GGUF instead of carrying its tensor directory; hardware defaults to a live probe.
fn complete_request(req: &Value) -> Result<Value, String> {
    let Value::Obj(mut m) = req.clone() else { return Err("request must be a JSON object".into()) };
    if !m.contains_key("tensors") {
        let path = m.get("gguf").and_then(Value::as_str).ok_or("request needs tensors or gguf")?.to_string();
        let p = Path::new(&path);
        let tensors = read_tensor_dir(p).map_err(|e| e.message)?;
        m.insert(
            "tensors".into(),
            Value::Arr(
                tensors
                    .into_iter()
                    .map(|t| {
                        obj([
                            ("name", t.name.into()),
                            ("size_bytes", (t.size_bytes as i64).into()),
                            ("dtype", t.dtype.into()),
                        ])
                    })
                    .collect(),
            ),
        );
        if !m.contains_key("model") {
            let meta = read_model_meta(p).map_err(|e| e.message)?;
            m.insert(
                "model".into(),
                obj([
                    ("name", meta.name.into()),
                    ("family", meta.family.into()),
                    ("n_layers", (meta.n_layers as i64).into()),
                    ("n_experts", (meta.n_experts as i64).into()),
                    ("kv_bytes_per_token_f16", (meta.kv_bytes_per_token_f16 as i64).into()),
                ]),
            );
        }
    }
    if !m.contains_key("hardware") {
        m.insert("hardware".into(), peridot_probe::detect_hardware());
    }
    Ok(Value::Obj(m))
}

fn preflight_line(path: &str) -> String {
    match inspect_metadata(Path::new(path)) {
        Ok(report) => format!("{{\"protocol\":1,\"ok\":true,\"result\":{}}}", report.to_json()),
        Err(err) => {
            let code = if (1..=255).contains(&err.code) { err.code } else { 5 };
            format!(
                "{{\"protocol\":1,\"ok\":false,\"error\":{{\"code\":{},\"message\":{}}}}}",
                code,
                json_escape(&err.message)
            )
        }
    }
}

fn serve_one(line: &str) -> Value {
    let reply = |r: Result<Value, String>| match r {
        Ok(v) => obj([("ok", true.into()), ("result", v)]),
        Err(e) => obj([("ok", false.into()), ("error", e.into())]),
    };
    let req = match json::parse(line) {
        Ok(v) => v,
        Err(e) => return reply(Err(format!("bad JSON: {e}"))),
    };
    reply(match req.get("cmd").and_then(Value::as_str) {
        Some("probe") => Ok(peridot_probe::detect_hardware()),
        Some("plan") => complete_request(&req).and_then(|r| {
            let tensors = tensors_from_json(r.get("tensors").unwrap_or(&Value::Null))?;
            let ctx = r.get("ctx").and_then(Value::as_int).filter(|c| *c > 0).ok_or("ctx must be positive")?;
            Ok(plan(&tensors, r.get("hardware").unwrap_or(&Value::Null), ctx, r.get("model").unwrap_or(&Value::Null)))
        }),
        Some("preflight") => req
            .get("path")
            .and_then(Value::as_str)
            .ok_or_else(|| "preflight needs path".to_string())
            .and_then(|p| json::parse(&preflight_line(p))),
        _ => Err("cmd must be probe, plan or preflight".into()),
    })
}

fn fail(msg: &str, code: i32) -> ! {
    eprintln!("peridot-ctl: {msg}");
    process::exit(code)
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let out = io::stdout();
    let mut out = out.lock();
    match args.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        ["--version"] => {
            let _ = writeln!(out, "peridot-ctl {}", env!("CARGO_PKG_VERSION"));
        }
        ["probe"] => {
            let _ = writeln!(out, "{}", json::dumps_pretty(&peridot_probe::detect_hardware()));
        }
        ["plan"] => {
            let mut text = String::new();
            if io::stdin().take(MAX_REQUEST_BYTES).read_to_string(&mut text).is_err() {
                fail("request is not UTF-8 text", 1);
            }
            let result = json::parse(&text).and_then(|req| complete_request(&req)).and_then(|req| plan_request(&req));
            match result {
                Ok(s) => {
                    let _ = out.write_all(s.as_bytes());
                }
                Err(e) => fail(&e, 1),
            }
        }
        ["preflight", path] => {
            let _ = writeln!(out, "{}", preflight_line(path));
        }
        ["serve"] => {
            for line in io::stdin().lock().lines() {
                let Ok(line) = line else { break };
                if line.trim().is_empty() {
                    continue;
                }
                if writeln!(out, "{}", json::dumps(&serve_one(&line))).and_then(|_| out.flush()).is_err() {
                    break;
                }
            }
        }
        _ => fail(USAGE, 2),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn serve_reports_errors_as_json() {
        let v = serve_one("{nope");
        assert_eq!(v.get("ok"), Some(&Value::Bool(false)));
        let v = serve_one(r#"{"cmd":"dance"}"#);
        assert_eq!(v.get("ok"), Some(&Value::Bool(false)));
        let v = serve_one(r#"{"cmd":"plan","tensors":[],"ctx":4096,"hardware":{"backend":"cpu","ram_avail_gb":8}}"#);
        assert_eq!(v.get("ok"), Some(&Value::Bool(true)));
        assert_eq!(v.get("result").and_then(|r| r.get("schema")), Some(&Value::Int(1)));
    }

    #[test]
    fn request_needs_tensors_or_gguf() {
        assert!(complete_request(&json::parse(r#"{"ctx": 8}"#).unwrap()).is_err());
        assert!(complete_request(&json::parse("[]").unwrap()).is_err());
        let missing = complete_request(&json::parse(r#"{"gguf": "no_such_file.gguf", "ctx": 8}"#).unwrap());
        assert!(missing.is_err());
    }
}
