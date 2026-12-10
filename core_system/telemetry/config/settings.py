from pathlib import Path
SPECULATIVE_THRESHOLD = 0.65
INACTIVITY_TIMER = 15.0
LAMBDA_DECAY = 0.1
WEIGHT_KEY = 0.45
WEIGHT_AUD = 0.35
TELEMETRY_HZ = 10
# The speculative-restore target is injected (LlamaClient(base_url=...) or the
# ZAT_RESTORE_URL env var); there is deliberately no hard-coded default.
SLOT_SAVE_PATH = Path("./slots")
