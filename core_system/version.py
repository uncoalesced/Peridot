"""Single version source: pyproject.toml `version` (installed: package metadata)."""
from importlib.metadata import PackageNotFoundError, version as _dist_version
from pathlib import Path


def get_version() -> str:
    try:
        return _dist_version("peridot-local")
    except PackageNotFoundError:  # running from a source checkout, not installed
        import tomllib
        with open(Path(__file__).resolve().parent.parent / "pyproject.toml", "rb") as f:
            return tomllib.load(f)["project"]["version"]


__version__ = get_version()
