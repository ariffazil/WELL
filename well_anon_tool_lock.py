"""Anonymous-caller lock for non-read tools (SEC 2026-12-30).

Why: `initialize` hands any anonymous client an Mcp-Session-Id, and the
session guard accepts any session id. So "has a session" != "is authenticated".
KVM4 review (2026-12-30) showed anonymous calls to these tools returned real
results.

Rule (fail-closed, ALLOWLIST since 2026-12-30 "lulus senarai"):
  - Tools in OPEN_TOOLS (audited read-only) are open to anonymous callers.
  - Every other tool is locked, including tools added later.
  - Over HTTP, a locked tool runs ONLY with `Authorization: Bearer <token>`
    matching env $WELL_OPERATOR_TOKEN (constant-time compare).
  - If $WELL_OPERATOR_TOKEN is unset or empty, every HTTP call to a locked tool is refused.
  - No HTTP request context (local stdio) -> allowed (no network exposure).
Refusal: ToolError "TOOL_LOCKED: ..." (tool stays listed; honest surface).
"""
from __future__ import annotations

import hmac
import logging
import os

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware

logger = logging.getLogger(__name__)

TOKEN_ENV = "WELL_OPERATOR_TOKEN"
# Audited read-only tools open to anonymous callers (Arif "lulus senarai" 2026-12-30).
OPEN_TOOLS: frozenset[str] = frozenset({
    "well_machine_diagnose", "well_machine_recommend", "well_trace_lineage",
    "well_assess_homeostasis",  # NOTE: appends a Reality Ledger row per call
    "well_validate_vitality", "well_assess_reliability", "well_guard_dignity",
    "well_registry_status",
    "well_health_check",  # internal diagnostic, session-exempt, not in tools/list
})


def is_locked(tool_name: str) -> bool:
    return tool_name not in OPEN_TOOLS


def _bearer_from_request() -> tuple[bool, str | None]:
    """Return (is_http, bearer_token_or_None)."""
    try:
        from fastmcp.server.dependencies import get_http_request

        req = get_http_request()
    except Exception:
        return False, None
    auth = req.headers.get("authorization", "") if req is not None else ""
    if auth[:7].lower() == "bearer ":
        return True, auth[7:].strip() or None
    return True, None


def is_authorized(tool_name: str) -> bool:
    if not is_locked(tool_name):
        return True
    is_http, token = _bearer_from_request()
    if not is_http:
        return True
    expected = os.environ.get(TOKEN_ENV, "")
    if not expected or not token:
        return False
    return hmac.compare_digest(token.encode(), expected.encode())


class AnonToolLockMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        name = getattr(context.message, "name", "") or ""
        if not is_authorized(name):
            logger.warning("TOOL_LOCKED: anonymous HTTP call to %s refused", name)
            raise ToolError(
                f"TOOL_LOCKED: '{name}' requires operator authorization "
                f"(Authorization: Bearer). Anonymous calls are refused."
            )
        return await call_next(context)
