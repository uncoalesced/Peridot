# Computer use (scaffold, disabled)

`core_system/computer/` is a scaffold with four parts: typed actions with validation (`actions.py`), a backend
interface that has only a `NullBackend` (`backend.py`), a policy (`policy.py`), and tool definitions plus
a handler (`tools.py`). It is not wired into tool dispatch (`core_system/extensions/tools.py`) or
the agent loop, so the model is never offered these tools.

## Fail-closed guard

Every public entry (`handle`, `from_tool_call`, `get_backend`, `computer_tool_catalog`) refuses with
`computer use not enabled` unless the environment variable `PERIDOT_COMPUTER_USE` is `1`, `true`, `yes` or `on`.
It is off by default. Even when on, only `NullBackend` exists, so nothing can act on the screen.
Tests: `tests/test_computer_guard.py`.

## Known issues, tracked for v1.7 (not fixed in v1.6.1)

- Policy: `computer.allowed_apps` is checked against a caller-supplied `context["app"]`, not a verified
  foreground window; `computer.require_approval` relies on `context["approved"]` set by the caller.
- Policy: the per-turn cap resets whenever the caller-supplied `turn` changes, so a caller can bypass it.
- `computer_type` can enter text into password fields or elevated windows; there is no secure-desktop or UAC detection.
- Screenshots are returned as base64 PNG with no size cap or per-region allow-list; `redact_screens` is a placeholder that does nothing.
- No Win32/X11 backend exists; screen capture and `SendInput` code is unwritten and unreviewed.
- Before any backend lands, the guard above must be replaced by a real settings-driven enable path with user approval UI.
