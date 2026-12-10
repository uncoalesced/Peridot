"""One version source: pyproject.toml. Docs, MCP server and core_system.version must agree."""
import importlib.util
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def _head(name, n):
    return "\n".join((ROOT / name).read_text(encoding="utf-8").splitlines()[:n])


def test_readme_header_has_version():
    assert VERSION in _head("README.md", 25)


def test_security_policy_has_version():
    assert VERSION in (ROOT / "SECURITY.md").read_text(encoding="utf-8")


def test_changelog_top_heading_has_version():
    top = next(l for l in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines() if l.startswith("## ["))
    assert f"[{VERSION}]" in top


def test_mcp_server_version():
    spec = importlib.util.spec_from_file_location("mcp_ver", ROOT / "mcp" / "peridot_mcp.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.SERVER_VERSION == VERSION


def test_core_system_version_falls_back_to_pyproject(monkeypatch):
    from importlib import metadata
    from core_system import version as v

    def missing(_name):
        raise metadata.PackageNotFoundError
    monkeypatch.setattr(v, "_dist_version", missing)
    assert v.get_version() == VERSION
