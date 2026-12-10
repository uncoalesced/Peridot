# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | A5 TOOL-PARAMETER COERCION TESTS
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""json.loads only for params whose schema declares a non-string type."""

import json

import pytest

from core_system import settings
from core_system.extensions import registry, tools


@pytest.fixture
def plugin(tmp_path):
    old = registry.EXTENSIONS_DIR
    root = tmp_path / "extensions"
    d = root / "plugins" / "web_search"
    d.mkdir(parents=True)
    (root / "skills").mkdir()
    (d / "plugin.json").write_text(json.dumps({
        "name": "web_search", "permissions": {"network": True, "files": "none"},
        "tools": [{"name": "web_search", "description": "s", "parameters": {
            "type": "object", "properties": {"query": {"type": "string"}, "n": {"type": "integer"}}}}],
    }), encoding="utf-8")
    (d / "main.py").write_text("def web_search(query, n=5):\n    return query\n", encoding="utf-8")
    registry.set_root(root)
    settings.set_path(tmp_path / "settings.json")
    yield
    settings.set_path(tmp_path / "unused.json")
    registry.set_root(old)


def _call(name, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return tools.parse_tool_calls(f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>")[0][1]


def test_write_file_json_looking_content_stays_string():
    args = _call("write_file", path="a.json", content='{"a":1}')
    assert args == {"path": "a.json", "content": '{"a":1}'}


def test_web_search_numeric_query_stays_string_but_integer_param_coerced(plugin):
    args = _call("web_search", query="1984", n="3")
    assert args == {"query": "1984", "n": 3} and isinstance(args["query"], str)
