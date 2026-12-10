# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL
# Copyright (C) 2026 uncoalesced
#
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

import re
import os
import json
import logging
from pathlib import Path

# --- CONFIGURATION ---
# Matched on whole path parts / file names (lowercase), not substrings.
SECRET_DIR_PARTS = {".ssh", ".aws", ".gnupg"}
SECRET_SUFFIXES = {".pem", ".key", ".kdbx", ".pfx", ".p12"}
SECRET_NAMES = {".git-credentials", ".npmrc", "id_rsa", "id_ed25519", "login data", "cookies",
                "passwords.txt", "auth.token"}
SENSITIVE_DIRS = ["C:\\Windows\\", "/etc/", "/root/", "/boot/", "/sys/", "/proc/"]

# Model download boundary (v1.5.4). Downloads run in an isolated child process
# (see core_system/model_fetch.py); the main process never leaves offline mode.
_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

DEFAULT_CONSTITUTION = {
    "allow_file_read": False,
    "allow_file_write": False,
    "allow_code_execute": False,
}

# --- LOGGING SETUP ---
LOG_PATH = Path("logs")
LOG_PATH.mkdir(exist_ok=True)

security_logger = logging.getLogger("Peridot-Security")
security_logger.setLevel(logging.INFO)
if not security_logger.handlers:
    handler = logging.FileHandler(LOG_PATH / "security.log")
    formatter = logging.Formatter('%(asctime)s - [%(levelname)s] - %(message)s')
    handler.setFormatter(formatter)
    security_logger.addHandler(handler)
    security_logger.propagate = False

def log_event(event_type: str, details: str, severity: str = "INFO"):
    message = f"[{event_type}] {details}"
    if severity == "CRITICAL": security_logger.critical(message)
    elif severity == "WARNING": security_logger.warning(message)
    else: security_logger.info(message)

# --- CORE SECURITY FUNCTIONS ---

# One message must leave room in the 8k-token context for the system prompt,
# history and the answer: ~6k tokens of input, ~4 chars/token.
MAX_INPUT_CHARS = 24000


def sanitize_input(user_input: str) -> tuple[str, bool]:
    """Task 1: Input Sanitization"""
    if len(user_input) > MAX_INPUT_CHARS:
        log_event("INPUT_REJECTED", "Payload too large", "WARNING")
        return "", False

    # v1.6.0: no content filtering. Prompt text is never executed, so keyword
    # blocking only refused legitimate questions (e.g. about subprocess.run).
    # Clean up null bytes
    return user_input.replace("\x00", ""), True

def _normalize_path(raw) -> str:
    """
    Collapse a path to a lowercase, forward-slash form for blacklist matching.

    Deliberately does NOT call os.path.abspath: abspath is platform-relative, so
    on Linux it turns "C:\\Windows\\..." into "<cwd>/C:\\Windows\\..." and on
    Windows it turns "/etc/shadow" into "<drive>:\\etc\\shadow". Matching the
    normalized literal keeps both platforms' blacklists enforceable everywhere.
    """
    return str(raw).replace("\\", "/").lower().rstrip("/")

def _blocked_secret(path: str) -> str:
    """Name of the secret rule a normalised path trips, else "". Matches whole path
    parts / the file name, never substrings (so `design.env.md` stays readable)."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return ""
    name = parts[-1]
    for part in parts:
        if part in SECRET_DIR_PARTS:
            return part
    if name == ".env" or name.startswith(".env."):
        return name
    if name in SECRET_NAMES:
        return name
    if os.path.splitext(name)[1] in SECRET_SUFFIXES:
        return name
    return ""


def is_file_safe(filepath: str) -> tuple[bool, str]:
    """Task 2: File Access Blacklist"""
    # Check the literal path AND its resolved form. The literal catches
    # foreign-platform absolute paths; the resolved form catches traversal
    # (e.g. "../../etc/shadow") on the platform we are actually running on.
    candidates = {_normalize_path(filepath), _normalize_path(os.path.abspath(filepath))}

    for c in candidates:
        hit = _blocked_secret(c)
        if hit:
            log_event("FILE_DENIED", f"Blacklisted file: {hit}", "WARNING")
            return False, f"Access to {hit} is restricted."

    for s_dir in SENSITIVE_DIRS:
        prefix = _normalize_path(s_dir)
        if any(c == prefix or c.startswith(prefix + "/") for c in candidates):
            log_event("FILE_DENIED", f"Sensitive directory: {s_dir}", "WARNING")
            return False, f"Access to system directory {s_dir} is restricted."

    return True, "OK"

def is_model_download_safe(repo_id: str, filename: str, dest_dir) -> tuple[bool, str]:
    """
    Task 6 (v1.5.4): Model Download Boundary.

    Every outbound model fetch routes through here before a child process is
    spawned. Validates the repo/file identifiers against a strict charset (no
    traversal, no shell metacharacters, no URLs) and confirms the destination
    stays inside the operator's local models directory.
    """
    if not isinstance(repo_id, str) or not _REPO_ID_RE.match(repo_id):
        log_event("DOWNLOAD_DENIED", f"Malformed repo id: {repo_id!r}", "WARNING")
        return False, "Repository identifier rejected. Expected '<owner>/<repo>'."

    if not isinstance(filename, str) or not _FILENAME_RE.match(filename):
        log_event("DOWNLOAD_DENIED", f"Malformed filename: {filename!r}", "WARNING")
        return False, "Filename rejected. Path separators and traversal are not permitted."

    dest = Path(dest_dir).resolve()
    target = (dest / filename).resolve()
    if dest not in target.parents:
        log_event("DOWNLOAD_DENIED", f"Destination escapes model directory: {target}", "CRITICAL")
        return False, "Download destination must remain inside the local models directory."

    log_event("DOWNLOAD_APPROVED", f"{repo_id}/{filename} -> {dest}", "INFO")
    return True, "OK"

def load_constitution(path: str = None) -> dict:
    """Task 5: Constitution Validation"""
    if path is None:
        resolved_path = Path(__file__).resolve().parent / "data" / "constitution.json"
    else:
        resolved_path = Path(path)

    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        # Ensure all default keys exist
        for key, value in DEFAULT_CONSTITUTION.items():
            if key not in config:
                config[key] = value
        return config
    except (FileNotFoundError, json.JSONDecodeError):
        # Fallback completely silently
        return DEFAULT_CONSTITUTION.copy()