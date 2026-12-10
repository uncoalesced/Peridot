# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | COMMAND ROUTER TESTS
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""
Covers the two router defects found in the v1.5.4 maintainability audit:

  * `vault` passed the raw query string to PersistentVault.search(), which
    takes an embedding. It raised on every invocation, and route()'s catch-all
    turned that into a generic "command failed" -- so a command advertised in
    `help` had never once worked.
  * `clear` assigned to core.chat_memory, an attribute PeridotCore no longer
    has, then reported that memory had been cleared.

Everything is stubbed; no model, no GPU, no database.
"""

from core_system.command_router import CommandRouter


class _FakeCore:
    """vault_search() stands for the server's POST /vault/search."""

    def __init__(self, chunks=None, error=None):
        self.ui = None
        self.chunks, self.error = chunks, error
        self.searched = []
        self.isolated_prompts = []

    def vault_search(self, query):
        self.searched.append(query)
        if self.error:
            raise self.error
        return self.chunks

    def _ask_ai_isolated(self, prompt):
        self.isolated_prompts.append(prompt)
        return "answer"


def test_vault_sends_the_text_to_the_server_search():
    core = _FakeCore(chunks=["chunk one", "chunk two"])
    result = CommandRouter(core=core).route("vault", "tell me about mitochondria")

    assert core.searched == ["tell me about mitochondria"], "the UI must not embed or search locally"
    assert result == "answer"


def test_vault_joins_chunks_instead_of_interpolating_a_list():
    core = _FakeCore(chunks=["alpha", "beta"])
    CommandRouter(core=core).route("vault", "query")

    prompt = core.isolated_prompts[0]
    assert "alpha" in prompt and "beta" in prompt
    assert "['alpha'" not in prompt, "a Python list repr leaked into the prompt"


def test_vault_reports_a_miss_rather_than_failing():
    router = CommandRouter(core=_FakeCore(chunks=None))
    assert "No matching records" in router.route("vault", "query")


def test_vault_without_args_asks_for_a_query():
    router = CommandRouter(core=_FakeCore())
    assert "specify" in router.route("vault").lower()


def test_vault_degrades_when_the_server_search_fails():
    """A dead server/embedder must not surface as a generic command failure."""
    core = _FakeCore(error=RuntimeError("vault offline"))
    assert "unavailable" in CommandRouter(core=core).route("vault", "query").lower()


def test_clear_does_not_claim_to_have_cleared_memory():
    result = CommandRouter(core=_FakeCore()).route("clear")
    assert "memory" not in result.lower() or "unchanged" in result.lower()


def test_clear_no_longer_writes_a_phantom_attribute():
    core = _FakeCore()
    CommandRouter(core=core).route("clear")
    assert not hasattr(core, "chat_memory"), (
        "clear resurrected core.chat_memory, which nothing reads"
    )


def test_help_does_not_advertise_clearing_history():
    help_text = CommandRouter(core=_FakeCore()).route("help")
    assert "clear chat history" not in help_text.lower()


def test_unknown_command_is_reported_not_raised():
    result = CommandRouter(core=_FakeCore()).route("nonsense")
    assert "Unknown command" in result
