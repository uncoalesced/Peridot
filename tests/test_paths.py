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


def test_state_lands_in_data_dir_not_cwd(tmp_path):
    """Fresh process (no config stubs): key lock, logs and NO_PROXY with PERIDOT_HOME and an unrelated cwd."""
    import json
    import subprocess
    import sys
    from pathlib import Path

    home, cwd = tmp_path / "home", tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    code_dir = Path(paths.__file__).resolve().parent.parent
    script = (
        "import os, json\n"
        "opened = []\n"
        "real = os.open\n"
        "os.open = lambda p, *a, **k: (opened.append(str(p)), real(p, *a, **k))[1]\n"
        "import config, core_system.security, core_system.enhancedlogger\n"
        "os.open = real\n"
        "print(json.dumps({'opened': opened, 'no_proxy': os.environ['no_proxy'], 'NO_PROXY': os.environ['NO_PROXY']}))\n"
    )
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("API_KEY", "NO_PROXY")}
    env.update(PERIDOT_HOME=str(home), PYTHONPATH=str(code_dir), NO_PROXY="corp.example")
    out = subprocess.run([sys.executable, "-c", script], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert str(home.resolve() / ".env.lock") in got["opened"]
    assert (home / ".env").read_text().count("API_KEY=") == 1
    assert (home / "logs").is_dir()
    assert not any(cwd.iterdir())  # no stray logs/ or lock in the launch folder
    assert got["NO_PROXY"].startswith("corp.example,") and "127.0.0.1" in got["NO_PROXY"]
    assert "127.0.0.1" in got["no_proxy"]
