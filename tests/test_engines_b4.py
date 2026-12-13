"""B4: pinned engine installer, strata-poly / basalt providers, engine selector. No network, no binaries."""

import hashlib
import json
import zipfile

import pytest

from core_system import settings
from core_system.providers import (BasaltProvider, LlamaCppProvider, LlamaServerProvider, StrataPolyProvider,
                                   UnsupportedModelFormat, basalt, provider_for, strata_poly)
from core_system.providers.base import ProviderLoadError
from scripts import fetch_engine as fe


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    settings.set_path(tmp_path / "settings.json")
    monkeypatch.delenv("PERIDOT_ENGINE", raising=False)
    for k in ("STRATA_POLY_HOME", "STRATA_POLY_BIN", "STRATA_POLY_SERVER", "STRATA_POLY_TOKENIZER", "BASALT_BIN"):
        monkeypatch.delenv(k, raising=False)
    yield
    settings.set_path(tmp_path / "unused.json")


# --- installer ---------------------------------------------------------------------------------

def test_hash_mismatch_refuses(tmp_path):
    z = tmp_path / "a.zip"
    _zip(z, {"x.exe": b"x"})
    with pytest.raises(fe.EngineInstallError, match="sha256 mismatch"):
        fe.verify(z, "0" * 64)


def test_unsafe_members_refused_and_nothing_written(tmp_path):
    for bad in ("../evil.txt", "/abs.txt", "C:/win.txt", "a/../../b.txt"):
        z = tmp_path / "bad.zip"
        _zip(z, {"ok.txt": b"1", bad: b"2"})
        dest = tmp_path / "out"
        with pytest.raises(fe.EngineInstallError, match="unsafe"):
            fe.safe_extract(z, dest)
        assert not dest.exists()


def test_install_uses_verified_download_and_refuses_bad_hash(tmp_path, monkeypatch):
    zname = "strata-fake.zip"
    (tmp_path / "dl").mkdir()
    sha = _zip(tmp_path / "dl" / zname, {"strata-poly.exe": b"x"})
    monkeypatch.setattr(fe, "TOOLS", tmp_path / "tools")
    monkeypatch.setattr(fe, "DOWNLOADS", tmp_path / "dl")
    # a network call would be a bug: the archive is already in downloads
    monkeypatch.setattr("core_system.modelfit.download", lambda *a, **k: pytest.fail("network used"))
    monkeypatch.setattr(fe, "PINS", {"fake": {"dir": "fake", "files": [("https://x/" + zname, sha)]},
                                     "wrong": {"dir": "wrong", "files": [("https://x/" + zname, "f" * 64)]}})
    progress = []
    assert fe.install_engine("fake", progress=progress.append) == tmp_path / "tools" / "fake"
    assert (tmp_path / "tools" / "fake" / "strata-poly.exe").read_bytes() == b"x"
    assert progress
    with pytest.raises(fe.EngineInstallError, match="mismatch"):
        fe.install_engine("wrong")
    assert not (tmp_path / "tools" / "wrong").exists()
    with pytest.raises(fe.EngineInstallError, match="Unknown engine"):
        fe.install_engine("not-pinned")


def test_real_pins_are_the_requested_ones():
    strata = fe.PINS["strata-poly"]["files"]
    assert strata[0][1] == "6d48242b2ca251f280530652bbd434c41aba64530e72db07faa653bbf57d762c"  # pragma: allowlist secret
    # front end pinned at the engine release's tag commit, terminal/ only
    assert fe._STRATA_SRC in strata[1][0] and strata[1][1][:8] == "832538d8" and strata[1][2] == "terminal/"
    assert [h[:8] for _, h in fe.PINS["llama-server"]["files"]] == ["c2e262e3", "c2bf4cc2"]


def test_source_zip_unpacks_only_the_kept_folder(tmp_path):
    z = tmp_path / "src.zip"
    _zip(z, {"Repo-abc/README.md": b"r", "Repo-abc/engine/a.c": b"c",
             "Repo-abc/terminal/serve/server.py": b"s", "Repo-abc/terminal/tools/t.py": b"t"})
    dest = tmp_path / "out"
    got = fe.safe_extract(z, dest, "terminal/")
    assert sorted(got) == ["terminal/serve/server.py", "terminal/tools/t.py"]
    assert (dest / "terminal" / "serve" / "server.py").read_bytes() == b"s"
    assert not (dest / "engine").exists() and not (dest / "README.md").exists()
    # traversal inside the wrapper is still refused, and nothing is written
    _zip(z, {"Repo-abc/terminal/ok.py": b"1", "Repo-abc/terminal/../../evil.py": b"2"})
    with pytest.raises(fe.EngineInstallError, match="unsafe"):
        fe.safe_extract(z, tmp_path / "out2", "terminal/")
    assert not (tmp_path / "out2").exists()
    _zip(z, {"Repo-abc/engine/a.c": b"c"})
    with pytest.raises(fe.EngineInstallError, match="no 'terminal/' folder"):
        fe.safe_extract(z, tmp_path / "out3", "terminal/")


def test_install_adds_the_front_end_from_a_source_zip(tmp_path, monkeypatch):
    (tmp_path / "dl").mkdir()
    sha_bin = _zip(tmp_path / "dl" / "engine.zip", {"strata-poly.exe": b"x"})
    sha_src = _zip(tmp_path / "dl" / "PolyStrata-abc.zip", {"PolyStrata-abc/terminal/serve/server.py": b"s",
                                                           "PolyStrata-abc/engine/big.c": b"c"})
    monkeypatch.setattr(fe, "TOOLS", tmp_path / "tools")
    monkeypatch.setattr(fe, "DOWNLOADS", tmp_path / "dl")
    monkeypatch.setattr("core_system.modelfit.download", lambda *a, **k: pytest.fail("network used"))
    monkeypatch.setattr(fe, "PINS", {"sp": {"dir": "sp", "files": [
        ("https://x/engine.zip", sha_bin), ("https://x/archive/abc.zip", sha_src, "terminal/")]}})
    dest = fe.install_engine("sp")
    assert (dest / "strata-poly.exe").is_file() and (dest / "terminal" / "serve" / "server.py").is_file()
    assert not (dest / "engine").exists()


# --- strata-poly -------------------------------------------------------------------------------

_FAKE_EXTRACTOR = """import pathlib, sys
a = sys.argv
if "BAD" in a[a.index("--gguf") + 1]:
    sys.exit("not a gguf")
out = pathlib.Path(a[a.index("--out") + 1]) / "tokenizer"
out.mkdir(parents=True, exist_ok=True)
calls = out.parent / "calls"
calls.write_text(str(int(calls.read_text()) + 1 if calls.exists() else 1))
(out / "vocab.json").write_text("{}")
"""


def _strata_home(tmp_path, monkeypatch, server=True):
    home = tmp_path / "sp"
    home.mkdir()
    (home / strata_poly._EXE).write_bytes(b"x")
    if server:
        (home / "terminal" / "serve").mkdir(parents=True)
        (home / "terminal" / "serve" / "server.py").write_text("")
        (home / "terminal" / "tools").mkdir()
        (home / "terminal" / "tools" / "strata_tokenizer.py").write_text(_FAKE_EXTRACTOR)
    monkeypatch.setenv("STRATA_POLY_HOME", str(home))
    return home


def test_tokenizer_extracted_once_per_model_and_failure_is_clear(tmp_path, monkeypatch):
    home = _strata_home(tmp_path, monkeypatch)
    model = tmp_path / "Qwen4 A.gguf"
    model.write_bytes(b"x")
    tok = strata_poly.ensure_tokenizer(model)
    assert tok == home / "tokenizers" / "Qwen4_A" / "tokenizer" and (tok / "vocab.json").is_file()
    assert strata_poly.ensure_tokenizer(model) == tok
    assert (tok.parent / "calls").read_text() == "1"  # second load reuses it
    other = tmp_path / "Other.gguf"
    other.write_bytes(b"x")
    assert strata_poly.ensure_tokenizer(other) != tok  # never another model's tokenizer
    bad = tmp_path / "BAD.gguf"
    bad.write_bytes(b"x")
    with pytest.raises(ProviderLoadError, match="tokenizer extraction failed.*not a gguf"):
        strata_poly.ensure_tokenizer(bad)
    monkeypatch.setenv("STRATA_POLY_TOKENIZER", str(tmp_path / "empty"))
    with pytest.raises(ProviderLoadError, match="incomplete"):
        strata_poly.ensure_tokenizer(model)


def test_missing_binary_gives_clear_message(tmp_path, monkeypatch):
    monkeypatch.setenv("STRATA_POLY_HOME", str(tmp_path / "nope"))
    ok, why = strata_poly.status()
    assert not ok and "missing" in why and "Install engine" in why
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    with pytest.raises(ProviderLoadError, match="strata-poly is not available"):
        StrataPolyProvider(model).load()
    _strata_home(tmp_path, monkeypatch, server=False)
    ok, why = strata_poly.status()
    assert not ok and "front end" in why


def test_translate_flags_and_command(tmp_path, monkeypatch):
    prof = tmp_path / "p.bin"
    flags, fam = strata_poly.translate_flags(
        ["--family", "qwen4", "--expert-profile", "--vram-pool", "7000", "--kv", "q8_0", "--lock-experts", "--mlock"], prof)
    assert fam == "qwen4"
    assert flags == ["--expert-profile", str(prof), "--vram-pool", "--kv", "q8_0"]

    _strata_home(tmp_path, monkeypatch)
    monkeypatch.setattr(strata_poly, "STORAGE", tmp_path / "storage")
    model = tmp_path / "Qwen4-35B.gguf"
    model.write_bytes(b"x")
    p = StrataPolyProvider(model, flags=["--family", "qwen4", "--host", "0.0.0.0", "--lock-experts"])
    cmd = p.build_command(5555)
    assert "0.0.0.0" not in cmd
    assert cmd.count("--host") == 1 and cmd[-4:] == ["--host", "127.0.0.1", "--port", "5555"]
    cfg = json.loads(p._cfg.read_text())
    assert cfg["host"] == "127.0.0.1" and "--lock-experts" not in cfg["args"] and "--family" not in cfg["args"]


def test_rendered_chatml_becomes_messages_for_the_strata_server(tmp_path):
    # PolyStrata's server has no /v1/completions: Peridot's rendered prompt must go as messages, once.
    p = ("<|im_start|>system\nBe brief.<|im_end|>\n<|im_start|>user\nHi\nthere<|im_end|>\n"
         "<|im_start|>assistant\n<think>\n\n</think>\n\n")
    msgs, thinking = strata_poly.chatml_to_messages(p)
    assert msgs == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi\nthere"}]
    assert thinking is False
    assert strata_poly.chatml_to_messages(p.rsplit("</think>", 1)[0])[1] is True  # open think: model reasons
    assert strata_poly.chatml_to_messages("plain text") == ([{"role": "user", "content": "plain text"}], None)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    payload = StrataPolyProvider(model).build_payload(p, max_tokens=8)
    assert "prompt" not in payload and payload["messages"] == msgs
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    given = [{"role": "user", "content": "x"}]
    assert StrataPolyProvider(model).build_payload("ignored", messages=given)["messages"] == given


def test_profile_skipped_when_present(tmp_path, monkeypatch):
    monkeypatch.setattr(strata_poly, "STORAGE", tmp_path)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    p = StrataPolyProvider(model)
    p.profile_path.write_bytes(b"STRP")
    msgs = []
    assert p.profile_experts(progress=msgs.append) == p.profile_path and "already present" in msgs[0]


# --- selector ----------------------------------------------------------------------------------

def test_selector_round_trips_and_provider_for_honours_it(tmp_path):
    assert settings.get("engine.selector") == "auto" and settings.get("engine.strata_gate_passed") is False
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    settings.update({"engine.selector": "llama-server"})
    settings.set_path(tmp_path / "settings.json")  # cold re-read
    assert settings.get("engine.selector") == "llama-server"
    assert isinstance(provider_for(model), LlamaServerProvider)
    settings.update({"engine.selector": "llama.cpp"})
    assert isinstance(provider_for(model), LlamaCppProvider)
    assert isinstance(provider_for(model, engine="llama-server"), LlamaServerProvider)
    settings.update({"engine.selector": "auto"})
    assert isinstance(provider_for(model), LlamaCppProvider)


def test_env_overrides_setting(tmp_path, monkeypatch):
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    settings.update({"engine.selector": "llama.cpp"})
    monkeypatch.setenv("PERIDOT_ENGINE", "llama-server")
    assert isinstance(provider_for(model), LlamaServerProvider)


def test_auto_picks_strata_only_with_gate_and_binary(tmp_path, monkeypatch):
    model = tmp_path / "Qwen4-35B-A3B.gguf"
    model.write_bytes(b"x")
    plan = {"model": {"family": "qwen4"}, "strata_flags": ["--vram-pool"], "llama_flags": ["-ngl", "9"]}
    # gate passed but no binary
    settings.update({"engine.strata_gate_passed": True})
    monkeypatch.setenv("STRATA_POLY_HOME", str(tmp_path / "none"))
    assert isinstance(provider_for(model, plan=plan), LlamaCppProvider)
    # binary but gate not passed
    _strata_home(tmp_path, monkeypatch)
    settings.update({"engine.strata_gate_passed": False})
    assert isinstance(provider_for(model, plan=plan), LlamaCppProvider)
    # both
    settings.update({"engine.strata_gate_passed": True})
    got = provider_for(model, plan=plan)
    assert isinstance(got, StrataPolyProvider) and got.flags == ["--vram-pool"] and got.family == "qwen4"
    # unsupported family never goes to strata
    other = tmp_path / "llama3.gguf"
    other.write_bytes(b"x")
    assert isinstance(provider_for(other, plan={"model": {"family": "llama"}}), LlamaCppProvider)
    # tier plans without strata still go to llama-server
    assert isinstance(provider_for(other, plan={"needs_tiering": True, "llama_flags": ["-ngl", "9"]}),
                      LlamaServerProvider)


# --- basalt ------------------------------------------------------------------------------------

def _basalt_env(tmp_path, monkeypatch, cc, pack=True, binary=True):
    exe = tmp_path / "basalt.exe"
    if binary:
        exe.write_bytes(b"x")
    monkeypatch.setenv("BASALT_BIN", str(exe))
    monkeypatch.setattr(basalt, "compute_cap", lambda: cc)
    p = tmp_path / "q.basalt"
    if pack:
        p.write_bytes(b"x")
        settings.update({"engine.basalt_pack": str(p)})
    return p


def test_basalt_never_selected_below_blackwell_or_without_pack(tmp_path, monkeypatch):
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    settings.update({"engine.selector": "basalt"})
    _basalt_env(tmp_path, monkeypatch, 9.0)
    ok, why = basalt.status()
    assert not ok and "not supported on this GPU" in why
    assert isinstance(provider_for(model), LlamaCppProvider)
    with pytest.raises(UnsupportedModelFormat):
        provider_for(tmp_path / "q.basalt")
    settings.update({"engine.basalt_pack": ""})
    monkeypatch.setattr(basalt, "compute_cap", lambda: 12.0)
    ok, why = basalt.status()
    assert not ok and "no .basalt pack" in why and "does not download" in why
    assert isinstance(provider_for(model), LlamaCppProvider)
    monkeypatch.setattr(basalt, "compute_cap", lambda: None)
    assert not basalt.status(tmp_path / "q.basalt")[0]


def test_basalt_selected_when_gate_passes_and_command_is_loopback_only(tmp_path, monkeypatch):
    pack = _basalt_env(tmp_path, monkeypatch, 12.0)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    settings.update({"engine.selector": "basalt"})
    got = provider_for(model)
    assert isinstance(got, BasaltProvider) and got.model_path == pack
    p = BasaltProvider(pack, flags=["--host", "0.0.0.0", "--allowed-host", "*", "--api-key", "k", "--config", "c.json",
                                    "--cors-origin", "*", "--kv", "int8", "--ple-io", "ram"])
    cmd = p.build_command(4321)
    assert cmd[1:3] == ["serve", str(pack)]
    assert cmd[-4:] == ["--host", "127.0.0.1", "--port", "4321"]
    assert cmd.count("--host") == 1 and "0.0.0.0" not in cmd and "*" not in cmd
    assert not {"--api-key", "--config", "--allowed-host", "--cors-origin"} & set(cmd)
    assert "--kv" in cmd and "int8" in cmd and "--ple-io" in cmd


def test_qwen4exp_tier_plan_routes_to_llama_server_or_strata(tmp_path, monkeypatch):
    model = tmp_path / "Qwen4-35B-A3B-UD-IQ2_XS-00001-of-00002.gguf"
    model.write_bytes(b"x")
    real_plan = {
        "model": {"name": "Qwen4-35B-A3B", "family": "qwen4exp", "n_layers": 41, "n_experts": 256, "moe": True},
        "experts": {"llama_n_cpu_moe": 26},
        "ple": {"bytes": 11520258048, "tensors": 1, "placement": "disk_mmap"},
        "llama_flags": ["-ngl", "999", "--n-cpu-moe", "26", "--override-tensor", "(ngram|engram|per_layer_token_embd)=CPU", "-fa", "on", "-c", "4096"],
        "strata_flags": ["--expert-profile", "--vram-pool", "--kv", "fp16"],
    }
    settings.update({"engine.selector": "auto", "engine.strata_gate_passed": False})
    got = provider_for(model, plan=real_plan)
    assert isinstance(got, LlamaServerProvider)
    assert "--n-cpu-moe" in got.flags and "--override-tensor" in got.flags

    _strata_home(tmp_path, monkeypatch)
    settings.update({"engine.strata_gate_passed": True})
    got_strata = provider_for(model, plan=real_plan)
    assert isinstance(got_strata, StrataPolyProvider) and got_strata.family == "qwen4exp"
