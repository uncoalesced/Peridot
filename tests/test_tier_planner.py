import json
from pathlib import Path

import pytest

from core_system.tiering import gguf_dir
from core_system.tiering.planner import plan, plan_json

FX = Path(__file__).parent / "fixtures" / "tier"
CASES = sorted(p.name[len("expected_"):-len(".json")] for p in FX.glob("expected_*.json"))


def load(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


def run(case):
    model_name, hw_name = case.split("__")
    m = load(f"{model_name}.model.json")
    return m, plan_json(m["tensors"], load(f"{hw_name}.hw.json"), m["ctx_target"], m["model"])


def test_fixture_matrix_is_complete():
    assert len(CASES) == 8


@pytest.mark.parametrize("case", CASES)
def test_golden_plan_matches_byte_for_byte(case):
    _, out = run(case)
    assert out == (FX / f"expected_{case}.json").read_bytes().decode("utf-8")
    assert out.endswith("}\n") and not out.endswith("\n\n")


@pytest.mark.parametrize("case", CASES)
def test_plan_invariants(case):
    m, out = run(case)
    p = json.loads(out)
    e = p["experts"]
    if p["model"]["moe"]:
        assert e["hot_vram"] + e["warm_ram"] + e["cold_disk"] == p["model"]["n_experts"]
        assert p["usage"]["vram_mib"] <= p["budget"]["vram_mib"]
        assert p["ple"]["placement"] == "disk_mmap" and "--override-tensor" in p["llama_flags"]
        assert "--ple" not in p["llama_flags"]  # llama-server's --ple wants a shard FILE
        assert "--expert-profile" in p["strata_flags"]
    else:
        assert e["hot_vram"] == e["warm_ram"] == e["cold_disk"] == 0 and p["ple"] is None
        assert "--n-cpu-moe" not in p["llama_flags"]
    assert p["layers"]["gpu"] + p["layers"]["cpu"] == p["model"]["n_layers"]
    assert p["ctx"] <= p["ctx_requested"]
    assert p["always_vram"]["bytes"] == sum(p["always_vram"]["groups"].values())


def test_more_vram_never_means_fewer_hot_experts():
    m = load("qwen4_35b_a3b.model.json")
    hot = [plan(m["tensors"], {"backend": "cuda", "vram_free_gb": v, "ram_avail_gb": 32}, 32768, m["model"])
           ["experts"]["hot_vram"] for v in (3.5, 5.5, 7.5, 11.5)]
    assert hot == sorted(hot) and hot[0] < hot[-1]


def test_cpu_backend_puts_everything_in_ram():
    m = load("qwen3_8b_q4km.model.json")
    p = plan(m["tensors"], {"backend": "cpu", "vram_free_gb": 0, "ram_avail_gb": 16}, 8192, m["model"])
    assert p["layers"] == {"cpu": 36, "gpu": 0} and p["llama_flags"][:2] == ["-ngl", "0"]
    assert "--vram-pool" not in p["strata_flags"] and "--family" not in p["strata_flags"]


def test_free_vram_not_total_drives_the_plan():
    m = load("qwen4_35b_a3b.model.json")
    a = plan(m["tensors"], {"backend": "cuda", "vram_free_gb": 3.5, "vram_total_gb": 8, "ram_avail_gb": 16}, 32768, m["model"])
    b = plan(m["tensors"], {"backend": "cuda", "vram_free_gb": 3.5, "vram_total_gb": 24, "ram_avail_gb": 16}, 32768, m["model"])
    assert a == b


# ── gguf_dir ────────────────────────────────────────────────────────────────
def _write_shard(path, tensors):
    np = pytest.importorskip("numpy")
    try:
        gguf = gguf_dir._gguf()
    except ImportError:  # CI has no llama.cpp/gguf-py checkout
        pytest.skip("llama.cpp/gguf-py not present")
    w = gguf.GGUFWriter(str(path), "llama")
    w.add_block_count(2)
    for name, n in tensors:
        w.add_tensor(name, np.zeros(n, dtype=np.float32))
    w.write_header_to_file(); w.write_kv_data_to_file(); w.write_tensors_to_file(); w.close()


def test_read_tensor_dir_across_split_shards(tmp_path):
    _write_shard(tmp_path / "m-00001-of-00002.gguf", [("blk.0.attn_q.weight", 64)])
    _write_shard(tmp_path / "m-00002-of-00002.gguf", [("ngram_embd.weight", 128)])
    d = gguf_dir.read_tensor_dir(tmp_path / "m-00001-of-00002.gguf")
    assert d == [{"name": "blk.0.attn_q.weight", "size_bytes": 256, "dtype": "F32"},
                 {"name": "ngram_embd.weight", "size_bytes": 512, "dtype": "F32"}]
    assert gguf_dir.read_model_meta(tmp_path / "m-00001-of-00002.gguf")["family"] == "llama"


def test_missing_shard_raises(tmp_path):
    _write_shard(tmp_path / "m-00001-of-00002.gguf", [("a", 4)])
    with pytest.raises(ValueError):
        gguf_dir.read_tensor_dir(tmp_path / "m-00001-of-00002.gguf")


def test_single_file_and_mmap_released(tmp_path):
    f = tmp_path / "one.gguf"
    _write_shard(f, [("a", 4)])
    assert gguf_dir.shard_paths(f) == [f]
    gguf_dir.read_tensor_dir(f)
    f.unlink()  # fails on Windows if the mmap leaked


# --- B8: Rust sidecar (tools/peridot-ctl) with Python fallback -------------------------------------
from core_system.tiering import planner as _planner  # noqa: E402


def test_run_plan_json_falls_back_without_ctl(monkeypatch, tmp_path):
    monkeypatch.setattr(_planner, "CTL_PATH", tmp_path / "absent.exe")
    m, want = run(CASES[0])
    model_name, hw_name = CASES[0].split("__")
    got = _planner.run_plan_json(m["tensors"], load(f"{hw_name}.hw.json"), m["ctx_target"], m["model"])
    assert got == want


def test_run_plan_json_falls_back_on_bad_ctl_output(monkeypatch, tmp_path):
    fake = tmp_path / "peridot-ctl.exe"
    fake.write_bytes(b"x")
    monkeypatch.setattr(_planner, "CTL_PATH", fake)
    calls = []

    def bad_run(*a, **k):
        calls.append(a[0])
        return type("R", (), {"returncode": 0, "stdout": "not json"})()
    monkeypatch.setattr(_planner.subprocess, "run", bad_run)
    m, want = run(CASES[0])
    _, hw_name = CASES[0].split("__")
    assert _planner.run_plan_json(m["tensors"], load(f"{hw_name}.hw.json"), m["ctx_target"], m["model"]) == want
    assert calls and calls[0][1] == "plan"


def test_run_plan_json_skips_ctl_when_setting_off(monkeypatch, tmp_path):
    fake = tmp_path / "peridot-ctl.exe"
    fake.write_bytes(b"x")
    monkeypatch.setattr(_planner, "CTL_PATH", fake)
    from core_system import settings
    monkeypatch.setattr(settings, "get", lambda k: False if k == "tiering.rust_ctl" else None)
    monkeypatch.setattr(_planner.subprocess, "run", lambda *a, **k: pytest.fail("ctl must not run"))
    m, want = run(CASES[0])
    _, hw_name = CASES[0].split("__")
    assert _planner.run_plan_json(m["tensors"], load(f"{hw_name}.hw.json"), m["ctx_target"], m["model"]) == want


@pytest.mark.skipif(not _planner.CTL_PATH.is_file(), reason="tools/peridot-ctl not built (cargo build --release)")
@pytest.mark.parametrize("case", CASES)
def test_installed_ctl_matches_python(case):
    m, want = run(case)
    _, hw_name = case.split("__")
    req = json.dumps({"tensors": m["tensors"], "hardware": load(f"{hw_name}.hw.json"),
                      "ctx": m["ctx_target"], "model": m["model"]})
    import subprocess
    out = subprocess.run([str(_planner.CTL_PATH), "plan"], input=req.encode(), capture_output=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout.decode("utf-8") == want
