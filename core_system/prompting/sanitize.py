# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | UNTRUSTED-TEXT NEUTRALIZER
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""Defuse chat-template / tool-protocol tokens inside untrusted text (RAG
excerpts, history, user prompt, tool results) so it cannot forge turns."""

import re

ZWSP = "​"

# Each token is split after its first character (zero-width space inserted).
_TOKENS = ("<|", "|>", "<s>", "</s>", "[INST]", "[/INST]", "[SYSTEM_PROMPT]", "<think>",
           "</think>", "<tool_response", "</tool_response", "<tool_call", "<function=",
           "<start_of_turn>", "<end_of_turn>")
_RE = re.compile("|".join(re.escape(t) for t in sorted(_TOKENS, key=len, reverse=True)))


def neutralize(text):
    """Insert U+200B inside every special token; other text is unchanged."""
    if not text:
        return text
    return _RE.sub(lambda m: m.group(0)[0] + ZWSP + m.group(0)[1:], str(text))
