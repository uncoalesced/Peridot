# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | A8 TOOL AUDIT-TRAIL TESTS
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""tools.dispatch logs name, truncated args (path/url, byte length) and status, never content."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core_system import settings
from core_system.extensions import tools
from core_system.invocation import agent, filetools  # noqa: F401 - registers file handlers


class _Rec:
    def __init__(self):
        self.lines = []

    def info(self, msg):
        self.lines.append(msg)


def test_write_logs_path_and_length_not_content(tmp_path, monkeypatch):
    settings.set_path(tmp_path / "settings.json")
    try:
        rw = tmp_path / "rw"
        rw.mkdir()
        settings.update({"allow.folders": [{"path": str(rw), "write": True}]})
        rec = _Rec()
        monkeypatch.setattr(tools, "ghost", rec)
        secret = "TOP-SECRET-BODY"  # pragma: allowlist secret
        out = tools.dispatch("write_file", {"path": str(rw / "n.txt"), "content": secret}, allow_files=True)
        assert out["ok"], out
        log = "\n".join(rec.lines)
        assert "write_file" in log and "n.txt" in log and f"<{len(secret)} bytes>" in log
        assert "status=ok" in log and secret not in log
    finally:
        settings.set_path(tmp_path / "unused.json")


def test_agent_emits_url_and_path_in_event(monkeypatch):
    monkeypatch.setattr(tools, "dispatch", lambda *a, **k: {"ok": True, "result": "", "error": ""})
    events = []
    agent.dispatch("web_fetch", {"url": "https://x.example/p", "content": "SECRET"}, events.append)
    assert events[0] == {"tool": "web_fetch", "status": "start", "url": "https://x.example/p"}
