# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | SHARED TEST FIXTURES
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""Shared pytest fixtures.

Pins the offline environment that one test module was silently relying on
another to establish.
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config):
    """Keep test scratch on the repo's drive, not the system temp folder.

    Default %TEMP% is on C:, and pytest keeps three runs of tmp_path trees there (30 GB seen).
    basetemp is wiped by pytest at the start of each run, so it cannot pile up.
    PERIDOT_TEST_TMP moves it elsewhere (e.g. another drive).
    """
    # beside the repo, not in it: file tools refuse writes inside the install folder
    base = Path(os.environ.get("PERIDOT_TEST_TMP") or ROOT.parent / f"{ROOT.name}-test-tmp")
    if not config.option.basetemp:
        config.option.basetemp = str(base / "run")
    other = base / "tmp"  # tempfile.* users in the code under test; emptied each run like basetemp
    shutil.rmtree(other, ignore_errors=True)
    other.mkdir(parents=True, exist_ok=True)
    for var in ("TMP", "TEMP", "TMPDIR"):
        os.environ[var] = str(other)
    tempfile.tempdir = str(other)


@pytest.fixture(autouse=True, scope="session")
def _offline_environment():
    """Guarantee the sovereignty-lock env vars for the whole session.

    core_system/model_fetch.assert_main_process_offline() raises unless
    HF_HUB_OFFLINE and TRANSFORMERS_OFFLINE are "1", and server.py calls it at
    import time. Those variables are normally set as a side effect of importing
    the real `config`, so test_agent3_rag_mtbf.py -- which imports `server`
    against a *fabricated* config module -- only passed when some other test
    module happened to import the real config first. Running that file alone
    failed with RuntimeError from model_fetch.py. Setting them here makes every
    test file runnable on its own.
    """
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


_UI = {}


@pytest.fixture(scope="session")
def peridot_ui():
    """One withdrawn PeridotUI for the whole session.

    Tcl on Windows cannot initialise a second interpreter in the same process
    (tcl_findLibrary), so every live UI test shares this window; each test
    module swaps in its own fake core via `app.core`.
    """
    import tkinter as tk

    if "app" not in _UI:
        import ui
        try:
            _UI["app"] = ui.PeridotUI(core=None)
        except tk.TclError as e:
            _UI["app"] = e
        else:
            _UI["app"].root.withdraw()
    if isinstance(_UI["app"], Exception):
        pytest.skip(f"no display: {_UI['app']}")
    return _UI["app"]
