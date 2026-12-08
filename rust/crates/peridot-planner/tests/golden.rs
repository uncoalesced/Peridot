//! Rust plan_json() == Python plan_json() for every fixture pair in tests/fixtures/tier/.

use peridot_planner::{json, plan_json, tensors_from_json};
use std::fs;
use std::path::PathBuf;

fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../tests/fixtures/tier")
}

fn read(name: &str) -> json::Value {
    json::parse(&fs::read_to_string(fixtures().join(name)).unwrap()).unwrap()
}

#[test]
fn golden_files_match_python_byte_for_byte() {
    let mut checked = 0;
    for entry in fs::read_dir(fixtures()).unwrap() {
        let file = entry.unwrap().file_name().into_string().unwrap();
        let Some(pair) = file.strip_prefix("expected_").and_then(|s| s.strip_suffix(".json")) else {
            continue;
        };
        let (model_name, hw_name) = pair.split_once("__").unwrap();
        let m = read(&format!("{model_name}.model.json"));
        let hw = read(&format!("{hw_name}.hw.json"));
        let tensors = tensors_from_json(m.get("tensors").unwrap()).unwrap();
        let ctx = m.get("ctx_target").unwrap().as_int().unwrap();
        let got = plan_json(&tensors, &hw, ctx, m.get("model").unwrap());
        // git may check the expected file out with CRLF on Windows; the content check is on LF text
        let want = fs::read_to_string(fixtures().join(&file)).unwrap().replace("\r\n", "\n");
        assert_eq!(got, want, "{file}");
        checked += 1;
    }
    assert_eq!(checked, 8, "expected 2 models x 4 hardware fixtures");
}
