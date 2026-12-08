"""A15b: relay kill safety (audit EXT-F12)."""

import sys
from pathlib import Path
from types import SimpleNamespace

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core_system.invocation import relay as relay_mod  # noqa: E402


class _Proc:
    def __init__(self, log, name, kill_exc=None, children=()):
        self.log, self.name, self.kill_exc, self._children = log, name, kill_exc, list(children)

    def children(self, recursive=True):
        return self._children

    def kill(self):
        self.log.append(self.name)
        if self.kill_exc:
            raise self.kill_exc


def _patch(monkeypatch, parent, alive=()):
    monkeypatch.setattr(relay_mod.psutil, "Process", lambda pid: parent)
    monkeypatch.setattr(relay_mod.psutil, "wait_procs", lambda procs, timeout=None: ([], list(alive)))


def test_child_exiting_mid_kill_does_not_spare_parent(monkeypatch):
    log = []
    kids = [_Proc(log, "c1", psutil.NoSuchProcess(1)), _Proc(log, "c2", psutil.AccessDenied(2)),
            _Proc(log, "c3")]
    _patch(monkeypatch, _Proc(log, "parent", children=kids))
    assert relay_mod.kill_proc_tree(1) is True
    assert log == ["c1", "c2", "c3", "parent"]


def test_survivors_are_reported(monkeypatch):
    log = []
    _patch(monkeypatch, _Proc(log, "parent", children=[_Proc(log, "c")]), alive=["stubborn"])
    assert relay_mod.kill_proc_tree(1) is False


def test_missing_process_counts_as_dead(monkeypatch):
    def boom(pid):
        raise psutil.NoSuchProcess(pid)
    monkeypatch.setattr(relay_mod.psutil, "Process", boom)
    assert relay_mod.kill_proc_tree(1) is True


def _relay(health_seq, kill_result=None):
    health = iter(health_seq)
    killed = []
    r = relay_mod.Relay(health_fn=lambda: next(health), spawn_fn=lambda: None,
                        kill_fn=lambda pid: killed.append(pid) or kill_result,
                        clock=lambda: 0.0, idle_timeout_fn=lambda: 300,
                        request_file="x.req", quit_file="x.quit")
    r.child = SimpleNamespace(pid=10, poll=lambda: None)
    return r, killed


def _idle(**kw):
    return {"ok": True, "pid": 10, "idle_s": 999, "inflight": 0, **kw}


def test_request_arriving_before_kill_cancels_idle_unload():
    r, killed = _relay([_idle(), _idle(inflight=1)])
    r.check_idle()
    assert killed == [] and r.child is not None


def test_still_idle_on_recheck_unloads():
    r, killed = _relay([_idle(), _idle()])
    r.check_idle()
    assert killed == [10] and r.child is None


def test_child_kept_when_tree_survives():
    r, killed = _relay([_idle(), _idle()], kill_result=False)
    r.check_idle()
    assert killed == [10] and r.child is not None
