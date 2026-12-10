# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | v1.6.1 /invoke PRIVACY GATE TESTS (spec A2)
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""The server, not the bridge, enforces what /invoke may hand back or do."""

import importlib.util
import sys
import threading
import time
import types
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v160_invoke import folders, srv  # noqa: E402,F401  (fixtures)
from test_v160_toolloop import ScriptedLLM, body, status  # noqa: E402

from core_system import settings  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "mcp" / "peridot_mcp.py"
_spec = importlib.util.spec_from_file_location("peridot_mcp_privacy_under_test", SCRIPT)
pm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pm)

ANSWER = "[ANALYSIS]\nx\n[KERNEL_RESPONSE]\nAccount 12345 holds 900 dollars."
SUMMARY = "[ANALYSIS]\nx\n[KERNEL_RESPONSE]\nThe balance looks healthy."


# --------------------------------------------------------------------------- server

def test_full_mode_defaults_to_summary_only(srv):
    settings.update({"invoke.allow_full": False})  # the shared fixture may enable it
    srv.llm = ScriptedLLM(ANSWER, SUMMARY)
    data = body(srv.invoke())
    assert "answer" not in data and "12345" not in str(data)
    assert data["summary"] == "The balance looks healthy."
    assert "token" not in data  # full mode needs no review


def test_full_mode_returns_answer_when_enabled(srv):
    settings.update({"invoke.allow_full": True})
    srv.llm = ScriptedLLM(ANSWER)
    data = body(srv.invoke())
    assert data["answer"] == "Account 12345 holds 900 dollars." and data["summary"] == ""


def test_status_only_never_carries_the_answer(srv):
    srv.request.json = {"task": "t", "return_mode": "status_only"}
    srv.llm = ScriptedLLM(ANSWER)
    assert "answer" not in body(srv.invoke())


def test_review_mode_holds_result_behind_one_time_token(srv):
    srv.request.json = {"task": "t", "return_mode": "review"}
    srv.llm = ScriptedLLM(ANSWER, SUMMARY)
    data = body(srv.invoke())
    assert "answer" not in data and data["status"] == "pending_review"
    # The bridge needs the summary for its approval dialog, so it arrives now; the
    # privacy gate is the bridge returning nothing before approval (test below).
    assert data["summary"] == "The balance looks healthy."
    token = data["token"]

    srv.request.headers = {}  # release needs auth
    srv.request.json = {"token": token}
    assert status(srv.invoke_release()) == 403
    srv.request.headers = {"Authorization": f"Bearer {srv.API_KEY}"}

    released = srv.invoke_release()
    assert status(released) == 200 and body(released) == {"summary": "The balance looks healthy."}
    assert status(srv.invoke_release()) == 404  # one time only
    srv.request.json = {"token": 5}
    assert status(srv.invoke_release()) == 400
    srv.request.json = None
    assert status(srv.invoke_release()) == 400


def test_review_token_expires(srv, monkeypatch):
    token = srv._store_review("s")
    real = time.monotonic
    monkeypatch.setattr(srv.time, "monotonic", lambda: real() + srv.REVIEW_TOKEN_TTL_S + 1)
    srv.request.json = {"token": token}
    assert status(srv.invoke_release()) == 404


def test_pending_reviews_are_bounded(srv):
    tokens = [srv._store_review(str(i)) for i in range(srv.MAX_PENDING_REVIEWS + 5)]
    assert len(srv._pending_reviews) == srv.MAX_PENDING_REVIEWS
    assert tokens[0] not in srv._pending_reviews and tokens[-1] in srv._pending_reviews


def _write_call(path):
    return '<tool_call>{"name": "write_file", "arguments": {"path": "%s", "content": "x"}}' % path


def test_write_file_refused_by_default(srv, folders):
    settings.update({"invoke.allow_writes": False})  # the shared fixture may enable it
    target = folders[1] / "out.txt"
    srv.llm = ScriptedLLM(_write_call(str(target).replace("\\", "/")), ANSWER, SUMMARY)
    data = body(srv.invoke())
    assert not target.exists()
    assert '"name": "write_file"' not in srv.llm.prompts[0]  # not even offered
    assert data["action_only"] is False


def test_write_file_runs_when_enabled(srv, folders):
    settings.update({"invoke.allow_writes": True})
    target = folders[1] / "out.txt"
    srv.llm = ScriptedLLM(_write_call(str(target).replace("\\", "/")),
                          "[ANALYSIS]\nx\n[KERNEL_RESPONSE]\nDone.", SUMMARY)
    data = body(srv.invoke())
    assert target.read_text(encoding="utf-8") == "x"
    assert '"name": "write_file"' in srv.llm.prompts[0]
    assert data["action_only"] is True


# --------------------------------------------------------------------------- bridge

class _Client:
    api_key = "k"

    def __init__(self, response):
        self.response = response
        self.released = []

    def ensure_server(self):
        return True

    def invoke(self, payload, timeout=None):
        return self.response

    def release(self, token):
        self.released.append(token)
        return {"summary": "x"}


def _call(args, client, approver):
    return pm.call_peridot_invoke(args, client, approver)


PENDING = {"status": "pending_review", "token": "tok", "summary": "short", "action_only": False}


def test_bridge_releases_only_after_approval():
    client = _Client(PENDING)
    res = _call({"task": "t"}, client, lambda *a: ("deny", ""))
    assert res["content"][0]["text"] == pm.DECLINED_TEXT and client.released == []
    res = _call({"task": "t"}, client, lambda s, t, to: ("approve", "edited"))
    assert res["content"][0]["text"] == "edited" and client.released == ["tok"]


def test_bridge_rejects_review_reply_without_token():
    client = _Client({"summary": "short", "answer": "RAW"})
    res = _call({"task": "t"}, client, lambda *a: ("approve", "edited"))
    assert res["isError"] is True and "RAW" not in res["content"][0]["text"]
    assert client.released == []


def test_bridge_full_mode_relays_summary_when_no_answer():
    res = _call({"task": "t", "return_mode": "full"}, _Client({"summary": "just this"}), None)
    assert res["content"][0]["text"] == "just this"


def test_approval_dialogs_are_serialized(monkeypatch):
    active, peak, lock = [0], [0], threading.Lock()

    def fake_run(*_a, **_k):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return types.SimpleNamespace(stdout='{"decision": "deny", "text": ""}\n')

    monkeypatch.setattr(pm.subprocess, "run", fake_run)
    threads = [threading.Thread(target=pm.run_approval, args=("s", "t", 5)) for _ in range(5)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert peak[0] == 1
