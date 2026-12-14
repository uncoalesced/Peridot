#!/usr/bin/env python3
# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL v1.6.2 | IGNITION LAUNCHER
# Copyright (C) 2026 uncoalesced
# 
# Licensed under the MIT License.
# Engineered by uncoalesced.
# -----------------------------------------------------------------------------

import subprocess
import time
import sys
import os
import psutil
import requests
from pathlib import Path
from core_system.envfile import load_env

# 1. ENVIRONMENT BOOTSTRAP
from core_system.paths import DATA_DIR
load_env(DATA_DIR / ".env")

from config import LOG_PATH, STORAGE_PATH, server_url

# The engine's pid. The launcher writes its own child here; the UI overwrites
# it when a model swap restarts the engine (ui.spawn_server), so cleanup can
# still find a server this process never spawned.
SERVER_PID_FILE = STORAGE_PATH / "server.pid"

ROOT = Path(__file__).resolve().parent


def engine_answering(url, timeout=2):
    """True if anything (even 503 'booting') answers /health at url."""
    try:
        requests.get(url, timeout=timeout)
        return True
    except requests.exceptions.RequestException:
        return False


def kill_proc_tree(pid, including_parent=True):
    """Sovereign protocol to forcibly terminate all child threads."""
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for child in children:
        try:
            child.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass  # one stubborn child must not spare the rest
    if including_parent:
        try:
            parent.kill()
        except psutil.NoSuchProcess:
            pass

def kill_pidfile_server(pid_file=SERVER_PID_FILE):
    """Kill the engine recorded in pid_file, then remove the file.

    Only a process whose command line runs server.py is killed: a stale file
    whose pid has since been reused must never take an unrelated process down.
    """
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return False
    killed = False
    try:
        if any(os.path.basename(arg) == "server.py" for arg in psutil.Process(pid).cmdline()):
            kill_proc_tree(pid)
            killed = True
    except (psutil.Error, OSError):
        pass
    try:
        pid_file.unlink()
    except OSError:
        pass
    return killed

def main():
    print("==================================================")
    print("  PERIDOT SOVEREIGN KERNEL v1.6.2 | INITIATING BOOT ")
    print("==================================================")

    custom_env = os.environ.copy()
    health_url = server_url("/health")

    # A second launch must never spawn a second engine (VRAM + port clash).
    if engine_answering(health_url):
        print(">> Peridot engine already running; not starting another.")
        print(">> Close the running Peridot window (or its launcher) before launching again.")
        return

    print(">> [1/2] Igniting Neural Engine (server.py)...")
    server_cmd = [sys.executable, str(ROOT / "server.py")]

    try:
        LOG_PATH.mkdir(parents=True, exist_ok=True)
        server_log_path = LOG_PATH / "server.log"

        with open(server_log_path, "a") as server_log:  # the child keeps its own handle
            server_process = subprocess.Popen(
                server_cmd, cwd=str(ROOT), stdout=server_log, stderr=subprocess.STDOUT, env=custom_env
            )
        SERVER_PID_FILE.write_text(str(server_process.pid))
    except Exception as e:
        print(f"[FATAL] Inference server failed to start: {e}")
        sys.exit(1)

    print(">> [WAIT] Allocating VRAM and verifying API health...")

    server_ready = False
    
    for _ in range(120):
        if server_process.poll() is not None:
            print("\n[SYSTEM ERROR] Neural Engine crashed during boot sequence.")
            break

        try:
            r = requests.get(health_url, timeout=1)
            if r.status_code == 200:
                server_ready = True
                break
        except requests.exceptions.RequestException:
            pass
        
        time.sleep(1)
        sys.stdout.write(".")
        sys.stdout.flush()

    print("")

    if not server_ready:
        print("[ERROR] Engine failed to establish Neural Link.")
        try:
            with open(server_log_path, "r") as f:
                lines = f.readlines()
                print("\n--- CRASH LOG DUMP ---")
                print("".join(lines[-10:]))
                print("----------------------\n")
        except Exception:
            pass
        kill_proc_tree(server_process.pid)
        kill_pidfile_server()
        sys.exit(1)

    print(">> [2/2] Launching Interface (main.py)...")
    try:
        subprocess.run([sys.executable, str(ROOT / "main.py")], cwd=str(ROOT), check=True, env=custom_env)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"[ERROR] Client interface execution failed: {e}")
    finally:
        print("\n>> Shutting down Kernel Subsystems...")
        kill_proc_tree(server_process.pid)
        kill_pidfile_server()  # a server the UI restarted for a model swap

        token_path = LOG_PATH / "auth.token"
        if token_path.exists():
            try:
                token_path.unlink()
            except Exception:
                pass
                
        print(">> Neural Link Severed. Hardware released. Goodbye.")

if __name__ == "__main__":
    main()