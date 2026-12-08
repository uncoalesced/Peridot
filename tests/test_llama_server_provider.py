"""LlamaServerProvider against a FAKE llama-server (no binary, no network beyond loopback)."""

import json
import sys
import threading
import time

import psutil
import pytest

from core_system.providers import LlamaCppProvider, LlamaServerProvider, provider_for
from core_system.providers.base import ProviderLoadError

FAKE = r'''
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
log = open(args[args.index("--log") + 1], "a") if "--log" in args else None
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _json(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self._json({"status": "ok"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            return self._json({"tokens": list(range(len(body["content"].split())))})
        if log: log.write(json.dumps(dict(body, _path=self.path)) + "\n"); log.flush()
        if body.get("reasoning_effort") == "off": return self._json({"error": "bad"}, 500)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for w in ["hel", "lo"]:
            time.sleep(0.2)
            c = {"delta": {"content": w}} if self.path == "/v1/chat/completions" else {"text": w}
            self.wfile.write(b"data: " + json.dumps({"choices": [c]}).encode() + b"\n\n"); self.wfile.flush()
        self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'); self.wfile.flush()
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_server.py"
    script.write_text(FAKE)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    log = tmp_path / "req.log"

    def make(**kw):
        kw.setdefault("flags", ["--log", str(log)])
        kw.setdefault("idle_minutes", 0)
        return LlamaServerProvider(model, command=[sys.executable, str(script)], **kw)

    make.log = log
    return make


def _requests(fake):
    return [json.loads(line) for line in fake.log.read_text().splitlines()]


def test_provider_selection(tmp_path):
    p = tmp_path / "m.gguf"
    assert isinstance(provider_for(p), LlamaCppProvider)
    assert isinstance(provider_for(p, engine="llama-server"), LlamaServerProvider)
    assert isinstance(provider_for(p, plan={"needs_tiering": True}), LlamaServerProvider)
    pr = provider_for(p, plan={"needs_tiering": True, "llama_flags": ["-ngl", "20"]})
    assert pr.flags == ["-ngl", "20"]
    assert isinstance(provider_for(p, plan={"needs_tiering": False}), LlamaCppProvider)


def test_flag_assembly_binds_loopback_and_keeps_planner_flags(tmp_path):
    p = LlamaServerProvider(tmp_path / "m.gguf", flags=["-ngl", "20", "--flash-attn", "on"],
                            command=["srv"], n_ctx=2048)
    cmd = p.build_command(5555)
    assert cmd[:3] == ["srv", "-m", str(tmp_path / "m.gguf")]
    assert cmd[-4:] == ["--host", "127.0.0.1", "--port", "5555"]
    assert "-ngl" in cmd and cmd[cmd.index("-c") + 1] == "2048"
    # a planner-supplied ctx flag wins over n_ctx
    assert LlamaServerProvider("m.gguf", flags=["-c", "999"], command=["s"]).build_command(1).count("-c") == 1


def test_reasoning_off_is_never_sent_alone(tmp_path):
    p = LlamaServerProvider(tmp_path / "m.gguf", command=["s"])
    msgs = [{"role": "user", "content": "hi"}]
    off = p.build_payload("", messages=msgs, reasoning_effort="off")
    assert "reasoning_effort" not in off
    assert off["chat_template_kwargs"] == {"enable_thinking": False}
    assert p.build_payload("", messages=msgs, reasoning_effort="high")["reasoning_effort"] == "high"
    assert "chat_template_kwargs" not in p.build_payload("", messages=msgs)
    assert p.build_payload("hi")["repeat_penalty"] == 1.1
    assert p.build_payload("hi", tools=[{"type": "function"}])["repeat_penalty"] == 1.0


def test_rendered_prompt_is_not_templated_twice(tmp_path):
    p = LlamaServerProvider(tmp_path / "m.gguf", command=["s"])
    chatml = "<|im_start|>user\nhi<|im_end|>\n<|im_start|>assistant\n"
    raw = p.build_payload(chatml, reasoning_effort="off")
    assert raw["prompt"] == chatml and "messages" not in raw and raw["cache_prompt"] is True
    assert "reasoning_effort" not in raw and "chat_template_kwargs" not in raw


def test_generate_unload_kills_child(fake):
    p = fake()
    r = p.generate("one two three", reasoning_effort="off")
    assert r.text == "hello" and r.finish_reason == "stop" and r.prompt_tokens == 3
    assert "reasoning_effort" not in _requests(fake)[0]
    assert _requests(fake)[0]["_path"] == "/v1/completions"
    pid = p._proc.pid
    assert psutil.pid_exists(pid)
    p.unload()
    assert not psutil.pid_exists(pid) and not p.is_loaded
    p.unload()  # idempotent
    assert p.generate("again").text == "hello"  # transparent reload
    p.unload()


def test_concurrent_generates_are_serialized(fake):
    p = fake()
    p.load()
    spans = []

    def run():
        t0 = time.monotonic()
        p.generate("x")
        spans.append((t0, time.monotonic()))

    ts = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    # each generation takes >=0.4s; serialized total must be >=0.8s
    assert max(e for _, e in spans) - min(s for s, _ in spans) >= 0.75
    p.unload()


def test_idle_unload(fake):
    p = fake(idle_minutes=0.01)  # 0.6s
    p.load()
    pid = p._proc.pid
    deadline = time.monotonic() + 10
    while psutil.pid_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not psutil.pid_exists(pid) and not p.is_loaded


def test_missing_binary_gives_install_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("LLAMA_SERVER_BIN", str(tmp_path / "nope.exe"))
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    with pytest.raises(ProviderLoadError, match="LLAMA_SERVER_BIN"):
        LlamaServerProvider(model).load()


def test_child_exit_surfaces_stderr(tmp_path):
    script = tmp_path / "die.py"
    script.write_text("import sys; print('boom: bad gguf', file=sys.stderr); sys.exit(3)")
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    with pytest.raises(ProviderLoadError, match="boom: bad gguf"):
        LlamaServerProvider(model, command=[sys.executable, str(script)], startup_timeout=20).load()


# --- llamacpp fixes (audit MEM-F13) ---------------------------------------------


def test_quantized_v_cache_forces_flash_attn(tmp_path, monkeypatch):
    import types
    seen = {}

    class FakeLlama:
        def __init__(self, **kw):
            seen.update(kw)

    mod = types.ModuleType("llama_cpp")
    mod.Llama, mod.GGML_TYPE_Q8_0 = FakeLlama, 8
    monkeypatch.setitem(sys.modules, "llama_cpp", mod)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    LlamaCppProvider(model, kv_cache_type="q8_0", flash_attn=False).load()
    assert seen["flash_attn"] is True and seen["type_v"] == 8 and "n_gpu" not in seen


def test_llamacpp_repeat_penalty_default_follows_tools():
    class C:
        def __call__(self, prompt, **kw):
            self.kw = kw
            return iter([])

    p = LlamaCppProvider("x.gguf")
    p._llm, p._loaded = C(), True
    list(p.generate_stream("a"))
    assert p._llm.kw["repeat_penalty"] == 1.1
    list(p.generate_stream("a", tools=[1]))
    assert p._llm.kw["repeat_penalty"] == 1.0
