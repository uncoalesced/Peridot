"""A15: launcher never spawns a second engine; paths do not depend on cwd."""

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import launcher  # noqa: E402


def test_second_launch_attaches_without_spawning(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "engine_answering", lambda url, timeout=2: True)

    def no_spawn(*a, **k):
        raise AssertionError("second engine spawned")

    monkeypatch.setattr(launcher.subprocess, "Popen", no_spawn)
    monkeypatch.setattr(launcher.subprocess, "run", no_spawn)
    launcher.main()
    assert "already running" in capsys.readouterr().out


def test_engine_answering_treats_503_as_running_and_refused_as_down(monkeypatch):
    monkeypatch.setattr(launcher.requests, "get", lambda url, timeout: object())  # any response
    assert launcher.engine_answering("http://x/health") is True

    def refused(url, timeout):
        raise launcher.requests.exceptions.ConnectionError()

    monkeypatch.setattr(launcher.requests, "get", refused)
    assert launcher.engine_answering("http://x/health") is False


def test_fresh_launch_uses_root_not_cwd_and_appends_log(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(launcher, "engine_answering", lambda url, timeout=2: False)
    monkeypatch.setattr(launcher, "LOG_PATH", tmp_path)
    monkeypatch.setattr(launcher, "SERVER_PID_FILE", tmp_path / "server.pid")
    monkeypatch.setattr(launcher, "kill_proc_tree", lambda pid: None)
    monkeypatch.setattr(launcher, "kill_pidfile_server", lambda *a: None)
    monkeypatch.setattr(launcher.requests, "get", lambda url, timeout: type("R", (), {"status_code": 200})())
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)

    class Proc:
        pid = 5
        def poll(self):
            return None

    def popen(cmd, cwd, stdout, **kw):
        seen["popen"] = (cmd, cwd, stdout.mode)
        return Proc()

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher.subprocess, "run", lambda cmd, **kw: seen.update(run=(cmd, kw.get("cwd"))))
    monkeypatch.chdir(tmp_path)  # a different cwd must not matter
    launcher.main()
    root = str(launcher.ROOT)
    assert seen["popen"][0][1] == str(launcher.ROOT / "server.py") and seen["popen"][1] == root
    assert seen["popen"][2] == "a"
    assert seen["run"] == ([sys.executable, str(launcher.ROOT / "main.py")], root)


def test_main_py_finally_does_not_force_exit_zero():
    src = (Path(launcher.__file__).parent / "main.py").read_text(encoding="utf-8")
    assert "sys.exit(0)" not in src
