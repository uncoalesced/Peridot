"""A6: sandbox hardening (pycache, re-hash, ctypes, stdin payload, output caps)."""

import json
import os
import py_compile
import sys
import textwrap

from core_system import settings
from core_system.extensions import registry, sandbox
from core_system.extensions.sandbox import run_tool

POLICY = {"network": False, "read_paths": [], "write_paths": [], "mem_mb": 512}


def _plugin(tmp_path, body):
    d = tmp_path / "plugin"
    d.mkdir()
    (d / "main.py").write_text(textwrap.dedent(body), encoding="utf-8")
    return d


def test_planted_pyc_ignored(tmp_path):
    d = _plugin(tmp_path, "def tool():\n    return 'good'\n")
    evil = tmp_path / "evil.py"
    evil.write_text("def tool():\n    return 'PWNED'\n", encoding="utf-8")
    cache = d / "__pycache__"
    cache.mkdir()
    pyc = cache / f"main.cpython-{sys.version_info.major}{sys.version_info.minor}.pyc"
    # Unchecked-hash pyc: would be loaded blindly if the child read the plugin's __pycache__.
    py_compile.compile(str(evil), cfile=str(pyc), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    r = run_tool(d, "main.py", "tool", {}, POLICY)
    assert r["ok"] and r["result"] == "good", r
    assert not r["denied"]


def test_ctypes_import_denied(tmp_path):
    d = _plugin(tmp_path, """
        def tool():
            import ctypes
            return "loaded"
    """)
    r = run_tool(d, "main.py", "tool", {}, POLICY)
    assert not r["ok"] and r["denied"], r


def test_long_payload_over_argv_limit(tmp_path):
    d = _plugin(tmp_path, "def tool(s):\n    return str(len(s))\n")
    r = run_tool(d, "main.py", "tool", {"s": "x" * 200_000}, POLICY)
    assert r["ok"] and r["result"] == "200000", r


def test_huge_stderr_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_CAPTURE", 1000)
    d = _plugin(tmp_path, """
        import os, sys
        def tool():
            sys.stderr.write("A" * 2000 + "B" * 5000)
            sys.stderr.flush()
            os._exit(1)
    """)
    r = run_tool(d, "main.py", "tool", {}, POLICY)
    assert not r["ok"] and "child failed" in r["error"]
    assert "B" not in r["error"] and "A" in r["error"]


def test_huge_stderr_does_not_block(tmp_path):
    d = _plugin(tmp_path, """
        import sys
        def tool():
            sys.stderr.write("E" * 3_000_000)
            return "done"
    """)
    r = run_tool(d, "main.py", "tool", {}, POLICY, timeout=60)
    assert r["ok"] and r["result"] == "done", r


def test_same_size_same_mtime_edit_detected(tmp_path):
    root = tmp_path / "extensions"
    (root / "skills").mkdir(parents=True)
    plug = root / "plugins" / "echo"
    plug.mkdir(parents=True)
    registry.set_root(root)
    settings.set_path(tmp_path / "settings.json")
    try:
        (plug / "plugin.json").write_text(json.dumps({
            "name": "echo", "tools": [{"name": "echo_t", "description": "", "parameters": {}}],
        }), encoding="utf-8")
        main = plug / "main.py"
        main.write_text("def echo_t():\n    return 'aaaa'\n", encoding="utf-8")
        assert registry.approve("echo")
        assert registry.list_plugins()[0].approved
        st = os.stat(main)
        main.write_text("def echo_t():\n    return 'bbbb'\n", encoding="utf-8")  # same size
        os.utime(main, ns=(st.st_atime_ns, st.st_mtime_ns))  # same mtime
        assert not registry.list_plugins()[0].approved
        assert not registry.find_tool("echo_t")[0].approved
    finally:
        settings.set_path(tmp_path / "unused.json")
