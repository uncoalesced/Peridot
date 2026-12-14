# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | AGENT-WIRE ENGINE RUNNER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

"""
Dispatches web and intelligence tool calls to the pulled agent-wire CLI.

Agent-wire runs as a standalone isolated tool in <BASE_DIR>/tools/agent-wire
only (never a `wire` found on PATH: it would run with no approval check).
Zero vendored code inside Peridot, zero dependencies in Peridot's venv.

It runs outside the plugin sandbox, so this module carries the sandbox's
guarantees itself: a trimmed environment (no API_KEY), model text always after
`--` so it can never become a CLI option, and the private-address check on
every URL handed to `read`.
"""

import importlib.util
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

import psutil

from core_system.extensions.sandbox import _ENV_KEEP

from core_system.paths import DATA_DIR  # noqa: E402
BASE_DIR = DATA_DIR  # tools/, storage/ and extensions/ live in the data dir
_WEB_PLUGIN_MAIN = Path(__file__).resolve().parent / "bundled" / "web_search" / "main.py"
# What wire needs beyond the sandbox's base set: home/appdata for its config,
# proxy and CA settings for corporate networks. WIRE_* is wire's own config.
_ENV_EXTRA = {"USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"}
_check_url_fn = None

try:
    from core_system.audit import ghost
except Exception:  # pragma: no cover
    ghost = None

WIRE_DIR = Path(BASE_DIR) / "tools" / "agent-wire"
_WIRE_BIN_CACHE: Optional[Path] = None


def _audit(level: str, message: str) -> None:
    if ghost is None:
        return
    try:
        getattr(ghost, level)(message)
    except Exception:
        pass


def get_wire_path(force_refresh: bool = False) -> Optional[Path]:
    """The wire CLI in tools/agent-wire/venv, or None. PATH is deliberately not
    searched: any `wire` there (or in the working folder) would run unvetted."""
    global _WIRE_BIN_CACHE
    if _WIRE_BIN_CACHE is not None and not force_refresh and _WIRE_BIN_CACHE.is_file():
        return _WIRE_BIN_CACHE

    _WIRE_BIN_CACHE = None
    scripts_dir = "Scripts" if os.name == "nt" else "bin"
    bin_name = "wire.exe" if os.name == "nt" else "wire"
    local_wire = WIRE_DIR / "venv" / scripts_dir / bin_name
    if local_wire.is_file():
        _WIRE_BIN_CACHE = local_wire
        return local_wire
    return None


def wire_env(searxng_url: str = "") -> dict:
    """The child's environment: the sandbox base set plus what wire needs.
    Never the parent's API_KEY / PERIDOT_AUTH_TOKEN (they unlock /invoke)."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() in _ENV_KEEP or k.upper() in _ENV_EXTRA or k.upper().startswith("WIRE_")}
    wire_home = Path(BASE_DIR) / "storage" / ".wire"
    wire_home.mkdir(parents=True, exist_ok=True)
    env["WIRE_HOME"] = str(wire_home)
    env.pop("WIRE_SEARXNG_URL", None)
    if searxng_url:
        env["WIRE_SEARXNG_URL"] = searxng_url  # wire has no --searxng flag
    return env


def _check_url(url: str):
    """Error string if url is not a public http(s) URL, else None. Reuses the
    web_search plugin's guard (stdlib-only file, loaded by path)."""
    global _check_url_fn
    if _check_url_fn is None:
        spec = importlib.util.spec_from_file_location("_peridot_web_guard", _WEB_PLUGIN_MAIN)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _check_url_fn = mod._check_url
    return _check_url_fn(url)


def is_wire_available() -> bool:
    return get_wire_path() is not None


MAX_OUTPUT = 1024 * 1024  # per stream
MAX_CITE_URLS = 20
MAX_HOPS = 5
_URL_RE = re.compile(r"""https?://[^\s<>"'\])]*""", re.I)  # backslash stays in: _check_url rejects it


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill proc and every descendant (a bare proc.kill() orphans grandchildren)."""
    try:
        parent = psutil.Process(proc.pid)
        victims = parent.children(recursive=True) + [parent]
    except psutil.Error:
        victims = []
    for p in victims:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(victims, timeout=3)
    try:
        proc.kill()
    except OSError:
        pass


def run_wire(args: list[str], timeout: float = 35.0, input_text: Optional[str] = None,
             searxng_url: str = "") -> dict:
    """Executes a wire CLI command. Returns {'ok': bool, 'result': str, 'error': str}.
    On timeout (or >1 MB output) the whole child process tree is killed."""
    wire_exe = get_wire_path()
    if wire_exe is None:
        return {"ok": False, "result": "", "error": "agent-wire binary not found in tools/agent-wire"}

    env = wire_env(searxng_url)
    cmd = [str(wire_exe)] + args
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, shell=False, **kwargs)
    except Exception as exc:
        _audit("warning", f"[WIRE] Execution failed: {exc}")
        return {"ok": False, "result": "", "error": str(exc)}

    bufs = {"out": bytearray(), "err": bytearray()}
    overflow = threading.Event()

    def drain(stream, key):
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    return
                bufs[key] += chunk
                if len(bufs[key]) > MAX_OUTPUT:
                    del bufs[key][MAX_OUTPUT:]
                    overflow.set()
                    _kill_tree(proc)
                    return
        except (OSError, ValueError):
            pass

    def feed():
        try:
            proc.stdin.write(input_text.encode("utf-8"))
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    threads = [threading.Thread(target=drain, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err"), daemon=True)]
    if input_text is not None:
        threads.append(threading.Thread(target=feed, daemon=True))
    for t in threads:
        t.start()

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        _audit("warning", f"[WIRE] Command timed out after {timeout}s: {' '.join(args[:3])}")
        return {"ok": False, "result": "", "error": f"agent-wire timed out after {timeout}s"}
    finally:
        for t in threads:
            t.join(2)

    elapsed = time.monotonic() - started
    stdout = bytes(bufs["out"]).decode("utf-8", errors="replace").strip()
    stderr = bytes(bufs["err"]).decode("utf-8", errors="replace").strip()

    if overflow.is_set():
        _audit("warning", f"[WIRE] output exceeded {MAX_OUTPUT} bytes, killed: {' '.join(args[:2])}")
        return {"ok": True, "result": stdout + "\n[truncated]", "error": ""}
    if proc.returncode != 0:
        err_msg = stderr or stdout or f"exited with code {proc.returncode}"
        _audit("warning", f"[WIRE] rc={proc.returncode} error: {err_msg[:200]}")
        return {"ok": False, "result": "", "error": err_msg}

    _audit("info", f"[WIRE] command {' '.join(args[:2])} ok {elapsed:.2f}s")
    return {"ok": True, "result": stdout, "error": ""}


def _refuse(msg: str) -> dict:
    return {"ok": False, "result": "", "error": msg}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # surfaces the 3xx as HTTPError so we can inspect Location


def _final_url(url: str):
    """Follow redirects ourselves (wire follows up to 8 with no SSRF check), running
    _check_url on every hop. Returns (final_url, error). shortcut: costs one extra GET
    per read, and a server can still redirect wire differently than it did us; a wire
    SSRF/redirect flag would replace this."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    for _ in range(MAX_HOPS + 1):
        err = _check_url(url)
        if err:
            return None, err
        try:
            opener.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                        timeout=8).close()
            return url, None
        except urllib.error.HTTPError as exc:
            loc = exc.headers.get("Location") if 300 <= exc.code < 400 else None
            exc.close()
            if not loc:
                return url, None  # final (even a 4xx: wire reports it)
            url = urllib.parse.urljoin(url, loc)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return None, f"cannot reach {url} ({getattr(exc, 'reason', exc)})"
    return None, f"too many redirects (> {MAX_HOPS})"


def dispatch_wire_tool(name: str, arguments: dict) -> dict:
    """Dispatches web/intelligence tool calls to agent-wire with the local profile."""
    if name == "web_search":
        query = str(arguments.get("query", "")).strip()
        if not query:
            return _refuse("Error: query must be a non-empty string")
        limit = arguments.get("n", arguments.get("limit", 5))
        try:
            limit = max(1, min(10, int(limit)))
        except (ValueError, TypeError):
            limit = 5
        # Options first, then "--": model text after it can never become an option.
        args = ["search", "--profile", "local", "--limit", str(limit), "--", query]
        return run_wire(args, timeout=30.0, searxng_url=str(arguments.get("searxng_url") or ""))

    elif name == "web_fetch":
        url = str(arguments.get("url", "")).strip()
        if not url:
            return _refuse("Error: url must be a non-empty string")
        url, err = _final_url(url)
        if err:
            return _refuse(f"Error: {err}")
        args = ["read", "--profile", "local", "--", url]
        return run_wire(args, timeout=30.0)

    # wire_research is intentionally absent: `wire research` fans out to many sites and
    # wire exposes no SSRF/redirect hook, so it cannot be made safe from here.

    elif name == "wire_cite":
        text = str(arguments.get("text", "")).strip()
        if not text:
            return _refuse("Error: text must be a non-empty string")
        urls = [u.rstrip(".,;:!?") for u in _URL_RE.findall(text)]
        if len(urls) > MAX_CITE_URLS:
            return _refuse(f"Error: too many URLs to verify (max {MAX_CITE_URLS})")
        for u in urls:
            err = _check_url(u)
            if err:
                return _refuse(f"Error: {u[:100]}: {err}")
        args = ["cite", "-"]
        return run_wire(args, timeout=40.0, input_text=text)

    return {"ok": False, "result": "", "error": f"Unsupported agent-wire tool: {name}"}
