"""B7 / MEM-F11: ZAT telemetry is opt-in, cannot saturate, ignores stale keys."""
import sys
import types

from core_system.telemetry import keyboard as kb
from core_system.telemetry import processor as proc


class _Orch:
    def evaluate_probability(self, p):
        pass


class _Audio:
    available = True

    def __init__(self, level):
        self.level = level

    def start(self):
        return True

    def get_envelope(self):
        return self.level


def test_probability_bounded_and_not_saturating(monkeypatch):
    monkeypatch.setenv("ZAT_SCS_ENABLED", "1")
    clock = [1000.0]
    monkeypatch.setattr(proc.time, "time", lambda: clock[0])
    eng = proc.PhysicalTelemetryEngine(_Orch())
    eng.audio_tracker = _Audio(1.0)
    eng.key_tracker.available = False
    eng.weight_key = 0.0
    eng.last_event_time = clock[0]
    ps = []
    for _ in range(300):  # 30 simulated seconds at 10 Hz of steady full-scale audio
        clock[0] += 0.1
        ps.append(eng.tick())
    assert all(0.0 <= p <= 1.0 for p in ps)
    assert max(ps) < 0.5  # holds at weight_aud (0.35), does not climb to 1.0


def test_old_keystrokes_ignored(monkeypatch):
    monkeypatch.setattr(kb.time, "time", lambda: 100.0)
    t = kb.KeyboardTracker()
    t.available = True
    t.keystroke_timestamps = [90.0, 90.1, 90.2, 97.0]  # only one within 2 s
    assert t.calculate_acceleration() == 0.0
    t.keystroke_timestamps = [90.0, 99.5, 99.9]
    assert t.calculate_acceleration() > 0.0


def test_flag_off_starts_no_hooks(monkeypatch):
    monkeypatch.delenv("ZAT_SCS_ENABLED", raising=False)
    starts = []

    class _Listener:
        def __init__(self, **kw):
            pass

        def start(self):
            starts.append("pynput")

    class _Stream:
        def __init__(self, **kw):
            pass

        def start(self):
            starts.append("sounddevice")

    pynput = types.ModuleType("pynput")
    pynput.keyboard = types.SimpleNamespace(Listener=_Listener)
    sd = types.ModuleType("sounddevice")
    sd.InputStream = _Stream
    monkeypatch.setitem(sys.modules, "pynput", pynput)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(kb, "detect_session_type", lambda: "native")

    eng = proc.PhysicalTelemetryEngine(_Orch())
    eng._loop = lambda: None
    assert eng.start() is False
    assert starts == []

    monkeypatch.setenv("ZAT_SCS_ENABLED", "1")
    eng.start()
    assert sorted(starts) == ["pynput", "sounddevice"]


def test_restore_disabled_without_target(monkeypatch):
    from core_system.telemetry.client.api import LlamaClient
    monkeypatch.delenv("ZAT_RESTORE_URL", raising=False)
    assert LlamaClient().base_url is None
    assert LlamaClient().restore_slot() is False
    assert LlamaClient("http://127.0.0.1:9/").base_url == "http://127.0.0.1:9"
