# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | v1.6.1 CORE / CLIENT HARDENING TESTS (spec A17)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""Error replies never reach the ledger, wizard re-run honours the model, bad
numeric env vars fall back, /vault/search is authed and served by the server."""

import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_server_hardening import real  # noqa: E402,F401  (fixture: real Flask client)

import core  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _core_with_rows(rows):
    c = core.PeridotCore.__new__(core.PeridotCore)
    c.current_session_id, c.logger = "s", core.logger
    c.chat_ledger = SimpleNamespace(add_message=lambda *a: rows.append(a),
                                    get_session=lambda sid: {"title": "x"})
    return c


# --- (2) error replies are never stored ------------------------------------------

@pytest.mark.parametrize("code", [403, 404, 500])
def test_http_error_is_reported_and_never_stored(monkeypatch, code):
    def fake_post(*a, **k):
        resp = SimpleNamespace(status_code=code)

        def boom():
            raise requests.exceptions.HTTPError(f"{code} error", response=resp)

        resp.raise_for_status = boom
        return resp

    monkeypatch.setattr(core.requests, "post", fake_post)
    ok, text = core.PeridotCore.__new__(core.PeridotCore)._send_to_server("q")
    assert ok is False
    assert (code != 403) or text.startswith("[SECURITY BLOCK]")

    rows = []
    reply = _core_with_rows(rows)._ask_ai_with_memory("hi")
    assert reply == text
    assert [r[1] for r in rows] == ["user"], "an error reply was written to the ledger as an assistant turn"


def test_stream_error_status_and_bad_lines(monkeypatch):
    lines = ['{"delta": "a"}', "not json {{", '{"done": true, "status": 500, "error": "boom"}']
    resp = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                           iter_lines=lambda decode_unicode=True: iter(lines))
    monkeypatch.setattr(core.requests, "post", lambda *a, **k: resp)
    ok, text = core.PeridotCore.__new__(core.PeridotCore)._send_to_server("q", on_delta=lambda v: None)
    assert ok is False and "500" in text  # the garbled line was skipped, not raised


def test_a_good_reply_is_stored(monkeypatch):
    monkeypatch.setattr(core.requests, "post", lambda *a, **k: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"response": "[KERNEL_RESPONSE]\nfine"}))
    monkeypatch.setattr(core, "is_storable_answer", None)
    rows = []
    _core_with_rows(rows)._ask_ai_with_memory("hi")
    assert [r[1] for r in rows] == ["user", "assistant"]


# --- (3) wizard re-run updates the model -----------------------------------------

def test_wizard_rerun_updates_active_model(tmp_path):
    import install_wizard
    env = tmp_path / ".env"
    env.write_text("API_KEY=abc\nACTIVE_MODEL_NAME=old.gguf\n", encoding="utf-8")
    assert install_wizard.create_environment(tmp_path, "new.gguf") is True
    text = env.read_text(encoding="utf-8")
    assert "ACTIVE_MODEL_NAME=new.gguf" in text and "old.gguf" not in text and "API_KEY=abc" in text


# --- (5) bad numeric env var falls back ------------------------------------------

def test_bad_gpu_layers_falls_back_to_default():
    env = {k: v for k, v in __import__("os").environ.items()}
    env["GPU_LAYERS"] = "abc"
    out = subprocess.run([sys.executable, "-c", "import config; print(config.GPU_LAYERS)"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip().splitlines()[-1].lstrip("-").isdigit()


# --- (1) POST /vault/search ------------------------------------------------------

class _Vault:
    reingest_needed = False

    def __init__(self):
        self.vectors = []

    def search(self, vec, top_k=6):
        self.vectors.append(vec)
        return ["chunk A", "chunk B"]


def test_vault_search_needs_auth_and_returns_chunks(real):
    server, client, auth = real
    server.vault = _Vault()
    server.embedder = types.SimpleNamespace(available=True, embed_query=lambda q: [0.1, 0.2])

    assert client.post("/vault/search", json={"query": "x"}).status_code == 403
    resp = client.post("/vault/search", json={"query": "mito"}, headers=auth)
    assert resp.status_code == 200 and resp.get_json() == {"chunks": ["chunk A", "chunk B"]}
    assert server.vault.vectors == [[0.1, 0.2]]

    for bad in ([1], {"query": 5}, {"query": ""}, {"query": "x" * 32_001}):
        assert client.post("/vault/search", json=bad, headers=auth).status_code == 400

    server.vault = None
    assert client.post("/vault/search", json={"query": "x"}, headers=auth).status_code == 503


def test_research_status_reports_reingest_flag(real):
    server, client, auth = real
    server.vault = types.SimpleNamespace(index=types.SimpleNamespace(size=3), reingest_needed=True)
    body = client.get("/research/status", headers=auth).get_json()
    assert body["vault_reingest_needed"] is True and body["vault_sectors"] == 3


@pytest.mark.parametrize("version,ok", [((3, 11), True), ((3, 12), True), ((3, 13), False), ((3, 10), False)])
def test_wizard_rejects_unsupported_python(version, ok):
    """Issue #62: an unsupported interpreter failed inside pip with 'not a supported wheel'."""
    import install_wizard
    msg = install_wizard.unsupported_python(version)
    assert (msg == "") is ok
    if not ok:
        assert "3.11 or 3.12" in msg
