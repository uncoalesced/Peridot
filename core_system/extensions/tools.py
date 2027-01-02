# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.0 | MODEL TOOL CATALOG & DISPATCH
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
What the model may call, how calls are written (Qwen3.x <tool_call> XML; the
older JSON form is still parsed), and
where they go: use_skill returns a skill body, plugin tools run in the
sandbox, file tools go to FILE_TOOL_HANDLERS. Unapproved plugins never reach
the catalog and are refused at dispatch.
"""

import json
from pathlib import Path
import re
import time

from core_system import settings
from core_system.extensions import registry, sandbox, wire_runner
from core_system.paths import CODE_DIR, DATA_DIR
from core_system.prompting.constitution import FUNCTION_RE, TOOL_CALL_RE, strip_tool_markup

try:
    from core_system.audit import ghost
except Exception:  # pragma: no cover - audit is optional at import time
    ghost = None

WEB_PLUGIN = "web_search"

FILE_TOOLS = [
    {"name": "read_file", "description": "Read a text file inside an allowed folder.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                    "required": ["path"]}},
    {"name": "list_dir", "description": "List the entries of a directory inside an allowed folder.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                    "required": ["path"]}},
    {"name": "write_file", "description": "Write a text file inside a writable allowed folder. Overwriting an existing file needs overwrite=true and keeps a .bak copy.",
     "parameters": {"type": "object",
                    "properties": {"path": {"type": "string"}, "content": {"type": "string"},
                                   "overwrite": {"type": "boolean"}},
                    "required": ["path", "content"]}},
]

# name -> handler(arguments: dict) -> {"ok", "result", "error"}; populated by the file-tools leaf.
FILE_TOOL_HANDLERS: dict = {}

_PARAM_RE = re.compile(r"<parameter=([^>\n]+)>(.*?)(?:</parameter>|(?=<parameter=)|\Z)", re.DOTALL)


def _out(ok, result="", error=""):
    return {"ok": ok, "result": result, "error": error}


_BUNDLED_WEB_DIR = Path(__file__).resolve().parent / "bundled" / WEB_PLUGIN


def _bundled_web_plugin():
    """Built-in web_search plugin (always approved; controlled only by Settings web.enabled)."""
    manifest_path = _BUNDLED_WEB_DIR / "plugin.json"
    if not manifest_path.is_file():
        return None
    try:
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        return registry.Plugin(
            name=WEB_PLUGIN,
            description=str(m.get("description", "")),
            version=str(m.get("version", "1.0.0")),
            entry=str(m.get("entry", "main.py")),
            permissions=dict(m.get("permissions", {"network": True, "files": "none"})),
            tools=list(m.get("tools", [])),
            path=_BUNDLED_WEB_DIR,
            hash="",
            approved=True,
        )
    except Exception:
        return None


def tool_catalog(include_files: bool = False, offline: bool = False) -> list:
    """Tools the model is offered. web_search's tools are left out while web
    access is off in Settings: offering them only produced calls that dispatch
    then refused. offline=True drops every plugin that has network access, so a
    job that reads private files can never also send them out (/invoke)."""
    reg = registry.scan()
    catalog = []
    if reg.skills:
        catalog.append({
            "name": "use_skill",
            "description": "Load the instructions of a named skill. Skills: " + "; ".join(
                f"{s.name}: {s.description}" for s in reg.skills.values()),
            "parameters": {"type": "object",
                           "properties": {"name": {"type": "string", "enum": sorted(reg.skills)}},
                           "required": ["name"]},
        })
    web_on = bool(settings.get("web.enabled"))
    added_web = False
    for plugin in reg.plugins.values():
        if offline and plugin.permissions["network"]:
            continue
        if plugin.name == WEB_PLUGIN:
            if not web_on:
                continue
            if registry.EXTENSIONS_DIR == registry._DEFAULT_EXTENSIONS_DIR:
                # Built-in bundled web_search supersedes any unapproved/stale copy in extensions/plugins/.
                bundled = _bundled_web_plugin()
                if bundled is not None:
                    catalog.extend(dict(t) for t in bundled.tools)
                    added_web = True
                continue
        if plugin.approved and (web_on or plugin.name != WEB_PLUGIN):
            catalog.extend(dict(t) for t in plugin.tools)
            if plugin.name == WEB_PLUGIN:
                added_web = True
    if web_on and not offline and not added_web and registry.EXTENSIONS_DIR == registry._DEFAULT_EXTENSIONS_DIR:
        bundled = _bundled_web_plugin()
        if bundled is not None:
            catalog.extend(dict(t) for t in bundled.tools)
    if include_files:
        catalog.extend(dict(t) for t in FILE_TOOLS)
    return catalog


def _folder_policy():
    read, write = [], []
    for entry in settings.get("allow.folders"):
        if isinstance(entry, str):
            read.append(entry)
        elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
            read.append(entry["path"])
            if entry.get("write") is True:
                write.append(entry["path"])
    return read, write


def _dispatch(name, arguments, allow_files, offline=False):
    if not isinstance(arguments, dict):
        return _out(False, error="Tool arguments must be an object.")

    if name == "use_skill":
        skill = registry.get_skill(str(arguments.get("name", "")))
        if skill is None:
            return _out(False, error=f"Unknown skill: {arguments.get('name')!r}")
        return _out(True, skill.body)

    if name in registry.RESERVED_TOOLS:  # file tools
        if not allow_files:
            return _out(False, error="File access is not enabled for this request.")
        handler = FILE_TOOL_HANDLERS.get(name)
        if handler is None:
            return _out(False, error=f"File tool {name!r} is not available.")
        return handler(arguments)

    found = registry.find_tool(name)
    if (found is None or (found[0].name == WEB_PLUGIN and registry.EXTENSIONS_DIR == registry._DEFAULT_EXTENSIONS_DIR)) \
            and registry.EXTENSIONS_DIR == registry._DEFAULT_EXTENSIONS_DIR:
        bundled = _bundled_web_plugin()
        if bundled is not None:
            btool = next((t for t in bundled.tools if t["name"] == name), None)
            if btool is not None:
                found = (bundled, btool)
    if found is None:
        return _out(False, error=f"Unknown tool: {name!r}")
    plugin, _tool = found
    if not plugin.approved:
        return _out(False, error="Plugin not approved")
    # Enforced here, not only via the caller's `allowed` list (tool_catalog(offline=True)).
    if offline and plugin.permissions["network"]:
        return _out(False, error="Network tools are disabled for this request (offline).")

    # web_search's network is additionally gated by the Settings toggle.
    if plugin.name == WEB_PLUGIN:
        if not settings.get("web.enabled"):
            return _out(False, error="Web access is disabled in Settings.")
        # searxng_url is a hidden arg (bundled/web_search/main.py): SearXNG
        # requests skip the private-address guard, so only Settings may set it.
        arguments = {k: v for k, v in arguments.items() if k != "searxng_url"}
        searxng = settings.get("web.searxng_url").strip()
        if name == "web_search" and searxng:
            arguments["searxng_url"] = searxng
        if wire_runner.is_wire_available() and plugin.path.resolve() in {
            (Path(wire_runner.BASE_DIR) / "extensions" / "plugins" / WEB_PLUGIN).resolve(),
            _BUNDLED_WEB_DIR.resolve(),
        }:
            r = wire_runner.dispatch_wire_tool(name, arguments)
            return _out(r["ok"], r["result"], r["error"])
    network = plugin.permissions["network"]
    read, write = _folder_policy() if plugin.permissions["files"] == "allowlist" else ([], [])
    policy = {"network": network, "read_paths": read, "write_paths": write,
              "deny_paths": [str(CODE_DIR), str(DATA_DIR)], "mem_mb": 512}
    r = sandbox.run_tool(plugin.path, plugin.entry, name, arguments, policy)
    return _out(r["ok"], r["result"], r["error"])


_AUDIT_SHOWN = {"path", "url", "query", "name"}  # short identifiers; everything else is length-only


def audit_args(arguments) -> dict:
    """Loggable view of tool arguments: path/url/query truncated, other strings
    (file content!) reduced to their byte length. Never includes content."""
    if not isinstance(arguments, dict):
        return {}
    return {str(k)[:40]: (v[:120] if k in _AUDIT_SHOWN else f"<{len(v.encode('utf-8', 'replace'))} bytes>")
            if isinstance(v, str) else (v if isinstance(v, (bool, int, float)) else type(v).__name__)
            for k, v in arguments.items()}


def dispatch(name, arguments: dict, *, allow_files: bool = False, offline: bool = False) -> dict:
    started = time.monotonic()
    try:
        out = _dispatch(name, arguments, allow_files, offline)
    except Exception as e:
        out = _out(False, error=f"Tool {name!r} failed: {e}")
    if ghost is not None:
        try:
            ghost.info(f"[TOOLS] dispatch {name} args={audit_args(arguments)} "
                       f"status={'ok' if out['ok'] else 'error'} {time.monotonic() - started:.2f}s")
        except Exception:
            pass
    return out


def render_tools_block(catalog: list) -> str:
    """Tool declaration in the model's own (Qwen3.x GGUF template) format; empty catalog -> ""."""
    if not catalog:
        return ""
    lines = [
        "# Tools",
        "",
        "You have access to the following functions:",
        "",
        "<tools>",
        *(json.dumps(t, ensure_ascii=False) for t in catalog),
        "</tools>",
        "",
        "If you choose to call a function ONLY reply in the following format with NO suffix:",
        "",
        "<tool_call>",
        "<function=example_function_name>",
        "<parameter=example_parameter_1>",
        "value_1",
        "</parameter>",
        "</function>",
        "</tool_call>",
        "",
        "After a tool call, stop and wait for <tool_response>. Never claim to have looked "
        "something up unless a tool_response gave you the result. Call a tool only when it "
        "actually helps; otherwise answer normally.",
    ]
    return "\n".join(lines) + "\n"


_JSON_TYPES = {"integer", "number", "boolean", "array", "object"}


def _param_types(tool_name: str):
    """{param: declared JSON type} from the tool's schema; None if the tool is unknown."""
    tool = next((t for t in FILE_TOOLS if t["name"] == tool_name), None)
    if tool is None:
        found = registry.find_tool(tool_name)
        tool = found[1] if found else None
    if tool is None:
        return None
    props = (tool.get("parameters") or {}).get("properties") or {}
    return {k: (v or {}).get("type") for k, v in props.items()}


def _param_value(raw: str, declared=None, known=True):
    """json.loads only for params whose schema type is non-string, so write_file
    content '{"a":1}' and web_search query "1984" stay strings. A tool with no
    schema (unknown; dispatch refuses it anyway) keeps the legacy coercion."""
    value = raw.strip("\r\n")
    if known and declared not in _JSON_TYPES:
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def _parse_json_call(raw: str):
    try:
        obj = json.loads(raw.strip())
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str):
        return None
    args = obj.get("arguments", {})
    if args is None:
        args = {}
    return (obj["name"], args) if isinstance(args, dict) else None


def _parse_xml_call(name: str, body: str):
    name = name.strip()
    if not name:
        return None
    types = _param_types(name)
    return name, {k.strip(): _param_value(v, (types or {}).get(k.strip()), types is not None)
                  for k, v in _PARAM_RE.findall(body)}


def parse_tool_calls(text: str) -> list:
    """[(name, arguments)] from tool calls; malformed blocks are skipped.

    Accepts the Qwen3.x XML form (<function=NAME><parameter=K>V</parameter>...)
    and the older JSON form inside <tool_call>, a final unclosed block (when
    </tool_call> is a stop token) and a bare <function=...> without the outer tag.
    """
    calls = []
    text = text or ""
    for raw in TOOL_CALL_RE.findall(text):
        fn = FUNCTION_RE.search(raw)
        call = _parse_xml_call(*fn.groups()) if fn else _parse_json_call(raw)
        if call:
            calls.append(call)
    for name, body in FUNCTION_RE.findall(TOOL_CALL_RE.sub("", text)):
        call = _parse_xml_call(name, body)
        if call:
            calls.append(call)
    return calls


def strip_tool_calls(text: str) -> str:
    return strip_tool_markup(text)
