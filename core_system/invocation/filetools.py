# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.0 | INVOCATION FILE TOOLS
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
read_file / list_dir / write_file for the model, confined to the Settings
"allow.folders" allowlist ({path, write} dicts; plain strings are read-only).

Every path is resolved (symlinks followed, ".." collapsed) before the
containment check, so a link or traversal that lands outside a root is
refused. Errors never carry file contents. Importing this module registers
the handlers in tools.FILE_TOOL_HANDLERS.
"""

import os
import shutil
from pathlib import Path

from core_system.extensions import tools
from core_system.security import is_file_safe, log_event

MAX_READ = 200 * 1024
MAX_ENTRIES = 500
MAX_WRITE = 1024 * 1024  # bytes (utf-8)
# Launchable / auto-run file types and startup, VCS and editor-config folders are never written.
WRITE_BLOCK_SUFFIXES = {".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".lnk",
                        ".url", ".scr", ".com", ".exe", ".dll", ".py", ".pyw", ".pth", ".jar", ".sh", ".msi", ".reg",
                        # Explorer runs or follows these on view/open (.scf leaks NTLM hashes).
                        ".scf", ".settingcontent-ms", ".library-ms", ".searchconnector-ms", ".cpl", ".pif",
                        ".inf", ".msc", ".application", ".appref-ms", ".gadget", ".wsh", ".mjs", ".cjs",
                        ".vb", ".ps1xml", ".psd1"}
WRITE_BLOCK_PARTS = {".git", ".vscode", "startup", "start menu"}
DENIED = "Path is outside the folders allowlisted for Sovereign Invocation."
# Peridot's own install (settings, code, ledger) is never reachable, even when an
# allowlisted root contains it: a write there could widen the allowlist itself.
from core_system.paths import CODE_DIR, DATA_DIR  # noqa: E402
PERIDOT_DIR = CODE_DIR


def _out(ok, result="", error=""):
    return {"ok": ok, "result": result, "error": error}


def allowed_roots():
    """[(resolved root Path, writable)] from the allow.folders setting."""
    read, write = tools._folder_policy()
    roots = []
    for path in read:
        if not path.strip():
            continue
        try:
            roots.append((Path(path).expanduser().resolve(), path in write))
        except (OSError, RuntimeError):
            continue
    return roots


def _inside(path, root):
    a, b = os.path.normcase(str(path)), os.path.normcase(str(root))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:  # different drives
        return False


def _write_blocked(p):
    return p.suffix.lower() in WRITE_BLOCK_SUFFIXES or any(x.lower() in WRITE_BLOCK_PARTS for x in p.parts)


def _win_alias(raw_path):
    """True if a component is one Windows silently rewrites ("x.py.", ".env ") or an
    NTFS stream ("x::$DATA"): name checks would see one file, the OS opens another."""
    for part in raw_path.parts[1 if raw_path.anchor else 0:]:
        if part in (".", ".."):
            continue
        if part != part.rstrip(" .") or ":" in part:
            return True
    return False


def resolve(raw, write=False, tool="invoke"):
    """Resolved Path when raw sits inside an allowlisted (writable, if write) root, else None.

    An absolute path is governed by the longest root containing it, and that root
    must be writable for a write. Relative paths are tried against each root
    (writable roots only, for a write). Denials go to the security log.
    """
    if isinstance(raw, str) and raw.strip() and "\x00" not in raw:
        raw_path = Path(raw).expanduser()
        roots = [] if _win_alias(raw_path) else allowed_roots()
        if write and not raw_path.is_absolute():
            roots = [r for r in roots if r[1]]
        best = None  # (root, writable, resolved path)
        for root, writable in roots:
            try:
                p = (raw_path if raw_path.is_absolute() else root / raw_path).resolve()
            except (OSError, RuntimeError):
                continue
            if _inside(p, root) and (best is None or len(str(root)) > len(str(best[0]))):
                best = (root, writable, p)
        if best is not None:
            _root, writable, p = best
            if ((writable or not write) and not _inside(p, PERIDOT_DIR) and not _inside(p, DATA_DIR) and is_file_safe(str(p))[0]
                    and not (write and _write_blocked(p))):
                return p
    log_event("INVOKE_DENIED", f"{tool} {'write' if write else 'read'} {str(raw)[:200]!r}", "WARNING")
    return None


def read_file(arguments):
    p = resolve(arguments.get("path"), tool="read_file")
    if p is None:
        return _out(False, error=DENIED)
    if not p.is_file():
        return _out(False, error="Not a file.")
    try:
        if p.suffix.lower() == ".pdf":
            from core_system import pdftext
            try:
                import pypdf  # noqa: F401
            except ImportError:
                return _out(False, error="PDF support (pypdf) is not installed.")
            pages, n = [], 0
            for page_text in pdftext.page_texts(p):
                pages.append(page_text)
                n += len(page_text) + 1
                if n > MAX_READ:  # stop early: a huge PDF is never fully extracted
                    break
            text = "\n".join(pages)
            raw_len = len(text)
            text = text[:MAX_READ]
        else:
            with open(p, "rb") as f:
                raw = f.read(MAX_READ + 1)
            if b"\x00" in raw[:8192]:
                return _out(False, error="Binary file; only text and PDF files can be read.")
            raw_len = len(raw)
            text = raw[:MAX_READ].decode("utf-8", errors="replace")
    except Exception as e:
        return _out(False, error=f"Could not read file ({type(e).__name__}).")
    if raw_len > MAX_READ:
        text += "\n[truncated at 200KB]"
    return _out(True, text)


def list_dir(arguments):
    p = resolve(arguments.get("path"), tool="list_dir")
    if p is None:
        return _out(False, error=DENIED)
    if not p.is_dir():
        return _out(False, error="Not a directory.")
    try:
        with os.scandir(p) as it:
            entries = sorted((e for e in it if is_file_safe(os.path.join(p, e.name))[0]),
                             key=lambda e: e.name.lower())
        lines = []
        for e in entries[:MAX_ENTRIES]:
            try:
                lines.append(f"{e.name}/ [dir]" if e.is_dir() else f"{e.name} ({e.stat().st_size} bytes)")
            except OSError:
                lines.append(f"{e.name} (unreadable)")
    except Exception as e:
        return _out(False, error=f"Could not list directory ({type(e).__name__}).")
    if len(entries) > MAX_ENTRIES:
        lines.append(f"... {len(entries) - MAX_ENTRIES} more entries")
    return _out(True, "\n".join(lines) or "(empty)")


def write_file(arguments):
    content = arguments.get("content")
    if not isinstance(content, str):
        return _out(False, error="'content' must be a string.")
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        return _out(False, error="Content is not valid text.")
    if len(data) > MAX_WRITE:
        return _out(False, error="Content too large (max 1MB).")
    p = resolve(arguments.get("path"), write=True, tool="write_file")
    if p is None:
        return _out(False, error="Path is outside the writable folders allowlisted for Sovereign Invocation, "
                                 "or is a file type or folder that may not be written.")
    if p.is_dir():
        return _out(False, error="Path is a directory.")
    overwrite = arguments.get("overwrite") is True or str(arguments.get("overwrite")).lower() == "true"
    exists = p.exists()
    if exists and not overwrite:
        return _out(False, error="File exists; pass overwrite=true to replace it (a .bak copy is kept).")
    tmp = p.with_name(p.name + ".peridot-tmp")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if exists:
            shutil.copy2(p, p.with_name(p.name + ".bak"))
        # temp + replace: a crash or shutdown mid-write never truncates the user's file
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)
    except Exception as e:
        return _out(False, error=f"Could not write file ({type(e).__name__}).")
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return _out(True, f"Wrote {len(data)} bytes to {p.name}.")


tools.FILE_TOOL_HANDLERS.update(read_file=read_file, list_dir=list_dir, write_file=write_file)
