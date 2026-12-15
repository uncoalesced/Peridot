# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | v1.6.1 SERVER HARDENING TESTS (spec A9, A11-A14)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""Audit log content, L1 cache keying, input validation, bounded waits, F@H lock."""

import importlib
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agent3_rag_mtbf import _STUBBED_MODULES, _drop_modules, _install_common_runtime_stubs  # noqa: E402
from test_v160_invoke import folders, srv as invoke_srv  # noqa: E402,F401  (fixtures)
from test_v160_toolloop import ANSWER, ScriptedLLM, body, drain_kernel, srv, status  # noqa: E402,F401

from core_system import settings  # noqa: E402


class RecordingGhost:
    def __init__(self):
        self.lines = []

    def info(self, msg, *a, **k):
        self.lines.append(str(msg))

    warning = error = info


# --------------------------------------------------------------------------- A9

def test_audit_log_has_no_generated_or_prompt_text_by_default(srv, monkeypatch):
    monkeypatch.delenv("PERIDOT_DEBUG_RAW", raising=False)
    srv.ghost = RecordingGhost()
    srv.request.json = {"query": "MY-PRIVATE-QUERY", "session_id": "s1"}
    srv.llm = ScriptedLLM("[ANALYSIS]\nok\n[KERNEL_RESPONSE]\nTOPSECRET-PAYLOAD")
    assert "TOPSECRET-PAYLOAD" in body(srv.ask())["response"]
    log = "\n".join(srv.ghost.lines)
    assert "TOPSECRET-PAYLOAD" not in log and "MY-PRIVATE-QUERY" not in log
    assert "RAW_OUTPUT" in log and "finish=stop" in log and "text_len=" in log


def test_audit_log_keeps_raw_text_only_with_debug_flag(srv, monkeypatch):
    monkeypatch.setenv("PERIDOT_DEBUG_RAW", "1")
    srv.ghost = RecordingGhost()
    srv.llm = ScriptedLLM("[ANALYSIS]\nok\n[KERNEL_RESPONSE]\nTOPSECRET-PAYLOAD")
    srv.ask()
    assert "TOPSECRET-PAYLOAD" in "\n".join(srv.ghost.lines)


# --------------------------------------------------------------------------- A10 (server side)

def test_clearance_timeout_without_nvml_does_not_panic(srv, monkeypatch):
    monkeypatch.setattr(srv.kernel, "wait_for_state", lambda pred, timeout: False)
    srv.kernel.state = srv.KernelState.IDLE
    srv.kernel.gpu_handle = None
    assert srv._acquire_kernel()[1] == 504
    assert srv.kernel.state == srv.KernelState.IDLE

    srv.kernel.gpu_handle = object()
    assert srv._acquire_kernel()[1] == 504
    assert srv.kernel.state == srv.KernelState.PANIC


# --------------------------------------------------------------------------- A11

class _Cache:
    def __init__(self):
        self.searched, self.added = [], []

    def search(self, q, model="", system_hash=""):
        self.searched.append(q)
        self.scope = (model, system_hash)

    def add(self, q, r, model="", system_hash=""):
        self.added.append(q)
        self.scope_added = (model, system_hash)


class _BigHistoryLLM(ScriptedLLM):
    """Prompts carrying the history marker overflow the window; without it they fit."""

    def token_count(self, text):
        return 600 if "HISTMARK" in text else 10


def _ledger(history):
    return types.SimpleNamespace(get_history=lambda sid, limit=6: [dict(m) for m in history])


def test_trimmed_history_does_not_touch_the_l1_cache(srv):
    srv.l1_cache = _Cache()
    srv.chat_ledger = _ledger([
        {"role": "user", "content": "HISTMARK q1"}, {"role": "assistant", "content": "HISTMARK a1"},
        {"role": "user", "content": "follow-up"},  # the turn core.py already wrote
    ])
    srv.llm = _BigHistoryLLM(ANSWER)
    assert status(srv.ask()) == 200
    assert "HISTMARK" not in srv.llm.prompts[0]  # the trim loop really emptied the history
    assert srv.l1_cache.searched == [] and srv.l1_cache.added == []


def test_genuine_first_turn_is_still_cached(srv):
    srv.l1_cache = _Cache()
    srv.chat_ledger = _ledger([{"role": "user", "content": "what is it?"}])
    srv.llm = ScriptedLLM(ANSWER)
    srv.ask()
    assert srv.l1_cache.searched == ["what is it?"] and srv.l1_cache.added == ["what is it?"]


# --------------------------------------------------------------------------- A12 (real Flask)

@pytest.fixture
def real(tmp_path):
    """server.py imported against the real Flask / flask_limiter (the shared harness fakes them)."""
    def flask_keys():
        return [k for k in sys.modules if k.split(".")[0] in ("flask", "flask_limiter")]

    saved = {k: sys.modules[k] for k in flask_keys()}
    _drop_modules(*_STUBBED_MODULES)
    _install_common_runtime_stubs()
    for k in flask_keys():
        del sys.modules[k]
    server = importlib.import_module("server")
    server.limiter.enabled = False
    settings.set_path(tmp_path / "settings.json")
    yield server, server.app.test_client(), {"Authorization": f"Bearer {server.API_KEY}"}
    _drop_modules(*_STUBBED_MODULES)
    for k in flask_keys():
        del sys.modules[k]
    sys.modules.update(saved)
    settings.set_path(tmp_path / "unused.json")


def test_every_route_but_health_rejects_unauthenticated_calls(real):
    server, client, _auth = real
    rules = list(server.app.url_map.iter_rules())
    assert len(rules) >= 15
    checked = 0
    for rule in rules:
        path = re.sub(r"<[^>]+>", "x", rule.rule)
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            resp = client.open(path, method=method)
            if rule.rule == "/health":
                assert resp.status_code in (200, 503)
            else:
                assert resp.status_code == 403, f"{method} {rule.rule} -> {resp.status_code}"
            checked += 1
    assert checked >= len(rules)


@pytest.mark.parametrize("raw", ["null", "[1, 2]", '"text"', "12"])
def test_ask_requires_a_json_object(real, raw):
    _server, client, auth = real
    resp = client.post("/ask", data=raw, content_type="application/json", headers=auth)
    assert resp.status_code == 400


@pytest.mark.parametrize("payload", [
    {"query": 123}, {"query": ["a"]}, {"query": "x" * 32_001},
    {"query": "hi", "session_id": ["s"]}, {"query": "hi", "session_id": "s" * 129},
])
def test_ask_validates_field_types_and_sizes(real, payload):
    _server, client, auth = real
    assert client.post("/ask", json=payload, headers=auth).status_code == 400


def test_oversize_body_is_413_not_a_traceback(real):
    _server, client, auth = real
    resp = client.post("/ask", data=b'{"query": "' + b"a" * (2 << 20) + b'"}',
                       content_type="application/json", headers=auth)
    assert resp.status_code == 413 and resp.get_json()["error"]


def test_ingest_rejects_a_non_object_body(real):
    _server, client, auth = real
    assert client.post("/ingest", json=[1], headers=auth).status_code == 400
    assert client.post("/ingest", data="x" * (2 << 20), content_type="application/json",
                       headers=auth).status_code == 413


@pytest.mark.parametrize("header", ["Bearer é中", "é", "Bearer", "Bearer  "])
def test_odd_authorization_headers_are_403(real, header):
    _server, client, _auth = real
    assert client.post("/ask", json={"query": "hi"},
                       headers={"Authorization": header}).status_code == 403


# --------------------------------------------------------------------------- A13

def test_busy_inference_lock_gives_503(srv, monkeypatch):
    monkeypatch.setattr(srv, "QUEUE_LOCK_TIMEOUT_S", 0.05)
    srv.llm = ScriptedLLM(ANSWER)
    with srv.inference_lock:
        resp = srv.ask()
    assert status(resp) == 503 and body(resp)["error"] == "busy"
    assert srv.llm.prompts == []
    assert status(srv.ask()) == 200  # and the lock is free again afterwards


def test_busy_lock_on_stream_ends_with_503(srv, monkeypatch):
    import json
    monkeypatch.setattr(srv, "QUEUE_LOCK_TIMEOUT_S", 0.05)
    with srv.inference_lock:
        events = [json.loads(line) for line in srv.ask_stream().body]
    assert events[-1]["done"] and events[-1]["status"] == 503


def test_busy_inference_lock_on_ingest(srv, monkeypatch):
    monkeypatch.setattr(srv, "INGEST_LOCK_TIMEOUT_S", 0.05)
    srv.vault = types.SimpleNamespace(ingest_directory=lambda: None, index=types.SimpleNamespace(size=0))
    with srv.inference_lock:
        resp = srv.ingest_vault_nodes()
    assert status(resp) == 503
    assert status(srv.ingest_vault_nodes()) == 200


def test_busy_inference_lock_on_invoke(invoke_srv, monkeypatch):
    srv = invoke_srv
    monkeypatch.setattr(srv, "INVOKE_LOCK_TIMEOUT_S", 0.05)
    srv.llm = ScriptedLLM(ANSWER)
    with srv.inference_lock:
        resp = srv.invoke()
    assert status(resp) == 503 and body(resp)["error"] == "busy"
    assert drain_kernel(srv) == []  # never reached the kernel handshake


def test_cancel_reports_false_unless_an_ask_is_running(srv):
    assert body(srv.ask_cancel()) == {"cancelled": False}
    with srv.inference_lock:  # /invoke or /ingest hold it too, but are not cancellable
        assert body(srv.ask_cancel()) == {"cancelled": False}
        assert not srv._cancel.is_set()
        srv._ask_active.set()
        assert body(srv.ask_cancel()) == {"cancelled": True}
    srv._ask_active.clear()
    srv._cancel.clear()


def test_dropped_queued_stream_does_not_cancel_the_running_one(srv, monkeypatch):
    """Client B gives up while A's generation holds the lock: A must not be cancelled."""
    import json
    import queue

    seeded = []

    class SeededQueue(queue.Queue):  # first queue made = the stream's events; gives it something to yield
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            if not seeded:
                seeded.append(self)
                self.put({"delta": "x"})

    monkeypatch.setattr(srv.queue, "Queue", SeededQueue)
    monkeypatch.setattr(srv, "QUEUE_LOCK_TIMEOUT_S", 0.3)
    try:
        with srv.inference_lock:  # A is generating
            gen = iter(srv.ask_stream().body)
            assert json.loads(next(gen)) == {"delta": "x"}
            gen.close()  # B's client disconnects while B still waits for the lock
            assert not srv._cancel.is_set()
        assert srv.inference_lock.acquire(timeout=2)  # B's worker let go without generating
        srv.inference_lock.release()
    finally:
        srv._cancel.clear()


def test_ask_clears_its_active_flag(srv):
    srv.llm = ScriptedLLM(ANSWER)
    srv.ask()
    assert not srv._ask_active.is_set()


def test_shutdown_sends_kernel_event_only_from_exit_process(srv, monkeypatch):
    timers = []
    monkeypatch.setattr(srv.threading, "Timer",
                        lambda delay, fn: types.SimpleNamespace(start=lambda: timers.append(fn)))
    monkeypatch.setattr(srv, "send_fah_command", lambda cmd: True)
    exited = []
    monkeypatch.setattr(srv.os, "_exit", exited.append)
    flushed = []
    monkeypatch.setattr(srv, "ledger", types.SimpleNamespace(flush=lambda: flushed.append(len(exited))))

    assert status(srv.shutdown()) == 200
    assert "SHUTDOWN" not in drain_kernel(srv) and not exited
    timers[0]()
    assert "SHUTDOWN" in drain_kernel(srv) and exited == [0]
    assert flushed == [0]  # flushed before os._exit, which skips atexit


# --------------------------------------------------------------------------- A14

def test_slow_fah_socket_does_not_block_state_changes(srv, monkeypatch):
    entered, release, sent = threading.Event(), threading.Event(), []

    def slow_fah(cmd):
        sent.append(cmd)
        if cmd == "fold":
            entered.set()
            release.wait(5)
        return True

    monkeypatch.setattr(srv, "send_fah_command", slow_fah)
    srv.kernel.state = srv.KernelState.IDLE
    tick = threading.Thread(target=srv._fah_idle_tick, daemon=True)
    tick.start()
    assert entered.wait(2)

    start = time.perf_counter()
    assert srv.kernel.request_state_change(srv.KernelState.INFERENCE, "prompt arrived")
    assert time.perf_counter() - start < 0.5  # state_lock was not held across the socket call
    release.set()
    tick.join(2)
    # The re-check saw the prompt: F@H is paused again and the state is untouched.
    assert srv.kernel.state == srv.KernelState.INFERENCE and sent == ["fold", "pause"]


def test_idle_tick_hands_over_when_still_idle(srv, monkeypatch):
    monkeypatch.setattr(srv, "send_fah_command", lambda cmd: True)
    srv.kernel.state = srv.KernelState.IDLE
    srv._fah_idle_tick()
    assert srv.kernel.state == srv.KernelState.FAH_ACTIVE


def test_polled_endpoints_are_not_activity(srv):
    for path, counts in (("/research/status", False), ("/telemetry/stability", False),
                         ("/health", False), ("/ask", True)):
        srv.request.path, srv.request.method, srv.request.environ = path, "GET", {}
        srv._last_activity = 0.0
        before = srv._inflight
        srv._track_request_start()
        assert (srv._last_activity > 0.0) is counts, path
        assert srv._inflight == before + (1 if counts else 0)
        srv._track_request_end()
        assert srv._inflight == before


def test_ask_refreshes_the_single_activity_tracker_on_finish(srv):
    srv.llm = ScriptedLLM(ANSWER)
    srv._last_activity = 0.0
    srv.ask()
    assert srv._last_activity > 0.0
    assert not hasattr(srv, "last_activity_time")  # one tracker, not two


# --------------------------------------------------------------------------- L1 scope / embedder / offline

def test_l1_cache_is_scoped_by_model_and_system_prompt(srv):
    srv.l1_cache = _Cache()
    srv.chat_ledger = _ledger([{"role": "user", "content": "what is it?"}])
    srv.llm = ScriptedLLM(ANSWER)
    srv.ask()
    model, system_hash = srv.l1_cache.scope
    assert model == srv.MODEL_PATH.name and len(system_hash) == 16
    assert srv.l1_cache.scope_added == (model, system_hash)


def test_missing_embedding_model_skips_rag_and_l1(srv):
    class Boom:
        available = False

        def embed_query(self, _t):
            raise RuntimeError("embedding model unavailable")

    class Vault:
        def search(self, *a, **k):
            raise AssertionError("vault must not be searched")

    srv.l1_cache, srv.vault, srv.embedder = _Cache(), Vault(), Boom()
    srv.llm = ScriptedLLM(ANSWER)
    resp = srv.ask()
    assert status(resp) == 200 and "The answer is 42" in body(resp)["response"]
    assert srv.l1_cache.searched == [] and srv.l1_cache.added == []


def test_invoke_runs_its_tool_loop_offline(invoke_srv, monkeypatch):
    srv = invoke_srv
    seen = {}
    real = srv.agent.run_tool_loop

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(srv.agent, "run_tool_loop", spy)
    srv.llm = ScriptedLLM(ANSWER, ANSWER)
    assert status(srv.invoke()) == 200
    assert seen["offline"] is True and seen["allow_files"] is True


# --------------------------------------------------------------------------- B6 Qwen4 sampling presets

def test_qwen4_sampling_presets(srv):
    q4, seed = "Qwen4-35B-A3B-UD-IQ2_XS-00001-of-00002.gguf", srv.THINK_SEED
    assert srv._sampling("x" + seed, "primary", q4) == {
        "temperature": 1.0, "top_p": 0.95, "top_k": 20, "repeat_penalty": srv.REPEAT_PENALTY}
    plain = srv._sampling("x", "primary", q4)
    assert (plain["temperature"], plain["top_p"], plain["presence_penalty"]) == (0.7, 0.8, 1.5)
    assert srv._sampling("x" + seed, "tool_step_1", q4)["temperature"] == 0.2
    base = {"temperature": srv.TEMPERATURE, "top_p": srv.TOP_P, "top_k": srv.TOP_K,
            "repeat_penalty": srv.REPEAT_PENALTY}
    assert srv._sampling("x" + seed, "primary", "Qwen3-8B-Q4_K_M.gguf") == base
    settings.update({"sampling.qwen4_presets": False})
    assert srv._sampling("x" + seed, "primary", q4) == base


def test_vram_purge_skips_panic_when_fah_inactive(srv, monkeypatch):
    srv.research_allowed = False
    srv.kernel._was_fah_active = False
    srv.kernel.gpu_handle = object()
    srv.kernel.state = srv.KernelState.VRAM_PURGE
    monkeypatch.setattr(srv, "send_fah_command", lambda _cmd: (_ for _ in ()).throw(AssertionError("should not poll FAH")))
    srv.kernel._execute_vram_purge()
    assert srv.kernel.state == srv.KernelState.INFERENCE

    # Even if research_allowed=True, if FAH is not running (send_fah_command returns False), do not PANIC at 179MB free
    srv.research_allowed = True
    srv.kernel.state = srv.KernelState.VRAM_PURGE
    monkeypatch.setattr(srv, "send_fah_command", lambda _cmd: False)
    monkeypatch.setattr(srv.pynvml, "nvmlDeviceGetMemoryInfo", lambda _h: types.SimpleNamespace(used=8000 * 1024 ** 2, free=179 * 1024 ** 2), raising=False)
    srv.kernel._execute_vram_purge()
    assert srv.kernel.state == srv.KernelState.INFERENCE


def test_ingest_returns_503_when_embedder_offline(srv):
    srv.embedder = types.SimpleNamespace(available=False)
    srv.vault = object()
    resp = srv.ingest_vault_nodes()
    assert status(resp) == 503
