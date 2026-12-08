import os
import requests
from core_system.audit import ghost

class LlamaClient:
    """EXPERIMENTAL speculative slot restore. No default target: pass base_url
    (e.g. the llama-server provider's own URL) or set ZAT_RESTORE_URL; with
    neither, restore is disabled and restore_slot() is a no-op."""

    def __init__(self, base_url=None):
        self.base_url = (base_url or os.getenv("ZAT_RESTORE_URL") or "").rstrip("/") or None

    def restore_slot(self, slot_id=0) -> bool:
        if not self.base_url:
            return False
        try:
            r = requests.post(f"{self.base_url}/slots/{slot_id}/restore", json={}, timeout=5.0)
            if r.status_code == 200:
                ghost.info(f"[ZAT-SCS | CLIENT] Speculative restore executed for slot {slot_id}.")
                return True
            return False
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            ghost.error("[ZAT-SCS | CLIENT | OFFLINE] restore target is unreachable. Speculative restore bypassed.")
            return False
