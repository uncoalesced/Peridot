"""v1.6.1 A20: constitution load errors and <think> literals in answers."""

import pytest

from core_system.prompting import constitution as c


@pytest.fixture
def cpath(tmp_path, monkeypatch):
    path = tmp_path / "constitution.json"
    monkeypatch.setattr(c, "CONSTITUTION_PATH", path)
    monkeypatch.setattr(c, "_CONSTITUTION_CACHE", None)
    return path


@pytest.mark.parametrize("body", ["{not json", "[1, 2]"])
def test_invalid_constitution_raises_clear_error(cpath, body):
    cpath.write_text(body, encoding="utf-8")
    with pytest.raises(RuntimeError, match="constitution.json is invalid"):
        c.load_constitution()


def test_missing_constitution_uses_defaults(cpath):
    assert c.load_constitution() == {}


def test_think_literal_inside_answer_is_kept():
    answer = "Wrap reasoning in a <think> tag like this."
    assert c.strip_reasoning(answer) == answer
    assert c.split_reasoning(answer) == ("", answer)
    assert c.strip_reasoning("<think>\nstill reasoning") == ""
