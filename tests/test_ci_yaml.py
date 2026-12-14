"""Workflow hygiene (v1.6.1 A23): permissions set, PyPI job gated to stable tags, actions pinned."""
import re
from pathlib import Path

import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parent.parent / ".github" / "workflows").glob("*.yml"))


def _load(p):
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def test_workflows_found():
    assert WORKFLOWS


def test_every_workflow_sets_permissions():
    for p in WORKFLOWS:
        assert "permissions" in _load(p), f"{p.name}: no top-level permissions"
        assert _load(p)["permissions"] == {"contents": "read"}, p.name


def test_pypi_job_only_runs_for_stable_tags():
    for p in WORKFLOWS:
        for name, job in _load(p).get("jobs", {}).items():
            if "pypi" in name.lower():
                cond = str(job.get("if"))  # tag flow skips pre-releases; manual flow runs from main only
                assert "contains(github.ref_name, '-')" in cond or "github.ref == 'refs/heads/main'" in cond, f"{p.name}:{name} needs a release guard"
                assert job.get("environment") == "pypi" and job["permissions"] == {"id-token": "write"}


def test_actions_pinned_to_full_sha():
    for p in WORKFLOWS:
        for name, job in _load(p).get("jobs", {}).items():
            if job.get("if") is False:
                continue
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses:
                    assert re.fullmatch(r".+@[0-9a-f]{40}", uses), f"{p.name}:{name} {uses}"


def test_release_requires_tests_and_version_check():
    rel = _load(next(p for p in WORKFLOWS if p.name == "release.yml"))["jobs"]
    assert rel["release"]["needs"] == "test"
    assert "pyproject" in str(rel["test"]["steps"])
