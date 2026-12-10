"""A22: core_system/computer fails closed unless PERIDOT_COMPUTER_USE is on."""
import pytest

from core_system.computer import ComputerDisabled, backend, from_tool_call, get_backend, handle
from core_system.computer import tools


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv("PERIDOT_COMPUTER_USE", raising=False)


def test_get_backend_refuses():
    with pytest.raises(ComputerDisabled, match="computer use not enabled"):
        get_backend()


def test_from_tool_call_refuses():
    with pytest.raises(ComputerDisabled, match="computer use not enabled"):
        from_tool_call("computer_click", {"x": 1, "y": 1})


def test_handle_refuses_even_with_enabled_policy_and_backend():
    class Live(backend.NullBackend):
        available = True

    out = handle("computer_click", {"x": 1, "y": 1}, policy=tools.ComputerPolicy(enabled=True,
                 require_approval=False), backend=Live())
    assert out == {"ok": False, "result": "", "error": "computer use not enabled"}


def test_catalog_empty():
    assert tools.computer_tool_catalog() == []


@pytest.mark.parametrize("val", ["", "0", "no", "off"])
def test_falsy_values_stay_off(monkeypatch, val):
    monkeypatch.setenv("PERIDOT_COMPUTER_USE", val)
    assert not backend.computer_enabled()


def test_flag_on_unlocks_parsing_only(monkeypatch):
    monkeypatch.setenv("PERIDOT_COMPUTER_USE", "1")
    assert from_tool_call("computer_wait", {"seconds": 1})
    assert not get_backend().available  # still NullBackend


def test_not_wired_into_dispatch():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "core_system" / "extensions" / "tools.py").read_text(encoding="utf-8")
    assert "computer" not in src.lower()
