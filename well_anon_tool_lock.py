"""Anonymous-caller lock for non-read tools and the operator's state (SEC 2026-12-30).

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
  - The operator's state follows the same rule. OPEN_MODES, OPEN_RESOURCES and
    OPEN_PROMPTS answer the same whatever that state is. Every other mode of
    those tools, resource and prompt, including one added later, is locked.
  - Plain web routes ask is_outside_visitor() before showing the operator's state.
Refusal: TOOL_LOCKED, RESOURCE_LOCKED or PROMPT_LOCKED (still listed; honest
surface).
"""
from __future__ import annotations

import hmac
import logging
import os

from fastmcp.exceptions import PromptError, ResourceError, ToolError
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

# Measured by asking the same question under two opposite made-up states: see
# tests/test_anon_state_lock.py. "" is a call that names no mode.
OPEN_MODES: dict[str, frozenset[str]] = {
    "well_trace_lineage": frozenset({"chain"}),
    "well_assess_homeostasis": frozenset({"readiness", "critique", "dignity", "maruah"}),
    "well_validate_vitality": frozenset({"cabar", "falsify"}),
    "well_assess_reliability": frozenset({"", "health", "machine", "model"}),
}
OPEN_RESOURCES: frozenset[str] = frozenset({
    "well://identity", "well://doctrine", "well://registry", "well://schema",
    "well://bio/signals", "well://metabolic/flux", "well://decision/classes",
    "well://coupling", "well://chemistry/glue", "well://physics/laws",
    "well://human/substrate", "well://machine/substrate",
    "well://substrate/interaction", "well://substrate/registry",
    "well://signals/information-asymmetry", "well://signals/consent-integrity",
    "well://bridge/wealth", "well://bridge/geox", "well://bridge/arifos-kernel",
    "well://transport/loop", "well://transport/stages", "well://tools/canon_map",
    "well://causal_dag",
})
OPEN_PROMPTS: frozenset[str] = frozenset({
    "well_init", "well_sense", "well_qc", "well_compose", "well_route",
    "well_critique", "well_repair", "well_judge", "well_seal",
    "prompt_recovery_protocol", "prompt_substrate_classify", "prompt_niat_check",
    "prompt_fatigue_boundary_review", "prompt_energy_assessment",
    "prompt_shadow_check", "prompt_individuation_readiness",
})


def is_locked(tool_name: str, mode: str | None = None) -> bool:
    """mode is what the caller sent; None asks about the tool as a whole."""
    if tool_name not in OPEN_TOOLS:
        return True
    return mode is not None and tool_name in OPEN_MODES and mode not in OPEN_MODES[tool_name]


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


def _is_operator(token: str | None) -> bool:
    expected = os.environ.get(TOKEN_ENV, "")
    if not expected or not token:
        return False
    return hmac.compare_digest(token.encode(), expected.encode())


def _operator_or_local() -> bool:
    is_http, token = _bearer_from_request()
    return not is_http or _is_operator(token)


def is_outside_visitor(headers) -> bool:
    """A web request that came through the public proxy without the operator's token."""
    if "x-forwarded-for" not in headers and "cf-connecting-ip" not in headers:
        return False
    scheme, _, token = headers.get("authorization", "").partition(" ")
    return scheme.lower() != "bearer" or not _is_operator(token.strip())


def is_authorized(tool_name: str, mode: str | None = None) -> bool:
    return not is_locked(tool_name, mode) or _operator_or_local()


def is_resource_authorized(uri: str) -> bool:
    return uri in OPEN_RESOURCES or _operator_or_local()


def is_prompt_authorized(name: str) -> bool:
    return name in OPEN_PROMPTS or _operator_or_local()


class AnonToolLockMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        name = getattr(context.message, "name", "") or ""
        mode = str((getattr(context.message, "arguments", None) or {}).get("mode", ""))
        if not is_authorized(name, mode):
            logger.warning("TOOL_LOCKED: anonymous HTTP call to %s refused", name)
            open_modes = "" if is_locked(name) else ", ".join(sorted(OPEN_MODES[name] - {""}))
            raise ToolError(
                f"TOOL_LOCKED: '{name}' requires operator authorization "
                f"(Authorization: Bearer). Anonymous calls are refused."
                + (f" Open modes: {open_modes}." if open_modes else "")
            )
        return await call_next(context)

    async def on_read_resource(self, context, call_next):
        uri = str(getattr(context.message, "uri", "") or "")
        if not is_resource_authorized(uri):
            logger.warning("RESOURCE_LOCKED: anonymous HTTP read of %s refused", uri)
            raise ResourceError(
                f"RESOURCE_LOCKED: '{uri}' requires operator authorization "
                f"(Authorization: Bearer). Anonymous reads are refused."
            )
        return await call_next(context)

    async def on_get_prompt(self, context, call_next):
        name = getattr(context.message, "name", "") or ""
        if not is_prompt_authorized(name):
            logger.warning("PROMPT_LOCKED: anonymous HTTP prompt %s refused", name)
            raise PromptError(
                f"PROMPT_LOCKED: '{name}' requires operator authorization "
                f"(Authorization: Bearer). Anonymous requests are refused."
            )
        return await call_next(context)
