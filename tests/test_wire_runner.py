# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | AGENT-WIRE INTEGRATION TESTS
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

import http.server
import importlib.util
import shutil
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from core_system import settings
from core_system.extensions import registry, tools, wire_runner

BUNDLED_WEB = Path(wire_runner.__file__).resolve().parent / "bundled" / "web_search"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    """Settings, extensions root and wire BASE_DIR all in tmp_path: never the real install."""
    old_root = registry.EXTENSIONS_DIR
    plugins = tmp_path / "extensions" / "plugins"
    (tmp_path / "extensions" / "skills").mkdir(parents=True)
    shutil.copytree(BUNDLED_WEB, plugins / "web_search")
    registry.set_root(tmp_path / "extensions")
    settings.set_path(tmp_path / "settings.json")
    monkeypatch.setattr(wire_runner, "BASE_DIR", tmp_path)
    yield tmp_path
    settings.set_path(tmp_path / "unused.json")
    registry.set_root(old_root)


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake_run_wire(args, timeout=35.0, input_text=None, searxng_url=""):
        seen.append({"args": args, "input": input_text, "searxng": searxng_url})
        return {"ok": True, "result": "mocked wire result", "error": ""}

    monkeypatch.setattr(wire_runner, "run_wire", fake_run_wire)
    return seen


def test_wire_path_is_local_venv_only(monkeypatch, tmp_path):
    """A `wire` on PATH is never used (it would run unvetted with the parent's rights)."""
    fake = tmp_path / "wire.exe"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(wire_runner, "WIRE_DIR", tmp_path / "missing")
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: str(fake))
    assert wire_runner.get_wire_path(force_refresh=True) is None
    assert wire_runner.is_wire_available() is False


def test_wire_dispatch_validation():
    for name, arg in (("web_search", "query"), ("web_fetch", "url"), ("wire_cite", "text")):
        res = wire_runner.dispatch_wire_tool(name, {arg: ""})
        assert res["ok"] is False and f"{arg} must be a non-empty string" in res["error"]
    # research and the old wire_* aliases are gone
    for gone in ("wire_research", "wire_search", "wire_read"):
        assert wire_runner.dispatch_wire_tool(gone, {"topic": "x"})["ok"] is False
    res = wire_runner.dispatch_wire_tool("unknown_tool", {})
    assert res["ok"] is False and "Unsupported" in res["error"]


def test_wire_command_assembly(calls, monkeypatch):
    monkeypatch.setattr(wire_runner, "_check_url", lambda url: None)
    monkeypatch.setattr(wire_runner, "_final_url", lambda url: (url, None))
    wire_runner.dispatch_wire_tool("web_search", {"query": "peridot local ai", "n": 3})
    assert calls[-1]["args"] == ["search", "--profile", "local", "--limit", "3", "--", "peridot local ai"]
    wire_runner.dispatch_wire_tool("web_fetch", {"url": "https://example.com/article"})
    assert calls[-1]["args"] == ["read", "--profile", "local", "--", "https://example.com/article"]
    wire_runner.dispatch_wire_tool("wire_cite", {"text": "According to https://example.com this is true."})
    assert calls[-1]["args"] == ["cite", "-"]
    assert calls[-1]["input"] == "According to https://example.com this is true."


@pytest.mark.parametrize("name,key", [("web_search", "query"), ("web_fetch", "url")])
def test_model_text_never_becomes_a_cli_option(calls, monkeypatch, name, key):
    """`-o<path>` from the model must stay a positional value after `--`."""
    monkeypatch.setattr(wire_runner, "_check_url", lambda url: None)
    monkeypatch.setattr(wire_runner, "_final_url", lambda url: (url, None))
    evil = r"-oC:\Users\x\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\x.cmd"
    wire_runner.dispatch_wire_tool(name, {key: evil})
    args = calls[-1]["args"]
    assert args[-2:] == ["--", evil]
    assert evil not in args[:-1]


@pytest.mark.parametrize("url", ["http://192.168.1.1/", "http://127.0.0.1:5000/health",
                                 "http://169.254.169.254/latest/meta-data/", "http://localhost/",
                                 "file:///C:/Windows/win.ini"])
def test_web_fetch_refuses_private_addresses(calls, url):
    res = wire_runner.dispatch_wire_tool("web_fetch", {"url": url})
    assert res["ok"] is False and res["error"].startswith("Error:")
    assert calls == []  # wire never ran


def test_wire_env_has_no_secrets(monkeypatch, iso):
    monkeypatch.setenv("API_KEY", "sekret")
    monkeypatch.setenv("PERIDOT_AUTH_TOKEN", "sekret2")
    monkeypatch.setenv("WIRE_SEARXNG_URL", "http://model-cannot-set-this/")
    env = wire_runner.wire_env()
    assert "API_KEY" not in env and "PERIDOT_AUTH_TOKEN" not in env
    assert "WIRE_SEARXNG_URL" not in env
    assert env["WIRE_HOME"] == str(iso / "storage" / ".wire")
    assert wire_runner.wire_env("http://127.0.0.1:8888")["WIRE_SEARXNG_URL"] == "http://127.0.0.1:8888"


def test_searxng_goes_through_env_not_a_flag(calls):
    wire_runner.dispatch_wire_tool("web_search", {"query": "x", "searxng_url": "http://127.0.0.1:8888"})
    assert "--searxng" not in calls[-1]["args"]
    assert calls[-1]["searxng"] == "http://127.0.0.1:8888"


def test_tools_dispatch_gated_by_web_enabled(iso):
    assert registry.approve("web_search")
    settings.update({"web.enabled": False})
    out = tools.dispatch("web_search", {"query": "test"})
    assert out["ok"] is False and "Web access is disabled in Settings" in out["error"]


def test_tools_dispatch_routes_to_wire(iso, monkeypatch):
    settings.update({"web.enabled": True, "web.searxng_url": "http://127.0.0.1:8888"})
    assert registry.approve("web_search")
    called = []
    monkeypatch.setattr(wire_runner, "is_wire_available", lambda: True)
    monkeypatch.setattr(wire_runner, "dispatch_wire_tool",
                        lambda name, args: called.append((name, args)) or {"ok": True, "result": "wire-out", "error": ""})
    # a model-supplied searxng_url is dropped; only Settings may set it
    out = tools.dispatch("web_search", {"query": "hello world", "searxng_url": "http://evil/"})
    assert out == {"ok": True, "result": "wire-out", "error": ""}
    assert called == [("web_search", {"query": "hello world", "searxng_url": "http://127.0.0.1:8888"})]


def test_invoke_catalog_has_no_network_tools(iso):
    """/invoke reads private files, so its catalog (offline=True) carries no network plugin."""
    settings.update({"web.enabled": True})
    assert registry.approve("web_search")
    online = {t["name"] for t in tools.tool_catalog(include_files=True)}
    offline = {t["name"] for t in tools.tool_catalog(include_files=True, offline=True)}
    assert {"web_search", "web_fetch"} <= online
    assert offline.isdisjoint({"web_search", "web_fetch", "wire_cite"})
    assert {"read_file", "list_dir", "write_file"} <= offline


# --------------------------------------------------------------------------- #
# A3: SSRF guard
# --------------------------------------------------------------------------- #

def _web_guard():
    spec = importlib.util.spec_from_file_location("_t_web_guard", BUNDLED_WEB / "main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("bad", [
    "http://169.254.169.254/latest/meta-data/",
    "http://100.100.100.200/latest/meta-data/",
    "http://127.0.0.1\\@public.example/",
    "http://public.example\\@127.0.0.1/",
    "http://user@8.8.8.8/",
    "http://8.8.8.8/?q=" + "a" * 201,
    "http://8.8.8.8/" + "a" * 1000,
    "http://[2002:0a00:0001::]/",          # 6to4 of 10.0.0.1
    "http://[2001:0:4136:e378:8000:63bf:f5ff:fffe]/",  # Teredo, client 10.0.0.1
    "http://192.0.0.5/",
])
def test_cite_refuses_ssrf_urls(calls, bad):
    res = wire_runner.dispatch_wire_tool("wire_cite", {"text": f"see {bad} for proof"})
    assert res["ok"] is False and res["error"].startswith("Error:")
    assert calls == []


def test_check_url_rejects_whitespace():
    assert _web_guard()._check_url("http://8.8.8.8/a b")


def test_cite_allows_public_ip_url(calls):
    res = wire_runner.dispatch_wire_tool("wire_cite", {"text": "per http://8.8.8.8/x."})
    assert res["ok"] is True and calls[-1]["args"] == ["cite", "-"]


def test_dns_lookup_is_bounded(monkeypatch):
    web = _web_guard()
    monkeypatch.setattr(web, "DNS_TIMEOUT", 0.2)
    monkeypatch.setattr(web.socket, "getaddrinfo", lambda *a, **k: time.sleep(3))
    started = time.monotonic()
    err = web._check_url("http://slow.example/")
    assert "timed out" in err and time.monotonic() - started < 2


def test_read_refuses_redirect_to_private(monkeypatch):
    """wire follows redirects blind, so the runner walks the chain and checks each hop."""
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/"
    real = wire_runner._check_url
    monkeypatch.setattr(wire_runner, "_check_url", lambda u: None if u == base else real(u))
    try:
        final, err = wire_runner._final_url(base)
    finally:
        srv.shutdown()
    assert final is None and "169.254.169.254" in err


# --------------------------------------------------------------------------- #
# A7: subprocess supervision
# --------------------------------------------------------------------------- #

def _fake_wire(tmp_path, monkeypatch, script: str) -> Path:
    py = tmp_path / "fake_wire.py"
    py.write_text(script, encoding="utf-8")
    if sys.platform == "win32":
        exe = tmp_path / "wire.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp_path / "wire"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    monkeypatch.setattr(wire_runner, "get_wire_path", lambda force_refresh=False: exe)
    return exe


def test_timeout_kills_whole_process_tree(iso, monkeypatch):
    pidfile = (iso / "grandchild.pid").as_posix()
    _fake_wire(iso, monkeypatch, f"""
import subprocess, sys, time, os
gc = subprocess.Popen([sys.executable, "-c",
    "import os,time; open(r'{pidfile}','w').write(str(os.getpid())); time.sleep(60)"])
for _ in range(100):
    if os.path.exists(r'{pidfile}'): break
    time.sleep(0.1)
time.sleep(60)
""")
    started = time.monotonic()
    res = wire_runner.run_wire(["x"], timeout=4.0)
    assert time.monotonic() - started < 15
    assert res["ok"] is False and "timed out" in res["error"]
    pid = int(Path(pidfile).read_text())
    for _ in range(30):
        if not psutil.pid_exists(pid):
            break
        time.sleep(0.1)
    assert not psutil.pid_exists(pid), "grandchild survived the timeout"


def test_run_wire_ok_and_stdout_cap(iso, monkeypatch):
    _fake_wire(iso, monkeypatch, "import sys\nprint('hello ' + sys.stdin.read())\n")
    res = wire_runner.run_wire(["x"], input_text="world")
    assert res == {"ok": True, "result": "hello world", "error": ""}
    monkeypatch.setattr(wire_runner, "MAX_OUTPUT", 1000)
    _fake_wire(iso, monkeypatch, "import sys\nsys.stdout.write('a' * 5000000)\n")
    res = wire_runner.run_wire(["x"], timeout=20.0)
    assert res["ok"] is True and res["result"].endswith("[truncated]") and len(res["result"]) < 2000


def test_run_wire_nonzero_exit_is_not_ok(iso, monkeypatch):
    _fake_wire(iso, monkeypatch, "import sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    res = wire_runner.run_wire(["x"])
    assert res["ok"] is False and res["error"] == "boom"
