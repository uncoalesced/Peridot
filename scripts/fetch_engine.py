# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
Install an inference engine binary from a PINNED release archive, on demand.

Nothing here runs unless install_engine() is called (the Settings "Install engine" button, or
`python scripts/fetch_engine.py <name>`): no silent download. Every archive is checked against
a sha256 pinned below before it is unpacked; an unknown engine or a mismatching file is refused.
Unpacking rejects absolute and '..' members. Archives already in tools/downloads/ are reused
after their hash is verified.

    python scripts/fetch_engine.py strata-poly | llama-server
"""

from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script: find core_system
from core_system.paths import DATA_DIR  # noqa: E402
ROOT = DATA_DIR
TOOLS = ROOT / "tools"
DOWNLOADS = TOOLS / "downloads"
MAX_UNPACKED = 6 * 1024 ** 3  # zip-bomb ceiling over all members

_LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b13071/"
_STRATA_SRC = "461eeedf3863208539302fe731624cfc2dbfd16e"  # v0.2.20-poly.12 tag commit  # pragma: allowlist secret
# name -> {dir, files: [(url, sha256[, keep])]}; release archives are flat and unpack into tools/<dir>/.
# With `keep`, the archive is a GitHub source zip: its wrapper folder is dropped and only `keep` is unpacked.
PINS = {
    "strata-poly": {
        "dir": "strata-poly",
        "files": [("https://github.com/simplexai-labs/PolyStrata/releases/download/v0.2.20-poly.12/"
                   "strata-poly-windows-x64-7c16e2d38bef8f3b.zip",
                   "6d48242b2ca251f280530652bbd434c41aba64530e72db07faa653bbf57d762c"),  # pragma: allowlist secret (sha256 pin)
                  # the OpenAI front end (terminal/serve/server.py) that drives `strata-poly --serve`
                  (f"https://github.com/simplexai-labs/PolyStrata/archive/{_STRATA_SRC}.zip",
                   "832538d8f8a5716c7d7e37bcc245e351c135cce98b5b186f78bede6712a12d52",  # pragma: allowlist secret (sha256 pin)
                   "terminal/")],
    },
    "llama-server": {
        "dir": "llama-server",
        "files": [(_LLAMA + "llama-b13071-bin-win-cuda-13.5-x64.zip",
                   "c2e262e3491943dcb1007cfbd1b57904e18cfd786c52b4fd9e670a6e2c681d28"),  # pragma: allowlist secret (sha256 pin)
                  (_LLAMA + "cudart-llama-bin-win-cuda-13.5-x64.zip",
                   "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba")],  # pragma: allowlist secret (sha256 pin)
    },
}


class EngineInstallError(RuntimeError):
    """Install refused or failed; the message is safe to show the user."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path, sha256: str) -> None:
    got = _sha256(path)
    if got != sha256.lower():
        raise EngineInstallError(f"{path.name}: sha256 mismatch (expected {sha256[:12]}..., got {got[:12]}...); refusing to use it.")


def _unsafe(name: str) -> bool:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return (not name or PureWindowsPath(name).is_absolute() or PurePosixPath(name).is_absolute()
            or ".." in parts or (bool(parts) and ":" in parts[0]))


def safe_extract(archive: Path, dest: Path, keep: str | None = None) -> list[str]:
    """Unzip into dest after checking every member; nothing is written if any member is unsafe.

    keep: a source zip's wrapper folder is dropped and only members under `keep` (e.g. "terminal/") are written.
    """
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        for i in infos:
            if _unsafe(i.filename):
                raise EngineInstallError(f"{archive.name}: unsafe member path {i.filename!r}; refusing to unpack.")
        if keep:
            picked = []
            for i in infos:
                rel = i.filename.replace("\\", "/").split("/", 1)[1] if "/" in i.filename.replace("\\", "/") else ""
                if rel.startswith(keep) and not i.is_dir():
                    picked.append((i, rel))
            if not picked:
                raise EngineInstallError(f"{archive.name}: no {keep!r} folder inside; refusing to use it.")
        else:
            picked = [(i, i.filename) for i in infos]
        total = sum(i.file_size for i, _ in picked)
        if total > MAX_UNPACKED:
            raise EngineInstallError(f"{archive.name}: unpacks to {total >> 20} MiB, over the safety limit.")
        dest.mkdir(parents=True, exist_ok=True)
        root = dest.resolve()
        for _, rel in picked:
            target = (dest / rel).resolve()
            if root != target and root not in target.parents:  # belt and braces after the checks above
                raise EngineInstallError(f"{archive.name}: member {rel!r} escapes the target folder.")
        if not keep:
            z.extractall(dest)
        else:
            for i, rel in picked:
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(target, "wb") as out:
                    for chunk in iter(lambda: src.read(1 << 20), b""):
                        out.write(chunk)
        return [rel for i, rel in picked if not i.is_dir()]


def install_engine(name: str, progress=None, cancel=None) -> Path:
    """Download (if needed), verify and unpack the pinned archive(s) for `name`; returns tools/<dir>.

    progress(text) gets human-readable status lines. Raises EngineInstallError on any refusal.
    """
    pin = PINS.get(name)
    if pin is None:
        raise EngineInstallError(f"Unknown engine {name!r}; installable: {', '.join(PINS)}.")
    say = progress or (lambda _t: None)
    from core_system import modelfit  # lazy: keeps `import scripts.fetch_engine` light

    dest = TOOLS / pin["dir"]
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    for url, sha, *keep in pin["files"]:
        zname = url.rsplit("/", 1)[1]
        zpath = DOWNLOADS / (f"PolyStrata-{zname}" if keep else zname)  # a bare <commit>.zip says nothing
        if zpath.exists():
            say(f"{name}: verifying {zpath.name}")
            verify(zpath, sha)
        else:
            say(f"{name}: downloading {zpath.name}")

            def _p(done, total, _n=zpath.name):
                say(f"{name}: downloading {_n} {done / 1048576:.0f}/{total / 1048576:.0f} MB" if total else
                    f"{name}: downloading {_n} {done / 1048576:.0f} MB")

            try:
                modelfit.download(url, zpath, progress=_p, cancel=cancel, sha256=sha)
            except Exception as e:  # network, size or hash failure: no half-trusted file is left behind
                raise EngineInstallError(f"{name}: download failed: {e}") from e
        say(f"{name}: unpacking {zpath.name}")
        safe_extract(zpath, dest, keep[0] if keep else None)
    say(f"{name}: installed in {dest}")
    return dest


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PINS:
        sys.exit(f"usage: fetch_engine.py {{{'|'.join(PINS)}}}")
    try:
        install_engine(sys.argv[1], progress=print)
    except EngineInstallError as e:
        sys.exit(str(e))
