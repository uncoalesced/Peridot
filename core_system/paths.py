"""Where Peridot keeps mutable state (models, storage, logs, tools, .env, user extensions).

Source checkout: beside the code, as always. `pip install`: the code lives in
site-packages, which must never receive data, so state goes to a per-user dir.
PERIDOT_HOME overrides both. Stdlib only: config and every provider import this.
"""
import os
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent


def _default_home() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Peridot"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Peridot"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "peridot"


def resolve_data_dir() -> Path:
    override = os.environ.get("PERIDOT_HOME")
    if override:
        return Path(override).expanduser().resolve()
    # pyproject.toml sits beside the code in a checkout and is never in a wheel.
    return CODE_DIR if (CODE_DIR / "pyproject.toml").is_file() else _default_home()


DATA_DIR = resolve_data_dir()
