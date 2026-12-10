# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | A21 AUDIT FIXES 1-4 RE-CHECK
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""Prior audit fixes (2026-11-25). Already covered elsewhere, not duplicated:
  1 invoke offline catalog : tests/test_wire_runner.py::test_invoke_catalog_has_no_network_tools
  2 wire `--` injection    : tests/test_wire_runner.py::test_model_text_never_becomes_a_cli_option
  3 env allowlist          : tests/test_wire_runner.py::test_wire_env_has_no_secrets
  4 SSRF                   : tests/test_wire_runner.py (private-address / redirect tests)
New here: the offline refusal lives in tools._dispatch itself (A21)."""

import json

from core_system import settings
from core_system.extensions import registry, sandbox, tools


def _setup(tmp_path):
    root = tmp_path / "extensions"
    d = root / "plugins" / "netplug"
    d.mkdir(parents=True)
    (root / "skills").mkdir()
    (d / "plugin.json").write_text(json.dumps({
        "name": "netplug", "permissions": {"network": True, "files": "none"},
        "tools": [{"name": "net_tool", "description": "n"}]}), encoding="utf-8")
    (d / "main.py").write_text("def net_tool():\n    return 'x'\n", encoding="utf-8")
    registry.set_root(root)
    registry.approve("netplug")


def test_dispatch_refuses_network_tools_when_offline_regardless_of_allowed(tmp_path, monkeypatch):
    old = registry.EXTENSIONS_DIR
    settings.set_path(tmp_path / "settings.json")
    try:
        _setup(tmp_path)
        ran = []
        monkeypatch.setattr(sandbox, "run_tool", lambda *a, **k: ran.append(1) or
                            {"ok": True, "result": "r", "error": "", "denied": False})
        refused = tools.dispatch("net_tool", {}, offline=True)
        assert not refused["ok"] and "offline" in refused["error"] and not ran
        assert tools.dispatch("net_tool", {})["ok"] and ran  # online: unchanged
    finally:
        settings.set_path(tmp_path / "unused.json")
        registry.set_root(old)
