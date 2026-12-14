"""Where mutable state lives: checkout vs pip install, and the file-tool guard on it."""
import os

from core_system import paths
from core_system.invocation import filetools


def test_env_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("PERIDOT_HOME", str(tmp_path))
    assert paths.resolve_data_dir() == tmp_path.resolve()


def test_checkout_uses_code_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("PERIDOT_HOME", raising=False)
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.setattr(paths, "CODE_DIR", tmp_path)
    assert paths.resolve_data_dir() == tmp_path


def test_installed_copy_uses_user_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("PERIDOT_HOME", raising=False)
    monkeypatch.setattr(paths, "CODE_DIR", tmp_path)  # no pyproject.toml here, like site-packages
    got = paths.resolve_data_dir()
    assert got != tmp_path and got == paths._default_home()
    assert got.name.lower() == "peridot"


def test_default_home_follows_localappdata_on_windows(monkeypatch, tmp_path):
    if os.name != "nt":
        return
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert paths._default_home() == tmp_path / "Peridot"


def test_file_tools_never_touch_data_dir(monkeypatch, tmp_path):
    """An allowlisted parent must not expose settings.json, which holds the allowlist itself."""
    data = tmp_path / "data"
    (data / "storage").mkdir(parents=True)
    target = data / "storage" / "settings.json"
    target.write_text("{}")
    monkeypatch.setattr(filetools, "allowed_roots", lambda: [(tmp_path.resolve(), True)])
    monkeypatch.setattr(filetools, "DATA_DIR", data.resolve())
    assert filetools.resolve(str(tmp_path / "ok.txt"), write=True) is not None  # control: the root itself works
    assert filetools.resolve(str(target), write=True) is None
    assert filetools.resolve(str(target)) is None  # reads are blocked too
