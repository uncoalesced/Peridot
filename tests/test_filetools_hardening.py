# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | A4 file-tool hardening tests
# -----------------------------------------------------------------------------
"""Write denylist, overwrite+.bak, longest-root, secret filter, list_dir filter, caps."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core_system import settings  # noqa: E402
from core_system.invocation import filetools  # noqa: E402
from core_system.security import is_file_safe  # noqa: E402


@pytest.fixture
def rw(tmp_path):
    root = tmp_path / "rw"
    root.mkdir()
    settings.set_path(tmp_path / "settings.json")
    settings.update({"allow.folders": [{"path": str(root), "write": True}]})
    yield root
    settings.set_path(tmp_path / "unused.json")


def _write(root, rel, content="x", **kw):
    return filetools.write_file({"path": str(root / rel), "content": content, **kw})


@pytest.mark.parametrize("name", ["a.bat", "a.CMD", "a.ps1", "a.vbs", "a.js", "a.lnk", "a.exe",
                                  "a.dll", "a.py", "a.SH", "a.msi", "a.reg", "a.scf",
                                  "a.settingcontent-ms", "a.cpl", "a.PIF", "a.mjs"])
def test_dangerous_suffix_refused(rw, name):
    assert not _write(rw, name)["ok"]
    assert not (rw / name).exists()


@pytest.mark.parametrize("part", [".git", ".vscode", "Startup", "Start Menu", "startup"])
def test_dangerous_dir_refused(rw, part):
    assert not _write(rw, f"{part}/notes.txt")["ok"]
    assert not (rw / part).exists()


def test_overwrite_requires_flag_and_keeps_bak(rw):
    assert _write(rw, "a.txt", "old")["ok"]
    r = _write(rw, "a.txt", "new")
    assert not r["ok"] and "overwrite" in r["error"]
    assert (rw / "a.txt").read_text(encoding="utf-8") == "old"
    assert _write(rw, "a.txt", "new", overwrite=True)["ok"]
    assert (rw / "a.txt").read_text(encoding="utf-8") == "new"
    assert (rw / "a.txt.bak").read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in rw.iterdir()) == ["a.txt", "a.txt.bak"]  # temp removed


def test_longest_root_wins_and_must_be_writable(tmp_path):
    outer, inner = tmp_path / "outer", tmp_path / "outer" / "inner"
    inner.mkdir(parents=True)
    settings.set_path(tmp_path / "settings.json")
    settings.update({"allow.folders": [{"path": str(outer), "write": True}, str(inner)]})
    try:
        assert filetools.resolve(str(inner / "f.txt"), write=True) is None  # inner is read-only
        assert filetools.resolve(str(outer / "f.txt"), write=True) is not None
        assert filetools.resolve(str(inner / "f.txt")) is not None
    finally:
        settings.set_path(tmp_path / "unused.json")


@pytest.mark.parametrize("path", [
    ".env", "a/.env", ".env.local", "x.pem", "x.KEY", "x.kdbx", "x.pfx", "x.p12",
    ".ssh/config", ".aws/credentials", ".gnupg/x", ".git-credentials", ".npmrc",
    "id_rsa", "id_ed25519", "Login Data", "Cookies",
])
def test_secrets_blocked(path):
    assert not is_file_safe(path)[0]
    assert not is_file_safe(path.replace("/", "\\"))[0]


@pytest.mark.parametrize("path", [r".environment\x.txt",".environment/x.txt", "design.env.md",
                                  "notes.txt", "keyboard.txt", "cookies.md"])
def test_lookalikes_allowed(path):
    assert is_file_safe(path)[0]


def test_list_dir_hides_secrets(rw):
    for n in (".env", "key.pem", "ok.txt", "design.env.md"):
        (rw / n).write_text("s", encoding="utf-8")
    (rw / ".ssh").mkdir()
    r = filetools.list_dir({"path": str(rw)})
    assert r["ok"] and r["result"].splitlines() == ["design.env.md (1 bytes)", "ok.txt (1 bytes)"]


def test_write_cap_counts_bytes(rw):
    assert not _write(rw, "big.txt", "é" * (filetools.MAX_WRITE // 2 + 1))["ok"]  # 2 bytes each
    assert _write(rw, "ok.txt", "é" * (filetools.MAX_WRITE // 2))["ok"]


def test_temp_removed_on_failure(rw, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(filetools.os, "replace", boom)
    assert not _write(rw, "a.txt")["ok"]
    assert list(rw.iterdir()) == []


def test_pdf_extraction_stops_at_cap(rw, monkeypatch):
    import types
    seen = []

    class Page:
        def __init__(self, i):
            self.i = i

        def extract_text(self):
            seen.append(self.i)
            return "x" * (filetools.MAX_READ // 2)

    pages = [Page(i) for i in range(50)]
    monkeypatch.setitem(sys.modules, "pypdf", types.SimpleNamespace(PdfReader=lambda p: types.SimpleNamespace(pages=pages)))
    (rw / "a.pdf").write_bytes(b"%PDF")
    r = filetools.read_file({"path": str(rw / "a.pdf")})
    assert r["ok"] and r["result"].endswith("[truncated at 200KB]")
    assert len(seen) == 2


@pytest.mark.parametrize("name", ["evil.py.", "evil.py ", "x.py::$DATA", ".env ", "a.txt:stream"])
def test_windows_name_aliases_refused(rw, name):
    """Windows strips trailing dots/spaces and maps ':' to NTFS streams (review finding)."""
    assert not filetools.write_file({"path": str(rw / name), "content": "x"})["ok"]
    assert not filetools.read_file({"path": str(rw / name)})["ok"]
