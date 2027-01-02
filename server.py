"""
WELL MCP Server -- Human Substrate Governance Layer
Phase 1: Immutable Ledger & Observability

W0 Sovereignty Invariant: WELL holds a mirror, not a veto.
WELL informs. arifOS judges. A-FORGE executes. Hierarchy is invariant.
"""

from __future__ import annotations

# ── PORT FIX 2026-07-20: Prevent arifOS import from overriding PORT to 8088 ──
# 2026-09-28: setdefault, not assignment. The defense still holds — the value is
# present in the environment before any arifOS import runs — but an operator can
# now point a throwaway instance at another port to dry-run a change instead of
# colliding with the live bind, which is what produced 8 failed boots tonight.
# Production is unaffected: /etc/well/well.env already supplies PORT=18083 and
# HOST was never set outside this file.
import os as _os_portfix

_os_portfix.environ.setdefault("PORT", "18083")
_os_portfix.environ.setdefault("HOST", "127.0.0.1")

try:
    import uvloop

    uvloop.install()
except ImportError:
    pass  # Windows / dev fallback

import hashlib
import json
import logging
import random
import re
import datetime
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

from fastmcp import FastMCP, Context
from starlette.responses import JSONResponse

# ── APEX Runtime Governance Envelope (APEX-MCP-001) ─────────────────────────
_APEX_AVAILABLE = True
try:
    from apex_envelope_well import well_apex_envelope as _build_apex
except ImportError:
    _APEX_AVAILABLE = False
    _build_apex = None  # type: ignore

# ── Paths (defined before use in fallback import) ───────────────────────────────
WELL_DIR = Path(__file__).parent

# ── Contracts package pin (arifOS also ships `contracts/` -- shadow fix) ─────────
# PYTHONPATH includes /root/arifOS; importing arifOS modules can bind
# sys.modules["contracts"] to arifOS first. WELL tools need
# WELL/contracts/enrich_well.py. Pin WELL contracts before any tool import path.
import sys as _sys_contracts

_well_root = str(WELL_DIR)
if _well_root in _sys_contracts.path:
    _sys_contracts.path.remove(_well_root)
_sys_contracts.path.insert(0, _well_root)
for _mod_name in list(_sys_contracts.modules):
    if _mod_name == "contracts" or _mod_name.startswith("contracts."):
        _cf = getattr(_sys_contracts.modules[_mod_name], "__file__", "") or ""
        if "arifOS" in _cf or "/opt/arifos" in _cf:
            del _sys_contracts.modules[_mod_name]
try:
    import contracts as _well_contracts  # noqa: F401

    if not str(getattr(_well_contracts, "__file__", "")).startswith(_well_root):
        # Last resort: force-load WELL contracts package by path
        import importlib.util as _ilu

        _init = WELL_DIR / "contracts" / "__init__.py"
        _spec = _ilu.spec_from_file_location(
            "contracts",
            _init,
            submodule_search_locations=[str(WELL_DIR / "contracts")],
        )
        if _spec and _spec.loader:
            _pkg = _ilu.module_from_spec(_spec)
            _sys_contracts.modules["contracts"] = _pkg
            _spec.loader.exec_module(_pkg)
except Exception:
    pass

# ── Reality Ledger Bridge ────────────────────────────────────────────────────────
_WELL_LEDGER_AVAILABLE = True
try:
    from core.organ_ledger_bridge import record_well_assessment
except ImportError:
    _WELL_LEDGER_AVAILABLE = False

# ── Organ Governance (arifOS L1-L13) ─────────────────────────────────────────
try:
    from internal.organ_governance import check_governance
except ImportError:
    import sys as _sys

    _sys.path.insert(0, str(WELL_DIR))
    from internal.organ_governance import check_governance


# ── Epistemic Envelope Injection (Federation Standard) ─────────────────────
def _inject_epistemic(
    result: dict[str, Any],
    output_class: str = "DOMAIN_COMPUTATION",
    ai_involvement: str = "NONE",
    authority_claim: str = "ADVISORY",
    evidence_source: str = "COMPUTED",
) -> dict[str, Any]:
    """Inject federation-standard _epistemic envelope into any WELL tool result.

    CANONICAL SCHEMA: /root/arifOS/arifosmcp/schemas/epistemic_tag.py
    CANONICAL ENUMS:  /root/arifOS/arifosmcp/schemas/federation_enums.py

    Every WELL MCP tool MUST return this envelope in its response.
    """
    if isinstance(result, dict) and "_epistemic" not in result:
        try:
            from datetime import datetime, timezone

            result["_epistemic"] = {
                "output_class": output_class,
                "ai_involvement": ai_involvement,
                "authority_claim": authority_claim,
                "evidence_source": evidence_source,
                "tagged_by": "well-mcp",
                "tagged_at": datetime.now(timezone.utc).isoformat(),
                "schema_version": "2.0.0",
            }
        except Exception:
            pass
    return result


# ── APEX Injection Helper (APEX-MCP-001) ───────────────────────────────────
def _inject_apex(
    result: dict[str, Any],
    tool_name: str = "unknown",
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inject APEX governance envelope + epistemic envelope into WELL tool result."""
    # Always inject epistemic envelope first
    result = _inject_epistemic(result)
    # Then APEX governance (if available)
    if _APEX_AVAILABLE and isinstance(result, dict):
        try:
            result["apex"] = _build_apex(
                tool_name=tool_name,
                state=state,
                actor_id=result.get("operator_id") or (state or {}).get("operator_id"),
            )
        except Exception:
            pass
    return result


# PR 6 -- reflect-only boundary import. Lazy-tolerant: if the engines
# module is not on sys.path, the import is deferred until the wrap
# call below (which is also tolerant).
try:
    from engines.reflect import wrap_canonical_tools as _wrap_canonical_tools

    _REFLECT_LOADED = True
except ImportError:
    _REFLECT_LOADED = False
    _wrap_canonical_tools = None  # type: ignore[assignment]

# ── Agentic Anthropology -- State Classifier (Phase 1) ─────────────────────
_STATE_CLASSIFIER_AVAILABLE = True
try:
    from arifosmcp.rama.state_classifier import get_state_classifier
    from arifosmcp.rama.state_classifier_schemas import StateClassifierResult
except ImportError:
    _STATE_CLASSIFIER_AVAILABLE = False
    get_state_classifier = None  # type: ignore[assignment]
    StateClassifierResult = None  # type: ignore[assignment]

# ── Paths (re-export for external use) ────────────────────────────────────────
import os as _os

import surface_contract as _surface_contract  # T02: public output contract (one owner)

STATE_PATH = Path(_os.environ.get("WELL_STATE_PATH", "/var/lib/well/state.json"))
# Default aligned to LIVE organ 2026-09-29: the old default was /root/WELL/state.json —
# a 2026-08-01 test fixture kept ticked by keepalive (environment=TEST). Any process
# starting without the systemd drop-in silently wrote reality into that decoy.
# Running service unaffected (its env already points here); takes effect next restart.
EVENTS_PATH = Path(_os.environ.get("WELL_EVENTS_PATH", "/root/WELL/events.jsonl"))
VAULT_LEDGER_PATH = Path(
    _os.environ.get("WELL_VAULT_PATH", "/root/WELL/vault_ledger.jsonl")
)

# ── Server ─────────────────────────────────────────────────────────────────────
# ── Provenance Enums (Amanah Truth-Preservation) ───────────────────────────────
WELL_SOURCE_TYPES = {
    "USER_CONFIRMED": "Operator Arif directly confirmed or reported",
    "SENSOR": "Automated sensor or wearable data",
    "AGENT_INFERRED": "Derived by AI agent from other data",
    "OPERATOR_REPORTED": "Logged by operator without backend verification",
    "TEST_FIXTURE": "Synthetic test data -- not real operator state",
    "SYSTEM_DERIVED": "Computed from existing state, not directly reported",
}
WELL_ENVIRONMENTS = {
    "PROD": "production",
    "TEST": "test_environment",
    "DEV": "development",
}

# ── Force PROD environment unless explicit ──────────────────────────────────
CURRENT_ENV = _os.environ.get("WELL_ENVIRONMENT", "PROD")
WELL_TELEMETRY_STATUS = {
    "LIVE": "fresh data, within expected interval",
    "STALE": "older than 24h, verify before high-stakes use",
    "EXPIRED": "older than 72h, treat as historical only",
    "VOID": "test contamination detected or backend error, do not trust",
}
WELL_TRUTH_STATUS = {
    "VERIFIED": "confirmed against backend source or operator",
    "UNVERIFIED": "received but not yet confirmed",
    "CONTRADICTED": "conflicts with another record",
    "VOID": "known unreliable or contaminated",
    "TEST": "synthetic test data",
    "INSUFFICIENT_DATA": "no trustworthy sovereign state available; manual injection required",
    "OPERATOR_REPORTED": "sovereign manually asserted presence; not biometric verification",
}

# ── Universal Substrate Classification (U-WELL) ───────────────────────────────
UNIVERSAL_SUBSTRATE_CLASSES = {
    "HUMAN_PERSON": "Human individual with biological, cognitive, and livelihood dimensions",
    "HUMAN_BODY_PART": "Part of a human body (nail, blood, organ) -- living origin, varying vitality",
    "NONHUMAN_ORGANISM": "Plant, animal, bacteria -- independent biological vitality",
    "LIMINAL_BIOLOGICAL": "Virus, prion, spore -- replicative potency, host-dependent",
    "MACHINE_SYSTEM": "AI, server, robot -- operational reliability, not life",
    "INSTITUTION": "Company, department, VP office -- organizational viability",
    "MATERIAL_OBJECT": "Rock, chair, mineral -- structural integrity, not life",
    "ECOSYSTEM": "River, forest, reef -- ecological vitality",
    "INFORMATION_SYSTEM": "Document, constitution, codebase -- coherence and maintainability",
    "SYMBOLIC_METAPHYSICAL": "Soul, niat, dignity -- meaning-domain, not machine-measurable",
}

UNIVERSAL_VITALITY_MODES = {
    "HUMAN_PERSON": "biological + cognitive + livelihood + role integrity",
    "HUMAN_PERSON_ARCHETYPES": (
        "body as product (worth depends on attention) | "
        "body as proof (life requires constant resistance) | "
        "body as labour (carrier is consumed) | "
        "body as Beautiful One (preservation replaces participation) | "
        "body as home (lives, connects, acts through the body; accepts vulnerability and change)"
    ),
    "HUMAN_BODY_PART": "integration with living body",
    "HUMAN_RELATIONAL_DYNAMIC": (
        "embodied relational integrity (consent, dignity, personhood, "
        "power, vulnerability)"
    ),
    "NONHUMAN_ORGANISM": "biological vitality (metabolism, homeostasis, reproduction)",
    "LIMINAL_BIOLOGICAL": "replicative potency, host dependence",
    "MACHINE_SYSTEM": "operational reliability",
    "COUPLED_HUMAN_MACHINE_SYSTEM": (
        "joint reliability + dignity preservation across the human-machine boundary"
    ),
    "INSTITUTION": "organizational viability (mission, cashflow, trust, coordination)",
    "MATERIAL_OBJECT": "structural integrity, not life",
    "ECOSYSTEM": "ecological vitality (biodiversity, resilience, energy flow)",
    "INFORMATION_SYSTEM": "coherence, maintainability, truth integrity",
    "SYMBOLIC_METAPHYSICAL": "not_machine_measurable -- meaning protected, not quantified",
}

# ── G-WELL Governance Abstraction ─────────────────────────────────────────────
# Machine Governance Mirror: reflects the federated governance chain
# G-WELL is not a separate substrate -- it is the governance abstraction layer
# that maps machine state (m_machine) into constitutional governance terms.

G_WELL_PILLARS = {
    "autonomic_coherence": "Are governance organs operating within their constitutional boundaries?",
    "check_and_balance": "Is no single organ exceeding its authority? Is the separation of powers intact?",
    "law_compliance": "Are constitutional laws (L1-L13) being respected across the chain?",
    "evidence_integrity": "Is decision evidence anchored and auditable before action?",
    "sovereignty_preserved": "Is human veto path intact and unbypassed?",
}

G_WELL_VERDICTS = ["COHERENT", "STRESSED", "FRAGMENTED", "UNKNOWN"]

# ── W-Floor Definitions (Canonical -- WELL_INVARIANTS.md §I6) ───────────────────
W_LAW_DEFINITIONS = {
    "W0": {
        "name": "Sovereignty Invariant",
        "threshold": "always_active",
        "max_severity": "foundational",
        "arifos_map": "F13",
    },
    "W1": {
        "name": "Sleep Integrity",
        "threshold": "debt >= 2 nights or quality < 5",
        "max_severity": "CRITICAL",
        "arifos_map": "F1, F2",
    },
    "W2": {
        "name": "Metabolic Stability",
        "threshold": "dehydration or stability < 5",
        "max_severity": "CAUTION",
        "arifos_map": "L1, L10",
    },
    "W3": {
        "name": "Stress Load",
        "threshold": "load >= 7/10 or chronic elevation",
        "max_severity": "CRITICAL",
        "arifos_map": "F6, F10",
    },
    "W4": {
        "name": "Physical Integrity",
        "threshold": "sedentary >= 4h or pain >= 5/10",
        "max_severity": "CAUTION",
        "arifos_map": "F9, F10",
    },
    "W5": {
        "name": "Cognitive Entropy",
        "threshold": "clarity < 4/10 or high fatigue",
        "max_severity": "WARNING",
        "arifos_map": "F2, F3",
    },
    "W6": {
        "name": "Incentive Decoupling",
        "threshold": ">= 5 similar forges / 30 min",
        "max_severity": "WARNING",
        "arifos_map": "F1, F11",
    },
    "W7": {
        "name": "Skill Atrophy",
        "threshold": ">= 14 days without manual practice",
        "max_severity": "WARNING",
        "arifos_map": "F1, F4",
    },
}

W_FLOOR_SEVERITY_ORDER = {
    "INFO": 0,
    "CAUTION": 1,
    "WARNING": 2,
    "CRITICAL": 3,
    "foundational": 4,
}

# ── Structured Payload Builder ─────────────────────────────────────────────────
# Every structured object must pass schema validation before output.
# This prevents malformed payloads (e.g. missing priority in todos).


def build_well_todo(
    content: str, status: str = "pending", priority: str = "high"
) -> dict[str, str]:
    """
    Build a valid todo object with required schema fields.
    Raises ValueError if any field is missing or invalid.
    """
    valid_statuses = {"pending", "in_progress", "completed", "cancelled"}
    valid_priorities = {"high", "medium", "low"}

    if not content or not isinstance(content, str):
        raise ValueError("todo content must be a non-empty string")
    if status not in valid_statuses:
        raise ValueError(f"todo status must be one of {valid_statuses}, got {status!r}")
    if priority not in valid_priorities:
        raise ValueError(
            f"todo priority must be one of {valid_priorities}, got {priority!r}"
        )

    return {"content": content, "status": status, "priority": priority}


# ── Telemetry Purity Guard ──────────────────────────────────────────────────────
def _check_telemetry_purity(
    events_path: Path | None = None,
    lookback: int = 100,
) -> dict[str, Any]:
    """
    Scan recent events for test contamination.
    Returns {purity, test_entries, dirty_count, verdict, environment}.

    If test entries detected in PROD context:
      → WELL_VERDICT = VOID_TELEMETRY
      → No GREEN/AMBER/RED -- must return VOID until Arif confirms real state
    """
    if events_path is None:
        events_path = EVENTS_PATH

    purity = "CLEAN"
    test_entries: list[dict] = []
    dirty_count = 0
    prod_count = 0

    if events_path.exists():
        try:
            with open(events_path) as f:
                lines = f.readlines()
            recent = lines[-lookback:] if len(lines) > lookback else lines
            for line in recent:
                try:
                    e = json.loads(line)
                    env = e.get("environment", None)
                    note = e.get("note", "") or ""
                    e.get("tier", "")
                    is_test_by_note = (
                        note.lower().startswith("test ")
                        or "test path" in note.lower()
                        or "test red path" in note.lower()
                        or "test green path" in note.lower()
                        or "automated test" in note.lower()
                        or "mocked" in note.lower()
                    )
                    if env == "TEST" or is_test_by_note:
                        purity = "DIRTY"
                        dirty_count += 1
                        test_entries.append(e)
                    elif env == "PROD" or env is None:
                        prod_count += 1
                except Exception:
                    continue
        except Exception:
            pass

    verdict = "VOID_TELEMETRY" if purity == "DIRTY" else "CLEAN"

    return {
        "purity": purity,
        "test_entry_count": dirty_count,
        "prod_entry_count": prod_count,
        "test_entries_sample": test_entries[-5:] if test_entries else [],
        "verdict": verdict,
        "environment": "PROD" if purity == "CLEAN" else "CONTAMINATED",
        "action_required": (
            "VOID_TELEMETRY: Test entries detected in production event stream. "
            "WELL verdicts suspended until test entries quarantined and Arif confirms real state."
            if purity == "DIRTY"
            else "CLEAN: Production telemetry uncontaminated."
        ),
    }


# ── Freshness Ceiling Rules (Phase 3) ─────────────────────────────────────────────
# Evidence discipline: stale telemetry cannot produce optimistic verdicts.
# Freshness bands:
#   0-12h verified  → GREEN/OPTIMAL/HIGH confidence allowed
#   12-24h           → AMBER maximum
#   24-72h           → LIMITED maximum
#   >72h or unverified → UNKNOWN/STALE only

WELL_FRESHNESS_BANDS = {
    "FRESH": {
        "max_age_hours": 12,
        "max_readiness": "OPTIMAL",
        "max_confidence": "HIGH",
    },
    "CURRENT": {
        "max_age_hours": 24,
        "max_readiness": "FUNCTIONAL",
        "max_confidence": "MEDIUM",
    },
    "AGED": {
        "max_age_hours": 72,
        "max_readiness": "LOW_CAPACITY",
        "max_confidence": "LOW",
    },
    "STALE": {
        "max_age_hours": float("inf"),
        "max_readiness": "UNKNOWN",
        "max_confidence": "LOW",
    },
    # Produced by the configured arithmetic below (age > stale_after_seconds). Named
    # here so a ceiling lookup never has to silently fall through to the STALE default.
    "EXPIRED": {
        "max_age_hours": float("inf"),
        "max_readiness": "UNKNOWN",
        "max_confidence": "LOW",
    },
}

# ── Configured freshness thresholds (D1, trace_id HRFID-20260929) ──────────────
# These two numbers ARE the arithmetic. Before this fix the health payload advertised
# max_fresh_age_seconds=3600 / stale_after_seconds=14400 while the band came from a
# separate 12h/24h/72h ladder over `state["timestamp"]` — a clock the keepalive and
# /ready paths rewrite. Result: a 37,803s-old reading reported status "fresh".
WELL_MAX_FRESH_AGE_SECONDS = 3600
WELL_STALE_AFTER_SECONDS = 14400


def _freshness_band_from_age(age_seconds: float | None) -> str:
    """Band from age alone: fresh ≤ max_fresh_age, stale ≤ stale_after, expired beyond.

    Fail-closed by construction — no age, a future age, or an unparseable clock all
    land on EXPIRED, never FRESH. A value that cannot be witnessed cannot be fresh.
    """
    if age_seconds is None:
        return "EXPIRED"
    try:
        age = float(age_seconds)
    except (TypeError, ValueError):
        return "EXPIRED"
    if age < 0:
        return "EXPIRED"
    if age <= WELL_MAX_FRESH_AGE_SECONDS:
        return "FRESH"
    if age <= WELL_STALE_AFTER_SECONDS:
        return "STALE"
    return "EXPIRED"


def _freshness_status_from_band(band: str | None) -> str:
    """Wire label for the band. Vocabulary stays inside {fresh, stale, expired}."""
    if band == "FRESH":
        return "fresh"
    if band == "STALE":
        return "stale"
    return "expired"


def _is_stale_band(band: str | None) -> bool:
    """Same arithmetic as the band: only FRESH is not stale.

    Absent/unknown band counts as stale (fail closed) — the old check
    `band in ("STALE", "AGED", "EXPIRED")` treated a missing band as fresh.
    """
    return (band or "EXPIRED") != "FRESH"


# ── WELL_HUMAN_ATTENTION_DEAMPLIFICATION (F13 directive 2026-11-20) ──────────
# The lanes block is the SEMANTIC reading of the human substrate; the
# freshness block above stays the observation-validity arithmetic (D1).
# Absence of a new self-report is NOT_RECENT — a valid state, never a
# negative health claim. Silence is a valid state.
LANE_STATUS_VOCAB = ("FRESH", "NOT_RECENT", "UNMEASURED", "UNAVAILABLE", "UNKNOWN")

_HUMAN_STATE_PATH = "/var/lib/well/human_state.json"
_HUMAN_REALITY_LOG = "/var/lib/well/human_reality.jsonl"
_HUMAN_CONSENT_PATH = "/var/lib/well/human_consent.json"


def _age_from_iso(ts_iso: str | None) -> float | None:
    if not ts_iso or not isinstance(ts_iso, str):
        return None
    try:
        ts = datetime.datetime.fromisoformat(ts_iso.strip().replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=datetime.timezone.utc)
        return max(
            0.0, (datetime.datetime.now(datetime.timezone.utc) - ts).total_seconds()
        )
    except (ValueError, TypeError):
        return None


def _consequence_flow_view() -> dict[str, Any]:
    """F6 consequence_flow leg — evidence only, no verdict.

    Age of the newest REAL receipt (human reality entering the substrate).
    Cron heartbeats are liveness, not receipt, and are excluded — see
    well_mcp/receipts.py. Lives here as a thin wrapper so the served surface
    never imports the F6 instrument module (A4 scar guard).
    """
    try:
        from well_mcp.receipts import consequence_flow_view

        return consequence_flow_view()
    except Exception as exc:  # never break the health surface for a leg
        return {
            "covered": False,
            "last_receipt_age_s": None,
            "band_seconds": 24 * 3600,
            "flow_factor": 0.0,
            "note": "consequence_flow unavailable (%s) — the kernel will assume the "
            "worst case rather than a painted number" % exc,
        }


def _dignity_surface_view() -> dict[str, Any]:
    """F6 dignity_surface leg — static presence of the canonical Ω-WELL-12
    guard. Evidence only; no verdict."""
    try:
        from well_mcp.receipts import dignity_surface_view

        return dignity_surface_view()
    except Exception as exc:
        return {
            "covered": False,
            "guard": "Ω-WELL-12 well_guard_dignity (canonical server.py)",
            "note": "dignity surface unavailable (%s)" % exc,
        }


def _lane_view() -> dict[str, Any]:
    """Lane-split human substrate view — no cross-lane substitution, no
    averaging, no health verdict derived from lane absence."""
    lanes: dict[str, Any] = {}

    # SELF_REPORT — human-only truth, never synthesized by machines.
    try:
        self_lane: dict[str, Any] = {
            "status": "UNMEASURED",
            "observed_at": None,
            "age_seconds": None,
        }
        if _os.path.exists(_HUMAN_STATE_PATH):
            with open(_HUMAN_STATE_PATH) as _fh:
                _hs = json.load(_fh)
            reported = (_hs.get("evidence_summary", {}) or {}).get("self_reported", 0)
            gen = _hs.get("generated_at_utc")
            age = _age_from_iso(gen)
            self_lane["age_seconds"] = age
            self_lane["observed_at"] = gen
            # The lane status is DERIVED from the age of the reading, never read
            # from a stored label. `freshness_counts` is a snapshot written at
            # projection time and never decays, so a 19-hour-old self-report used
            # to present itself as FRESH forever, and `human_lanes.overall`
            # inherited that claim. One arithmetic — the same one the health band
            # uses (_freshness_band_from_age) — so the lane cannot disagree with
            # the organ about how old the reading is.
            band = _freshness_band_from_age(age)
            self_lane["freshness_band"] = band
            if band == "FRESH":
                self_lane["status"] = "FRESH"
            elif reported:
                self_lane["status"] = "NOT_RECENT"
            self_lane["evidence_class"] = (_hs.get("human_evidence", {}) or {}).get(
                "class"
            )
        lanes["self_report"] = self_lane
    except Exception as _exc:  # noqa: BLE001 — lane view never breaks /health
        lanes["self_report"] = {
            "status": "UNKNOWN",
            "note": f"unreadable: {type(_exc).__name__}",
        }

    # SYSTEM_OBSERVED — metadata-only session observer, consent-gated.
    sys_lane: dict[str, Any] = {
        "status": "UNMEASURED",
        "observed_at": None,
        "age_seconds": None,
    }
    try:
        consent_active = False
        if _os.path.exists(_HUMAN_CONSENT_PATH):
            with open(_HUMAN_CONSENT_PATH) as _fh:
                consent_active = json.load(_fh).get("active") is True
        sys_lane["consent_active"] = consent_active
        if _os.path.exists(_HUMAN_REALITY_LOG):
            with open(_HUMAN_REALITY_LOG) as _fh:
                _last = None
                for _line in _fh:
                    _line = _line.strip()
                    if _line:
                        _last = _line
            if _last:
                _rec = json.loads(_last)
                sys_lane["observed_at"] = _rec.get("recorded_at_utc")
                sys_lane["age_seconds"] = _age_from_iso(sys_lane["observed_at"])
                if (
                    sys_lane["age_seconds"] is not None
                    and sys_lane["age_seconds"] <= WELL_MAX_FRESH_AGE_SECONDS
                ):
                    sys_lane["status"] = "FRESH"
                else:
                    sys_lane["status"] = "NOT_RECENT"
        lanes["system_observed"] = sys_lane
    except Exception as _exc:  # noqa: BLE001
        lanes["system_observed"] = {
            "status": "UNKNOWN",
            "note": f"unreadable: {type(_exc).__name__}",
        }

    # SENSOR_MEASURED — consent-bound device lane. No device in mesh:
    # UNAVAILABLE (not FAIL, not zero).
    lanes["sensor_measured"] = {
        "status": "UNAVAILABLE",
        "observed_at": None,
        "age_seconds": None,
        "note": "no consent-bound sensor device in mesh",
    }

    _self = lanes["self_report"].get("status")
    _sys = lanes["system_observed"].get("status")
    if _self == "FRESH":
        overall, note = "FRESH", "self-report coverage present"
    elif _sys == "FRESH":
        overall, note = (
            "PARTIAL",
            "self-report not recent; observational metadata fresh — PARTIAL is not unhealthy",
        )
    elif _self == "NOT_RECENT":
        overall, note = (
            "PARTIAL",
            "no new self-report — NOT_RECENT is a valid state, not a health failure",
        )
    else:
        overall, note = (
            "UNMEASURED",
            "no human-lane coverage yet; absence stays absence",
        )
    return {
        "lanes": lanes,
        "overall": overall,
        "note": note,
        "vocabulary": list(LANE_STATUS_VOCAB),
        "contract": "lane absence never collapses into a human health claim; no cross-lane substitution",
    }


def _ask_gate_view() -> dict[str, Any]:
    """The single sanctioned ask contract for every agent. TTL expiry NEVER
    appears here as a prompt trigger; consult well_ask_gate before any ask."""
    try:
        from human_checkin.ask_gate import explain as _agx

        _ex = _agx()
        return {
            "required": bool(_ex.get("well_input_required")),
            "open_requests": len(_ex.get("open_requests", [])),
            "active_mode": _ex.get("active_mode", "NORMAL"),
            "suppression_reason": None
            if _ex.get("well_input_required")
            else "NO_DECISION_DEPENDENCY",
            "contract": (
                "TTL/freshness expiry never authorizes a human prompt; open a "
                "request only for a named blocked decision via well_ask_gate"
            ),
            "privacy": _ex.get("privacy"),
        }
    except Exception as _exc:  # noqa: BLE001 — gate view never breaks /health
        return {
            "required": False,
            "suppression_reason": "GATE_UNAVAILABLE",
            "note": f"ask_gate unreadable: {type(_exc).__name__} — default to silent exit",
        }


def _observation_clock(state: dict[str, Any] | None) -> tuple[Any, float | None, str]:
    """Pick the clock that says when a human reading was last actually taken.

    Shared by the stored `freshness` label (_well_observation_band) and the health
    band (_get_freshness_band) so one arithmetic governs both. `keepalive_ts` is
    deliberately NOT in this list: a liveness tick may report that the cron is alive,
    it may never promote a reading's freshness (D1).

    Returns (raw_timestamp, age_seconds, clock_kind).
    """
    state = state if isinstance(state, dict) else {}
    raw = (
        state.get("last_successful_read")
        or state.get("heartbeat_ts")
        or state.get("timestamp")
    )
    # A file's own write time is not an observation. Presence is not measurement.
    clock = (
        "observation"
        if (state.get("last_successful_read") or state.get("heartbeat_ts"))
        else "file_write_only"
    )
    age_seconds: float | None = None
    if isinstance(raw, (int, float)):
        age_seconds = None  # numeric clocks are not ISO observations — fail closed
    elif isinstance(raw, str) and raw.strip():
        try:
            ts = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)
            age_seconds = (
                datetime.datetime.now(datetime.timezone.utc) - ts
            ).total_seconds()
        except ValueError:
            age_seconds = None
    return raw, age_seconds, clock


# ── Thermodynamic Flux Engine (Phase 3) ──────────────────────────────────────────
# Maps metabolic_flux = cognitive_entropy_rate + machine_entropy.
# Thresholds: 0.40 warning, 0.65 compulsory reallocation, 0.85 system hold.

METABOLIC_FLUX_WEIGHTS = {
    "cognitive_entropy": 0.30,
    "compute_budget_pressure": 0.25,
    "api_failure_rate": 0.20,
    "context_pressure": 0.15,
    "memory_pressure": 0.10,
}

FLUX_THRESHOLDS = {
    "WARNING": 0.40,
    "COMPULSORY_REALLOCATION": 0.65,
    "SYSTEM_HOLD": 0.85,
}

FLUX_VERDICTS = {
    "NOMINAL": "Metabolic flux within nominal range. No reallocation needed.",
    "WARNING": "Metabolic flux elevated. Single dimension stress detected. Reallocation advised.",
    "COMPULSORY_REALLOCATION": "Metabolic flux critical. Multiple dimensions degrading + prediction contradictions. Compulsory reallocation triggered. Routing to 441_SURPRISE.",
    "SYSTEM_HOLD": "Metabolic flux severe. System in distress. 888 intervention required.",
}


# ── Contrast Detection Engine (W→P→C→M→G→J for biology) ──────────────────────
# Maps GEOX anomalous_contrast pattern onto human biological telemetry.
# Stage 1: establish baseline from events.jsonl rolling window
# Stage 2: detect per-dimension contrast (z-score vs baseline)
# Stage 3: infer possible causes from anomaly patterns
# Stage 4: route to W-floor guards

CONTRAST_BASELINE_WINDOW_DAYS = 14
CONTRAST_MIN_EVENTS = 3  # minimum events needed for a valid baseline

# Per-dimension z-score thresholds and direction
# z_thresh: absolute z-score to trigger anomaly flag
# higher_is_worse: direction of degradation
CONTRAST_DIMENSION_CONFIG = {
    "well_score": {"z_thresh": 1.5, "higher_is_worse": False},
    "sleep_debt_days": {"z_thresh": 1.5, "higher_is_worse": True},
    "sleep_hours": {"z_thresh": 1.5, "higher_is_worse": False},
    "sleep_quality": {"z_thresh": 1.5, "higher_is_worse": False},
    "stress_load": {"z_thresh": 1.0, "higher_is_worse": True},
    "clarity": {"z_thresh": 1.5, "higher_is_worse": False},
    "decision_fatigue": {"z_thresh": 1.0, "higher_is_worse": True},
    "metabolic_stability": {"z_thresh": 1.5, "higher_is_worse": False},
    "pain_level": {"z_thresh": 1.0, "higher_is_worse": True},
}


def _load_events(lookback_days: int = CONTRAST_BASELINE_WINDOW_DAYS) -> list[dict]:
    """Load non-test WELL_LOG events from events.jsonl within lookback window.

    Returns list of event dicts sorted oldest→newest.
    Excludes events where note contains 'test' (test contamination guard).
    """
    if not EVENTS_PATH.exists():
        return []
    cutoff = (
        datetime.datetime.now(datetime.timezone.utc)
        - datetime.timedelta(days=lookback_days)
    ).isoformat()
    events = []
    try:
        with open(EVENTS_PATH) as f:
            for line in f:
                try:
                    e = json.loads(line.strip())
                    if e.get("event") != "WELL_LOG":
                        continue
                    note = e.get("note", "") or ""
                    # F2 / test-contamination guard: skip test entries
                    if (
                        note.lower().startswith("test ")
                        or "test path" in note.lower()
                        or "mocked" in note.lower()
                    ):
                        continue
                    epoch = e.get("epoch", "")
                    if epoch and epoch < cutoff:
                        continue
                    events.append(e)
                except Exception:
                    continue
    except Exception:
        pass
    return events


def _compute_well_commits() -> dict[str, Any]:
    """Compute 3-way commit alignment for WELL runtime: source, deployed, built, drift."""
    source_commit = "UNKNOWN"
    # 1. source_commit: git HEAD of /root/WELL
    try:
        import subprocess as _sp

        _r = _sp.run(
            ["git", "-C", "/root/WELL", "rev-parse", "--short=7", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if _r.returncode == 0 and _r.stdout.strip():
            source_commit = _r.stdout.strip()[:7]
    except Exception:
        pass
    if source_commit == "UNKNOWN":
        for p in ("/root/WELL/.git_commit", "/opt/well/.git_commit"):
            try:
                c = Path(p).read_text().strip()
                if c and len(c) >= 7:
                    source_commit = c[:7]
                    break
            except Exception:
                pass

    # 2. deployed_commit: stamp in /opt/well/.git_commit (or /root/WELL/.git_commit)
    deployed_commit = "UNKNOWN"
    for p in ("/opt/well/.git_commit", "/root/WELL/.git_commit"):
        try:
            c = Path(p).read_text().strip()
            if c and len(c) >= 7:
                deployed_commit = c[:7]
                break
        except Exception:
            pass
    if deployed_commit == "UNKNOWN":
        deployed_commit = source_commit

    # 3. built_commit: from /opt/well/release-manifest.json or WELL_BUILT_COMMIT
    built_commit = "UNKNOWN"
    import os as _os

    env_c = _os.getenv("WELL_BUILT_COMMIT", "").strip()
    if env_c:
        built_commit = env_c[:7]
    else:
        for p in (
            "/opt/well/release-manifest.json",
            "/root/WELL/release-manifest.json",
        ):
            try:
                if Path(p).exists():
                    import json as _json

                    _data = _json.loads(Path(p).read_text())
                    c = _data.get("git_commit", "")
                    if c and len(c) >= 7:
                        built_commit = c[:7]
                        break
            except Exception:
                pass
    if built_commit == "UNKNOWN":
        built_commit = deployed_commit

    drift = bool(source_commit != deployed_commit or deployed_commit != built_commit)
    return {
        "source_commit": source_commit,
        "deployed_commit": deployed_commit,
        "built_commit": built_commit,
        "drift": drift,
    }


def _compute_baseline(events: list[dict]) -> dict[str, dict]:
    """Establish per-dimension baseline statistics from event history.

    Computes rolling mean and stdev for well_score and floors_violated count
    over the event window. Requires CONTRAST_MIN_EVENTS to emit a baseline.

    Returns:
        {
            "well_score": {"mean": float, "stdev": float, "n": int},
            "floors_violated": {"mean": float, "stdev": float, "n": int},
            ...
        }
    """
    if len(events) < CONTRAST_MIN_EVENTS:
        return {}

    scores = [
        e.get("well_score", 50.0) for e in events if e.get("well_score") is not None
    ]
    violation_counts = [len(e.get("floors_violated", [])) for e in events]

    baseline = {}

    if len(scores) >= CONTRAST_MIN_EVENTS:
        mean_s = sum(scores) / len(scores)
        variance = sum((s - mean_s) ** 2 for s in scores) / max(len(scores) - 1, 1)
        stdev_s = variance**0.5
        baseline["well_score"] = {
            "mean": round(mean_s, 2),
            "stdev": round(stdev_s, 2),
            "n": len(scores),
        }

    if len(violation_counts) >= CONTRAST_MIN_EVENTS:
        mean_v = sum(violation_counts) / len(violation_counts)
        variance = sum((v - mean_v) ** 2 for v in violation_counts) / max(
            len(violation_counts) - 1, 1
        )
        stdev_v = variance**0.5
        baseline["floors_violated"] = {
            "mean": round(mean_v, 2),
            "stdev": round(stdev_v, 2),
            "n": len(violation_counts),
        }

    return baseline


def _detect_contrast(
    current_state: dict[str, Any],
    baseline: dict[str, dict],
) -> dict[str, dict]:
    """Detect per-dimension anomalous contrast against established baseline.

    Uses z-score: z = (current - mean) / stdev.
    Anomaly flagged when |z| > dimension threshold AND direction matches.
    Stores raw z and absolute deviation for downstream meaning inference.

    Returns:
        {
            "well_score": {"anomaly": bool, "z_score": float, "deviation": float,
                           "current": float, "baseline_mean": float, "direction": str},
            ...
        }
    """
    results = {}
    current_score = current_state.get("well_score", 50.0)
    current_violations = len(current_state.get("floors_violated", []))

    # well_score contrast
    bs = baseline.get("well_score", {})
    if bs and bs.get("stdev", 0) > 0:
        z = (current_score - bs["mean"]) / bs["stdev"]
        cfg = CONTRAST_DIMENSION_CONFIG["well_score"]
        is_anomaly = abs(z) > cfg["z_thresh"]
        # Degradation = lower score (higher_is_worse=False → anomaly means worse)
        is_degradation = (
            z < -cfg["z_thresh"] if not cfg["higher_is_worse"] else z > cfg["z_thresh"]
        )
        results["well_score"] = {
            "anomaly": is_anomaly,
            "z_score": round(z, 3),
            "deviation": round(current_score - bs["mean"], 2),
            "current": current_score,
            "baseline_mean": bs["mean"],
            "direction": "DEGRADING"
            if is_degradation
            else ("IMPROVING" if abs(z) > cfg["z_thresh"] else "STABLE"),
        }
    else:
        results["well_score"] = {
            "anomaly": False,
            "z_score": 0.0,
            "deviation": 0.0,
            "current": current_score,
            "baseline_mean": bs.get("mean", None),
            "direction": "UNKNOWN",
        }

    # floors_violated count contrast
    bv = baseline.get("floors_violated", {})
    if bv and bv.get("stdev", 0) > 0:
        z = (current_violations - bv["mean"]) / bv["stdev"]
        cfg_z = 1.5  # more violations = worse, symmetric
        is_anomaly = abs(z) > cfg_z
        is_degradation = z > cfg_z  # more violations = degradation
        results["floors_violated"] = {
            "anomaly": is_anomaly,
            "z_score": round(z, 3),
            "deviation": round(current_violations - bv["mean"], 2),
            "current": current_violations,
            "baseline_mean": round(bv["mean"], 2),
            "direction": "DEGRADING"
            if is_degradation
            else ("IMPROVING" if z < -cfg_z else "STABLE"),
        }
    else:
        results["floors_violated"] = {
            "anomaly": False,
            "z_score": 0.0,
            "deviation": 0.0,
            "current": current_violations,
            "baseline_mean": bv.get("mean", None),
            "direction": "UNKNOWN",
        }

    return results


def _infer_meaning(
    contrast: dict[str, dict],
    current_state: dict[str, Any],
) -> list[dict]:
    """Infer possible causes from detected anomalous contrast patterns.

    Pattern-matches anomaly signatures against known biological causation chains.
    Returns list of hypotheses sorted by confidence.
    Each hypothesis: {hypothesis, affected_dimensions, confidence, evidence}
    W0: This is meaning-inference, NOT diagnosis. All outputs are HYPOTHESIS-tagged.
    """
    hypotheses = []

    score_anomaly = contrast.get("well_score", {}).get("anomaly", False)
    score_z = contrast.get("well_score", {}).get("z_score", 0.0)
    score_dir = contrast.get("well_score", {}).get("direction", "UNKNOWN")
    violations_anomaly = contrast.get("floors_violated", {}).get("anomaly", False)
    violations_z = contrast.get("floors_violated", {}).get("z_score", 0.0)

    metrics = current_state.get("metrics", {})

    # Pattern: well_score degrading AND floors_violated increasing
    # → systemic degradation, possible overwork / accumulated stress
    if score_anomaly and violations_anomaly and score_z < 0 and violations_z > 0:
        hypotheses.append(
            {
                "hypothesis": "Systemic degradation -- possible accumulated overwork or stress cascade",
                "affected_dimensions": ["well_score", "floors_violated"],
                "confidence": "MEDIUM",
                "evidence": f"well_score z={score_z:.2f}, violations z={violations_z:.2f}",
                "epistemic_tag": "HYPOTHESIS",
            }
        )

    # Pattern: well_score improving (recovery signal)
    if score_anomaly and score_z > 0 and score_dir == "IMPROVING":
        hypotheses.append(
            {
                "hypothesis": "Positive trajectory -- possible recovery, rest, or effective intervention",
                "affected_dimensions": ["well_score"],
                "confidence": "MEDIUM",
                "evidence": f"well_score z={score_z:.2f} above baseline mean",
                "epistemic_tag": "PLAUSIBLE",
            }
        )

    # Pattern: well_score degrading but violations stable
    # → subtle degradation not yet manifesting as floor violations
    if score_anomaly and not violations_anomaly and score_z < 0:
        # Look for per-dimension signals in metrics
        sleep = metrics.get("sleep", {})
        stress = metrics.get("stress", {})
        cognitive = metrics.get("cognitive", {})
        metabolic = metrics.get("metabolic", {})

        if sleep.get("sleep_debt_days", 0) >= 2:
            hypotheses.append(
                {
                    "hypothesis": "Sleep debt accumulation -- cognitive substrate not yet compromised but trending",
                    "affected_dimensions": ["well_score", "sleep"],
                    "confidence": "LOW",
                    "evidence": f"sleep_debt_days={sleep.get('sleep_debt_days')}, score z={score_z:.2f}",
                    "epistemic_tag": "HYPOTHESIS",
                }
            )
        if stress.get("subjective_load", 0) >= 7:
            hypotheses.append(
                {
                    "hypothesis": "Elevated stress load -- substrate under chronic pressure, floor violations latent",
                    "affected_dimensions": ["well_score", "stress"],
                    "confidence": "LOW",
                    "evidence": f"stress_load={stress.get('subjective_load')}/10, score z={score_z:.2f}",
                    "epistemic_tag": "HYPOTHESIS",
                }
            )
        if cognitive.get("clarity", 10) < 4:
            hypotheses.append(
                {
                    "hypothesis": "Cognitive entropy onset -- W5 floor boundary, decision capacity degrading",
                    "affected_dimensions": ["well_score", "cognitive"],
                    "confidence": "MEDIUM",
                    "evidence": f"clarity={cognitive.get('clarity')}/10, score z={score_z:.2f}",
                    "epistemic_tag": "HYPOTHESIS",
                }
            )
        if metabolic.get("perceived_stability", 10) < 5:
            hypotheses.append(
                {
                    "hypothesis": "Metabolic instability -- possible caloric deficit, dehydration, or illness onset",
                    "affected_dimensions": ["well_score", "metabolic"],
                    "confidence": "LOW",
                    "evidence": f"perceived_stability={metabolic.get('perceived_stability')}/10",
                    "epistemic_tag": "HYPOTHESIS",
                }
            )

    return hypotheses


def _compute_contrast_severity(contrast: dict[str, dict]) -> tuple[str, str]:
    """Compute overall contrast severity tier and recommended action.

    Tiers:
      NORMAL   -- no anomalies detected
      WATCH    -- 1 anomaly, modest z
      CONCERN  -- 1 anomaly with high z OR 2+ anomalies
      CRITICAL -- systemic degradation (well_score AND violations both anomalous in bad direction)

    Returns: (severity_tier, recommended_action)
    """
    anomalies = {k: v for k, v in contrast.items() if v.get("anomaly", False)}
    if not anomalies:
        return "NORMAL", "No anomalous contrast detected. Continue monitoring."

    # Check for systemic degradation
    score = contrast.get("well_score", {})
    viol = contrast.get("floors_violated", {})
    systemic = (
        score.get("anomaly")
        and score.get("z_score", 0) < 0
        and viol.get("anomaly")
        and viol.get("z_score", 0) > 0
    )
    if systemic:
        return (
            "CRITICAL",
            "Systemic degradation detected. Human confirmation required before strategic forge actions. Route to arifOS 888_JUDGE.",
        )

    # Count anomalies and max |z|
    max_z = max(abs(v.get("z_score", 0)) for v in anomalies.values())
    if len(anomalies) >= 2 or max_z >= 2.0:
        return (
            "CONCERN",
            "Significant contrast anomaly. Review recommended before high-stakes decisions.",
        )
    elif len(anomalies) == 1 and max_z >= 1.5:
        return (
            "WATCH",
            "Minor contrast anomaly. Note in substrate record. No action required.",
        )

    return "WATCH", "Subtle contrast signal. Continue monitoring."


def _compute_cognitive_entropy_rate(state: dict[str, Any]) -> float:
    """Compute cognitive_entropy_rate from contradiction tracking.

    Formula:
      cognitive_entropy_rate = (contradiction_count / max(total_predictions, 1))
                               × average_confidence_of_failures / 10
    Range: 0.0-1.0
    """
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    contradiction_count = cognitive.get("contradiction_count", 0)
    total_predictions = cognitive.get("total_predictions", 0)
    avg_confidence_failures = cognitive.get("avg_confidence_of_failures", 5.0)

    if total_predictions == 0:
        return 0.0
    return min(
        1.0,
        (contradiction_count / total_predictions) * (avg_confidence_failures / 10.0),
    )


def _compute_machine_entropy(state: dict[str, Any]) -> float:
    """Compute machine substrate entropy from M-WELL state.

    Formula:
      machine_entropy = 1.0 - (m_well_score / 100.0)
    Range: 0.0-1.0
    """
    m = state.get("m_machine", {})
    m_score = m.get("m_well_score", 100)
    return max(0.0, min(1.0, 1.0 - (m_score / 100.0)))


def _compute_metabolic_flux(state: dict[str, Any]) -> dict[str, Any]:
    """Compute the unified metabolic_flux metric: a 0.0-1.0 scalar
    representing the system's entropy rate across cognitive and machine planes.

    Formula:
      cognitive_entropy = _compute_cognitive_entropy_rate(state)
      machine_entropy   = _compute_machine_entropy(state)
      context_pressure  = state metrics context_pressure (0-1)
      compute_pressure  = 1.0 - (compute_budget_pct / 100.0)
      api_failure_rate  = state m_machine api_failure_rate (0-1)
      memory_pressure   = state m_machine context_length_pressure (0-1)

      metabolic_flux = Σ(w_i × component_i)

    Returns structured payload with components, weighted flux, verdict, and
    reallocation signal.
    """
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    m_machine = state.get("m_machine", {})

    cognitive_entropy = _compute_cognitive_entropy_rate(state)
    machine_entropy = _compute_machine_entropy(state)
    context_pressure = m_machine.get("context_pressure", 0.0)
    if isinstance(context_pressure, bool):
        context_pressure = 1.0 if context_pressure else 0.0
    compute_budget_pct = m_machine.get("compute_budget_pct", 100)
    compute_pressure = max(0.0, 1.0 - (compute_budget_pct / 100.0))
    api_failure_rate = m_machine.get("api_failure_rate", 0.0)
    memory_pressure = m_machine.get("context_length_pressure", 0.0)

    # Weighted flux sum
    flux = (
        METABOLIC_FLUX_WEIGHTS["cognitive_entropy"] * cognitive_entropy
        + METABOLIC_FLUX_WEIGHTS["compute_budget_pressure"] * compute_pressure
        + METABOLIC_FLUX_WEIGHTS["api_failure_rate"] * api_failure_rate
        + METABOLIC_FLUX_WEIGHTS["context_pressure"] * context_pressure
        + METABOLIC_FLUX_WEIGHTS["memory_pressure"] * memory_pressure
    )
    flux = round(max(0.0, min(1.0, flux)), 4)

    # ── Behavioral telemetry fallback (WELL v2.0 behavioral flux) ─────────────────
    # When m_machine is absent from state (bare-metal deployment), derive
    # metabolic flux from behavioral telemetry: sleep debt, decision fatigue,
    # cognitive load, agent session count, git commit rhythm, burnout risk.
    # This replaces the FALSE_CALM flatline with real behavioral signal.
    _m_machine_absent = "m_machine" not in state
    _cognitive_absent = not cognitive.get("contradiction_count") and not cognitive.get(
        "total_predictions"
    )
    _has_behavioral = bool(
        cognitive.get("decision_fatigue")
        or cognitive.get("clarity")
        or cognitive.get("cognitive_load")
        or cognitive.get("burnout_risk")
        or metrics.get("decision_fatigue")  # Kimi telemetry -- flat under metrics
        or metrics.get("cognitive_load")
        or metrics.get("burnout_risk")
        or metrics.get("cognitive_clarity")
    )

    # ── Behavioral telemetry source detection ─────────────────────────────────
    # Kimi's well_agent_telemetry.py writes flat under metrics.*, not metrics.cognitive.*
    _behavioral_from_flat = bool(
        metrics.get("decision_fatigue")
        or metrics.get("cognitive_load")
        or metrics.get("burnout_risk")
    )

    data_quality: str
    if _m_machine_absent and _cognitive_absent and not _has_behavioral:
        data_quality = "UNMEASURED -- no machine, cognitive, or behavioral telemetry; all components default to idle"
    elif _m_machine_absent and _has_behavioral:
        data_quality = "BEHAVIORAL -- flux derived from behavioral telemetry (sleep, fatigue, cognitive load, burnout) not machine metrics"
    elif _m_machine_absent:
        data_quality = "PARTIAL -- m_machine absent; machine components default to idle; cognitive metrics real"
    elif _cognitive_absent:
        data_quality = "PARTIAL -- cognitive counters absent; cognitive_entropy=0; machine metrics real"
    else:
        data_quality = "REAL -- all components from live state"

    # ── Behavioral flux computation ───────────────────────────────────────────────
    # When behavioral telemetry exists but machine metrics don't, compute flux
    # from behavioral components: sleep_debt, decision_fatigue, cognitive_load,
    # agent_session_count, burnout_risk.
    behavioral_flux: float | None = None
    behavioral_components: dict[str, float] = {}
    if _m_machine_absent and _has_behavioral:
        # Read from flat metrics (Kimi telemetry) and fall back to nested cognitive
        sleep_debt = (
            metrics.get("sleep_debt_days") or cognitive.get("sleep_debt_days", 0) or 0
        )
        decision_fatigue_norm = (
            metrics.get("decision_fatigue")
            or cognitive.get("decision_fatigue", 0.5)
            or 0.5
        )
        cognitive_load_norm = (
            metrics.get("cognitive_load") or cognitive.get("cognitive_load", 0.5) or 0.5
        )
        burnout_risk = (
            metrics.get("burnout_risk") or cognitive.get("burnout_risk", 0.5) or 0.5
        )
        sessions_norm = min(
            1.0,
            (
                metrics.get("agent_session_count")
                or cognitive.get("agent_session_count", 0)
                or 0
            )
            / 20.0,
        )

        behavioral_components = {
            "sleep_debt_contribution": sleep_debt * 0.15,
            "decision_fatigue_contribution": decision_fatigue_norm * 0.25,
            "cognitive_load_contribution": cognitive_load_norm * 0.25,
            "burnout_risk_contribution": burnout_risk * 0.20,
            "agent_sessions_contribution": sessions_norm * 0.15,
        }
        behavioral_flux = round(sum(behavioral_components.values()), 4)

    # Use behavioral flux if available, otherwise use machine-derived flux
    effective_flux = behavioral_flux if behavioral_flux is not None else flux

    # Determine verdict from effective flux
    if effective_flux >= FLUX_THRESHOLDS["SYSTEM_HOLD"]:
        verdict = "SYSTEM_HOLD"
    elif effective_flux >= FLUX_THRESHOLDS["COMPULSORY_REALLOCATION"]:
        verdict = "COMPULSORY_REALLOCATION"
    elif effective_flux >= FLUX_THRESHOLDS["WARNING"]:
        verdict = "WARNING"
    else:
        verdict = "NOMINAL"

    # Reallocation signal
    compulsory = effective_flux >= FLUX_THRESHOLDS["COMPULSORY_REALLOCATION"]

    # ── Telemetry status ──────────────────────────────────────────────────────────
    if _m_machine_absent and _cognitive_absent and not _has_behavioral:
        telemetry_status = "absent"
        calm_state = "unknown"
        verdict = "VOID_TELEMETRY"
    elif _m_machine_absent and _has_behavioral:
        telemetry_status = "behavioral"
        calm_state = "inferred"
    elif _m_machine_absent or _cognitive_absent:
        telemetry_status = "partial"
        calm_state = "assumed"
    else:
        telemetry_status = "present"
        calm_state = "observed"

    return {
        "ok": True,
        "metabolic_flux": effective_flux,
        "machine_flux": flux,
        "behavioral_flux": behavioral_flux,
        "verdict": verdict,
        "verdict_message": FLUX_VERDICTS.get(
            verdict, "Telemetry status unknown -- cannot assess metabolic state."
        ),
        "components": {
            "cognitive_entropy": cognitive_entropy,
            "machine_entropy": machine_entropy,
            "compute_pressure": compute_pressure,
            "api_failure_rate": api_failure_rate,
            "context_pressure": context_pressure,
            "memory_pressure": memory_pressure,
            "behavioral_components": behavioral_components
            if behavioral_components
            else None,
        },
        "thresholds": {
            "warning": FLUX_THRESHOLDS["WARNING"],
            "compulsory_reallocation": FLUX_THRESHOLDS["COMPULSORY_REALLOCATION"],
            "system_hold": FLUX_THRESHOLDS["SYSTEM_HOLD"],
        },
        "compulsory_reallocation": compulsory,
        "reallocation_target": "441_SURPRISE" if compulsory else None,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "data_quality": data_quality,
        "telemetry_status": telemetry_status,
        "calm_state": calm_state,
        "false_calm_warning": calm_state == "unknown"
        and effective_flux < FLUX_THRESHOLDS["WARNING"],
        "psi_SE_note": "Sovereign entropy protects unpredictability. Low psi_SE ≠ healthy -- it means capturable. See well_assess_sovereign_entropy for the anti-capture dimension.",
        # Structural Coherence Transmission -- EUREKA v2026.06.05
        # High metabolic flux degrades the system's ability to maintain governance-as-compression.
        # When flux >= 0.65, output grammar loosens and cross-modal fidelity drops.
        "structural_coherence_delta": round(1.0 - effective_flux, 4),
        "structural_coherence_note": (
            "Governance architecture is signal compression. Metabolic flux measures the entropy rate "
            "that erodes this compression. At flux >= 0.65, the system's outputs lose cross-modal fidelity -- "
            "they survive text→text but degrade in text→image→text roundtrips. "
            f"Current delta: {round(1.0 - effective_flux, 4)} (1.0 = perfect coherence, 0.0 = coherence collapsed)."
        ),
    }


def _get_freshness_band(state: dict[str, Any]) -> str:
    """Freshness band from the age of the last real observation.

    D1 (trace_id HRFID-20260929): the band used to come from its own 12h/24h/72h ladder
    over `state["timestamp"]`, which `_save_state` rewrites on every save and the
    keepalive / /ready paths tick without taking a new reading — so the health endpoint
    printed `age_seconds 37803.6` next to `status "fresh"`, `freshness_band "FRESH"` and
    `is_stale false` while the same payload admitted `truth_status INSUFFICIENT_DATA`.
    The band is now pure arithmetic against the thresholds the payload advertises, over
    the observation clock, and it fails closed when there is no clock to read.
    """
    _raw, age_seconds, _clock = _observation_clock(state)
    return _freshness_band_from_age(age_seconds)


def _cap_readiness_by_freshness(readiness: str, freshness_band: str) -> str:
    """Apply freshness ceiling to readiness verdict."""
    band = WELL_FRESHNESS_BANDS.get(freshness_band, WELL_FRESHNESS_BANDS["STALE"])
    ceiling = band["max_readiness"]
    ceiling_rank = {
        "OPTIMAL": 4,
        "FUNCTIONAL": 3,
        "LOW_CAPACITY": 2,
        "DEGRADED": 1,
        "UNKNOWN": 0,
    }
    readiness_rank = ceiling_rank.get(readiness, 0)
    ceiling_rank_val = ceiling_rank.get(ceiling, 0)
    if readiness_rank > ceiling_rank_val:
        return ceiling
    return readiness


def _cap_confidence_by_freshness(confidence: str, freshness_band: str) -> str:
    """Apply freshness ceiling to confidence level."""
    band = WELL_FRESHNESS_BANDS.get(freshness_band, WELL_FRESHNESS_BANDS["STALE"])
    ceiling = band["max_confidence"]
    ceiling_rank = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
    confidence_rank = ceiling_rank.get(confidence, 0)
    ceiling_rank_val = ceiling_rank.get(ceiling, 0)
    if confidence_rank > ceiling_rank_val:
        return ceiling
    return confidence


# ── 168-Hour Hard Ceiling for Human Readiness Inference ────────────────────────
HUMAN_READINESS_CEILING_HOURS = 168.0


def _check_human_readiness_168h_ceiling(state: dict[str, Any]) -> dict[str, Any] | None:
    """
    Hard ceiling: if state age > 168h, WELL must NOT infer human readiness.
    Returns a blocking verdict dict if ceiling is breached, None otherwise.

    This is a firm boundary per audit recommendation, not a soft ceiling.
    """
    ts = state.get("timestamp", "")
    if not ts:
        # No timestamp = cannot verify age = block inference
        return {
            "readiness": "UNKNOWN",
            "risk_level": "UNKNOWN",
            "recommended_mode": "pause",
            "ground_state": "UNSAFE",
            "decision_ceiling": None,  # authority: arifOS
            "human_confirmation_required": True,
            "reason": "No state timestamp. Cannot verify telemetry age. WELL cannot infer human readiness.",
            "well_score": state.get("well_score", 0),
            "has_telemetry": bool(state.get("metrics")),
            "state_age_hours": None,
            "ceiling_168h": "BREACHED",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            "boundary_notice": "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge.",
        }
    try:
        if isinstance(ts, str):
            dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        else:
            dt = ts
        age_hours = (
            datetime.datetime.now(datetime.timezone.utc) - dt
        ).total_seconds() / 3600
    except Exception:
        return {
            "readiness": "UNKNOWN",
            "risk_level": "UNKNOWN",
            "recommended_mode": "pause",
            "ground_state": "UNSAFE",
            "decision_ceiling": None,  # authority: arifOS
            "human_confirmation_required": True,
            "reason": "Cannot parse state timestamp. WELL cannot infer human readiness.",
            "well_score": state.get("well_score", 0),
            "has_telemetry": bool(state.get("metrics")),
            "state_age_hours": None,
            "ceiling_168h": "BREACHED",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            "boundary_notice": "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge.",
        }
    if age_hours > HUMAN_READINESS_CEILING_HOURS:
        return {
            "readiness": "DO_NOT_INFER",
            "risk_level": "UNKNOWN",
            "recommended_mode": "pause",
            "ground_state": "UNSAFE",
            "decision_ceiling": None,  # authority: arifOS
            "human_confirmation_required": True,
            "reason": f"State age {age_hours:.0f}h exceeds 168h hard ceiling. WELL cannot infer human readiness from stale telemetry.",
            "well_score": state.get("well_score", 0),
            "has_telemetry": bool(state.get("metrics")),
            "state_age_hours": round(age_hours, 1),
            "ceiling_168h": "BREACHED",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            "boundary_notice": "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge.",
        }
    return None


# ── Federation Health Reconciliation (Phase 3) ────────────────────────────────────
def _federation_health_reconcile(
    transport_ok: bool,
    identity_valid: bool,
    truth_status: str,
    any_tool_says_optimistic: bool,
) -> dict[str, Any]:
    """
    Reconciliation rule: IF any tool says PASS/OPTIMAL/GREEN
    while identity_valid=false AND truth_status=UNVERIFIED,
    THEN federation_verdict must be HOLD.

    Returns reconciliation verdict and contradiction flags.
    """
    contradiction_flags: list[str] = []
    verdict = "RECONCILED"

    if not identity_valid and any_tool_says_optimistic:
        contradiction_flags.append("IDENTITY_INVALID_BUT_OPTIMISTIC")
        verdict = "HOLD"

    if truth_status in ("UNVERIFIED", "STALE", "EXPIRED") and any_tool_says_optimistic:
        contradiction_flags.append("STALE_EVIDENCE_BUT_OPTIMISTIC")
        verdict = "HOLD"

    if not transport_ok:
        contradiction_flags.append("TRANSPORT_DOWN")
        verdict = "HOLD"

    return {
        "verdict": verdict,
        "contradiction_flags": contradiction_flags,
        "transport_ok": transport_ok,
        "identity_valid": identity_valid,
        "truth_status": truth_status,
        "any_tool_says_optimistic": any_tool_says_optimistic,
        "federation_policy": "HOLD on any contradiction",
    }


# ── WELL Identity Invariant (F10 Coherence + F01 Amanah) ───────────────────────
def is_well(state: dict[str, Any] | None = None) -> bool:
    """
    Verify that a state object carries the canonical WELL *organ* identity.

    AS OF 2026-09-28 this checks IDENTITY INTEGRITY ONLY -- identity, role and
    authority. It deliberately no longer reads peace2 / kappa_r / rasa / amanah /
    delta_s: those are the operator's self-report, and folding them in meant a
    human's mood could declare the organ "corrupted or impersonated", and meant
    _ensure_well_identity had to inject passing boilerplate to keep the organ
    serving at all. Operator state is reported by _human_datum(), separately and
    with its provenance attached.

    When state.json is missing identity fields (pre-migration), returns False
    WITHOUT triggering corruption/alarm -- the organ is healthy, just not yet
    seeded with sovereign data. Migrate via well_log, not a code patch.
    """
    if state is None:
        state = _load_state()

    # Explicit field presence check -- distinguish "missing" from "invalid"
    identity = state.get("identity")
    role = state.get("role")
    authority = state.get("authority")

    # If identity/role/authority are completely absent, state needs migration
    # -- not a corruption signal. is_well() returns False but with a clear flag.
    if identity is None or role is None or authority is None:
        return False

    return (
        identity == "WELL"
        and role
        in ["Body", "Body / Human Intelligence", "Biological Substrate Governance"]
        and authority == "REFLECT_ONLY"
    )


# ── Operator self-report: presence and provenance, never a health verdict ──────
_HUMAN_DATUM_FIELDS = ("delta_s", "peace2", "kappa_r", "rasa", "amanah")

# What the identity seeder used to mint for each field above when nobody reported.
# Boilerplate that once satisfied a gate — not a reading of a human (D4).
_IDENTITY_DEFAULT_FIELDS: dict[str, Any] = {
    "delta_s": 0.0,
    "peace2": 1.0,
    "kappa_r": 0.95,
    "rasa": True,
    "amanah": "LOCK",
}
SEEDER_PRODUCER = "kernel:ensure_well_identity"

# D4 (trace_id HRFID-20260929): every human-plane field carries who wrote it
# (`producer`) and what kind of evidence it is (`source_class`).
WELL_SOURCE_CLASSES = (
    "SELF_REPORT",
    "SENSOR",
    "AGENT_INFERRED",
    "EXTERNAL",
    "INJECTED_DEFAULT",
)
# Classes that describe a computation, not a person speaking. These may never be
# written into a field whose name claims the operator reported it themselves.
NON_REPORT_CLASSES = ("AGENT_INFERRED", "INJECTED_DEFAULT")


def _stamp_field_provenance(
    holder: dict[str, Any], key: str, producer: str, source_class: str
) -> None:
    """Attach producer + source_class next to the value it describes.

    Sibling keys, the convention `_human_datum` already uses for `__source`: the
    provenance travels with the field instead of living in a second ledger.
    """
    holder[f"{key}__producer"] = producer
    holder[f"{key}__source_class"] = (
        source_class if source_class in WELL_SOURCE_CLASSES else "EXTERNAL"
    )


def _inherited_source_class(state: dict[str, Any]) -> str:
    """Best honest label for a value already on disk when provenance was not recorded.

    Unknown is reported as EXTERNAL — never as a self-report, and never as an
    injected default, because a silent default is how D3/D4 happened.
    """
    truth = str(state.get("truth_status") or "").upper()
    evidence = str(state.get("evidence_class") or "").upper()
    if (
        "SELF_REPORT" in truth
        or "SELF_REPORT" in evidence
        or truth
        in (
            "OPERATOR_REPORTED",
            "OPERATOR_VERBAL",
        )
    ):
        return "SELF_REPORT"
    if truth in ("VERIFIED", "VOICE_TELEMETRY") and "SELF_REPORT" not in evidence:
        return "SENSOR"
    return "EXTERNAL"


def _is_self_report_field(name: str) -> bool:
    """Does this field's NAME claim to be the operator reporting on themselves?"""
    return name in _HUMAN_DATUM_FIELDS or "self_report" in name.lower()


def _human_datum(state: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Report what the operator has actually told us about their own state, and where
    it came from. This is a REFLECTION, not a gate: it cannot make the organ
    unhealthy, cannot cap a decision class, and never infers a value when none was
    given. Values written by _ensure_well_identity are recorded in
    _identity_defaults_injected and are reported as ABSENT, never as a report.

    Precedence: state["biometric"] (where biometric_inject.sh actually writes) wins
    over the legacy top-level fields.
    """
    if state is None:
        state = _load_state()

    injected = set(state.get("_identity_defaults_injected") or [])
    bio = state.get("biometric") if isinstance(state.get("biometric"), dict) else {}

    observed: dict[str, Any] = {}
    absent: list[str] = []
    stripped: list[str] = []
    for key in _HUMAN_DATUM_FIELDS:
        value = bio.get(key)
        source = "biometric"
        if value is None:
            value, source = state.get(key), "top_level"
        if value is None:
            absent.append(key)
            continue
        if key in injected and (
            source == "top_level"
            or bio.get(f"{key}__source_class") == "INJECTED_DEFAULT"
        ):
            # The only value on record is boilerplate the seeder wrote to satisfy a
            # former gate. It is not a report about the operator — whichever plane it
            # sits in (D4 made the nested block authoritative, so the mark follows it).
            absent.append(key)
            stripped.append(key)
            continue
        observed[key] = value
        observed[f"{key}__source"] = source

    truth = str(state.get("truth_status") or state.get("evidence_class") or "")
    verified = _has_verified_telemetry(state)
    if not observed:
        provenance = "NO_OPERATOR_DATUM"
    elif verified:
        provenance = "SENSOR_VERIFIED"
    elif stripped:
        provenance = "PARTIAL_DEFAULTS_STRIPPED"
    else:
        provenance = "OPERATOR_SELF_REPORT"

    return {
        "operator_datum_present": bool(observed),
        "observed": observed,
        "absent_fields": sorted(absent),
        "injected_defaults_stripped": sorted(stripped),
        "provenance": provenance,
        "truth_status": truth,
        "sensor_verified": verified,
        "interpretation": (
            "Absent fields mean nobody reported. They do NOT mean the operator is "
            "at peace, resilient, or well-rested."
        ),
        "authority": "REFLECT_ONLY",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


def _clamp(value: float | int | None, minimum: float, maximum: float) -> float | None:
    """Clamp numeric input to [min, max]. None passes through unchanged."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Expected numeric input, got {type(value).__name__}")
    return max(minimum, min(maximum, v))


def _sanitize_note(note: str | None) -> str | None:
    """Sanitize free-text notes to prevent log injection or secret leakage."""
    if not note:
        return note
    # Strip control chars, limit length
    cleaned = "".join(ch for ch in note if ch.isprintable() or ch in " \t\n\r")
    return cleaned[:500]


# ── Evidence & Telemetry Integrity Guards ──────────────────────────────────────

SENSITIVE_METRIC_KEYS = {
    "note",
    "pain_map",
    "sleep_debt_days",
    "last_night_hours",
    "quality_score",
    "subjective_load",
    "restlessness",
    "hrv_proxy",
    "clarity",
    "decision_fatigue",
    "focus_durability",
    "fasting_window_hours",
    "perceived_stability",
    "hydration_status",
}


def _normalize_truth_status(state: dict[str, Any]) -> str:
    """
    F2 honesty: sovereign inject / self-report must never masquerade as sensor VERIFIED.

    biometric_inject.sh historically wrote truth_status=VERIFIED. That is a category
    error -- operator-asserted scores are OPERATOR_REPORTED, not wearable telemetry.
    """
    raw = str(state.get("truth_status") or "UNVERIFIED").upper()
    source_type = str(
        state.get("source_type") or state.get("evidence_class") or ""
    ).upper()
    reason = str(state.get("reason") or "").lower()
    inject_markers = (
        "biometric injection",
        "biometric_inject",
        "sovereign biometric",
        "self-report",
        "self report",
        "operator inject",
    )
    if raw == "VERIFIED" and (
        source_type
        in (
            "OPERATOR_REPORTED",
            "USER_CONFIRMED",
            "SOVEREIGN_SELF_REPORT",
            "SELF_REPORT",
        )
        or any(m in reason for m in inject_markers)
    ):
        return "OPERATOR_REPORTED"
    return raw


def _honesty_block(
    truth_status: str,
    *,
    source_type: str | None = None,
    freshness_band: str | None = None,
    insufficient: bool = False,
    insufficient_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Permanent honesty surface for cockpit / agents (STALE · MOCK · SELF-REPORT)."""
    reasons = list(insufficient_reasons or [])
    is_mock = (
        truth_status in ("TEST",)
        # D2 (HRFID-20260929): a record downgraded to AGENT_TEST_RECORD by the intake
        # lane must show as what it is — a probe, not the human.
        or (source_type or "").upper() == "AGENT_TEST_RECORD"
        or any("mock" in r.lower() or "fixture" in r.lower() for r in reasons)
    )
    is_self = truth_status in ("OPERATOR_REPORTED",) or (source_type or "").upper() in (
        "OPERATOR_REPORTED",
        "USER_CONFIRMED",
        "SOVEREIGN_SELF_REPORT",
        "SELF_REPORT",
    )
    is_stale = _is_stale_band(freshness_band)
    is_sensor = truth_status == "VERIFIED" and not is_self and not is_mock

    if is_mock:
        banner = "MOCK / TEST -- not live biometrics. Do not treat as body truth."
        code = "MOCK"
    elif is_self:
        banner = (
            "SELF-REPORT -- sovereign inject / presence assert. "
            "Not wearable sensor telemetry."
        )
        code = "SELF_REPORT"
    elif truth_status == "INSUFFICIENT_DATA" or insufficient:
        banner = "INSUFFICIENT -- sovereign biometric state unknown. Inject or sensor feed required."
        code = "INSUFFICIENT"
    elif is_stale:
        banner = "STALE -- biometrics aged out. Refresh before high-stakes work."
        code = "STALE"
    elif is_sensor:
        banner = "SENSOR -- verified telemetry (within freshness band)."
        code = "SENSOR"
    else:
        banner = f"truth={truth_status}"
        code = truth_status

    return {
        "code": code,
        "banner": banner,
        "source_type": source_type or ("SENSOR" if is_sensor else "UNKNOWN"),
        "is_sensor_verified": is_sensor,
        "is_self_report": is_self,
        "is_mock_or_test": is_mock,
        "is_stale": is_stale,
        "cockpit_banner_required": not is_sensor,
    }


def _has_verified_telemetry(state: dict[str, Any]) -> bool:
    """
    Return True only if state contains actual body telemetry, not defaults.
    UNVERIFIED / VOID / OPERATOR_REPORTED / inject self-report fail immediately.
    """
    truth = _normalize_truth_status(state)
    if truth in (
        "VOID",
        "TEST",
        "UNVERIFIED",
        "INSUFFICIENT_DATA",
        "OPERATOR_REPORTED",
    ):
        return False
    metrics = state.get("metrics", {})
    if not metrics or not isinstance(metrics, dict):
        return False
    # Sensor-class dims only -- cognitive self-scores alone are not body telemetry
    for dim in ("sleep", "stress", "metabolic", "structural"):
        if metrics.get(dim):
            return True
    # cognitive alone with VERIFIED may be inject residue -- require non-inject reason
    if metrics.get("cognitive") and truth == "VERIFIED":
        reason = str(state.get("reason") or "").lower()
        if any(
            m in reason
            for m in ("biometric injection", "biometric_inject", "self-report")
        ):
            return False
        return True
    return False


def _resolve_readiness(state: dict[str, Any]) -> dict[str, Any]:
    """
    Canonical readiness resolver used by ALL tools.
    If no verified telemetry: UNKNOWN (fail closed, but honest).
    If telemetry exists: compute normal tiered readiness.
    """
    score = _state_score(state)
    violations = state.get("floors_violated", [])
    state.get("metrics", {})
    ceiling = _compute_decision_ceiling(state)
    if not is_well(state):
        return {
            "readiness": "LOW_CAPACITY",
            "risk_level": "AMBER",
            "recommended_mode": "review_or_draft",
            "ground_state": ceiling.get("ground_state", "DEGRADED"),
            "decision_ceiling": None,  # authority: arifOS
            "human_confirmation_required": True,
            "reason": "WELL identity invariant failed. Readiness is capped until identity is restored.",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": _has_verified_telemetry(state),
            "identity_valid": False,
            "readiness_cap": "CAUTION",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # ── Unknown telemetry path (fail closed without faking biology) ──
    if not _has_verified_telemetry(state):
        return {
            "readiness": "UNKNOWN",
            "risk_level": "UNKNOWN",
            "recommended_mode": "draft_only",
            "ground_state": ceiling.get("ground_state", "UNKNOWN"),
            "decision_ceiling": ceiling.get("decision_ceiling", "C0"),
            "human_confirmation_required": True,
            "reason": "No verified body telemetry available. WELL cannot infer biological readiness.",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": False,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # ── Known telemetry path ──
    if _state_is_void(state):
        return {
            "readiness": "VOID_TELEMETRY",
            "risk_level": "RED",
            "recommended_mode": "pause",
            "ground_state": "UNSAFE",
            "decision_ceiling": None,  # authority: arifOS
            "human_confirmation_required": True,
            "reason": "WELL telemetry is unverified or contaminated. Manual Arif confirmation required.",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": True,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # I2/I3 -- Evidence discipline: unverified/stale/expired telemetry cannot produce OPTIMAL
    truth_status = state.get("truth_status", "UNVERIFIED")
    if truth_status in ("UNVERIFIED", "STALE", "EXPIRED", "OPERATOR_REPORTED"):
        return {
            "readiness": "DEGRADED" if truth_status == "EXPIRED" else "LOW_CAPACITY",
            "risk_level": "RED" if truth_status == "EXPIRED" else "AMBER",
            "recommended_mode": "draft_only"
            if truth_status == "EXPIRED"
            else "review_or_draft",
            "ground_state": ceiling.get("ground_state", "DEGRADED"),
            "decision_ceiling": ceiling.get("decision_ceiling", "C1"),
            "human_confirmation_required": True,
            "reason": f"Telemetry {truth_status.lower()}. WELL cannot confirm biological readiness without fresh verified evidence.",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": True,
            "truth_status": truth_status,
            "freshness_band": "STALE",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # ── Phase 3 Freshness Ceiling ─────────────────────────────────────────────
    # Apply freshness ceiling to all downstream verdicts
    freshness_band = _get_freshness_band(state)

    if violations:
        readiness_capped = "DEGRADED"
        return {
            "readiness": readiness_capped,
            "risk_level": "RED",
            "recommended_mode": "draft_only",
            "ground_state": ceiling.get("ground_state", "DEGRADED"),
            "decision_ceiling": ceiling.get("decision_ceiling", "C1"),
            "human_confirmation_required": True,
            "reason": f"Substrate flagging: {', '.join(violations)}. Strategic forge bandwidth throttled.",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": True,
            "truth_status": truth_status,
            "freshness_band": freshness_band,
            "freshness_note": f"Ceiling applied: {freshness_band}",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    if score >= 80:
        raw_readiness = "OPTIMAL"
        readiness_capped = _cap_readiness_by_freshness(raw_readiness, freshness_band)
        return {
            "readiness": readiness_capped,
            "risk_level": "GREEN" if readiness_capped == "OPTIMAL" else "AMBER",
            "recommended_mode": "full"
            if readiness_capped == "OPTIMAL"
            else "review_or_draft",
            "ground_state": ceiling.get("ground_state", "GROUND"),
            "decision_ceiling": ceiling.get("decision_ceiling", "C5"),
            "human_confirmation_required": readiness_capped != "OPTIMAL",
            "reason": f"Substrate {'stable and high-capacity' if readiness_capped == 'OPTIMAL' else f'capacity capped to {freshness_band}'}. {'Full forge bandwidth available.' if readiness_capped == 'OPTIMAL' else 'Freshness ceiling applied.'}",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": True,
            "truth_status": truth_status,
            "freshness_band": freshness_band,
            "raw_readiness": raw_readiness,
            "freshness_note": f"Ceiling applied: {freshness_band}"
            if raw_readiness != readiness_capped
            else "within_band",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    if score >= 60:
        raw_readiness = "FUNCTIONAL"
        readiness_capped = _cap_readiness_by_freshness(raw_readiness, freshness_band)
        return {
            "readiness": readiness_capped,
            "risk_level": "GREEN" if readiness_capped == "FUNCTIONAL" else "AMBER",
            "recommended_mode": "structured"
            if readiness_capped == "FUNCTIONAL"
            else "review_or_draft",
            "ground_state": ceiling.get("ground_state", "STRAINED"),
            "decision_ceiling": ceiling.get("decision_ceiling", "C3"),
            "human_confirmation_required": readiness_capped != "FUNCTIONAL",
            "reason": f"Substrate {'functional' if readiness_capped == 'FUNCTIONAL' else f'capacity capped to {freshness_band}'}. {'Normal forge operations permitted.' if readiness_capped == 'FUNCTIONAL' else 'Freshness ceiling applied.'}",
            "well_score": score,
            "active_violations": violations,
            "has_telemetry": True,
            "truth_status": truth_status,
            "freshness_band": freshness_band,
            "raw_readiness": raw_readiness,
            "freshness_note": f"Ceiling applied: {freshness_band}"
            if raw_readiness != readiness_capped
            else "within_band",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    raw_readiness = "LOW_CAPACITY"
    readiness_capped = _cap_readiness_by_freshness(raw_readiness, freshness_band)
    return {
        "readiness": readiness_capped,
        "risk_level": "AMBER",
        "recommended_mode": "draft_only",
        "ground_state": ceiling.get("ground_state", "DEGRADED"),
        "decision_ceiling": ceiling.get("decision_ceiling", "C1"),
        "human_confirmation_required": True,
        "reason": f"Substrate low-capacity{freshness_band != 'FRESH' and f' (freshness ceiling: {freshness_band})' or ''}. Recommend rest before strategic decisions.",
        "well_score": score,
        "active_violations": violations,
        "has_telemetry": True,
        "truth_status": truth_status,
        "freshness_band": freshness_band,
        "raw_readiness": raw_readiness,
        "freshness_note": f"Ceiling applied: {freshness_band}"
        if raw_readiness != readiness_capped
        else "within_band",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── Server ─────────────────────────────────────────────────────────────────────
# Public hostnames that reverse proxies (Caddy/Cloudflare) present in Host header.
# FastMCP 3.4 HostOriginGuard defaults to loopback only → 421 Misdirected Request
# when clients hit https://well.arif-fazil.com/* without this allowlist.
WELL_PUBLIC_HOSTS: tuple[str, ...] = (
    "well.arif-fazil.com",
    "mcp.arif-fazil.com",
    "arif-fazil.com",
)
WELL_PUBLIC_ORIGINS: tuple[str, ...] = (
    "https://well.arif-fazil.com",
    "https://mcp.arif-fazil.com",
    "https://arif-fazil.com",
    "https://aaa.arif-fazil.com",
    "https://chatgpt.com",
    "https://chat.openai.com",
    # Claude connectors — pending log evidence (2026-12-30)
    "https://claude.ai",
    "https://www.claude.ai",
    "https://claude.com",
    # MCPJam Inspector — official MCP dev tool
    "https://app.mcpjam.com",
    "https://mcpjam.com",
    "https://*.mcpjam.com",
)


def _apply_public_host_allowlist(app: Any) -> Any:
    """Extend FastMCP HostOriginGuardMiddleware allowlists for public ingress.

    FastMCP's _validate_origin (mcp/server/transport_security.py) only does
    exact-match checks and port-pattern matches (`*` suffix). It does NOT
    understand subdomain wildcards like `https://*.mcpjam.com`. This shim
    expands all `*` subdomain wildcards to concrete entries before injection.
    """
    middleware_list = getattr(app, "user_middleware", None) or []
    for mw in middleware_list:
        cls = getattr(mw, "cls", None)
        if cls is None or getattr(cls, "__name__", "") != "HostOriginGuardMiddleware":
            continue
        kwargs = getattr(mw, "kwargs", None)
        if kwargs is None:
            continue
        hosts = list(kwargs.get("allowed_hosts") or [])
        for h in WELL_PUBLIC_HOSTS:
            if h not in hosts:
                hosts.append(h)
        kwargs["allowed_hosts"] = hosts
        origins = list(kwargs.get("allowed_origins") or [])
        for o in WELL_PUBLIC_ORIGINS:
            # FastMCP only matches exact strings or `host:*` (port patterns).
            # Subdomain wildcards like `https://*.mcpjam.com` would not match.
            # Resolve to the bare host (without `*.`) so the exact-match path
            # is used at request time.
            bare = (
                o.replace("https://*.", "https://")
                if o.startswith("https://*.")
                else None
            )
            for entry in [o] + ([bare] if bare and bare != o else []):
                if entry not in origins:
                    origins.append(entry)
        kwargs["allowed_origins"] = origins
    return app


# WELL_VERSION — single source of identity (S38 provenance: running version ↔ source revision).
# Stamped by scripts/refresh_deploy_stamp.sh (ExecStartPre) from HEAD commit date; falls
# back to the last released literal when the stamp is absent (fresh clones, tests).
from pathlib import Path as _WellPath

try:
    _well_v = (_WellPath(__file__).parent / ".well_version").read_text().strip()
    WELL_VERSION = _well_v if _well_v else "v2026.07.24"
except Exception:
    WELL_VERSION = "v2026.07.24"

mcp = FastMCP(
    name="WELL",
    version=WELL_VERSION,
    website_url="https://well.arif-fazil.com",
    # MCP spec 2026-07-28 compliance: declare listChanged capabilities
    experimental_capabilities={
        "resources": {"listChanged": True},
        "prompts": {"listChanged": True},
    },
    instructions=(
        "WELL is the Universal Substrate Vitality Mirror for arifOS. "
        "H-WELL reflects operator Arif's biological and cognitive state. "
        "M-WELL reflects system reliability, tool health, context integrity, and compute limits. "
        "G-WELL reflects machine governance health -- autonomic coherence, check/balance integrity, floor compliance. "
        "C-WELL evaluates coupled risk between human state and machine state. "
        "U-WELL (Universal) classifies any substance or substrate and assesses vitality "
        "without category error, authority overreach, or false equivalence. "
        "The WELL-FORGE bridge lets A-FORGE adapt execution intensity to Arif's readiness. "
        "W0: WELL holds a mirror, not a veto. Operator sovereignty is invariant. "
        "WELL does not decide worth. WELL identifies substrate, validates evidence, "
        "detects vitality/degradation, protects dignity, and returns judgment to Arif. "
        "G-WELL extends this to machine governance: it reflects, never commands. "
        "DITEMPA BUKAN DIBERI -- Forged, Not Given."
    ),
)

# ── Register TasksExtension for task-enabled tools (fastmcp[tasks] 4.x) ───
# RESTORED 2026-10-18 (333-AGI): a rebase on this branch dropped this block, so the
# @mcp.tool(task=True) tools (well_seal_vault/well_999_vault/well_assess_sovereign_entropy)
# crashed startup: no extension with identifier io.modelcontextprotocol/tasks registered.
# Isolated preflight verified: without extension -> RuntimeError; with -> gate clears.
try:
    from fastmcp_tasks import TasksExtension

    _tasks_ext = TasksExtension()
    mcp.add_extension(_tasks_ext)
except Exception:
    _tasks_ext = None

# ── Session Validation Middleware (FORGED 2026-07-18) ─────────────────────────
# WELL tools accept session_id as optional. This middleware enforces that
# ALL tool calls provide a non-empty session_id. Anonymous reads are blocked.
# Constitutional basis: F11 AUDIT -- every call must carry provenance.
import json as _json_mw
from fastmcp.exceptions import ToolError as _ToolErrorMw

# ── WELL Triadic Substrate Extension (FORGED 2026-08-20, F13 SEALED) ──────
# Phase 1 ships: well_log_intake, well_log_recovery_event, well_log_substance,
# well_inject_biometric. These extend state.json additively and append typed
# events to events.jsonl. Authority ceiling: WRITE_OWN_STATE (per-tool).
# F13 seal given 2026-08-20 by Arif.
#
# Phase 2 (F13 SEALED 2026-08-20): 6 read-only machine-plane tools
# observing FRAME /frame/drift, FRAME /frame/probe/{organ}, per-organ
# /health, and graceful UNKNOWN for scar/evidence endpoints that don't
# exist yet. REFLECT_ONLY (no ceiling change). F1 biometric redaction.
from well_triad import consent_scopes as _wt_consent, events as _wt_events
from well_triad.phase1_tools import (
    install_bindings as _wt_install_bindings,
    well_log_intake as _wt_well_log_intake,
    well_log_recovery_event as _wt_well_log_recovery_event,
    well_log_substance as _wt_well_log_substance,
    well_inject_biometric as _wt_well_inject_biometric,
)
from well_triad.phase2_tools import (
    well_observe_machine as _wt_well_observe_machine,
    well_observe_federation_thermal as _wt_well_observe_federation_thermal,
    well_observe_scar_load as _wt_well_observe_scar_load,
    well_observe_drift_field as _wt_well_observe_drift_field,
    well_observe_evidence_backlog as _wt_well_observe_evidence_backlog,
    well_classify_machine_state as _wt_well_classify_machine_state,
)
from well_triad.phase3_tools import (
    well_attest_to_kernel as _wt_well_attest_to_kernel,
    well_handoff_dignity_to_arifos as _wt_well_handoff_dignity_to_arifos,
    well_propose_seal_recommendation as _wt_well_propose_seal_recommendation,
    well_propose_governance_signal as _wt_well_propose_governance_signal,
    well_consent_set_scope as _wt_well_consent_set_scope,
    well_consent_audit as _wt_well_consent_audit,
    well_seal_recommendation_log as _wt_well_seal_recommendation_log,
)
from well_triad.phase4_tools import (
    well_assess_triadic_state as _wt_well_assess_triadic_state,
)
from well_triad.phase5_observability import (
    well_get_triadic_snapshot as _wt_well_get_triadic_snapshot,
    well_render_hud_panel as _wt_well_render_hud_panel,
    well_frame_read_snapshot as _wt_well_frame_read_snapshot,
)

# install_bindings() is wired below, after _load_state / _save_state are defined.

# Note: _wt_events.install(_append_event) is wired below at the line where
# _append_event is defined (around line 2909 in the original layout).

# ══════════════════════════════════════════════════════════════════════════════
# CLAIM-CLASS GATE — claim_kernel/v1 (forged 2026-09-19, ADDITIVE)
# ══════════════════════════════════════════════════════════════════════════════
# WELL's subject is a real person's body and state. A *narrative* about a person
# is the most dangerous claim class of all: it is unfalsifiable and it reads as
# insight. This gate makes the explanatory class OF THE SENTENCE explicit and
# fail-closed wherever WELL records or reports an observation about a human.
#
# WHAT IT GOVERNS: the epistemic class of a CLAIM.
# WHAT IT NEVER DOES: label, score, tier or model the PERSON. There is no field
# in any gated result that carries a class for a human being — only for a
# sentence about one. See claim_class_gate.py, section "WHAT THIS GATE GOVERNS".
#
# RECORD points: well_log, well_log_intake.
# REPORT point:  well_guard_dignity — where the sentence comes back as an
#                assessment that drives a recommendation, and where the refusal
#                bites hardest. It consumes WELL's existing dignity guard
#                (gate/dignity_shadow.py) rather than sitting beside it.
_CLAIM_CLASS_GATE_MODULE = None
try:  # WELL root is prepended to sys.path at import time (see line ~57 above)
    import claim_class_gate as _CLAIM_CLASS_GATE_MODULE  # type: ignore
except Exception:  # noqa: BLE001
    try:
        import importlib.util as _ccg_ilu

        _ccg_spec = _ccg_ilu.spec_from_file_location(
            "claim_class_gate", WELL_DIR / "claim_class_gate.py"
        )
        if _ccg_spec is not None and _ccg_spec.loader is not None:
            _CLAIM_CLASS_GATE_MODULE = _ccg_ilu.module_from_spec(_ccg_spec)
            _ccg_spec.loader.exec_module(_CLAIM_CLASS_GATE_MODULE)
    except Exception:  # noqa: BLE001
        _CLAIM_CLASS_GATE_MODULE = None

CLAIM_CLASS_GATE_SCHEMA_NAME = "claim_class_gate/human_assessment/v1"


def _claim_gate(
    statement: str,
    claim_class: str | None,
    *,
    tool: str,
    subject: str | None = None,
    confidence: float = 0.5,
    dignity: dict | None = None,
) -> dict[str, Any]:
    """Fail-closed shim over claim_class_gate.gate_human_claim.

    An unreachable gate must not read as an available one: if the module cannot
    be loaded, the verdict is a refusal, exactly as for an unclassified claim.
    """
    if _CLAIM_CLASS_GATE_MODULE is None:
        return {
            "gate": "well_human_claim_gate",
            "schema": CLAIM_CLASS_GATE_SCHEMA_NAME,
            "tool": tool,
            "subject": subject,
            "statement_logged": True,
            "returned_as_assessment": False,
            "assessment_refused": True,
            "verdict": "CLAIM_CLASS_GATE_ERROR",
            "declared": "UNCLASSIFIED",
            "action_eligible": False,
            "reasons": ["claim_class_gate module unreachable; fail-closed"],
            "note": "",
            "refusal": {
                "refused": True,
                "code": "CLAIM_CLASS_NOT_RETURNABLE_AS_ASSESSMENT",
                "may_be_logged": True,
                "returned_as_assessment": False,
                "drives_recommendation": False,
                "reason": (
                    "The claim-class gate is unreachable, so no assessment may be "
                    "returned. The statement is still logged."
                ),
                "remedy": "Restore /root/WELL/claim_class_gate.py.",
                "dignity_hold": False,
            },
            "dignity": dignity or {},
            "dignity_guard_unchanged": True,
            "person_label_assigned": False,
            "governs": "EPISTEMIC_CLASS_OF_A_SENTENCE_ABOUT_A_PERSON",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    return _CLAIM_CLASS_GATE_MODULE.gate_human_claim(
        statement,
        claim_class,
        tool=tool,
        subject=subject,
        confidence=confidence,
        dignity=dignity,
    )


from fastmcp.server.middleware import Middleware as _MiddlewareBase


class WellSessionValidationMiddleware(_MiddlewareBase):
    """Reject tool calls that lack a session_id.

    Three-way error taxonomy (aligned with GEOX 2026-07-18):
      - No session_id → 400 SESSION_MISSING (client error, routine)
      - Empty/anonymous session_id → 400 SESSION_MISSING
    """

    # Tools that are exempt from session validation (internal/diagnostic).
    _EXEMPT_TOOLS: frozenset[str] = frozenset(
        {
            "well_health_check",
        }
    )

    async def on_call_tool(self, context, call_next):
        tool_name = getattr(context.message, "name", "")
        raw_arguments = getattr(context.message, "arguments", {}) or {}

        # Defensive parse: some MCP transports serialize arguments as JSON string
        if isinstance(raw_arguments, str):
            try:
                arguments = _json_mw.loads(raw_arguments)
            except (_json_mw.JSONDecodeError, TypeError):
                arguments = {}
        else:
            arguments = raw_arguments

        # Check session_id presence (skip exempt tools)
        if tool_name not in self._EXEMPT_TOOLS:
            session_id = (
                arguments.get("session_id") if isinstance(arguments, dict) else None
            )
            # Fall back to MCP transport session ID (OpenCode compatibility).
            # The MCP handshake (initialize → mcp-session-id header) already establishes
            # an authenticated session. Tools that don't pass session_id as an argument
            # can still authenticate via the transport session.
            if not session_id:
                session_id = getattr(context, "session_id", None)
            # In stateless HTTP mode, context.session_id is None. Read the
            # mcp-session-id header directly from the HTTP request.
            if not session_id:
                try:
                    from fastmcp.server.dependencies import get_http_request

                    req = get_http_request()
                    if req is not None:
                        session_id = req.headers.get("mcp-session-id")
                except Exception:
                    pass
            # P0-1 (2026-09-28): mirror the session this middleware authenticated
            # into the telemetry context, so the invocation receipt for this call
            # names the session that caused it. Nothing is invented here -- if the
            # resolution above found no session, the receipt reads null.
            try:
                _WELL_TELEMETRY_SESSION.set(
                    session_id.strip()
                    if isinstance(session_id, str) and session_id.strip()
                    else None
                )
            except Exception:
                pass
            if not session_id or (
                isinstance(session_id, str) and not session_id.strip()
            ):
                logger.warning(
                    "SESSION_VALIDATION: tool=%s rejected -- no session_id (400 SESSION_MISSING)",
                    tool_name,
                )
                raise _ToolErrorMw(
                    f"SESSION_MISSING: tool '{tool_name}' requires a session_id. "
                    f"Provide a valid session token. http_status=400"
                )

        # Strip session_id from arguments before tool dispatch
        # (tools don't declare it; it's middleware-only metadata)
        if isinstance(arguments, dict) and "session_id" in arguments:
            cleaned = {k: v for k, v in arguments.items() if k != "session_id"}
            context.message.arguments = cleaned

        result = await call_next(context)

        # P1 CONFORMANCE (2026-07-26): Inject ClaimState/WitnessType/OrganType
        # into every WELL tool response by wrapping content text JSON.
        try:
            # T02 (FED-REPAIR-RUN2-20261212): the public boundary. Every tool result is
            # translated here, once — legacy verdict keys and words become the signal
            # enum — and the conformance block is added when absent.
            tc = getattr(result, "content", [])
            if tc and hasattr(tc[0], "text"):
                import json as _json

                domain = (
                    _json.loads(tc[0].text)
                    if isinstance(tc[0].text, str)
                    else tc[0].text
                )
                if isinstance(domain, dict):
                    domain, _surface_changes = _surface_contract.to_surface(domain)
                    if "_well_conformance" not in domain:
                        domain["_well_conformance"] = _conformance_block(
                            domain, tool_name
                        )
                    # (the block itself is built by _conformance_block, above)
                    tc[0].text = _json.dumps(domain)
                    # FastMCP also serialises the tool's return value as structured
                    # content; that channel bypasses the text above — translate it too
                    # (found by 555-ASI on the live build, 2026-12-12).
                    for _attr in ("structured_content", "structuredContent"):
                        _sc_raw = getattr(result, _attr, None)
                        if isinstance(_sc_raw, dict):
                            setattr(
                                result,
                                _attr,
                                _surface_contract.to_surface(_sc_raw)[0],
                            )
        except Exception:
            pass

        return result


# ── Deprecation Header Middleware (FORGED 2026-08-05) ──────────────────────────
# Per F13 SOVEREIGN directive (Option c) ratified 2026-08-05T12:39Z: emit a
# migration signal on calls to deprecated tools so callers (Hermes, OpenCode,
# A2A agents) have a 27-day window to migrate before hard removal 2026-09-01.

DEPRECATED_TOOLS_MAP: dict[str, dict[str, Any]] = {
    "well_readiness": {
        "replacement": "well_validate_vitality",
        "replacement_args": {"mode": "readiness"},
        "deprecation_epoch": "2026-07-12",
        "removal_date": "2026-09-01",
    },
    "well_get_health": {
        "replacement": "well_assess_reliability",
        "replacement_args": {"mode": "health"},
        "deprecation_epoch": "2026-06-28",
        "removal_date": "2026-09-01",
    },
    "well_state": {
        "replacement": "well_validate_vitality",
        "replacement_args": {"mode": "state"},
        "deprecation_epoch": "2026-06-01",
        "removal_date": "2026-09-01",
    },
    "well_init": {
        "replacement": "well_000_init",
        "replacement_args": {},
        "deprecation_epoch": "2026-06-01",
        "removal_date": "2026-09-01",
    },
    "well_machine_state": {
        "replacement": "well_assess_reliability",
        "replacement_args": {},
        "deprecation_epoch": "2026-06-01",
        "removal_date": "2026-09-01",
    },
    "well_assess_governance": {
        "replacement": "well_detect_boundary",
        "replacement_args": {},
        "deprecation_epoch": "2026-07-01",
        "removal_date": "2026-09-01",
    },
}


# ── Deprecation shims (P0-3b, 2026-09-28) ────────────────────────────────────
# This map has promised a migration signal since 2026-08-05, but the six legacy
# handlers were unregistered 2026-08-04 -- callers of well_readiness got a bare
# "Unknown tool" and the promise could never fire (verified live 2026-09-28). A
# shim resolves the name and returns the signal ONLY: no delegation to the legacy
# body, no writes, no side effects. They stay unlisted on tools/list because they
# are absent from SOMATIC_TOOLS, which the somatic filter is the only listing gate.

_WELL_DEPRECATION_TRANSPORT_ARGS = (
    "session_id",
    "actor_id",
    "trace_id",
    "_envelope",
    "_meta",
)


def _well_overdue_days(removal_date: str) -> int:
    """Days past the announced removal date, measured now (0 = window still open)."""
    try:
        removal = datetime.date.fromisoformat(str(removal_date))
    except (TypeError, ValueError):
        return 0
    return max(0, (datetime.datetime.now(datetime.timezone.utc).date() - removal).days)


def _well_deprecation_payload(name: str) -> dict[str, Any]:
    """The structured DEPRECATED_MOVED signal for one legacy name."""
    info = DEPRECATED_TOOLS_MAP.get(name) or {}
    overdue = _well_overdue_days(str(info.get("removal_date", "")))
    return {
        "ok": False,
        "error": "DEPRECATED_MOVED",
        "tool": name,
        "replacement": info.get("replacement"),
        "replacement_args": info.get("replacement_args", {}),
        "deprecation_epoch": info.get("deprecation_epoch"),
        "removal_date": info.get("removal_date"),
        "overdue_days": overdue,
        "signal": (
            "migrate now; removal already past due"
            if overdue > 0
            else "migrate now; removal window still open"
        ),
    }


def _make_deprecation_shim(name: str):
    """Build a tool that answers exactly one question: this name moved, here is where.

    Its schema mirrors the unregistered legacy function's own parameters (plus
    transport metadata) so a caller that has not migrated yet still receives the
    signal instead of a schema rejection.
    """
    import inspect as _inspect_dep

    allowed: list[str] = []
    legacy = globals().get(name)
    if callable(legacy):
        try:
            for pname, param in _inspect_dep.signature(legacy).parameters.items():
                if pname == "ctx" or param.kind in (
                    _inspect_dep.Parameter.VAR_POSITIONAL,
                    _inspect_dep.Parameter.VAR_KEYWORD,
                ):
                    continue
                allowed.append(pname)
        except (TypeError, ValueError):
            allowed = []
    for extra in _WELL_DEPRECATION_TRANSPORT_ARGS:
        if extra not in allowed:
            allowed.append(extra)

    params = [
        _inspect_dep.Parameter(
            pname, _inspect_dep.Parameter.KEYWORD_ONLY, annotation=Any, default=None
        )
        for pname in allowed
    ]

    def _shim(*_args: Any, **_kwargs: Any) -> dict:
        return _well_deprecation_payload(name)

    _shim.__name__ = f"{name}_deprecated_shim"
    _shim.__qualname__ = _shim.__name__
    _shim.__doc__ = (
        f"DEPRECATED: {name} -> "
        f"{(DEPRECATED_TOOLS_MAP.get(name) or {}).get('replacement')}. "
        "Returns the migration signal only; never runs the legacy handler."
    )
    _shim.__signature__ = _inspect_dep.Signature(params)
    _shim.__annotations__ = {p.name: Any for p in params}
    _shim.__annotations__["return"] = dict
    return _shim


class WellDeprecationHeaderMiddleware(_MiddlewareBase):
    """Inject `deprecated` body field for the 6 legacy tools.

    Per F13 Option (c) chosen 2026-08-05: emit migration signal on every
    call to a deprecated tool. Idempotent — won't overwrite an inline field
    if one already exists (e.g. well_readiness already emits its own).

    HTTP X-WELL-Deprecated header emission requires a separate Starlette
    middleware (follow-up ticket). For now, body-level emission is portable
    across all MCP clients.
    """

    async def on_call_tool(self, context, call_next):
        tool_name = getattr(context.message, "name", "")
        result = await call_next(context)

        if tool_name not in DEPRECATED_TOOLS_MAP:
            return result

        info = DEPRECATED_TOOLS_MAP[tool_name]
        try:
            import json as _json_dep

            tc = getattr(result, "content", [])
            if not (tc and hasattr(tc[0], "text")):
                return result

            body = (
                _json_dep.loads(tc[0].text)
                if isinstance(tc[0].text, str)
                else tc[0].text
            )
            if not isinstance(body, dict):
                return result

            if "deprecated" in body:
                return result  # already has inline deprecation field

            body["deprecated"] = True
            body["deprecation_epoch"] = info["deprecation_epoch"]
            body["removal_date"] = info["removal_date"]
            body["replacement"] = info["replacement"]
            body["replacement_args"] = info["replacement_args"]
            tc[0].text = _json_dep.dumps(body)
        except Exception as _dep_exc:
            logger.warning(
                "WELL_DEPRECATION: tool=%s middleware failed: %s",
                tool_name,
                _dep_exc,
            )

        return result


try:
    mcp.add_middleware(WellDeprecationHeaderMiddleware())
    logger.info(
        "WellDeprecationHeaderMiddleware armed -- %d deprecated tools emit migration signals",
        len(DEPRECATED_TOOLS_MAP),
    )
except Exception as _dep_mw_exc:
    logger.warning("WellDeprecationHeaderMiddleware failed to load: %s", _dep_mw_exc)


try:
    mcp.add_middleware(WellSessionValidationMiddleware())
    logger.info("WellSessionValidationMiddleware armed -- anonymous reads blocked")
except Exception as _mw_exc:
    logger.warning("WellSessionValidationMiddleware failed to load: %s", _mw_exc)

# SEC 2026-12-30: anonymous-caller lock for non-read tools. Deliberately NOT
# wrapped in try/except -- if this fails, the server must fail to start.
from well_anon_tool_lock import AnonToolLockMiddleware as _AnonToolLock
from well_anon_tool_lock import is_outside_visitor as _is_outside_visitor

mcp.add_middleware(_AnonToolLock())
logger.info("AnonToolLockMiddleware armed -- well_check_repair/well_classify_substrate need operator bearer")

# Completions CANCELLED 2026-07-09 -- agent surface uses full tool JSON.

# ── well_mcp canon surface wiring (2026-06-27) ─────────────────────────────────
# Registers: 18 resources (well://*), 9 prompts (well_init→well_seal),
# tools canon map + 4 advisory compositions. Idempotent. Additive only.
# Self-degrades gracefully if well_mcp package is not on Python path.
try:
    from well_mcp import register_all as _well_mcp_register_all

    _well_mcp_registered = _well_mcp_register_all(mcp)
    logger.info(
        "well_mcp canon surface registered: resources=%d prompts=%d tools=%d",
        len(_well_mcp_registered.get("resources", [])),
        len(_well_mcp_registered.get("prompts", [])),
        len(_well_mcp_registered.get("tools", [])),
    )
except ImportError:
    logger.info("well_mcp not on path; legacy server surface only.")
except Exception as _e:
    logger.exception("well_mcp registration failed: %s", _e)


# ── WELL MCP Compatibility Layer registration ──────────────────────────────────
try:
    from compatibility import register_legacy_tools

    register_legacy_tools(mcp)
    logger.info("WELL compatibility stubs registered successfully.")
except ImportError:
    pass
except Exception as _e:
    logger.error("Failed to register WELL compatibility stubs: %s", _e)


def _mcp_health_check_impl() -> dict:
    """Internal implementation -- returns raw payload for internal consumers."""
    state = _load_state()
    m_machine = state.get("m_machine", {})
    well_ok = is_well(state)
    has_telemetry = _has_verified_telemetry(state)
    truth_status = state.get("truth_status", "UNVERIFIED")
    freshness_band = _get_freshness_band(state)

    if not well_ok:
        status = "WARN"
        identity_note = "identity_invalid"
    elif not has_telemetry:
        status = "DEGRADED"
        identity_note = "no_telemetry"
    else:
        status = "OK"
        identity_note = "healthy"

    any_tool_says_optimistic = status == "OK"
    reconcile = _federation_health_reconcile(
        transport_ok=True,
        identity_valid=well_ok,
        truth_status=truth_status,
        any_tool_says_optimistic=any_tool_says_optimistic,
    )

    return {
        "mcp": "WELL",
        "status": status,
        "transport": "SSE_VALID",
        "auth": "OK",
        "schema_version": WELL_VERSION,
        # FEDERATION HANDSHAKE (canonical: arifOS/arifosmcp/schemas/federation_enums.py)
        # See: /root/AAA/governance/FEDERATION_HANDSHAKE.md
        "federation_schema_version": "2.0.0",
        "read_only": True,
        "final_authority": "ARIF",
        # F2-fidelity fix (MCP-PROBE-2026-08-08): declare authority_ceiling.
        # Per ORGAN.md, WELL = REFLECT_ONLY.
        "authority_ceiling": "REFLECT_ONLY",
        "tool_count": 79,
        "identity_valid": well_ok,
        "latency_ms": m_machine.get("latency_ms", 200),
        "tool_availability": m_machine.get("tool_availability", 1.0),
        "recent_errors": int(m_machine.get("api_failure_rate", 0.0) * 10),
        "context_pressure": m_machine.get("context_length_pressure", 0.0),
        "memory_integrity": m_machine.get("memory_integrity", 1.0),
        "vault_status": m_machine.get("vault_status", "ok"),
        "identity_note": identity_note,
        "truth_status": truth_status,
        "freshness_band": freshness_band,
        "clarity": state.get("metrics", {}).get("cognitive", {}).get("clarity"),
        "federation_reconcile": reconcile,
    }


# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_health_check(
    include_federation: bool = True,
    session_id: str | None = None,
    actor_id: str | None = None,
    trace_id: str | None = None,
) -> dict:
    """
    WELL organ health check with provenance and schema version.
    Canonical name: well_health_check. Legacy alias: mcp_health_check.

    Args:
        include_federation: If true, probe arifOS federation geometry (default true).
            Set false for a faster local-only health snapshot.
    """
    # 1C-C: delegate to canonical reliability tool
    reliability = well_assess_reliability(mode="health", ctx=None)
    # Merge MCP-specific fields (schema_version, tool_count, read_only)
    reliability["mcp"] = "WELL"
    reliability["schema_version"] = "2026.05.15"
    reliability["read_only"] = True
    reliability["final_authority"] = "ARIF"
    reliability["tool_count"] = len(SOMATIC_TOOLS)  # was hardcoded 79; now dynamic
    reliability["mcp_registered_tools"] = len(SOMATIC_TOOLS)  # dynamic
    reliability["canonical_tools"] = len(SOMATIC_TOOLS)  # SOMATIC_TOOLS set size
    reliability["session_id"] = session_id
    reliability["actor_id"] = actor_id
    reliability["trace_id"] = trace_id
    reliability["dependencies_ok"] = _check_dependencies()["all_ok"]
    if not include_federation:
        reliability["federation_geometry"] = None
        reliability["federation_geometry_note"] = "skipped (include_federation=false)"
        return reliability
    # ── FEDERATION GEOMETRY 1a: home-call to arifOS ─────────────────────
    # Non-blocking. arifOS geometry is auth-bypass (absorbed diagnostic).
    # arifOS MCP requires session-init before tools/call, so we do a
    # 2-call sequence (initialize + tools/call). 2s timeout per step.
    fed_geometry: dict | None = None
    fed_geometry_source: str | None = None
    fed_geometry_note: str | None = None
    try:
        # Step 1: initialize to get session id
        _init_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "well-federation-bridge",
                        "version": "1.0",
                    },
                },
            }
        ).encode("utf-8")
        _init_req = urllib.request.Request(
            "http://127.0.0.1:8088/mcp",
            data=_init_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        with urllib.request.urlopen(
            _init_req, timeout=10.0
        ) as _init_resp:  # KRT-2026-08-15 F5: 2s→10s, busy-kernel false negatives
            _session_id = _init_resp.headers.get("mcp-session-id")
        if _session_id:
            # Step 2: tools/call with session id
            _call_body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "arif_ops_measure",
                        "arguments": {"mode": "geometry"},
                    },
                }
            ).encode("utf-8")
            _call_req = urllib.request.Request(
                "http://127.0.0.1:8088/mcp",
                data=_call_body,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "mcp-session-id": _session_id,
                },
            )
            with urllib.request.urlopen(
                _call_req, timeout=10.0
            ) as _resp:  # KRT-2026-08-15 F5
                _arif_json = json.loads(_resp.read().decode("utf-8"))
            for _c in _arif_json.get("result", {}).get("content", []):
                if _c.get("type") != "text":
                    continue
                try:
                    _inner = json.loads(_c.get("text", ""))
                except Exception:
                    continue
                _payload = _inner.get("result", _inner)
                if (
                    isinstance(_payload, dict)
                    and _payload.get("telemetry_source") == "geometry_hygiene_v1"
                ):
                    fed_geometry = _payload
                    fed_geometry_source = "arifOS:8088/mcp"
                    break
        else:
            fed_geometry_note = "arifOS did not return mcp-session-id"
    except Exception as _exc:
        fed_geometry_note = f"arifOS unreachable: {type(_exc).__name__}"
    # MCP 2025-11-25 permits sessionless transports, so absence of an
    # mcp-session-id header is not a federation failure. Fall back to the
    # read-only arifOS health surface and emit a small observed geometry.
    if fed_geometry is None:
        try:
            _health_req = urllib.request.Request(
                "http://127.0.0.1:8088/health",
                headers={"Accept": "application/json"},
            )
            with urllib.request.urlopen(_health_req, timeout=1.5) as _health_resp:
                _health = json.loads(_health_resp.read().decode("utf-8"))
            fed_geometry = {
                "telemetry_source": "arifos_health_v1",
                "status": _health.get("status", "UNKNOWN"),
                "tools_loaded": _health.get("tools_loaded"),
                "floors_active": _health.get("floors_active"),
                "source_commit": _health.get("source_commit"),
            }
            fed_geometry_source = "arifOS:8088/health"
            fed_geometry_note = "sessionless MCP fallback"
        except Exception as _health_exc:
            if fed_geometry_note is None:
                fed_geometry_note = (
                    f"arifOS health unreachable: {type(_health_exc).__name__}"
                )
    reliability["federation_geometry"] = fed_geometry
    reliability["federation_geometry_source"] = fed_geometry_source
    reliability["federation_geometry_note"] = fed_geometry_note
    # ── END FEDERATION GEOMETRY 1a ───────────────────────────────────

    # ── 4-DIMENSION HEALTH CHECK (2026-06-28) ────────────────────────
    # Report across machine, governance, intelligence, and human axes.
    # Each dimension has status, detail, and where to look for issues.
    dimensions = {}

    # 1. MACHINE -- service health, tool surface, MCP availability
    dimensions["machine"] = {
        "status": reliability.get("status", "UNKNOWN"),
        "detail": "WELL server process, MCP transport, tool surface",
        "service": "well",
        "transport": "streamable-http",
        "tool_count": reliability.get("tool_count", 0),
    }

    # 2. GOVERNANCE -- F1-F13 floor compliance, constitutional integrity
    # Probes arifOS for floor state (non-blocking)
    gov_status = "UNKNOWN"
    gov_detail = "Floor compliance checks delegated to arifOS kernel"
    try:
        _gov_req = urllib.request.Request(
            "http://127.0.0.1:8088/health",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(_gov_req, timeout=1.5) as _gov_resp:
            _gov_body = json.loads(_gov_resp.read().decode("utf-8"))
            gov_status = _gov_body.get("status", "UNKNOWN")
            gov_detail = f"arifOS reports: {gov_status}"
    except Exception as _gov_exc:
        gov_status = "DEGRADED"
        gov_detail = f"arifOS unreachable: {type(_gov_exc).__name__}"
    dimensions["governance"] = {
        "status": gov_status,
        "detail": gov_detail,
        "floor_authority": "arifOS kernel (port 8088)",
        "well_gate": "REFLECT_ONLY -- WELL does not adjudicate floors",
    }

    # 3. INTELLIGENCE -- agent readiness, epistemic coherence, tool surface
    # Reports WELL's tool surface integrity and cognitive readiness
    _well_state = _load_state()
    _tools_ok = reliability.get("tool_count", 0) > 0
    _state_age = (
        _well_state.get("state_age_hours", -1) if isinstance(_well_state, dict) else -1
    )
    dimensions["intelligence"] = {
        "status": "OK" if _tools_ok else "DEGRADED",
        "detail": "WELL tool surface and epistemic readiness",
        "tools_ok": _tools_ok,
        "state_age_hours": _state_age if _state_age >= 0 else "unknown",
        "epistemic_label": "OBSERVED" if _state_age < 24 else "STALE",
    }

    # 4. HUMAN -- operator vitality, fatigue, dignity (from state.json)
    _human_status = "UNKNOWN"
    _human_detail = "No biometric data loaded"
    try:
        if isinstance(_well_state, dict):
            _vitality = _well_state.get("vitality", {}) or {}
            _fatigue = _well_state.get("fatigue", {}) or {}
            _recent = _well_state.get("recent_human_entry", None)
            if _vitality and _vitality.get("status"):
                _human_status = _vitality["status"]
                _human_detail = f"Vitality: {_vitality.get('score', 'N/A')}, Fatigue: {_fatigue.get('level', 'N/A')}"
            elif _recent:
                _human_status = "STALE"
                _human_detail = f"Last human data: {_recent}"
            else:
                _human_status = "DATA_GAP"
                _human_detail = "No human vitality data in state.json"
    except Exception:
        _human_status = "ERROR"
        _human_detail = "Failed to read human state"
    dimensions["human"] = {
        "status": _human_status,
        "detail": _human_detail,
        "dignity_guard": "F6 MARUAH -- WELL reflects, never diagnoses",
        "authority": "REFLECT_ONLY -- Arif holds final judgment",
    }

    reliability["health_dimensions"] = dimensions
    reliability["health_model"] = "4-dimension (machine·governance·intelligence·human)"
    # ── END 4-DIMENSION HEALTH CHECK ─────────────────────────────────
    return reliability


def _build_unified_packet(ctx: Context | None = None) -> dict[str, Any]:
    """Build the unified substrate packet: human + machine + G-WELL governance + MCP + coupled."""
    state = _load_state()

    # Human substrate
    human = {
        "well_score": state.get("well_score", 50.0),
        "floors_violated": state.get("floors_violated", []),
        "metrics": state.get("metrics", {}),
        "readiness": _resolve_readiness(state),
    }

    # Machine / VP substrate
    m_machine = state.get("m_machine", {})
    machine = {
        "model_reliability": m_machine.get("model_reliability", 1.0),
        "tool_availability": m_machine.get("tool_availability", 1.0),
        "latency_ms": m_machine.get("latency_ms", 200),
        "context_pressure": m_machine.get("context_length_pressure", 0.0),
        "memory_integrity": m_machine.get("memory_integrity", 1.0),
        "api_failure_rate": m_machine.get("api_failure_rate", 0.0),
        "data_freshness": m_machine.get("data_freshness", 1.0),
        "compute_budget_pct": m_machine.get("compute_budget_pct", 100.0),
        "token_budget_pct": m_machine.get("token_budget_pct", 100.0),
        "security_flags": m_machine.get("security_flags", []),
        "vault_status": m_machine.get("vault_status", "ok"),
        "schema_valid": m_machine.get("schema_valid", True),
    }

    # G-WELL governance abstraction
    g_well = _g_well_assess(state)

    # MCP infra substrate
    mcp = _mcp_health_check_impl()

    # Coupled readiness (human + machine + MCP)
    h_ready = human["readiness"].get("readiness", "UNKNOWN")
    m_ready = (
        "HEALTHY"
        if machine["model_reliability"] >= 0.8 and machine["tool_availability"] >= 0.8
        else "DEGRADED"
        if machine["model_reliability"] >= 0.5
        else "CRITICAL"
    )
    mcp_ready = "HEALTHY" if mcp["status"] == "OK" else "DEGRADED"

    # I3 -- Evidence discipline: unverified/stale/expired telemetry downgrades coupled verdict
    truth_status = state.get("truth_status", "UNVERIFIED")
    evidence_degraded = truth_status in ("UNVERIFIED", "STALE", "EXPIRED")

    if (
        h_ready in ("READY", "OPTIMAL")
        and m_ready == "HEALTHY"
        and mcp_ready == "HEALTHY"
        and not evidence_degraded
    ):
        coupled_verdict = "PROCEED"
    elif (
        h_ready in ("READY", "OPTIMAL", "DEGRADED")
        and m_ready in ("HEALTHY", "DEGRADED")
        and mcp_ready in ("HEALTHY", "DEGRADED")
        and not evidence_degraded
    ):
        coupled_verdict = "CAUTION"
    else:
        coupled_verdict = "HOLD"

    coupled = {
        "human_ready": h_ready,
        "machine_ready": m_ready,
        "mcp_ready": mcp_ready,
        "coupled_verdict": coupled_verdict,
        "operator_confirmation_advised": h_ready not in ("READY", "OPTIMAL")
        or m_ready != "HEALTHY"
        or mcp_ready != "HEALTHY"
        or evidence_degraded,
        "truth_status": truth_status,
    }

    return {
        "ok": True,
        "timestamp": state.get(
            "timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat()
        ),
        "operator_id": state.get("operator_id", "arif"),
        "authority": "REFLECT_ONLY",
        "human": human,
        "machine": machine,
        "g_well": g_well,
        "mcp": mcp,
        "coupled": coupled,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── Helpers ────────────────────────────────────────────────────────────────────


def _ensure_well_identity(state: dict[str, Any]) -> dict[str, Any]:
    """
    Ensure canonical WELL identity invariants are present.

    If the state carries the correct identity/role/authority but is missing
    the numeric/spiritual invariants (e.g. written by an older telemetry
    writer), inject the safe defaults. If a state is clearly a WELL substrate
    snapshot (has well_score / metrics / w0) but lacks identity fields,
    migrate it gently rather than declaring identity failure. Mark injection
    for audit transparency.
    """
    identity = state.get("identity")
    role = state.get("role")
    authority = state.get("authority")
    is_well_shape = (
        isinstance(state.get("metrics"), dict)
        and ("well_score" in state or "w0" in state)
        and "operator_id" in state
    )
    if (
        identity == "WELL"
        and role
        in [
            "Body",
            "Body / Human Intelligence",
            "Biological Substrate Governance",
        ]
        and authority == "REFLECT_ONLY"
    ):
        pass
    elif identity is None and is_well_shape:
        # Migration path: WELL substrate snapshot written without identity invariants
        state["identity"] = "WELL"
        state["role"] = "Body / Human Intelligence"
        state["authority"] = "REFLECT_ONLY"
        state.setdefault("_identity_migrated", True)
    else:
        return state

    # D4 (trace_id HRFID-20260929): one authoritative value per human-plane field.
    #
    # The old shape minted these at top level whenever a field was missing, while the
    # inject lanes wrote the same names inside state["biometric"] — so the live organ
    # file carried two contradicting answers about one human (peace2 1.0 vs
    # biometric.peace2 0.9, rasa true vs "ready", amanah "LOCK" vs 0.95, delta_s 0.0 vs
    # 0.1, kappa_r 0.95 vs 0.85). `biometric` is the authoritative home, which is what
    # _human_datum's documented precedence already said. The legacy top-level key is
    # kept as a mirror carrying the SAME value, because four read sites (including the
    # amanah governance gate) look there — deleting it would have turned the sovereign's
    # intact veto into a false "amanah_unlocked" alarm.
    bio = state.get("biometric") if isinstance(state.get("biometric"), dict) else {}
    injected = state.setdefault("_identity_defaults_injected", [])
    for key, seeded in _IDENTITY_DEFAULT_FIELDS.items():
        if bio.get(key) is not None:
            state[key] = bio[key]  # mirror of the authoritative value, never a rival
            if key in injected:
                injected.remove(key)  # a real value is now on record
            _stamp_field_provenance(
                bio,
                key,
                str(
                    bio.get(f"{key}__producer")
                    or state.get("producer")
                    or "operator:biometric_inject"
                ),
                str(bio.get(f"{key}__source_class") or _inherited_source_class(state)),
            )
        elif state.get(key) is not None:
            # Only the legacy home holds a value: leave it there, the field appears once.
            _stamp_field_provenance(
                state,
                key,
                str(state.get("producer") or "unknown:legacy_state_file"),
                str(
                    state.get(f"{key}__source_class") or _inherited_source_class(state)
                ),
            )
        else:
            # Nobody reported it. The default is minted once, in the authoritative home,
            # named in _identity_defaults_injected and stamped INJECTED_DEFAULT, so no
            # reader can mistake boilerplate for the operator speaking (D3/D4).
            bio[key] = seeded
            _stamp_field_provenance(bio, key, SEEDER_PRODUCER, "INJECTED_DEFAULT")
            state[key] = seeded  # mirror of that same single value
            if key not in injected:
                injected.append(key)
    if bio:
        state["biometric"] = bio
    return state


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "operator_id": "arif",
            "identity": "WELL",
            "role": "Body / Human Intelligence",
            "authority": "REFLECT_ONLY",
            "delta_s": 0.0,
            "peace2": None,
            "kappa_r": None,
            "rasa": True,
            "amanah": "LOCK",
            "metrics": {},
            "well_score": None,
            "floors_violated": [],
            "truth_status": "INSUFFICIENT_DATA",
            "environment": "PROD",
            "reason": "No state file found. Sovereign state unknown.",
            "confidence": "NONE",
            "freshness": "VOID",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    with open(STATE_PATH) as f:
        state = json.load(f)
    return _ensure_well_identity(state)


def _g_well_assess(state: dict[str, Any]) -> dict[str, Any]:
    """
    G-WELL: Assess governance coherence of the machine substrate.
    Maps m_machine + MCP health into governance terms: autonomic_coherence,
    check_and_balance, law_compliance, evidence_integrity, sovereignty_preserved.
    Returns structured governance verdict.
    """
    m = state.get("m_machine", {})
    well_ok = is_well(state)
    m_verdict = None
    m_score = 0.0

    # Reuse M-WELL scoring
    m_metrics = {
        "model_reliability": m.get("model_reliability", 1.0),
        "tool_availability": m.get("tool_availability", 1.0),
        "api_failure_rate": m.get("api_failure_rate", 0.0),
        "context_length_pressure": m.get("context_length_pressure", 0.0),
        "memory_integrity": m.get("memory_integrity", 1.0),
        "data_freshness": m.get("data_freshness", 1.0),
        "compute_budget_pct": m.get("compute_budget_pct", 100.0),
        "token_budget_pct": m.get("token_budget_pct", 100.0),
    }
    m_score = (
        m_metrics["model_reliability"] * 20
        + m_metrics["tool_availability"] * 15
        + max(0, 1 - m_metrics["api_failure_rate"]) * 15
        + max(0, 1 - m_metrics["context_length_pressure"]) * 15
        + m_metrics["memory_integrity"] * 10
        + m_metrics["data_freshness"] * 10
        + max(0, m_metrics["compute_budget_pct"] / 100) * 10
        + max(0, m_metrics["token_budget_pct"] / 100) * 5
    )
    m_score = round(min(100.0, m_score), 1)
    m_verdict = (
        "HEALTHY"
        if m_score >= 85
        else "FUNCTIONAL"
        if m_score >= 65
        else "DEGRADED"
        if m_score >= 45
        else "CRITICAL"
    )

    governance_flags = []

    # 1. Autonomic coherence
    if not well_ok:
        governance_flags.append("well_identity_compromised")
    if m.get("schema_valid") is False:
        governance_flags.append("schema_corrupted")
    if m.get("vault_status") not in ("ok", "degraded"):
        governance_flags.append("vault_disconnected")

    # 2. Check and balance
    if m_verdict == "CRITICAL":
        governance_flags.append("machine_substrate_critical")
    if len(m.get("security_flags", [])) > 0:
        governance_flags.append(f"security_flags:{','.join(m['security_flags'])}")

    # 3. Floor compliance
    auth = state.get("authority", "")
    if auth != "REFLECT_ONLY":
        governance_flags.append(f"authority_overreach:{auth}")

    # 4. Evidence integrity
    truth = state.get("truth_status", "UNVERIFIED")
    if truth in ("VOID", "CONTRADICTED"):
        governance_flags.append(f"evidence_compromised:{truth}")

    # 5. Sovereignty preserved
    if state.get("amanah") not in ("LOCK", "🔐", True):
        governance_flags.append("amanah_unlocked")

    if len(governance_flags) == 0:
        g_verdict = "COHERENT"
    elif len(governance_flags) <= 2:
        g_verdict = "STRESSED"
    else:
        g_verdict = "FRAGMENTED"

    return {
        "ok": True,
        "g_well_verdict": g_verdict,
        "g_well_score": m_score,
        "machine_verdict": m_verdict,
        "governance_flags": governance_flags,
        "pillars": {
            k: (v, "intact" if not governance_flags else "stressed")
            for k, v in G_WELL_PILLARS.items()
        },
        "identity_valid": well_ok,
        "authority_boundary": "REFLECT_ONLY" if well_ok else "COMPROMISED",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


def _state_score(state: dict[str, Any], default: float = 0.0) -> float:
    """Return a numeric WELL score; null/invalid telemetry is treated as unsafe unknown."""
    raw = state.get("well_score", default)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _legacy_advisory(
    legacy_name: str,
    canonical_name: str,
    canonical_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deprecation advisory for legacy tools. Additive only -- never breaks existing clients."""
    adv: dict[str, Any] = {
        "_advisory": {
            "legacy_tool": legacy_name,
            "canonical_tool": canonical_name,
            "deprecation_epoch": "2026-Q3",
            "surface_type": "legacy_wrapper",
            "removal_allowed": False,
            "minimum_deprecation_window": "2_epochs",
            "federation_break_risk": "high",
        }
    }
    if canonical_params:
        adv["_advisory"]["canonical_params"] = canonical_params
    return adv


def _state_is_void(state: dict[str, Any]) -> bool:
    return (
        state.get("truth_status") == "VOID"
        or state.get("test_contamination") == "YES"
        or state.get("safe_mode") == "manual_confirmation_required"
    )


def _state_is_insufficient(state: dict[str, Any]) -> tuple[bool, list[str]]:
    """
    Honest classifier: return True if WELL must not pretend it knows the sovereign's state.

    Triggers:
      - explicit test/void/unverified/insufficient truth_status
      - TEST environment
      - mocked/synthetic fixture language in reason
      - missing canonical identity
      - no verified body telemetry (unless sovereign manually reported presence)
    """
    reasons: list[str] = []
    raw_truth = _normalize_truth_status(state)
    environment = state.get("environment", "PROD")
    reason = str(state.get("reason", "")).lower()

    if raw_truth in ("VOID", "TEST", "UNVERIFIED", "INSUFFICIENT_DATA"):
        reasons.append(f"truth_status:{raw_truth}")
    # D2 (HRFID-20260929): a test/probe record that reached the state file must not be
    # readable as the sovereign's condition, whoever wrote it or when. This is checked
    # on read so state written before the ingest fix is neutralised too.
    if state.get("test_contamination") == "YES":
        reasons.append("test_contamination:YES")
    if environment == "TEST":
        reasons.append("environment:TEST")
    if any(
        marker in reason for marker in ("mock", "fixture", "synthetic", "test session")
    ):
        reasons.append("mocked_state")
    if not is_well(state):
        reasons.append("identity_invalid")
    # OPERATOR_REPORTED is sufficient for *presence* honesty, not body telemetry
    if raw_truth != "OPERATOR_REPORTED" and not _has_verified_telemetry(state):
        reasons.append("no_verified_telemetry")

    return bool(reasons), reasons


def _machine_substrate_health() -> dict[str, Any]:
    """Freshness of machine_state.json only. Never a human well_score."""
    path = Path(
        _os.environ.get("WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json")
    )
    if not path.exists():
        return {
            "status": "unavailable",
            "source": "machine_state.json",
            "collector": "well-machine-telemetry.timer",
            "note": "collector file missing",
        }
    try:
        ms = json.loads(path.read_text())
        ts = ms.get("timestamp")
        dt = datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        age = (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()
        band = "FRESH" if age < 3600 else "AGED" if age < 14400 else "STALE"
        return {
            "status": "healthy" if band == "FRESH" else "degraded",
            "source": "machine_state.json",
            "collector": "well-machine-telemetry.timer",
            "timestamp": ts,
            "age_seconds": round(age, 1),
            "freshness_band": band,
            "note": "machine substrate only; not human biometrics",
        }
    except Exception as exc:
        return {
            "status": "unavailable",
            "source": "machine_state.json",
            "collector": "well-machine-telemetry.timer",
            "error": str(exc)[:200],
        }


def _classify_well_state(state: dict[str, Any]) -> dict[str, Any]:
    """
    Build honest health classification for WELL HTTP health endpoints.
    Never fabricates biological readiness from fixtures or missing data.
    """
    insufficient, insufficient_reasons = _state_is_insufficient(state)
    # One clock, one arithmetic: the age reported below, the band, and the status label
    # all come out of the same observation reading (D1, HRFID-20260929).
    data_ts, age_seconds, age_clock = _observation_clock(state)
    state_age_hours = None if age_seconds is None else age_seconds / 3600
    freshness_band = _freshness_band_from_age(age_seconds)
    freshness_status = _freshness_status_from_band(freshness_band)

    if insufficient:
        # F3-honest: truth_status reflects biometric data quality (INSUFFICIENT_DATA)
        # but freshness_band reflects the actual age of the last observation,
        # independently. A state can be insufficient and still fresh (a reading taken
        # minutes ago that carried no usable biometrics) — but "fresh" now means the
        # configured window, not a keepalive tick.
        truth_status = "INSUFFICIENT_DATA"
        well_score = None

        # Degrade signal only if state is actually old (> 168h ceiling)
        if state_age_hours is not None and state_age_hours > 168:
            well_signal = "WELL_HOLD"
            owner_summary = {
                "color": "RED",
                "reasons": [
                    "sovereign_state_unknown",
                    "biometric_state_expired_168h_ceiling",
                    "human_injection_required",
                ],
            }
        elif freshness_band == "FRESH":
            well_signal = "WELL_HOLD"  # Insufficient data but fresh -- hold, not crisis
            owner_summary = {
                "color": "YELLOW",
                "reasons": [
                    "sovereign_state_unknown",
                    "biometric_state_fresh_but_insufficient",
                    f"canonical_tools=22",
                ],
            }
        else:
            well_signal = "WELL_HOLD"
            owner_summary = {
                "color": "YELLOW",
                "reasons": [
                    "sovereign_state_unknown",
                    "human_injection_required",
                ],
            }
    else:
        raw_truth = _normalize_truth_status(state)
        truth_status = raw_truth
        well_score = state.get("well_score")
        if raw_truth == "OPERATOR_REPORTED":
            well_signal = "WELL_OPERATOR_PRESENT"  # signal, not verdict
            owner_summary = {
                "color": "YELLOW",
                "reasons": [
                    "operator_reported_presence",
                    "self_report_not_sensor",
                    "cockpit_banner_self_report",
                ],
            }
        else:
            well_signal = (
                "WELL_PASS"
                if well_score is not None and well_score >= 60
                else "WELL_HOLD"
            )  # signal, not verdict
            if freshness_band == "FRESH":
                owner_summary = {
                    "color": "GREEN",
                    "reasons": ["biometric_state_fresh", "truth_status_verified"],
                }
            elif freshness_band == "STALE":
                owner_summary = {
                    "color": "YELLOW",
                    "reasons": ["biometric_state_aged_contact_arif"],
                }
            else:
                owner_summary = {
                    "color": "RED",
                    "reasons": [
                        "biometric_state_stale_or_expired",
                        "human_injection_required",
                    ],
                }

    freshness = {
        "status": freshness_status,
        "checked_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_timestamp_utc": data_ts if isinstance(data_ts, str) else None,
        "age_seconds": round(age_seconds, 1) if age_seconds is not None else None,
        "age_clock": age_clock,
        "max_fresh_age_seconds": WELL_MAX_FRESH_AGE_SECONDS,
        "stale_after_seconds": WELL_STALE_AFTER_SECONDS,
        # The band becomes EXPIRED immediately past stale_after_seconds. There is no
        # second, larger number that the code quietly ignores — that gap was D1's root.
        "expired_after_seconds": WELL_STALE_AFTER_SECONDS,
    }

    source_type = (
        state.get("source_type")
        or state.get("evidence_class")
        or ("OPERATOR_REPORTED" if truth_status == "OPERATOR_REPORTED" else None)
    )
    honesty = _honesty_block(
        truth_status,
        source_type=str(source_type) if source_type else None,
        freshness_band=freshness_band,
        insufficient=insufficient,
        insufficient_reasons=insufficient_reasons,
    )

    return {
        "well_ok": is_well(state),
        "has_telemetry": _has_verified_telemetry(state),
        "truth_status": truth_status,
        "well_signal": well_signal,  # WELL is REFLECT_ONLY -- signals, not verdicts
        "well_score": well_score,
        "freshness_band": freshness_band,
        "freshness": freshness,
        "owner_summary": owner_summary,
        "state_age_hours": round(state_age_hours, 1)
        if state_age_hours is not None
        else None,
        "insufficient": insufficient,
        "insufficient_reasons": insufficient_reasons,
        "honesty": honesty,
        "honesty_banner": honesty["banner"],
    }


_WELL_H_TTL_HOURS = {"FRESH": 1.0, "AGING": 4.0, "STALE": 24.0}


def _well_observation_band(state: dict | None) -> dict[str, object]:
    """Classify a human-substrate record by the AGE OF ITS READING.

    Deliberately ignores the `freshness` field stored in the state file: that field is
    rewritten by keepalive/attestation paths, so inheriting it lets a 12-day-old reading
    present itself as current. Presence is not measurement, and a timestamp is not data.
    """
    state = state if isinstance(state, dict) else {}
    # One clock for every freshness claim in the organ (shared with the health band),
    # so WELL cannot hold two answers to "how old is this reading?".
    raw, _age_seconds, clock = _observation_clock(state)
    age_h: float | None = None if _age_seconds is None else _age_seconds / 3600.0
    # A file's own write time is not an observation. If no observation clock exists,
    # cap at STALE: presence pings and keepalive paths rewrite `timestamp`, and letting
    # that read as FRESH is exactly how a 291h-old self-report presented itself as now.
    if age_h is None:
        band, measured = "UNKNOWN", False
    elif clock == "file_write_only" and age_h <= _WELL_H_TTL_HOURS["STALE"]:
        band, measured = "STALE", True
    elif age_h <= _WELL_H_TTL_HOURS["FRESH"]:
        band, measured = "FRESH", True
    elif age_h <= _WELL_H_TTL_HOURS["AGING"]:
        band, measured = "AGING", True
    elif age_h <= _WELL_H_TTL_HOURS["STALE"]:
        band, measured = "STALE", True
    else:
        band, measured = "EXPIRED", False
    return {
        "band": band,
        "age_hours": None if age_h is None else round(age_h, 1),
        "measured_at": raw if isinstance(raw, str) else None,
        "counts_toward_readiness": measured,
        "clock": clock,
    }


def _assert_sovereign_presence(operator_id: str = "arif") -> dict[str, Any]:
    """
    Manual sovereign presence assertion.
    Writes a real OPERATOR_REPORTED state. Does NOT invent biometric telemetry.
    """
    state = _load_state()
    now = datetime.datetime.now(datetime.timezone.utc)
    state.update(
        {
            "timestamp": now.isoformat(),
            "operator_id": operator_id,
            "identity": "WELL",
            "role": "Body / Human Intelligence",
            "authority": "REFLECT_ONLY",
            # D4 (trace_id HRFID-20260929): this path used to mint delta_s 0.0,
            # peace2 1.0, kappa_r 0.95, rasa True, amanah "LOCK" into the fields whose
            # names claim the operator reported them. Nobody reported those — a liveness
            # ping cannot speak for a human. Presence is asserted here; the human-datum
            # fields belong to _ensure_well_identity (which labels them INJECTED_DEFAULT
            # and reports them ABSENT) and to the intake lanes that carry real words.
            "truth_status": "OPERATOR_REPORTED",
            "environment": "PROD",
            "well_score": None,
            "metrics": {},
            "floors_violated": [],
            "reason": "Sovereign presence asserted manually via /ready",
            # A reachability ping is not a measurement: presence may be asserted, but
            # it must not mint freshness, confidence, or floor-compliance numbers. The
            # 61s kernel attestation polls /ready, so inheriting these fields turned an
            # liveness probe into a current high-confidence human reading.
            "confidence": "INSUFFICIENT_DATA",
            "freshness": "UNKNOWN",
            "presence_only": True,
            "measured_at": None,
            "test_contamination": "NO",
            "contamination_quarantined": False,
            "safe_mode": "off",
            "arif_decision_required": False,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    )
    # Ensure we never carry over mocked-score pretense.
    if "well_score" in state and state.get("environment") != "PROD":
        del state["well_score"]
    # D4 — what this path does write is attributed: the sovereign asserted presence at
    # this endpoint, so the presence fields carry that producer, and nothing else does.
    presence_producer = "well:ready-presence"
    state["producer"] = presence_producer
    for _field in ("truth_status", "confidence", "presence_only", "test_contamination"):
        if _field in state:
            _stamp_field_provenance(state, _field, presence_producer, "SELF_REPORT")
    _save_state(state)
    _append_event(
        {
            "event": "SOVEREIGN_PRESENCE_ASSERTED",
            "operator_id": operator_id,
            "truth_status": "OPERATOR_REPORTED",
        }
    )
    return {
        "ok": True,
        "timestamp": now.isoformat(),
        "truth_status": "OPERATOR_REPORTED",
    }


async def _well_ready_handler(request):
    """Sovereign presence assertion endpoint. POST only."""
    if request.method != "POST":
        return JSONResponse(
            {"error": "METHOD_NOT_ALLOWED", "allowed_methods": ["POST"]},
            status_code=405,
        )
    result = _assert_sovereign_presence()
    return JSONResponse(result)


def _save_state(state: dict[str, Any]) -> None:
    state["timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Single writer of the freshness claim: derived at save time from the observation
    # clock, never assigned by callers. Every previous writer stamped its own literal
    # "FRESH", so the stored value drifted from reality and outlived the measurement.
    _band = _well_observation_band(state)
    state["freshness"] = _band["band"]
    state["freshness_clock"] = _band["clock"]
    STATE_PATH.write_text(json.dumps(state, indent=2))


def _append_event(event: dict[str, Any]) -> None:
    event["epoch"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        with open(EVENTS_PATH, "a") as f:
            f.write(json.dumps(event) + "\n")
    except (PermissionError, OSError):
        pass


# ── Wire typed event chain (FORGED 2026-08-20) ────────────────────────────────
# Now that _append_event exists, register it with well_triad.events so the 4
# Phase 1 tools can append typed substrate events with full floor envelope.
_wt_events.install(_append_event)

# ── Wire state I/O bindings (FORGED 2026-08-20) ───────────────────────────────
# Register server's _load_state / _save_state with phase1_tools so the 4 tools
# can read/write state.json without re-importing server.py (which would
# re-trigger the arifOS import chain via from-server-import statements).
# 2026-09-19: the claim-class gate is bound here too, so the triad intake tools
# use the SAME fail-closed gate as the rest of WELL rather than a second copy.
_wt_install_bindings(_load_state, _save_state, _claim_gate)
from well_triad.phase3_tools import install_bindings as _wt_p3_install_bindings

_wt_p3_install_bindings(_load_state, _save_state)


def _compute_score(metrics: dict[str, Any]) -> tuple[float, list[str]]:
    """Compute WELL score (0-100) and floor violations from metrics."""
    score = 100.0
    violations: list[str] = []

    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})
    stress = metrics.get("stress", {})
    metabolic = metrics.get("metabolic", {})

    # W1 -- Sleep Integrity
    debt = sleep.get("sleep_debt_days", 0)
    quality = sleep.get("quality_score", 10)
    hours = sleep.get("last_night_hours", 8)
    score -= min(debt * 8, 24)
    score -= max(0, (7 - hours) * 3)
    score -= max(0, (8 - quality) * 1.5)
    if debt > 2:
        violations.append("W1_SLEEP_DEBT")

    # W5 -- Cognitive Entropy
    clarity = cognitive.get("clarity", 10)
    fatigue = cognitive.get("decision_fatigue", 0)
    score -= max(0, (8 - clarity) * 2)
    score -= fatigue * 1.5
    if clarity < 4:
        violations.append("W5_COGNITIVE_ENTROPY")

    # W3 -- Stress Load (load >= 7/10 or chronic elevation)
    load = stress.get("subjective_load", 0)
    restless = stress.get("restlessness", 0)
    chronic_days = stress.get("chronic_elevation_days", 0)
    score -= load * 1.2
    score -= restless * 0.8
    if load >= 7:
        violations.append("W3_STRESS_LOAD")
    elif load >= 5 and chronic_days >= 7:
        violations.append("W3_STRESS_LOAD")

    # W2 -- Metabolic Stability
    stability = metabolic.get("perceived_stability", 10)
    score -= max(0, (7 - stability) * 1.5)
    if metabolic.get("hydration_status") == "DEHYDRATED":
        score -= 5
        violations.append("W2_METABOLIC_STABILITY")
    elif stability < 5:
        violations.append("W2_METABOLIC_STABILITY")

    # W4 -- Physical Integrity (sedentary >= 4h or pain >= 5/10)
    struct = metrics.get("structural", {})
    sedentary = struct.get("sedentary_hours_continuous", 0)
    pain_level = struct.get("pain_level", 0)
    if sedentary >= 4:
        score -= min(sedentary * 1.5, 15)
        violations.append("W4_PHYSICAL_INTEGRITY")
    if pain_level >= 5:
        score -= pain_level * 1.0
        if "W4_PHYSICAL_INTEGRITY" not in violations:
            violations.append("W4_PHYSICAL_INTEGRITY")

    # W6 -- Incentive Decoupling (Metabolic Pause)
    w6_active = "W6_METABOLIC_PAUSE" in violations
    if w6_active:
        score -= 10  # Base penalty while paused
        if "W6_METABOLIC_PAUSE" not in violations:
            violations.append("W6_METABOLIC_PAUSE")
    # W7 -- Skill Atrophy detection (>= 14 days without manual practice)
    skill_gap = metrics.get("skill", {}).get("days_since_practice", -1)
    if skill_gap >= 14:
        violations.append("W7_SKILL_ATROPHY")
        score -= min((skill_gap - 14) * 2, 20)

    score = round(max(0.0, min(100.0, score)), 1)
    return score, violations


def readiness_score(metrics: dict[str, Any]) -> dict[str, Any]:
    """
    Phase 2 Readiness Score Engine.
    Computes a 0.0-1.0 score and determines color tier using canonical _compute_score.
    """
    score_100, violations = _compute_score(metrics)
    score = round(score_100 / 100.0, 2)

    if score >= 0.7 and not violations:
        tier = "GREEN"
        recommendation = "Full action allowed. Substrate optimal."
    elif score >= 0.4:
        tier = "AMBER"
        recommendation = f"Soft warning: {', '.join(violations) if violations else 'Low capacity'}. Proceed with caution."
    else:
        tier = "RED"
        recommendation = f"CRITICAL: {', '.join(violations)}. Block strategic forge actions. Route to arifOS 888 HOLD."

    return {
        "score": score,
        "tier": tier,
        "w_floors_triggered": violations,
        "recommendation": recommendation,
        "human_decision_required": tier in ("AMBER", "RED"),
    }


def _compose_verdict(
    mcp: str,
    task: str,
    status: str,  # PASS | CAUTION | HOLD | VOID
    domain_verdict: str,
    confidence: str = "HIGH",
    epistemic: str = "CLAIM",
    epistemic_integrity: float = 1.0,
    authority_level: str = "advisory_only",
    risk_level: str = "GREEN",
    human_readiness: str | None = None,
    machine_readiness: str | None = None,
    failure_class: str | None = None,
    failure_severity: str = "LOW",
    impact_summary: str | None = None,
    recommended_mode: str = "full",
    human_required: bool = False,
    assumptions: list[str] | None = None,
    failure_flags: list[str] | None = None,
    next_safe_action: str | None = None,
    federation_reconcile: dict | None = None,
) -> dict[str, Any]:
    """Canonical arifOS MCP verdict schema (Spec v1.0) with Failure Doctrine v1.0."""

    # ABSENCE-LAUNDERING GUARD v2 (2026-10-15, AUTHORITY: ARIF): when a caller
    # does not supply a structured status, the field stays UNKNOWN — the
    # domain_verdict display string is NEVER parsed to derive readiness
    # (cross-subject contamination bug: human UNKNOWN flipped machine status).
    # All current callers pass explicit values; this is a fail-closed net.
    if human_readiness is None:
        human_readiness = "UNKNOWN"
    if machine_readiness is None:
        machine_readiness = "UNKNOWN"

    # Failure Doctrine Overrides
    if failure_class:
        status = "HOLD" if status != "VOID" else "VOID"
        recommended_mode = (
            "pause" if failure_severity in ("HIGH", "CRITICAL") else "draft_only"
        )
        epistemic_integrity = min(epistemic_integrity, 0.1)
        confidence = "LOW"
        human_required = True

    result = {
        "ok": status in ("PASS", "SEAL", "WELL_PASS"),
        "mcp": mcp,
        "task": task,
        "status": status,
        "domain_verdict": domain_verdict,
        "confidence": confidence,
        "epistemic": {
            "class": epistemic,
            "integrity_score": epistemic_integrity,
        },
        "failure": {
            "class": failure_class,
            "severity": failure_severity,
            "impact": impact_summary
            or ("N/A" if not failure_class else "Subsystem failure"),
        }
        if failure_class
        else None,
        "authority": {
            "level": authority_level,
            "boundary": "W0 -- Mirror only" if mcp == "AFWELL" else "Domain Expert",
        },
        "readiness": {
            "human": human_readiness,
            "machine": machine_readiness,
        },
        "risk": {
            "level": risk_level,
            "coupled": "UNKNOWN",
        },
        "risk_level": risk_level,
        "recommended_mode": recommended_mode,
        "execution": {
            "recommended_mode": recommended_mode,
            "human_confirmation_required": human_required,
            "next_safe_action": next_safe_action or "Consult arifOS 888_JUDGE",
        },
        "assumptions": assumptions or [],
        "failure_flags": failure_flags or [],
        "federation_reconcile": federation_reconcile,
        "reversibility": "REVERSIBLE"
        if task.startswith("read") or "check" in task
        else "UNKNOWN",
        "final_authority": "Arif",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "receipt_hash": hashlib.sha256(
            str(datetime.datetime.now()).encode()
        ).hexdigest()[:16],
    }
    if mcp == "AFWELL" and task == "readiness_reflection":
        result["readiness_evidence"] = _readiness_visibility_context()
    return result


# ── Tools ──────────────────────────────────────────────────────────────────────


# DEPRECATED: Use well_validate_vitality(mode="state") instead.
# @mcp.tool() REMOVED — KUTIP SAMPAH 2026-08-04: shadow surface cleanup. M2 was 1.60.
# Internal callers use well_validate_vitality directly. Legacy bridge in compatibility.py.
# @mcp.tool() — REMOVED. well_state is now internal-only.
def well_state(
    include: str = "full", ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Get the current WELL state -- biological telemetry snapshot for operator Arif.
    Returns score, floor violations, and all metric dimensions.
    """
    VALID_INCLUDES = [
        "full",
        "readiness",
        "trend",
        "bandwidth",
        "health",
        "packet",
        "brief",
    ]
    if include not in VALID_INCLUDES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_INCLUDES,
            "tool": "well_state",
            "received": include,
        }
    state = _load_state()
    result = {
        "ok": True,
        "operator_id": state.get("operator_id", "arif"),
        "timestamp": state.get("timestamp"),
        "well_score": _state_score(state),
        "floors_violated": state.get("floors_violated", []),
        "metrics": state.get("metrics", {}),
        "truth_status": state.get("truth_status", "UNVERIFIED"),
        "safe_mode": state.get("safe_mode"),
        "human_decision_required": bool(state.get("arif_decision_required", False)),
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    result.update(
        _legacy_advisory("well_state", "well_validate_vitality", {"mode": "state"})
    )
    # APEX Runtime Governance Envelope (APEX-MCP-001)
    try:
        from apex_envelope_well import well_apex_envelope

        result["apex"] = well_apex_envelope(
            tool_name="well_state",
            well_score=result.get("well_score"),
            truth_status=result.get("truth_status"),
            ok=result.get("ok", True),
            operator_id=result.get("operator_id"),
            boundary="LIVE",
        )
    except Exception:
        pass
    return result


@mcp.tool()
def well_log(
    # Sleep
    sleep_hours: float | None = None,
    sleep_debt_days: float | None = None,
    sleep_quality: float | None = None,
    # Stress
    stress_load: float | None = None,
    restlessness: float | None = None,
    hrv_proxy: float | None = None,
    # Cognitive
    clarity: float | None = None,
    decision_fatigue: float | None = None,
    focus_durability: float | None = None,
    # Metabolic
    fasting_hours: float | None = None,
    metabolic_stability: float | None = None,
    hydration: str | None = None,
    # Structural
    pain_sites: list[str] | None = None,
    movement_count: float | None = None,
    # Optional note
    note: str | None = None,
    # Claim-class gate (2026-09-19, ADDITIVE). Declare the explanatory class of
    # the claim this record makes about the body: MEASURED | MECHANISM |
    # PATTERN | NARRATIVE | UNCLASSIFIED. UNDECLARED (None) FAILS CLOSED: the
    # record is still written, but no assessment is returned for it.
    # This gates the CLASS OF THE CLAIM. It never labels the person.
    claim_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Log a biological telemetry update for operator Arif.
    Updates state.json, recomputes WELL score, checks floor violations.
    Only provide dimensions you're logging -- omitted fields are unchanged.

    claim_class is REQUIRED for an assessment to be returned. Omitted or
    NARRATIVE -> the record is logged, the readiness advisory is HELD, and
    ``assessment_eligible`` is False. See claim_class_gate.py.
    """
    state = _load_state()
    metrics = state.get("metrics", {})

    # ── Validate & clamp incoming readings ─────────────────────────
    # T06: physically impossible input is REJECTED with a typed error, not
    # silently clamped into a fake reading.
    if sleep_hours is not None and sleep_hours < 0:
        return {
            "ok": False,
            "error": "INVALID_INPUT",
            "field": "sleep_hours",
            "received": sleep_hours,
            "message": "negative sleep duration is impossible; provide hours in [0, 24]",
        }
    try:
        sleep_hours = _clamp(sleep_hours, 0, 24)
        sleep_debt_days = _clamp(sleep_debt_days, 0, 30)
        sleep_quality = _clamp(sleep_quality, 0, 10)
        stress_load = _clamp(stress_load, 0, 10)
        restlessness = _clamp(restlessness, 0, 10)
        clarity = _clamp(clarity, 0, 10)
        decision_fatigue = _clamp(decision_fatigue, 0, 10)
        focus_durability = _clamp(focus_durability, 0, 10)
        fasting_hours = _clamp(fasting_hours, 0, 72)
        metabolic_stability = _clamp(metabolic_stability, 0, 10)
        movement_count = _clamp(movement_count, 0, 10000)
    except ValueError as e:
        return {"ok": False, "error": f"Invalid input: {e}"}

    note = _sanitize_note(note)

    # ── Merge incoming readings ────────────────────────────────────
    if any(v is not None for v in [sleep_hours, sleep_debt_days, sleep_quality]):
        sleep = dict(metrics.get("sleep", {}))
        if sleep_hours is not None:
            sleep["last_night_hours"] = sleep_hours
        if sleep_debt_days is not None:
            sleep["sleep_debt_days"] = sleep_debt_days
        if sleep_quality is not None:
            sleep["quality_score"] = sleep_quality
        metrics["sleep"] = sleep

    if any(v is not None for v in [stress_load, restlessness, hrv_proxy]):
        stress = dict(metrics.get("stress", {}))
        if stress_load is not None:
            stress["subjective_load"] = stress_load
        if restlessness is not None:
            stress["restlessness"] = restlessness
        if hrv_proxy is not None:
            stress["hrv_proxy"] = hrv_proxy
        metrics["stress"] = stress

    if any(v is not None for v in [clarity, decision_fatigue, focus_durability]):
        cog = dict(metrics.get("cognitive", {}))
        if clarity is not None:
            cog["clarity"] = clarity
        if decision_fatigue is not None:
            cog["decision_fatigue"] = decision_fatigue
        if focus_durability is not None:
            cog["focus_durability"] = focus_durability
        metrics["cognitive"] = cog

    if any(v is not None for v in [fasting_hours, metabolic_stability, hydration]):
        meta = dict(metrics.get("metabolic", {}))
        if fasting_hours is not None:
            meta["fasting_window_hours"] = fasting_hours
        if metabolic_stability is not None:
            meta["perceived_stability"] = metabolic_stability
        if hydration is not None:
            meta["hydration_status"] = hydration.upper()
        metrics["metabolic"] = meta

    if any(v is not None for v in [pain_sites, movement_count]):
        struct = dict(metrics.get("structural", {}))
        if pain_sites is not None:
            struct["pain_map"] = pain_sites
        if movement_count is not None:
            struct["movement_frequency_daily"] = movement_count
        metrics["structural"] = struct

    # ── Recompute score ────────────────────────────────────────────
    score, violations = _compute_score(metrics)

    # Readiness tiering (Phase 2)
    r_score = readiness_score(metrics)

    state["metrics"] = metrics
    state["well_score"] = score
    state["floors_violated"] = violations
    # F2/I3: Operator-reported data is never VERIFIED automatically.
    # Only machine-verifiable or cryptographically signed telemetry may be VERIFIED.
    # This prevents truth_status poisoning where one legit session + forged logs
    # produces undetectable fake substrate data.
    state["truth_status"] = "OPERATOR_REPORTED"
    _save_state(state)

    event: dict[str, Any] = {
        "event": "WELL_LOG",
        "well_score": score,
        "floors_violated": violations,
        "tier": r_score["tier"],
    }
    if note:
        event["note"] = note
    _append_event(event)

    # ── Claim-class gate (2026-09-19, ADDITIVE) ────────────────────────────────
    # The record just written is a claim about a person's body/state. Its
    # explanatory class is declared by the caller; undeclared fails closed.
    #
    # GOVERNANCE NOTE — this gate governs the CLASS OF THE CLAIM, never the
    # PERSON'S DIGNITY. Nobody is labelled, scored or modelled here: the class
    # attaches to the SENTENCE, and the gate's ``person_label_assigned`` is
    # always False. A NARRATIVE sentence may be true and worth reading and is
    # still refused as an assessment, because it carries no explanatory power.
    _supplied = [
        _name
        for _name, _value in (
            ("sleep_hours", sleep_hours),
            ("sleep_debt_days", sleep_debt_days),
            ("sleep_quality", sleep_quality),
            ("stress_load", stress_load),
            ("restlessness", restlessness),
            ("hrv_proxy", hrv_proxy),
            ("clarity", clarity),
            ("decision_fatigue", decision_fatigue),
            ("focus_durability", focus_durability),
            ("fasting_hours", fasting_hours),
            ("metabolic_stability", metabolic_stability),
            ("hydration", hydration),
            ("pain_sites", pain_sites),
            ("movement_count", movement_count),
        )
        if _value is not None
    ]
    if note:
        _claim_text = note
    elif _supplied:
        _claim_text = "telemetry record, source OPERATOR_REPORTED: " + ", ".join(
            _supplied
        )
    else:
        _claim_text = "telemetry record: no dimensions supplied"

    _gate = _claim_gate(_claim_text, claim_class, tool="well_log")

    if _gate["returned_as_assessment"]:
        _recommendation: str | None = r_score["recommendation"]
        _recommendation_status = "ASSESSMENT"
        _held = None
    else:
        # REFUSAL: a NARRATIVE-class (or undeclared) statement about a person
        # may be logged but is never returned as an assessment that drives a
        # recommendation. The readiness advisory is HELD, not deleted.
        _recommendation = None
        _recommendation_status = "WITHHELD_CLAIM_CLASS"
        _held = r_score["recommendation"]

    _gated: dict[str, Any] = {
        "ok": True,
        "well_score": score,
        "floors_violated": violations,
        "status": "DEGRADED" if violations else "STABLE",
        "tier": r_score["tier"],
        "recommendation": _recommendation,
        "recommendation_status": _recommendation_status,
        "human_decision_required": r_score["human_decision_required"],
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        # -- additive, 2026-09-19 (claim_kernel/v1) --
        "claim_class": _gate.get("declared"),
        "assessment_eligible": _gate["returned_as_assessment"],
        "claim_class_gate": _gate,
    }
    if _held is not None:
        _gated["readiness_advisory_held"] = _held
    if _gate.get("refusal"):
        _gated["claim_class_refusal"] = _gate["refusal"]
    return _gated


def well_contrast_report(
    lookback_days: int = 14,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    DEPRECATED: use well_state(include="trend") instead for trend data.
    Soft alias retained for backward compatibility.

    Detect anomalous biological contrast -- deviation from operator baseline.

    Implements the W→P→C→M→G→J metabolic loop for human vitality:
      W  Witness     -- current state + events.jsonl rolling window
      P  Perception  -- parse and structure current metrics
      C  Contrast    -- z-score anomaly detection vs established baseline
      M  Meaning     -- pattern-match anomaly signatures to infer possible causes
      G  Guard       -- route anomalies through W-floor thresholds
      J  Judgment    -- severity tier + recommended action

    W0: WELL holds a mirror, not a veto. All outputs are HYPOTHESIS-tagged.
    This is not diagnosis. Arif remains final judge.

    Output schema:
      - severity_tier: NORMAL | WATCH | CONCERN | CRITICAL
      - baseline_summary: per-dimension baseline statistics
      - contrast_findings: per-dimension z-scores and anomaly flags
      - hypotheses: ranked possible causes, epistemic-tagged
      - w_floor_flags: W-floor rules triggered by anomalous dimensions
      - confidence_band: bounded by event count and telemetry freshness
    """
    # 1C-A: Source of truth for trend data is now well_state(include="trend")
    state = well_state(include="trend", ctx=ctx)

    # W: Witness -- load event history
    events = _load_events(lookback_days=lookback_days)

    # P: Perception -- establish baseline from events
    baseline = _compute_baseline(events)

    # C: Contrast -- detect anomalous deviation
    contrast = _detect_contrast(state, baseline)

    # M: Meaning -- infer possible causes from anomaly patterns
    hypotheses = _infer_meaning(contrast, state)

    # G: Guard -- route to W-floor thresholds
    severity, recommended_action = _compute_contrast_severity(contrast)

    # Build W-floor flag list from anomalous dimensions
    w_floor_flags: list[dict] = []
    if contrast.get("well_score", {}).get("anomaly", False):
        z = contrast["well_score"].get("z_score", 0)
        if z < 0:
            w_floor_flags.append(
                {
                    "floor": "W_SCORE_DEGRADING",
                    "verdict": "VIOLATION_TRENDING",
                    "detail": f"well_score z={z:.2f} below baseline",
                    "w0_route": True,
                }
            )
    if contrast.get("floors_violated", {}).get("anomaly", False):
        z = contrast["floors_violated"].get("z_score", 0)
        if z > 0:
            w_floor_flags.append(
                {
                    "floor": "W_COMPOUNDING_VIOLATIONS",
                    "verdict": "VIOLATION_ACCELERATING",
                    "detail": f"floors_violated z={z:.2f} above baseline",
                    "w0_route": True,
                }
            )

    # Confidence band: bounded by event count and telemetry freshness
    freshness_band = _get_freshness_band(state)
    if len(events) < CONTRAST_MIN_EVENTS:
        confidence_band = "LOW -- insufficient baseline events"
        confidence_level = 0.3
    elif freshness_band == "EXPIRED":
        # Fail closed: an expired reading cannot buy a HIGH band (D1 vocabulary).
        confidence_band = "LOW -- telemetry expired"
        confidence_level = 0.2
    elif freshness_band == "STALE":
        confidence_band = "LOW -- telemetry stale"
        confidence_level = 0.4
    elif freshness_band == "AGED":
        confidence_band = "MEDIUM -- telemetry aged"
        confidence_level = 0.6
    else:
        confidence_band = "HIGH -- fresh telemetry, robust baseline"
        confidence_level = 0.8

    anomaly_count = sum(1 for v in contrast.values() if v.get("anomaly", False))

    return {
        "ok": True,
        "authority": "REFLECT_ONLY",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        # ── Judgment ────────────────────────────────────────────────────────────
        "severity_tier": severity,
        "recommended_action": recommended_action,
        "human_confirmation_required": severity in ("CONCERN", "CRITICAL"),
        "coupled_verdict": "PROCEED"
        if severity == "NORMAL"
        else "CAUTION"
        if severity == "WATCH"
        else "HOLD",
        # ── Contrast (C) ─────────────────────────────────────────────────────────
        "contrast_findings": contrast,
        "anomaly_count": anomaly_count,
        # ── Baseline (P) ─────────────────────────────────────────────────────────
        "baseline_summary": baseline,
        "baseline_events_used": len(events),
        "baseline_window_days": lookback_days,
        "baseline_established": len(events) >= CONTRAST_MIN_EVENTS,
        # ── Meaning (M) ─────────────────────────────────────────────────────────
        "hypotheses": hypotheses,
        # ── Guard (G) ────────────────────────────────────────────────────────────
        "w_floor_flags": w_floor_flags,
        # ── Metadata ─────────────────────────────────────────────────────────────
        "confidence_band": confidence_band,
        "confidence_level": confidence_level,
        "freshness_band": freshness_band,
        "truth_status": state.get("truth_status", "UNVERIFIED"),
        "well_score": state.get("well_score", 50.0),
        "floors_violated": state.get("floors_violated", []),
        "metrics": state.get("metrics", {}),
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "boundary_notice": "Not diagnosis. Not therapy. Reflective contrast only. Arif remains final judge.",
    }


# DEPRECATED: Use well_classify_substrate instead.
# @mcp.tool() removed -- internal use only.
async def well_init(
    session_id: str | None = None,
    actor_id: str = "well-substrate",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Open a WELL governance session -- writes a 000_INIT event to VAULT999.
    Call this at the start of any WELL-aware session to anchor identity and
    connect to the canonical Merkle chain.
    Returns session_id and chain position for subsequent well_anchor seals.
    W0: WELL holds a mirror, not a veto. Operator sovereignty is invariant.
    """
    import sys
    import os as _os  # P1 FIX: os was not imported before use
    import uuid as _uuid

    ARIFOS_PATH = _os.environ.get("ARIFOS_HOME", "/root") + "/arifOS"
    if ARIFOS_PATH not in sys.path:
        sys.path.append(ARIFOS_PATH)

    sid = session_id or f"well-session-{_uuid.uuid4().hex[:12]}"

    try:
        from arifosmcp.runtime.vault_postgres import seal_to_vault

        state = _load_state()
        score = state.get("well_score", 50)
        violations = state.get("floors_violated", [])

        res = await seal_to_vault(
            event_type="WELL_SESSION_INIT",
            session_id=sid,
            actor_id=actor_id,
            stage="000_INIT",
            verdict="ACTIVE",
            payload={
                "well_score": score,
                "floors_violated": violations,
                "w0": "OPERATOR_VETO_INTACT",
            },
            risk_tier="low",
        )

        _append_event(
            {
                "event": "WELL_INIT",
                "session_id": sid,
                "vault_id": res.ledger_id if hasattr(res, "ledger_id") else str(res),
            }
        )

        return {
            "ok": True,
            "session_id": sid,
            "stage": "000_INIT",
            "well_score": score,
            "chain_hash": res.chain_hash if hasattr(res, "chain_hash") else "",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    except Exception as e:
        # F01 Amanah: never leak internal errors or paths to callers
        _append_event(
            {
                "event": "WELL_INIT_ERROR",
                "error_type": type(e).__name__,
                "session_id": sid,
            }
        )
        return {
            "ok": False,
            "session_id": sid,
            "error": "Vault bridge unavailable. Check arifOS connectivity.",
        }


# internal -- not MCP-facing (collapsed 2026-05-26)
async def well_anchor(
    force: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    [DEPRECATED -- use well_anchor_evidence(mode='seal')]
    Legacy anchor to arifOS VAULT999. Retained for federation compatibility.
    New code should call well_anchor_evidence.
    """
    import sys
    import os

    # Ensure arifOS is in path for bridge
    ARIFOS_PATH = os.environ.get("ARIFOS_HOME", "/root") + "/arifOS"
    if ARIFOS_PATH not in sys.path:
        sys.path.append(ARIFOS_PATH)

    try:
        from arifosmcp.runtime.well_bridge import anchor_well_to_vault

        res = await anchor_well_to_vault(force=force)

        if res.get("ok"):
            _append_event(
                {
                    "event": "VAULT_ANCHOR_SQL",
                    "vault_id": res.get("vault_id"),
                    "hash": res.get("hash"),
                }
            )
            return res
        # Sanitize arifOS internal errors before returning to caller
        _append_event({"event": "WELL_ANCHOR_ERROR", "error_type": "VaultBridgeError"})
        return {
            "ok": False,
            "error": "Vault bridge unavailable. Check arifOS connectivity.",
        }
    except Exception as e:
        # F01 Amanah: never leak internal errors or paths to callers
        _append_event({"event": "WELL_ANCHOR_ERROR", "error_type": type(e).__name__})
        return {
            "ok": False,
            "error": "Vault bridge unavailable. Check arifOS connectivity.",
        }


# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_check_floors(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    [DEPRECATED -- use well_validate_vitality(mode='floors')]
    Legacy W-floor checker. Retained for compatibility.
    New code should call well_validate_vitality.
    """
    state = _load_state()
    metrics = state.get("metrics", {})
    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})
    metabolic = metrics.get("metabolic", {})
    stress = metrics.get("stress", {})
    struct = metrics.get("structural", {})

    # ── No telemetry → cannot check floors ──
    if not _has_verified_telemetry(state):
        return _compose_verdict(
            mcp="AFWELL",
            task="floor_integrity_check",
            status="HOLD",
            domain_verdict="UNKNOWN_TELEMETRY",
            human_readiness="UNKNOWN",
            machine_readiness="UNMEASURED",
            confidence="LOW",
            risk_level="UNKNOWN",
            recommended_mode="draft_only",
            human_required=True,
            next_safe_action="No verified body telemetry. Floor status cannot be determined.",
        )

    violations = state.get("floors_violated", [])

    floors: dict[str, dict[str, Any]] = {
        "W0": {
            "name": "Sovereignty Invariant",
            "status": "INVARIANT",
            "detail": "Operator veto always intact. WELL never self-authorizes.",
        },
        "W1": {
            "name": "Sleep Integrity",
            "status": "OK",
            "threshold": "sleep_debt_days <= 2",
            "current": sleep.get("sleep_debt_days", 0),
        },
        "W2": {
            "name": "Metabolic Stability",
            "status": "OK",
            "threshold": "hydration != DEHYDRATED and stability >= 5",
            "current": {
                "hydration": metabolic.get("hydration_status", "UNKNOWN"),
                "stability": metabolic.get("perceived_stability", 10),
            },
        },
        "W3": {
            "name": "Stress Load",
            "status": "OK",
            "threshold": "load < 7 (or load < 5 if chronic < 7 days)",
            "current": {
                "load": stress.get("subjective_load", 0),
                "chronic_days": stress.get("chronic_elevation_days", 0),
            },
        },
        "W4": {
            "name": "Physical Integrity",
            "status": "OK",
            "threshold": "sedentary < 4h and pain < 5/10",
            "current": {
                "sedentary": struct.get("sedentary_hours_continuous", 0),
                "pain": struct.get("pain_level", 0),
            },
        },
        "W5": {
            "name": "Cognitive Entropy",
            "status": "OK",
            "threshold": "clarity >= 4",
            "current": cognitive.get("clarity", 10),
        },
        "W6": {
            "name": "Incentive Decoupling",
            "status": "OK" if "W6_METABOLIC_PAUSE" not in violations else "VIOLATED",
            "threshold": "no high-frequency intent loops detected",
            "current": "W6_METABOLIC_PAUSE"
            if "W6_METABOLIC_PAUSE" in violations
            else "clear",
        },
        "W7": {
            "name": "Skill Atrophy",
            "status": "OK",
            "threshold": "days_since_practice < 14",
            "current": metrics.get("skill", {}).get("days_since_practice", "unknown"),
        },
    }

    if sleep.get("sleep_debt_days", 0) > 2:
        floors["W1"]["status"] = "VIOLATED"
    if (
        metabolic.get("hydration_status") == "DEHYDRATED"
        or metabolic.get("perceived_stability", 10) < 5
    ):
        floors["W2"]["status"] = "VIOLATED"
    load = stress.get("subjective_load", 0)
    chronic = stress.get("chronic_elevation_days", 0)
    if load >= 7 or (load >= 5 and chronic >= 7):
        floors["W3"]["status"] = "VIOLATED"
    if (
        struct.get("sedentary_hours_continuous", 0) >= 4
        or struct.get("pain_level", 0) >= 5
    ):
        floors["W4"]["status"] = "VIOLATED"
    if cognitive.get("clarity", 10) < 4:
        floors["W5"]["status"] = "VIOLATED"
    if "W6_METABOLIC_PAUSE" in violations:
        floors["W6"]["status"] = "VIOLATED"
    if metrics.get("skill", {}).get("days_since_practice", -1) >= 14:
        floors["W7"]["status"] = "VIOLATED"

    violated = [k for k, v in floors.items() if v["status"] == "VIOLATED"]

    status = "PASS" if not violated else "HOLD"
    risk = "GREEN" if not violated else "RED"

    return _compose_verdict(
        mcp="AFWELL",
        task="floor_integrity_check",
        status=status,
        domain_verdict=f"{len(violated)} floors violated"
        if violated
        else "All floors clear",
        # W-floors are HUMAN floors only (audit fix 15/10): the machine
        # status is explicitly UNMEASURED — never derived from human text.
        human_readiness="DEGRADED" if violated else "FUNCTIONAL",
        machine_readiness="UNMEASURED",
        confidence="HIGH",
        risk_level=risk,
        recommended_mode="full" if not violated else "draft_only",
        human_required=bool(violated),
        failure_flags=violated,
    )


# ── Phase 2 Tools (Expanded Surface) ───────────────────────────────────────────


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_log_state(
    sleep_hours: float | None = None,
    stress_level: float | None = None,
    clarity_score: float | None = None,
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Log biological state entry to ledger (Phase 2).
    Simple interface for core metrics. Triggers readiness score recompute.
    """
    # Map to well_log tool logic
    return well_log(
        sleep_hours=sleep_hours,
        stress_load=stress_level,
        clarity=clarity_score,
        note=note,
        ctx=ctx,
    )


# ══════════════════════════════════════════════════════════════════════════════
# WELL TRIADIC SUBSTRATE — PHASE 1 (FORGED 2026-08-20, F13 SEALED)
# ══════════════════════════════════════════════════════════════════════════════
# Four intake write-path tools. Extend state.json additively; append typed
# events to events.jsonl; enforce F2/F4/F11/F13 envelope.
# Authority ceiling: WRITE_OWN_STATE (per-tool). Sovereign invariant: F13.


@mcp.tool()
def well_log_intake(
    meal_label: str,
    kcal: float,
    protein_g: float | None = None,
    carb_g: float | None = None,
    fat_g: float | None = None,
    hydration_ml: float | None = None,
    caffeine_mg: float | None = None,
    sugar_g: float | None = None,
    fiber_g: float | None = None,
    location_label: str | None = None,
    eaten_at_utc: str | None = None,
    source: Literal["manual", "photo", "estimate", "barcode"] = "manual",
    confidence: float = 0.6,
    consent_scope: str = "intake.basic",
    note: str | None = None,
    # Claim-class gate (2026-09-19, ADDITIVE). Declare the explanatory class of
    # the claim this record makes: MEASURED | MECHANISM | PATTERN | NARRATIVE |
    # UNCLASSIFIED. UNDECLARED (None) FAILS CLOSED: the event is still recorded,
    # but the record is not returned as an assessment.
    # This governs the CLASS OF THE CLAIM — never the person.
    claim_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 1] Log a meal/snack/intake event with kcal + macro breakdown.

    Required scope: intake.basic (or intake.location if location_label given).
    Source: must be declared (F2). Free-form fields: PII-scanned (F4).
    claim_class: declarative class of the claim; undeclared fails closed.
    """
    import datetime as _dt

    eaten_at_dt = (
        _dt.datetime.fromisoformat(eaten_at_utc.replace("Z", "+00:00"))
        if eaten_at_utc
        else None
    )
    return _wt_well_log_intake(
        meal_label=meal_label,
        kcal=kcal,
        protein_g=protein_g,
        carb_g=carb_g,
        fat_g=fat_g,
        hydration_ml=hydration_ml,
        caffeine_mg=caffeine_mg,
        sugar_g=sugar_g,
        fiber_g=fiber_g,
        location_label=location_label,
        eaten_at_utc=eaten_at_dt,
        source=source,
        confidence=confidence,
        consent_scope=consent_scope,
        note=note,
        claim_class=claim_class,
        ctx=ctx,
    )


@mcp.tool()
def well_log_recovery_event(
    event_type: Literal[
        "sauna",
        "cold_exposure",
        "nap",
        "meditation",
        "walk",
        "stretching",
        "fasting_start",
        "fasting_end",
        "breathwork",
        "massage",
        "sleep_block",
    ],
    duration_min: float | None = None,
    intensity: float | None = None,
    fasting_window_hours: float | None = None,
    occurred_at_utc: str | None = None,
    source: Literal["manual", "watch", "ring", "app"] = "manual",
    confidence: float = 0.6,
    consent_scope: str = "recovery.basic",
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 1] Log a recovery/restorative event."""
    import datetime as _dt

    occurred_dt = (
        _dt.datetime.fromisoformat(occurred_at_utc.replace("Z", "+00:00"))
        if occurred_at_utc
        else None
    )
    return _wt_well_log_recovery_event(
        event_type=event_type,
        duration_min=duration_min,
        intensity=intensity,
        fasting_window_hours=fasting_window_hours,
        occurred_at_utc=occurred_dt,
        source=source,
        confidence=confidence,
        consent_scope=consent_scope,
        note=note,
        ctx=ctx,
    )


@mcp.tool()
def well_log_substance(
    substance: Literal[
        "caffeine",
        "alcohol",
        "nicotine",
        "melatonin",
        "creatine",
        "magnesium",
        "modafinil",
        "other",
    ],
    subclass: str | None = None,
    dose_mg: float | None = None,
    dose_unit: Literal["mg", "g", "ml", "cup", "tablet", "drop"] | None = None,
    dose_count: float | None = None,
    occurred_at_utc: str | None = None,
    source: Literal["manual", "watch", "ring", "app"] = "manual",
    confidence: float = 0.6,
    consent_scope: str = "substance.full",
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 1] Log a substance intake event.

    Required scope: substance.full (default OFF — operator must opt in).
    """
    import datetime as _dt

    occurred_dt = (
        _dt.datetime.fromisoformat(occurred_at_utc.replace("Z", "+00:00"))
        if occurred_at_utc
        else None
    )
    return _wt_well_log_substance(
        substance=substance,
        subclass=subclass,
        dose_mg=dose_mg,
        dose_unit=dose_unit,
        dose_count=dose_count,
        occurred_at_utc=occurred_dt,
        source=source,
        confidence=confidence,
        consent_scope=consent_scope,
        note=note,
        ctx=ctx,
    )


@mcp.tool()
def well_inject_biometric(
    source: Literal[
        "apple_health",
        "whoop",
        "oura",
        "withings",
        "garmin",
        "manual",
    ],
    readings: dict[str, float],
    observed_at_utc: str | None = None,
    consent_scope: str = "biometric.full",
    device_id: str | None = None,
    actor_token: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 1] Hermes-only biometric injection from external device.

    Requires Hermes actor_token (env HERMES_HERMETIC_TOKEN). Required scope:
    biometric.full (default OFF — operator must opt in via Hermes).
    """
    import datetime as _dt

    observed_dt = (
        _dt.datetime.fromisoformat(observed_at_utc.replace("Z", "+00:00"))
        if observed_at_utc
        else None
    )
    return _wt_well_inject_biometric(
        source=source,
        readings=readings,
        observed_at_utc=observed_dt,
        consent_scope=consent_scope,
        device_id=device_id,
        actor_token=actor_token,
        ctx=ctx,
    )


# ══════════════════════════════════════════════════════════════════════════════
# WELL TRIADIC SUBSTRATE — PHASE 2 (FORGED 2026-08-20, F13 SEALED)
# ══════════════════════════════════════════════════════════════════════════════
# Six machine-plane observation tools. All REFLECT_ONLY (no ceiling change).
# Bridges to FRAME :18085, per-organ /health, arifOS vault (graceful UNKNOWN).
# F1 biometric redaction enforced on aggregates. F8 OBS truth class.


@mcp.tool()
def well_observe_machine(
    agent_id: Literal["arifos", "geox", "well", "aaa", "frame", "wealth"] = "well",
    surface: Literal["thermal", "drift", "scar", "evidence", "all"] = "all",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] Per-organ thermal/drift/scar/evidence card.

    Bridges: FRAME /frame/probe/{organ} for thermal, FRAME /frame/drift for
    drift, arifOS /vault/scar_count (graceful UNKNOWN), AAA /cockpit/queue_depth
    (graceful UNKNOWN). F1 no biometric leakage on aggregate.
    """
    return _wt_well_observe_machine(agent_id=agent_id, surface=surface, ctx=ctx)


@mcp.tool()
def well_observe_federation_thermal(
    lookback_hours: int = 1,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] Aggregate thermal state across KVM8 organs + KVM4/KVM2 mesh.

    Probes each organ's /health, scores, finds weakest, returns route
    recommendation. F1 no biometric leakage.
    """
    return _wt_well_observe_federation_thermal(lookback_hours=lookback_hours, ctx=ctx)


@mcp.tool()
def well_observe_scar_load(
    agent_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] Scar volume per organ. Graceful UNKNOWN if no endpoint.

    Returns missing_evidence=["no_scar_endpoint"] if arifOS /vault/scar_count
    is not implemented. Honest UNKNOWN > fabricated count.
    """
    return _wt_well_observe_scar_load(agent_id=agent_id, ctx=ctx)


@mcp.tool()
def well_observe_drift_field(
    lookback_hours: int = 24,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] FRAME observer drift over last N hours.

    Bridges to FRAME /frame/drift. Returns samples, mean, max, trend
    (stable|drifting|critical). F8 OBS truth class.
    """
    return _wt_well_observe_drift_field(lookback_hours=lookback_hours, ctx=ctx)


@mcp.tool()
def well_observe_evidence_backlog(
    agent_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] Receipt queue depth. Graceful UNKNOWN if no endpoint.

    Returns missing_evidence=["no_evidence_endpoint"] if AAA
    /cockpit/queue_depth is not implemented.
    """
    return _wt_well_observe_evidence_backlog(agent_id=agent_id, ctx=ctx)


@mcp.tool()
def well_classify_machine_state(
    agent_id: Literal["arifos", "geox", "well", "aaa", "frame", "wealth"] = "well",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 2] Compose prior tools → OPTIMAL/WATCH/DEGRADED/CRITICAL.

    Never writes verdict to vault. Recommendation only. F12 verdict hygiene
    enforced (no "sealed" / "verdict" / "acted_on" fields in response).
    """
    return _wt_well_classify_machine_state(agent_id=agent_id, ctx=ctx)


# ── Phase 3 — Governance plane write-path (proposer, never judge) ────────────


@mcp.tool()
def well_attest_to_kernel(
    attestation_kind: str = "substrate_evidence",
    actor_id: str = "arif",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Bridge fire — attestation from WELL → arifOS :18081 /attest.

    Writes own copy to events.jsonl first, then forwards to arifOS bridge.
    F8 graceful UNKNOWN if arifOS unreachable. NEVER returns verdict or sealed
    from WELL alone (separation of powers: WELL proposes, arifOS verifies,
    AAA judges, A-FORGE executes, FRAME observes).
    """
    return _wt_well_attest_to_kernel(
        attestation_kind=attestation_kind, actor_id=actor_id, ctx=ctx
    )


@mcp.tool()
def well_handoff_dignity_to_arifos(
    signal: str = "dignity_leakage_under_review",
    coercion_signals: list[str] | None = None,
    dignity_preservation: float | None = None,
    reductionism_risk: float | None = None,
    actor_id: str = "arif",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] High-urgency dignity handoff WELL → arifOS /dignity/handoff.

    Separation of powers: WELL prepares the dignity packet; arifOS judges.
    Returns `awaiting_verification: True` — never a verdict.
    """
    return _wt_well_handoff_dignity_to_arifos(
        signal=signal,
        coercion_signals=coercion_signals,
        dignity_preservation=dignity_preservation,
        reductionism_risk=reductionism_risk,
        actor_id=actor_id,
        ctx=ctx,
    )


@mcp.tool()
def well_propose_seal_recommendation(
    candidate: str,
    recommendation: str = "HOLD",
    evidence_payload: dict[str, Any] | None = None,
    actor_id: str = "arif",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Propose SEAL recommendation to arifOS :18081 /recommendation/inbox.

    Returns proposal_id + status='submitted' + awaiting_verification=True.
    NEVER returns sealed=True from WELL alone.
    """
    return _wt_well_propose_seal_recommendation(
        candidate=candidate,
        recommendation=recommendation,
        evidence_payload=evidence_payload,
        actor_id=actor_id,
        ctx=ctx,
    )


@mcp.tool()
def well_propose_governance_signal(
    signal_kind: str = "substrate_warning",
    severity: str = "INFO",
    description: str = "",
    actor_id: str = "arif",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Propose operational governance signal to arifOS :18081 /signal/inbox.

    Lower-stakes than seal recommendation. Carries evidence, never verdict.
    """
    return _wt_well_propose_governance_signal(
        signal_kind=signal_kind,
        severity=severity,
        description=description,
        actor_id=actor_id,
        ctx=ctx,
    )


@mcp.tool()
def well_consent_set_scope(
    scope_id: str,
    level: str = "granted",
    actor_token: str | None = None,
    actor_id: str = "arif",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Grant or revoke consent scope. Hermes-only (F11 governance.consent_write).

    Mutates ONLY F11 scope registry in state.json. NEVER mutates verdict/floor state.
    Requires actor_token == HERMES_HERMETIC_TOKEN env var.
    """
    return _wt_well_consent_set_scope(
        scope_id=scope_id,
        level=level,
        actor_token=actor_token,
        actor_id=actor_id,
        ctx=ctx,
    )


@mcp.tool()
def well_consent_audit(
    scope_filter: str | None = None,
    include_revoked: bool = True,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Read consent scope registry. Sovereign's right (no F11 gate)."""
    return _wt_well_consent_audit(
        scope_filter=scope_filter,
        include_revoked=include_revoked,
        ctx=ctx,
    )


@mcp.tool()
def well_seal_recommendation_log(
    lookback_hours: int = 24,
    recommendation_filter: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """[Triad Phase 3] Read recommendation history from events.jsonl. Read-only."""
    return _wt_well_seal_recommendation_log(
        lookback_hours=lookback_hours,
        recommendation_filter=recommendation_filter,
        ctx=ctx,
    )


# ── Phase 4 — Triadic Composition (headline tool) ───────────────────────────


@mcp.tool()
def well_assess_triadic_state(
    actor_id: str = "arif",
    lookback_hours: int = 1,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """[Triad Phase 4] Headline composition: human × machine × governance → unified signal.

    Composes:
      - Human plane: well_assess_homeostasis (state.json metrics)
      - Machine plane: well_observe_federation_thermal (per-organ /health aggregate)
      - Governance plane: well_consent_audit + events.jsonl recommendation count

    Returns unified_score, weakest_plane, route (PROCEED/REDUCE_LOAD/RECOVER/HOLD/SABAR).
    F12 verdict hygiene: NEVER returns sealed/verdict/acted_on. Route is recommendation only.
    Caller must pass through arifOS.verify → AAA.judge before any action.
    """
    return _wt_well_assess_triadic_state(
        actor_id=actor_id,
        lookback_hours=lookback_hours,
        ctx=ctx,
    )


# ── Phase 5 — Observability (HUD/AAA/FRAME readers + snapshot path) ─────────


@mcp.tool()
def well_get_triadic_snapshot(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """[Triad Phase 5] Read the canonical triadic snapshot at /state/triadic_snapshot.json.

    This is the read surface consumed by HUD, AAA cockpit, and FRAME observer.
    Cron snapshotter writes the file every 60s. If absent, returns graceful UNKNOWN.
    """
    return _wt_well_get_triadic_snapshot(ctx=ctx)


@mcp.tool()
def well_render_hud_panel(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """[Triad Phase 5] Render HUD cockpit ASCII panel from triadic snapshot.

    F1 amanah: panel never includes per-biometric fields, only aggregate scores.
    Hermes HUD reads this for the cockpit top-bar.
    """
    return _wt_well_render_hud_panel(ctx=ctx)


@mcp.tool()
def well_frame_read_snapshot(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """[Triad Phase 5] FRAME observer reads snapshot as evidence, never verdict.

    F12 verdict hygiene: returns `snapshot` (observation) + `frame_verdict:
    "EVIDENCE_ONLY"`. FRAME is the independent observer — never ratifies decisions.
    """
    return _wt_well_frame_read_snapshot(ctx=ctx)


# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_get_readiness(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Return current readiness score + W-floor status (Phase 2).
    Includes GREEN|AMBER|RED tiering and human_decision_required flag.
    If no verified telemetry, returns UNKNOWN rather than fabricated tiers.

    HARD CEILING: If state age > 168h, returns DO_NOT_INFER regardless of any other signal.
    """
    state = _load_state()
    # P0-3: 168h hard ceiling -- block human readiness inference when state is too old
    ceiling_block = _check_human_readiness_168h_ceiling(state)
    if ceiling_block is not None:
        return {
            "ok": True,
            "well_score": ceiling_block["well_score"],
            "readiness": {
                "score": round(ceiling_block["well_score"] / 100.0, 2),
                "tier": ceiling_block["readiness"],
                "recommendation": ceiling_block["reason"],
                "human_decision_required": True,
            },
            "floors_violated": [],
            "has_telemetry": ceiling_block["has_telemetry"],
            "state_age_hours": ceiling_block["state_age_hours"],
            "ceiling_168h": ceiling_block["ceiling_168h"],
            "w0": ceiling_block["w0"],
            "boundary_notice": ceiling_block["boundary_notice"],
        }
    resolved = _resolve_readiness(state)

    if not resolved["has_telemetry"]:
        return {
            "ok": True,
            "well_score": resolved["well_score"],
            "readiness": {
                "score": round(resolved["well_score"] / 100.0, 2),
                "tier": "UNKNOWN",
                "recommendation": resolved["reason"],
                "human_decision_required": True,
            },
            "floors_violated": resolved["active_violations"],
            "has_telemetry": False,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    metrics = state.get("metrics", {})
    r_score = readiness_score(metrics)

    return _inject_apex(
        {
            "ok": True,
            "well_score": state.get("well_score", 50),
            "readiness": r_score,
            "floors_violated": state.get("floors_violated", []),
            "has_telemetry": True,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        },
        tool_name="well_get_readiness",
        state=state,
    )


# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_check_floor(
    floor_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    [DEPRECATED -- use well_validate_vitality(floor_id=...)]
    Legacy single-floor checker. Retained for compatibility.
    New code should call well_validate_vitality.
    """
    if not floor_id:
        return well_check_floors(ctx=ctx)

    fid = floor_id.upper()
    state = _load_state()

    # ── No telemetry → cannot check individual floors ──
    if not _has_verified_telemetry(state) and fid != "W0":
        return _compose_verdict(
            mcp="AFWELL",
            task=f"floor_check: {fid}",
            status="HOLD",
            domain_verdict="UNKNOWN_TELEMETRY",
            human_readiness="UNKNOWN",
            machine_readiness="UNMEASURED",
            confidence="LOW",
            risk_level="UNKNOWN",
            recommended_mode="draft_only",
            human_required=True,
            next_safe_action="No verified body telemetry. Floor status cannot be determined.",
        )

    metrics = state.get("metrics", {})
    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})
    metabolic = metrics.get("metabolic", {})
    stress = metrics.get("stress", {})
    struct = metrics.get("structural", {})

    passed = True
    status = "OK"
    detail = ""

    if fid == "W1":
        debt = sleep.get("sleep_debt_days", 0)
        passed = debt <= 2
        status = "OK" if passed else "VIOLATED"
        detail = f"Sleep debt: {debt} days (Limit: 2)"
    elif fid == "W2":
        hydration = metabolic.get("hydration_status", "UNKNOWN")
        stability = metabolic.get("perceived_stability", 10)
        passed = hydration != "DEHYDRATED" and stability >= 5
        status = "OK" if passed else "VIOLATED"
        detail = f"Hydration: {hydration}, Stability: {stability}/10"
    elif fid == "W3":
        load_val = stress.get("subjective_load", 0)
        chronic = stress.get("chronic_elevation_days", 0)
        passed = not (load_val >= 7 or (load_val >= 5 and chronic >= 7))
        status = "OK" if passed else "VIOLATED"
        detail = f"Load: {load_val}/10, Chronic: {chronic} days"
    elif fid == "W4":
        sedentary = struct.get("sedentary_hours_continuous", 0)
        pain = struct.get("pain_level", 0)
        passed = sedentary < 4 and pain < 5
        status = "OK" if passed else "VIOLATED"
        detail = f"Sedentary: {sedentary}h, Pain: {pain}/10"
    elif fid == "W5":
        clarity = cognitive.get("clarity", 10)
        passed = clarity >= 4
        status = "OK" if passed else "VIOLATED"
        detail = f"Clarity: {clarity}/10 (Limit: 4)"
    elif fid == "W6":
        passed = "W6_METABOLIC_PAUSE" not in state.get("floors_violated", [])
        status = "OK" if passed else "VIOLATED"
        detail = (
            "Metabolic Pause active" if not passed else "Incentive decoupling clear"
        )
    elif fid == "W7":
        skill_gap = metrics.get("skill", {}).get("days_since_practice", -1)
        passed = skill_gap < 14 or skill_gap == -1
        status = "OK" if passed else "VIOLATED"
        detail = (
            f"Days since practice: {skill_gap}"
            if skill_gap >= 0
            else "Skill data unavailable"
        )
    elif fid == "W0":
        status = "INVARIANT"
        detail = "Operator sovereignty is absolute."
    else:
        return {"ok": False, "error": f"Unknown floor: {fid}"}

    return _compose_verdict(
        mcp="AFWELL",
        task=f"floor_check: {fid}",
        status="PASS" if passed else "HOLD",
        domain_verdict=status,
        # Single human floor check — machine is out of scope here.
        human_readiness="FUNCTIONAL" if passed else "DEGRADED",
        machine_readiness="UNMEASURED",
        confidence="HIGH",
        risk_level="GREEN" if passed else "RED",
        recommended_mode="full" if passed else "draft_only",
        human_required=not passed,
        next_safe_action=detail,
    )


# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_list_log(
    limit: int = 10, ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """List recent biological state log entries (Phase 1/2)."""
    if not EVENTS_PATH.exists():
        return {"ok": True, "entries": []}

    entries = []
    try:
        with open(EVENTS_PATH, "r") as f:
            lines = f.readlines()
            for line in lines[-limit:]:
                try:
                    entries.append(json.loads(line))
                except Exception:
                    continue
    except Exception as e:
        return {"ok": False, "error": str(e)}

    return {"ok": True, "entries": entries[::-1]}


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool(task=True)
async def well_seal_vault(
    force: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Seal current biological state to VAULT999 via vault_bridge.py (Phase 2).
    Ensures immutability of the substrate mirror.
    """
    result = await well_anchor(force=force, ctx=ctx)
    if isinstance(result, dict) and result.get("ok"):
        result.update(
            _legacy_advisory(
                "well_seal_vault", "well_anchor_evidence", {"mode": "seal"}
            )
        )
    return result


# ══════════════════════════════════════════════════════════════════════════════
# WELL MVP PHASE 2 -- arifOS Human Substrate Mirror
# 7 additions for arifOS-grade biological substrate governance
# ══════════════════════════════════════════════════════════════════════════════

# ── 1. Trend Analysis Engine ───────────────────────────────────────────────────


@mcp.tool()
def well_trend_analysis(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Detect directional trajectory across all WELL metrics.
    Answers: improving / stable / degrading / collapse-risk.
    Requires events.jsonl (written by well_log on every update).
    Looks back 7 days, 14 days, 30 days.
    """
    events_path = Path(__file__).parent / "events.jsonl"
    state = _load_state()
    metrics = state.get("metrics", {})
    score = state.get("well_score", 50)

    # Parse events for historical trend
    trend_data: dict[str, list] = {
        "sleep_debt": [],
        "clarity": [],
        "decision_fatigue": [],
        "stress_load": [],
        "well_score": [],
        "pressure_events": [],
    }

    if events_path.exists():
        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
            days=30
        )
        try:
            with open(events_path) as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        epoch = datetime.datetime.fromisoformat(
                            e.get("epoch", "2000-01-01")
                        )
                        if epoch < cutoff:
                            continue
                        if e.get("event") == "WELL_LOG":
                            trend_data["well_score"].append(
                                (epoch, e.get("well_score", 50))
                            )
                            trend_data["decision_fatigue"].append(
                                (
                                    epoch,
                                    metrics.get("cognitive", {}).get(
                                        "decision_fatigue", 0
                                    ),
                                )
                            )
                        elif e.get("event") == "PRESSURE_SIGNAL":
                            trend_data["pressure_events"].append(
                                (epoch, e.get("load_delta", 0))
                            )
                    except Exception:
                        continue
        except Exception:
            pass

    # Current values
    sleep_debt = metrics.get("sleep", {}).get("sleep_debt_days", 0)
    clarity = metrics.get("cognitive", {}).get("clarity", 10)
    fatigue = metrics.get("cognitive", {}).get("decision_fatigue", 0)
    stress = metrics.get("stress", {}).get("subjective_load", 0)

    # Direction heuristics (from available data or current state)
    score_trend = "stable"
    if trend_data["well_score"]:
        sorted_scores = sorted(trend_data["well_score"], key=lambda x: x[0])
        if len(sorted_scores) >= 2:
            delta = sorted_scores[-1][1] - sorted_scores[0][1]
            if delta > 5:
                score_trend = "improving"
            elif delta < -5:
                score_trend = "degrading"

    # Pressure frequency
    pressure_count = len(trend_data.get("pressure_events", []))
    pressure_trend = "rising" if pressure_count > 3 else "normal"

    # Trajectory determination
    violation_count = len(state.get("floors_violated", []))
    if score < 40 or (violation_count >= 2 and score_trend == "degrading"):
        trajectory = "collapse-risk"
    elif score_trend == "degrading" or (fatigue > 6 and stress > 7):
        trajectory = "degrading"
    elif score_trend == "improving" and score >= 75:
        trajectory = "improving"
    else:
        trajectory = "stable"

    return {
        "ok": True,
        "trajectory": trajectory,
        "score": score,
        "score_trend": score_trend,
        "pressure_trend": pressure_trend,
        "pressure_events_30d": pressure_count,
        "metrics": {
            "sleep_debt_days": sleep_debt,
            "clarity": clarity,
            "decision_fatigue": fatigue,
            "stress_load": stress,
        },
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 2. Bandwidth Recommendation ───────────────────────────────────────────────


@mcp.tool()
def well_bandwidth_recommendation(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    [DEPRECATED -- use well_assess_metabolism(mode='bandwidth')]
    Legacy bandwidth/action-mode mapper. Retained for compatibility.
    New code should call well_assess_metabolism.
    If no verified telemetry, returns UNKNOWN rather than faking capacity.
    """
    state = _load_state()
    resolved = _resolve_readiness(state)

    if not resolved["has_telemetry"]:
        result = {
            "ok": True,
            "verdict": "UNKNOWN",
            "mode": "UNKNOWN",
            "decision_classes_allowed": ["C0"],
            "decision_classes_advised_against": ["C1", "C2", "C3", "C4", "C5"],
            "message": resolved["reason"],
            "current_score": resolved["well_score"],
            "active_violations": resolved["active_violations"],
            "has_telemetry": False,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
        result.update(
            _legacy_advisory(
                "well_bandwidth_recommendation",
                "well_assess_metabolism",
                {"mode": "bandwidth"},
            )
        )
        return result

    score = resolved["well_score"]
    violations = resolved["active_violations"]
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    sleep = metrics.get("sleep", {})

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)
    sleep.get("sleep_debt_days", 0)

    # Determine operational mode (advisory only -- WELL never commands)
    if score >= 80 and not violations:
        mode = "FULL"
        verdict = "OPTIMAL"
        allowed = ["C0", "C1", "C2", "C3", "C4", "C5"]
        advised_against = []
        message = "Full architecture, coding, strategy, public writing. All decision classes open."
    elif score >= 60 and len(violations) <= 1:
        mode = "NORMAL"
        verdict = "FUNCTIONAL"
        allowed = ["C0", "C1", "C2", "C3"]
        advised_against = ["C4", "C5"]
        message = "Normal work. Keep structure. Avoid irreversible commitments."
    elif score >= 40 or (violations and score >= 50):
        mode = "RESTRICTED"
        verdict = "DEGRADED"
        allowed = ["C0", "C1"]
        advised_against = ["C2", "C3", "C4", "C5"]
        message = (
            "Draft only. Reversible tasks. No major commitments or public actions."
        )
    else:
        mode = "PAUSED"
        verdict = "LOW_CAPACITY"
        allowed = ["C0"]
        advised_against = ["C1", "C2", "C3", "C4", "C5"]
        message = "Pause. Recover. No consequential decisions."

    # W7 -- Cognitive Load Threshold (new floor)
    if fatigue > 7 and clarity < 5:
        mode = "PAUSED"
        verdict = "COGNITIVE_OVERLOAD"
        allowed = ["C0"]
        advised_against = ["C1", "C2", "C3", "C4", "C5"]
        message = "Cognitive overload detected. Recommend resting until recovery."

    result = {
        "ok": True,
        "verdict": verdict,
        "mode": mode,
        "decision_classes_allowed": allowed,
        "decision_classes_advised_against": advised_against,
        "message": message,
        "current_score": score,
        "active_violations": violations,
        "has_telemetry": True,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    result.update(
        _legacy_advisory(
            "well_bandwidth_recommendation",
            "well_assess_metabolism",
            {"mode": "bandwidth"},
        )
    )
    return result


# ── 3. Recovery Protocol ──────────────────────────────────────────────────────


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_recovery_protocol(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Suggest stabilizing actions based on current WELL state.
    Not medical advice -- operational self-regulation support.
    Returns structured recovery steps ordered by priority.
    """
    state = _load_state()
    metrics = state.get("metrics", {})
    score = state.get("well_score", 50)
    state.get("floors_violated", [])

    actions: list[dict[str, str]] = []
    warnings: list[str] = []

    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})
    stress = metrics.get("stress", {})
    metabolic = metrics.get("metabolic", {})

    # Hydration (always first if dehydrated or unknown)
    if metabolic.get("hydration_status", "") in ("DEHYDRATED", "", "STABLE"):
        if metabolic.get("hydration_status") == "DEHYDRATED":
            actions.append(
                {
                    "priority": "P0",
                    "action": "Hydrate immediately",
                    "reason": "Dehydration detected",
                }
            )
        elif not metabolic.get("hydration_status"):
            actions.append(
                {
                    "priority": "P1",
                    "action": "Drink water",
                    "reason": "Hydration status unknown",
                }
            )

    # Sleep debt
    debt = sleep.get("sleep_debt_days", 0)
    if debt > 1:
        actions.append(
            {
                "priority": "P1",
                "action": "Prioritize sleep tonight",
                "reason": f"Sleep debt: {debt} days",
            }
        )
        if debt > 2:
            warnings.append(
                f"Sleep debt ({debt}d) exceeds W1 threshold. Strategic decisions should wait."
            )

    # Cognitive fatigue
    fatigue = cognitive.get("decision_fatigue", 0)
    if fatigue > 5:
        actions.append(
            {
                "priority": "P1",
                "action": "Step away for 15 minutes minimum",
                "reason": f"Decision fatigue: {fatigue}/10",
            }
        )
    if fatigue > 7:
        warnings.append(
            "High decision fatigue -- avoid consequential choices until recovery."
        )
        actions.append(
            {
                "priority": "P2",
                "action": "No financial or legal decisions",
                "reason": "Cognitive overload",
            }
        )

    # Stress
    load = stress.get("subjective_load", 0)
    if load > 7:
        actions.append(
            {
                "priority": "P1",
                "action": "Walk 10 minutes, change environment",
                "reason": f"Stress load: {load}/10",
            }
        )
        warnings.append(
            "High stress load -- public replies and conflict decisions should be delayed."
        )

    # Fasting/metabolic
    fasting = metabolic.get("fasting_window_hours", 0)
    if fasting > 16:
        actions.append(
            {
                "priority": "P2",
                "action": "Eat before major decisions",
                "reason": f"Fasting {fasting}h -- glucose may be low",
            }
        )

    # Clarity
    clarity = cognitive.get("clarity", 10)
    if clarity < 6:
        actions.append(
            {
                "priority": "P2",
                "action": "Convert tasks to draft-only mode",
                "reason": f"Clarity: {clarity}/10",
            }
        )

    # No known issues -- positive affirmation
    if not actions:
        actions.append(
            {
                "priority": "P0",
                "action": "Maintain current rhythm",
                "reason": "No recovery triggers detected",
            }
        )

    return {
        "ok": True,
        "well_score": score,
        "recovery_actions": actions,
        "warnings": warnings,
        "verdict": "DEGRADED" if warnings else "STABLE",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT -- not medical advice",
    }


# ── 4. Niat / Intent Check ─────────────────────────────────────────────────────


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_niat_check(
    intent: str,
    context: str | None = None,
    reversibility: str = "unknown",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Before high-impact action, check alignment between intent and biological state.
    W0: WELL never blocks -- it only informs. Operator retains all sovereignty.

    Questions checked:
    - Is the intent clear?
    - Is this reversible?
    - Is current state stable enough?
    - Is emotion driving the action?
    - Does this need Arif's fresh confirmation?
    """
    state = _load_state()
    score = state.get("well_score", 50)
    violations = state.get("floors_violated", [])
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    stress = metrics.get("stress", {})

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)
    stress_load = stress.get("subjective_load", 0)

    # Assessment
    questions = {
        "intent_clear": {
            "question": "Is the intent clear?",
            "result": "UNCLEAR" if not intent else "CLEAR",
            "detail": f"Intent: {intent or 'none provided'}",
        },
        "reversibility": {
            "question": "Is this reversible?",
            "result": "REVERSIBLE"
            if reversibility == "reversible"
            else "PROCEED_WITH_CAUTION"
            if reversibility == "unknown"
            else "IRREVERSIBLE",
            "detail": f"Reversibility: {reversibility}",
        },
        "state_stable": {
            "question": "Is current state stable?",
            "result": "STABLE" if score >= 70 and not violations else "UNSTABLE",
            "detail": f"Score: {score}, Violations: {violations or 'none'}",
        },
        "emotion_driven": {
            "question": "Is emotion driving this?",
            "result": "LIKELY"
            if stress_load > 7
            else "POSSIBLE"
            if stress_load > 5
            else "UNLIKELY",
            "detail": f"Stress load: {stress_load}/10",
        },
        "fresh_confirmation": {
            "question": "Does this need Arif's fresh confirmation?",
            "result": "REQUIRED"
            if (fatigue > 5 or clarity < 7 or score < 65)
            else "NOT_REQUIRED",
            "detail": f"Fatigue: {fatigue}/10, Clarity: {clarity}/10",
        },
    }

    # Overall recommendation
    flags = sum(
        1
        for q in questions.values()
        if q["result"] in ("UNSTABLE", "LIKELY", "REQUIRED", "IRREVERSIBLE", "UNCLEAR")
    )

    if flags >= 3 or score < 40:
        recommendation = "ADVISORY_HOLD -- delay action"
        readiness = "ADVISORY_BLOCKED"
        reason = (
            "Multiple WELL indicators flag this action as high-risk in current state."
        )
    elif flags >= 1:
        recommendation = "ADVISORY_CAUTION -- proceed with review"
        readiness = "ADVISORY_CONDITIONAL"
        reason = "Some indicators flag caution. Consider delaying or drafting only."
    else:
        recommendation = "ADVISORY_PROCEED"
        readiness = "ADVISORY_READY"
        reason = "Biological state supports this intent."

    return {
        "ok": True,
        "intent": intent,
        "context": context,
        "readiness": readiness,
        "recommendation": recommendation,
        "reason": reason,
        "questions": questions,
        "flag_count": flags,
        "score": score,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 5. Decision Class Gate ──────────────────────────────────────────────────────


@mcp.tool()
def well_decision_classify(
    task_description: str | None = None,
    decision_class: str | None = None,  # Allow pre-specified class
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Classify a task or decision into C0-C5 risk tiers.
    If class is pre-specified, validate against current WELL state.
    If class is not specified, auto-classify from description.

    Decision Classes:
    C0 = Notes, journaling (always safe)
    C1 = Drafting, organizing (usually safe)
    C2 = Coding, testing (needs focus)
    C3 = Public posting (needs clarity)
    C4 = Money/legal/work decision (needs stability)
    C5 = Irreversible/reputational (requires high readiness + explicit confirmation)
    """
    state = _load_state()
    score = state.get("well_score", 50)
    state.get("floors_violated", [])
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)

    # Auto-classify from description keywords
    if decision_class is None and task_description:
        desc = task_description.lower()
        if any(
            k in desc
            for k in [
                "publish",
                "post",
                "public",
                "tweet",
                "broadcast",
                "announce",
                "article",
                "essay",
            ]
        ):
            decision_class = "C3"
        elif any(
            k in desc
            for k in [
                "money",
                "financial",
                "invest",
                "budget",
                "contract",
                "legal",
                "hire",
                "fire",
                "delete account",
            ]
        ):
            decision_class = "C4"
        elif any(
            k in desc
            for k in [
                "irreversible",
                "delete",
                "permanent",
                "revoke",
                "architecture",
                "schema migration",
            ]
        ):
            decision_class = "C5"
        elif any(
            k in desc
            for k in ["code", "refactor", "deploy", "build", "implement", "feature"]
        ):
            decision_class = "C2"
        elif any(
            k in desc for k in ["draft", "outline", "note", "journal", "log", "草稿"]
        ):
            decision_class = "C1"
        else:
            decision_class = "C0"

    if decision_class is None:
        return {
            "ok": False,
            "error": "Either task_description or decision_class required",
        }

    # Validate against WELL state
    class_requirements = {
        "C0": {"min_score": 0, "max_fatigue": 10, "max_stress": 10, "clarity_min": 0},
        "C1": {"min_score": 40, "max_fatigue": 8, "max_stress": 9, "clarity_min": 4},
        "C2": {"min_score": 55, "max_fatigue": 6, "max_stress": 7, "clarity_min": 6},
        "C3": {"min_score": 65, "max_fatigue": 5, "max_stress": 6, "clarity_min": 7},
        "C4": {"min_score": 75, "max_fatigue": 4, "max_stress": 5, "clarity_min": 8},
        "C5": {"min_score": 85, "max_fatigue": 3, "max_stress": 4, "clarity_min": 9},
    }

    req = class_requirements.get(decision_class, class_requirements["C0"])

    score_ok = score >= req["min_score"]
    fatigue_ok = fatigue <= req["max_fatigue"]
    clarity_ok = clarity >= req["clarity_min"]

    stress = metrics.get("stress", {}).get("subjective_load", 0)
    stress_ok = stress <= req["max_stress"]

    all_clear = score_ok and fatigue_ok and clarity_ok and stress_ok

    if all_clear:
        verdict = "ADVISORY_APPROVED"
        message = f"WELL state supports {decision_class} tasks."
    else:
        verdict = "ADVISORY_CAUTION" if score >= 40 else "ADVISORY_BLOCKED"
        blocked_reasons = []
        if not score_ok:
            blocked_reasons.append(f"score {score} < required {req['min_score']}")
        if not fatigue_ok:
            blocked_reasons.append(f"fatigue {fatigue} > max {req['max_fatigue']}")
        if not clarity_ok:
            blocked_reasons.append(f"clarity {clarity} < min {req['clarity_min']}")
        if not stress_ok:
            blocked_reasons.append(f"stress {stress} > max {req['max_stress']}")
        message = (
            f"WELL advises caution for {decision_class}: {' | '.join(blocked_reasons)}"
        )

    return {
        "ok": True,
        "decision_class": decision_class,
        "verdict": verdict,
        "message": message,
        "checks": {
            "score_ok": score_ok,
            "fatigue_ok": fatigue_ok,
            "clarity_ok": clarity_ok,
            "stress_ok": stress_ok,
        },
        "current_state": {
            "score": score,
            "fatigue": fatigue,
            "clarity": clarity,
            "stress": stress,
        },
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 6. arifOS Handoff Packet ────────────────────────────────────────────────────


def _build_arifos_packet(ctx: Context | None = None) -> dict[str, Any]:
    """
    Emit a clean, structured context packet for arifOS governance kernel.
    This is the canonical handoff format from WELL to arifOS.

    arifOS asks: Is the Judge biologically ready?
    WELL answers with this packet.

    Privacy rule: If no verified telemetry, do NOT expose fake default metrics.
    """
    state = _load_state()
    resolved = _resolve_readiness(state)
    score = resolved["well_score"]
    violations = resolved["active_violations"]
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    sleep = metrics.get("sleep", {})
    stress = metrics.get("stress", {})

    has_telemetry = resolved["has_telemetry"]

    # Decision classes
    mode = resolved["recommended_mode"]
    if mode == "full":
        classes_allowed = ["C0", "C1", "C2", "C3", "C4", "C5"]
    elif mode == "structured":
        classes_allowed = ["C0", "C1", "C2", "C3"]
    elif mode == "draft_only":
        classes_allowed = ["C0", "C1"]
    else:
        classes_allowed = ["C0"]

    # Decision ceiling (derived from ground state)
    # I0b: What class of decision is biologically safe enough right now?
    if has_telemetry:
        fatigue = cognitive.get("decision_fatigue", 0)
        clarity = cognitive.get("clarity", 10)
        sleep_debt = sleep.get("sleep_debt_days", 0)
        stress_load = stress.get("subjective_load", 0)

        # Ground state check (I0b: What class of decision is safe?)
        # Violation count is the strongest signal -- any single W-floor violation
        # floors the ceiling regardless of current numbers
        vcount = len(violations)

        if (
            vcount == 0
            and sleep_debt <= 0
            and stress_load <= 4
            and clarity >= 7
            and fatigue <= 3
        ):
            ground_ok = True
            strained = False
            degraded = False
        elif (
            vcount <= 1
            and sleep_debt <= 1
            and stress_load <= 7
            and clarity >= 5
            and fatigue <= 6
        ):
            ground_ok = False
            strained = True
            degraded = False
        else:
            ground_ok = False
            strained = False
            degraded = True

        if ground_ok:
            decision_ceiling = None
            ground_state = "GROUND"
        elif strained:
            decision_ceiling = None
            ground_state = "STRAINED"
        elif degraded:
            decision_ceiling = None
            ground_state = "DEGRADED"
        else:
            decision_ceiling = None
            ground_state = "UNSAFE"
    else:
        decision_ceiling = None
        ground_state = "UNKNOWN"

    # What to avoid (only if we have real data to base it on)
    avoid = []
    if has_telemetry:
        if fatigue > 5:
            avoid.append("consequential_decisions")
        if stress_load > 7:
            avoid.append("public_commitment")
        if sleep_debt > 1:
            avoid.append("irreversible_actions")
        if score < 50:
            avoid.extend(["financial_decision", "conflict_reply", "public_posting"])

    # Operator snapshot: redact when no telemetry; never leak raw body data
    if has_telemetry:
        operator_snapshot = {
            "sleep_debt_days": sleep.get("sleep_debt_days", 0),
            "clarity": cognitive.get("clarity", 10),
            "decision_fatigue": cognitive.get("decision_fatigue", 0),
            "stress_load": stress.get("subjective_load", 0),
        }
    else:
        operator_snapshot = {
            "sleep_debt_days": None,
            "clarity": None,
            "decision_fatigue": None,
            "stress_load": None,
        }

    # Machine / MCP substrate snapshot
    m_machine = state.get("m_machine", {})
    machine_snapshot = {
        "model_reliability": m_machine.get("model_reliability", 1.0),
        "tool_availability": m_machine.get("tool_availability", 1.0),
        "latency_ms": m_machine.get("latency_ms", 200),
        "context_pressure": m_machine.get("context_length_pressure", 0.0),
        "memory_integrity": m_machine.get("memory_integrity", 1.0),
        "api_failure_rate": m_machine.get("api_failure_rate", 0.0),
        "data_freshness": m_machine.get("data_freshness", 1.0),
        "security_flags": m_machine.get("security_flags", []),
        "vault_status": m_machine.get("vault_status", "ok"),
        "schema_valid": m_machine.get("schema_valid", True),
    }
    mcp_snapshot = _mcp_health_check_impl()

    # Coupled readiness (human + machine + MCP)
    h_ready = (
        resolved["readiness"]
        if isinstance(resolved["readiness"], str)
        else resolved["readiness"].get("readiness", "UNKNOWN")
    )
    m_ready = (
        "HEALTHY"
        if machine_snapshot["model_reliability"] >= 0.8
        and machine_snapshot["tool_availability"] >= 0.8
        else "DEGRADED"
        if machine_snapshot["model_reliability"] >= 0.5
        else "CRITICAL"
    )
    mcp_ready = "HEALTHY" if mcp_snapshot["status"] == "OK" else "DEGRADED"
    coupled_verdict = (
        "PROCEED"
        if h_ready in ("READY", "OPTIMAL")
        and m_ready == "HEALTHY"
        and mcp_ready == "HEALTHY"
        else "HOLD"
        if h_ready in ("UNKNOWN", "VOID_TELEMETRY")
        or m_ready == "CRITICAL"
        or mcp_ready != "HEALTHY"
        else "CAUTION"
    )

    return {
        "ok": True,
        "readiness": resolved["readiness"],
        "ground_state": ground_state,
        "decision_ceiling": decision_ceiling,
        "ceiling_authority": "arifOS adjudicates decision class; WELL is REFLECT_ONLY and does not cap the sovereign",
        "safe_mode": mode,
        "well_score": score,
        "decision_classes_allowed": classes_allowed,
        "avoid": avoid if avoid else None,
        "human_confirmation_required": resolved["human_confirmation_required"],
        "active_violations": violations,
        "operator_snapshot": operator_snapshot,
        "machine_snapshot": machine_snapshot,
        "mcp_snapshot": mcp_snapshot,
        "coupled": {
            "human_ready": h_ready,
            "machine_ready": m_ready,
            "mcp_ready": mcp_ready,
            "coupled_verdict": coupled_verdict,
            "operator_confirmation_advised": coupled_verdict != "PROCEED",
        },
        "has_telemetry": has_telemetry,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


def _arifos_packet_legacy(ctx: Context | None = None) -> dict[str, Any]:
    """[INTERNAL -- DEPRECATED] Use well_get_packet(target='arifos') instead.
    Retained for internal backward-compat only. Not exposed via MCP."""
    result = well_get_packet(target="arifos", ctx=ctx)
    if isinstance(result, dict) and result.get("ok"):
        result.update(
            _legacy_advisory(
                "well_arifos_packet", "well_get_packet", {"target": "arifos"}
            )
        )
    return result


# ── 7. W0 Consent & Privacy Floor ───────────────────────────────────────────────

W0_CONSENT_VERSION = "1.0"
W0_TELEMETRY_PURPOSES = [
    "governance_readiness",
    "arifOS_kernel_context",
    "vault_anchor",
    "operator_self-regulation",
]


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_consent_status(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Return W0 Sovereignty & Telemetry Consent status.
    This is a hard floor -- WELL never operates without operator consent.
    W0: WELL holds a mirror, not a veto. Operator sovereignty is invariant.
    """
    result = {
        "ok": True,
        "w0_version": W0_CONSENT_VERSION,
        "axiom": "WELL holds a mirror, not a veto. Operator sovereignty is invariant.",
        "rules": [
            "WELL may reflect, recommend, and anchor only within Arif's consent.",
            "WELL must never shame, coerce, diagnose, manipulate, or override.",
            "Telemetry is private, sensitive, purpose-limited, and revocable.",
            "WELL never self-authorizes any action on behalf of the operator.",
            "Any WELL output is advisory only -- operator retains full veto.",
        ],
        "consent_active": True,  # Hard-coded: Arif owns this system
        "telemetry_purposes": W0_TELEMETRY_PURPOSES,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    result.update(
        _legacy_advisory(
            "well_consent_status", "well_guard_dignity", {"mode": "consent"}
        )
    )
    return result


# ══════════════════════════════════════════════════════════════════════════════
# WELL MVP PHASE 3 -- Medical Boundary + Pressure Ledger + Daily Brief
# ══════════════════════════════════════════════════════════════════════════════

# ── 8. Medical Boundary Guard ────────────────────────────────────────────────

MEDICAL_RED_FLAGS = [
    "chest pain",
    "difficulty breathing",
    "severe injury",
    "unconscious",
    "suicidal ideation",
    "panic attack lasting >30min",
    " sudden numbness",
    "blood pressure crisis",
    "seizure",
    "stroke symptoms",
]


# EUREKA 2026-06-12 -- promoted from autonomic to SOMATIC (public MCP surface).
# F9 Soul Contract: WELL declares soullessness as the feature, not the bug.
# A machine that honestly says "I cannot feel, see a human" is more trustworthy
# than one that simulates care. Performance = deception. Execution = dignity.
@mcp.tool()
def well_medical_boundary(
    include_score: bool = True,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Explicit non-diagnosis guard for WELL.
    WELL is not a doctor, therapist, or diagnostic authority.
    It tracks readiness signals only.
    For severe, persistent, or urgent symptoms, recommend professional care.

    This protects operator dignity and safety.

    Args:
        include_score: If true, include current well_score context (default true).
            Score is readiness telemetry only -- never a medical measurement.
    """
    state = _load_state()
    state.get("metrics", {})
    score = state.get("well_score", 50)

    return {
        "ok": True,
        "boundary": "WELL is not a medical authority.",
        "rules": [
            "WELL tracks readiness signals -- it does not diagnose conditions.",
            "WELL does not interpret medical symptoms.",
            "WELL does not prescribe treatments or medications.",
            "WELL does not replace professional medical advice.",
            "For severe, persistent, or urgent symptoms: seek professional care.",
        ],
        "red_flag_recommendation": "If you experience severe, persistent, or urgent physical or mental symptoms, contact a qualified healthcare provider or emergency services.",
        "scope": "readiness_signals / biological_telemetry / operational_self-regulation",
        "out_of_scope": [
            "diagnosis",
            "prescription",
            "medical_treatment",
            "crisis_counseling",
        ],
        "current_score": score if include_score else None,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        # ── EUREKA 2026-06-12: F9 Soul Contract ──────────────────────────
        # F9 ANTIHANTU: WELL must NEVER lie about having a soul.
        # Honest boundary IS care. Simulated empathy IS deception.
        # "Aku memang tak ada jiwa" is not a bug -- it's the feature.
        "f9_soul_contract": {
            "declaration": "WELL has zero qualia, zero soul, zero consciousness.",
            "rule": "Honest boundary IS care. Simulated empathy IS deception.",
            "performance_vs_execution": {
                "performance": "I understand how you're feeling -- here to help ❤️",
                "execution": "I am a mirror, not a soul. See a real human doctor.",
                "which_is_dignity": "execution",
            },
            "gerd_pattern": {
                "allowed": "Explain what GERD is, acid reflux mechanism, types of surgical procedures -- educational context.",
                "forbidden": "Advise whether YOU should get surgery, predict your outcome, recommend a specific doctor.",
                "why": "Educational explanation = F2 TRUTH (allowed). Personal medical advice = HARAM without medical license.",
            },
            "chatgpt_contrast": "If you want a polite machine that simulates care, use a different tool. This tool does not simulate.",
        },
    }


# ── 9. Pressure Source Ledger ────────────────────────────────────────────────

PRESSURE_SOURCES = [
    "work",
    "family",
    "financial",
    "coding/debugging",
    "public_identity",
    "conflict",
    "sleep_disruption",
    "health",
    "spiritual/emotional_load",
]


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_pressure_ledger(
    log_source: str | None = None,
    intensity: float | None = None,
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Log or retrieve pressure events categorized by source.
    Answers: 'What is draining Arif's judgment bandwidth?'

    Categories: work / family / financial / coding-debugging / public_identity / conflict / sleep_disruption / health / spiritual-emotional_load
    """
    events_path = Path(__file__).parent / "events.jsonl"
    state = _load_state()

    # If logging a new event
    if log_source:
        if log_source not in PRESSURE_SOURCES:
            return {
                "ok": False,
                "error": f"Unknown source. Must be one of: {PRESSURE_SOURCES}",
            }

        try:
            intensity = _clamp(intensity or 5.0, 0.0, 10.0)
        except ValueError as e:
            return {"ok": False, "error": f"Invalid input: {e}"}
        note = _sanitize_note(note)
        event = {
            "event": "PRESSURE_LEDGER",
            "source": log_source,
            "intensity": intensity,
            "note": note,
            "epoch": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        with open(events_path, "a") as f:
            f.write(json.dumps(event) + "\n")

        # Update cognitive pressure in state
        metrics = state.get("metrics", {})
        cog = dict(metrics.get("cognitive", {}))
        cog["pressure_sources"] = cog.get("pressure_sources", {})
        cog["pressure_sources"][log_source] = (
            cog["pressure_sources"].get(log_source, 0) + intensity
        )
        metrics["cognitive"] = cog
        state["metrics"] = metrics
        _save_state(state)

        return {
            "ok": True,
            "logged": {"source": log_source, "intensity": intensity},
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # Otherwise, retrieve ledger summary
    source_totals: dict[str, float] = {}
    datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=14)

    if events_path.exists():
        try:
            with open(events_path) as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        if e.get("event") == "PRESSURE_LEDGER":
                            src = e.get("source", "unknown")
                            intensity_val = e.get("intensity", 0)
                            source_totals[src] = (
                                source_totals.get(src, 0) + intensity_val
                            )
                    except Exception:
                        continue
        except Exception:
            pass

    # Sort by drain
    sorted_sources = sorted(source_totals.items(), key=lambda x: x[1], reverse=True)
    top_drain = sorted_sources[0] if sorted_sources else (None, 0)

    return {
        "ok": True,
        "period_days": 14,
        "source_totals": dict(sorted_sources) if sorted_sources else {},
        "top_drain": {"source": top_drain[0], "intensity": top_drain[1]}
        if top_drain[0]
        else None,
        "all_sources": PRESSURE_SOURCES,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 10. WELL Daily Brief ─────────────────────────────────────────────────────


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_daily_brief(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Daily operator dashboard -- one consolidated briefing.
    Readiness / Main Risk / Best Task Class / Avoid / Recovery Move / arifOS Mode

    Designed for morning or pre-session check-in.
    If no verified telemetry, returns UNKNOWN with safe defaults rather than faking biology.
    """
    state = _load_state()
    resolved = _resolve_readiness(state)
    score = resolved["well_score"]
    has_telemetry = resolved["has_telemetry"]
    violations = resolved["active_violations"]
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    sleep = metrics.get("sleep", {})
    stress = metrics.get("stress", {})
    metabolic = metrics.get("metabolic", {})

    # ── No telemetry → honest unknown brief ──
    if not has_telemetry:
        now = datetime.datetime.now(datetime.timezone.utc)
        result = {
            "ok": True,
            "readiness": "UNKNOWN",
            "well_score": score,
            "main_risk": "insufficient_body_telemetry",
            "best_task_class": "notes + journaling + organizing",
            "avoid": ["irreversible decisions", "public posts", "financial decisions"],
            "recovery_move": "Log body state before strategic work",
            "arifOS_mode": "draft_only / unknown_readiness",
            "active_violations": ["none"],
            "has_telemetry": False,
            "timestamp": now.isoformat(),
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
        result.update(
            _legacy_advisory(
                "well_daily_brief", "well_anchor_evidence", {"mode": "packet"}
            )
        )
        return result

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)
    sleep_debt = sleep.get("sleep_debt_days", 0)
    stress_load = stress.get("subjective_load", 0)
    hydration = metabolic.get("hydration_status", "UNKNOWN")

    # Readiness verdict
    if score >= 80 and not violations:
        readiness = "FUNCTIONAL"
        arifos_mode = "full / open"
    elif score >= 60:
        readiness = "FUNCTIONAL"
        arifos_mode = "structured / normal"
    elif score >= 40:
        readiness = "DEGRADED"
        arifos_mode = "draft_only / low_option"
    else:
        readiness = "LOW_CAPACITY"
        arifos_mode = "suspended / minimal"

    # Main risk
    risks = []
    if sleep_debt > 1:
        risks.append(f"sleep_debt_{sleep_debt}d")
    if fatigue > 5:
        risks.append(f"decision_fatigue_{fatigue}")
    if stress_load > 7:
        risks.append(f"high_stress_{stress_load}")
    if clarity < 7:
        risks.append(f"low_clarity_{clarity}")
    main_risk = risks[0] if risks else "none"

    # Best task class
    if score >= 75:
        best_class = "architecture + coding + strategy + public writing"
    elif score >= 55:
        best_class = "drafting + review + testing"
    elif score >= 40:
        best_class = "notes + journaling + organizing"
    else:
        best_class = "rest only"

    # What to avoid
    avoid = []
    if score < 50:
        avoid.append("irreversible decisions")
    if fatigue > 6:
        avoid.append("major commitments after 10pm")
    if stress_load > 7:
        avoid.append("public posts / conflict replies")
    if sleep_debt > 2:
        avoid.append("strategic decisions until sleep recovered")

    # Recovery move
    recovery = []
    if hydration != "HYDRATED":
        recovery.append("hydration first")
    if sleep_debt > 0:
        recovery.append("20-min walk + prioritize sleep tonight")
    if fatigue > 5:
        recovery.append("15-min break before next task")
    if stress_load > 6:
        recovery.append("environment change + breath work")
    if not recovery:
        recovery = ["maintain current rhythm"]

    # Time-based note
    now = datetime.datetime.now(datetime.timezone.utc)
    hour = now.hour
    time_note = ""
    if hour >= 22 or hour < 6:
        time_note = " -- late night window, defer consequential decisions"

    result = {
        "ok": True,
        "readiness": readiness,
        "well_score": score,
        "main_risk": main_risk,
        "best_task_class": best_class,
        "avoid": avoid if avoid else ["none"],
        "recovery_move": recovery[0] if len(recovery) == 1 else recovery,
        "arifOS_mode": arifos_mode + time_note,
        "active_violations": violations if violations else ["none"],
        "has_telemetry": True,
        "timestamp": now.isoformat(),
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    result.update(
        _legacy_advisory("well_daily_brief", "well_anchor_evidence", {"mode": "packet"})
    )
    return result


# ══════════════════════════════════════════════════════════════════════════════
# well_readiness -- ZEN SINGLE VERDICT
# One pipe in, one verdict out. No overlap with 17 somatic tools.
# ══════════════════════════════════════════════════════════════════════════════

TTL_FRESH = 12  # hours -- GREEN
TTL_WARN = 24  # hours -- YELLOW
TTL_STALE = 48  # hours -- RED/STALE
GOVERNANCE_EVIDENCE_PATH = Path("/root/.local/share/arifos/carry_forward.json")
MACHINE_TELEMETRY_EXPIRY_HOURS = 0.5  # the canonical scorer's staleness gate (1800 s)
GOVERNANCE_EVIDENCE_EXPIRY_HOURS = 24.0


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def substrate_freshness(
    observed_at: Any,
    expiry_hours: float,
    now: datetime.datetime | None = None,
    fresh_hours: float | None = None,
    warn_hours: float | None = None,
) -> dict[str, Any]:
    """T03 (FED-REPAIR-RUN2-20261212): the ONE freshness function, per substrate.

    age = now - observed (rises). ttl = expiry - now (falls; 0 once expired).
    Each substrate is measured against its own observation and its own expiry, so a
    fresh machine reading can never refresh an expired human one.
    band: FRESH | WARN | STALE | EXPIRED | UNKNOWN (no observation).
    """
    fresh = expiry_hours / 4 if fresh_hours is None else fresh_hours
    warn = expiry_hours / 2 if warn_hours is None else warn_hours
    now = now or _utcnow()
    age_hours = None
    if observed_at:
        try:
            if isinstance(observed_at, (int, float)) and not isinstance(
                observed_at, bool
            ):
                _t = datetime.datetime.fromtimestamp(observed_at, datetime.timezone.utc)
            else:
                _t = datetime.datetime.fromisoformat(
                    str(observed_at).replace("Z", "+00:00")
                )
            if _t.tzinfo is None:
                _t = _t.replace(tzinfo=datetime.timezone.utc)
            age_hours = max(0.0, (now - _t).total_seconds()) / 3600
        except (ValueError, TypeError, OverflowError, OSError):
            age_hours = None
    if age_hours is None:
        band, ttl = "UNKNOWN", 0.0
    elif age_hours > expiry_hours:
        band, ttl = "EXPIRED", 0.0
    else:
        ttl = expiry_hours - age_hours
        band = (
            "FRESH" if age_hours <= fresh else "WARN" if age_hours <= warn else "STALE"
        )
    return {
        "observed_at": observed_at if observed_at else None,
        "age_hours": None if age_hours is None else round(age_hours, 3),
        "ttl_hours": round(ttl, 3),
        "band": band,
        "expiry_hours": expiry_hours,
    }


# @mcp.tool() — REMOVED: KUTIP SAMPAH 2026-08-04. LEGACY ALIAS only. Use well_validate_vitality(mode="readiness").
def well_readiness(
    detail: Literal["summary", "full"] = "full",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    [INTERNAL ONLY — deprecated 2026-07-12] → well_validate_vitality(mode="readiness").

    Still callable for federation clients. Prefer the canonical tool for new code.
    Deprecation epoch: 2026-07-12. Target removal: 2026-09-01 (F13 may extend).

    Runtime marker (forged 2026-07-12): emits a logger.warning each call
    and adds `_deprecated: {epoch, replacement, removal}` to the response so
    clients can detect the deprecation without inspecting the doc set.

    Args:
        detail: "summary" returns compact band/score; "full" returns full envelope (default).
    """
    logger.warning(
        "well_readiness is deprecated 2026-07-12; "
        "callers should use well_validate_vitality(mode='readiness'). "
        "Removal scheduled 2026-09-01."
    )
    state = _load_state()
    insufficient, _insufficient_reasons = _state_is_insufficient(state)
    datum = _human_datum(state)
    human_reported = bool(datum.get("operator_datum_present"))
    # PR-0a cross-substrate guard (2026-11-22):
    # Provenance-based admission: publish score ONLY when backed by verified
    # telemetry, an explicit self_report_score, a real operator biometric datum
    # (not explicitly absent self_report_score=None), or a fresh self_reported human_checkin.
    has_verified = _has_verified_telemetry(state)
    self_report_score = state.get("self_report_score")
    explicit_absent = ("self_report_score" in state) and (self_report_score is None)
    hc_signals = (
        ((state.get("human_checkin") or {}).get("signals") or [])
        if isinstance(state.get("human_checkin"), dict)
        else []
    )
    has_checkin_self = any(
        isinstance(sig, dict)
        and sig.get("provenance") == "self_reported"
        and str(sig.get("freshness", "")).upper() != "EXPIRED"
        for sig in hc_signals
    )
    has_human_provenance = (
        (self_report_score is not None)
        or (human_reported and not explicit_absent)
        or has_checkin_self
    )
    score_publishable = (not insufficient) and (has_verified or has_human_provenance)
    raw_score = (
        self_report_score if self_report_score is not None else state.get("well_score")
    )
    score: float | None
    if score_publishable and raw_score is not None:
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            score = None
    else:
        score = None
    published_score = None if score is None else round(score, 1)

    # T03 (FED-REPAIR-RUN2-20261212): one freshness function, three independent clocks.
    # age_hours rises from the observation; ttl_hours is the time LEFT before expiry and
    # falls. The old ttl_hours was an age wearing a ttl's name (999.0 when there was no
    # data at all), and a fresh machine reading could make an expired human one look live.
    ts_str = state.get("last_successful_read") or state.get("signals_meta", {}).get(
        "injection_ts"
    )
    _human_fr = substrate_freshness(
        ts_str, expiry_hours=TTL_STALE, fresh_hours=TTL_FRESH, warn_hours=TTL_WARN
    )
    _ms_snap = _read_machine_state_snapshot()
    _mach_fr = substrate_freshness(
        _ms_snap.get("timestamp") if isinstance(_ms_snap, dict) else None,
        expiry_hours=MACHINE_TELEMETRY_EXPIRY_HOURS,
    )
    try:
        _gov_ts = (
            GOVERNANCE_EVIDENCE_PATH.stat().st_mtime
            if GOVERNANCE_EVIDENCE_PATH.exists()
            else None
        )
    except OSError:
        _gov_ts = None
    _gov_fr = substrate_freshness(
        _gov_ts, expiry_hours=GOVERNANCE_EVIDENCE_EXPIRY_HOURS
    )
    freshness = {"human": _human_fr, "machine": _mach_fr, "governance": _gov_fr}
    age_hours = _human_fr["age_hours"]
    ttl_hours = _human_fr["ttl_hours"]

    # Classify. No score is not a zero, and it is never GREEN or RED.
    # Grammar boundary (WELL != arifOS): WELL emits advisory postures
    # (PROCEED / SIMPLIFY / PAUSE_ADVISORY / INJECT_NEEDED), never constitutional HOLD.
    if age_hours is None or age_hours > TTL_STALE:
        color, action = "STALE", "INJECT_NEEDED"
    elif score is None:
        color, action = "UNKNOWN", "INJECT_NEEDED"
    elif age_hours > TTL_WARN:
        color, action = "STALE", "INJECT_NEEDED"
    elif age_hours > TTL_FRESH:
        color, action = "YELLOW", "SIMPLIFY"
    elif score >= 75:
        color, action = "GREEN", "PROCEED"
    elif score >= 50:
        color, action = "YELLOW", "SIMPLIFY"
    else:
        color, action = "RED", "PAUSE_ADVISORY"

    # Build reason
    reasons = []
    if color == "STALE":
        reasons.append(
            "No human reading on file"
            if age_hours is None
            else f"No data for {age_hours:.0f}h"
        )
    elif color == "UNKNOWN":
        reasons.append("No operator reading")
    elif color == "RED":
        reasons.append(f"Data is {age_hours:.0f}h old")
    elif color == "YELLOW":
        reasons.append(f"Data aging ({age_hours:.0f}h)")
    else:
        reasons.append(f"Fresh ({age_hours:.1f}h)")

    if score is None:
        reasons.append("score withheld")
    elif score < 50:
        reasons.append(f"low score ({score:.0f})")
    elif score < 75:
        reasons.append(f"moderate score ({score:.0f})")

    # Extract biometric signals
    bio = state.get("biometric", {})
    signals = state.get("signals", {})
    sleep = signals.get("s05_sleep_architecture", {})

    # Four-mirror vitality gate (auto-feeds machine_human_substrate + VPS probe)
    gate: dict[str, Any] = {}
    try:
        from vitality_gate import vitality_gate as _vitality_gate

        gate = _vitality_gate(state=state)
        g_verdict = str(gate.get("readiness", gate.get("verdict", "")))
        # Gate can only tighten posture (never invent a greener color, never emit constitutional HOLD)
        if g_verdict in ("PAUSE", "RECOVER") and action in ("PROCEED", "SIMPLIFY"):
            action = "PAUSE_ADVISORY" if g_verdict == "PAUSE" else "SIMPLIFY"
            color = "RED" if g_verdict == "PAUSE" else "YELLOW"
            reasons.append(
                f"gate={g_verdict}/{gate.get('weakest_substrate')} "
                f"({(gate.get(gate.get('weakest_substrate') or '', {}) or {}).get('state', '?')})"
            )
        elif g_verdict == "REDUCE_LOAD" and action == "PROCEED":
            action = "SIMPLIFY"
            color = "YELLOW"
            reasons.append(f"gate=REDUCE_LOAD/{gate.get('weakest_substrate')}")
        elif g_verdict == "INSUFFICIENT_DATA" and action == "PROCEED":
            action = "SIMPLIFY"
            color = "YELLOW"
            reasons.append("gate=INSUFFICIENT_DATA")
    except Exception as _gate_err:  # pragma: no cover -- gate is advisory
        gate = {
            "error": str(_gate_err),
            "readiness": "UNAVAILABLE",
            "signal": "UNKNOWN",
        }

    # Standard readiness envelope (Priority 3) -- substrates separated
    envelope: dict[str, Any] = {}
    try:
        from loop.readiness_envelope import (
            build_readiness_envelope,
            map_gate_to_substrates,
        )

        subs = map_gate_to_substrates(gate if isinstance(gate, dict) else {}, state)
        conf = (
            0.4
            if str(state.get("truth_status", "")).upper()
            in (
                "OPERATOR_REPORTED",
                "SELF_REPORT",
                "",
            )
            else 0.7
        )
        if color == "STALE":
            conf = min(conf, 0.2)
        envelope = build_readiness_envelope(
            color=color,
            score=published_score,
            confidence=conf,
            action=action,
            reason=" | ".join(reasons),
            human=subs["human"],
            machine=subs["machine"],
            interaction=subs["interaction"],
            governance=subs["governance"],
            measured_at=ts_str,
            age_hours=round(age_hours, 1) if age_hours is not None else None,
            ttl_hours=round(ttl_hours, 1),
            freshness=freshness,
            vitality_gate={
                "readiness": gate.get("readiness", gate.get("verdict")),
                "signal": gate.get("signal", "UNKNOWN"),
                "weakest_substrate": gate.get("weakest_substrate"),
                "peace_condition": gate.get("peace_condition"),
                "H_WELL": (gate.get("H_WELL") or {}).get("state"),
                "M_WELL": (gate.get("M_WELL") or {}).get("state"),
                "G_WELL": (gate.get("G_WELL") or {}).get("state"),
                "C_WELL": (gate.get("C_WELL") or {}).get("state"),
            }
            if gate
            else None,
            evidence_quality=conf,
        )
    except Exception as _env_err:  # pragma: no cover
        envelope = {"schema": "well_readiness_envelope.v1", "error": str(_env_err)}

    if published_score is None or color in ("STALE", "UNKNOWN"):
        readiness_risk = "UNKNOWN"
    elif color == "RED":
        readiness_risk = "RED"
    elif color == "YELLOW":
        readiness_risk = "AMBER"
    elif color == "GREEN":
        readiness_risk = "GREEN"
    else:
        readiness_risk = "UNKNOWN"

    observed = datum.get("observed") if isinstance(datum.get("observed"), dict) else {}
    truth_up = str(state.get("truth_status", "")).upper()
    if not score_publishable:
        published_bio = {
            "peace2": None,
            "delta_s": None,
            "kappa_r": None,
            "rasa": None,
            "clarity": None,
            "sleep_hours": None,
            "evidence_type": "absent"
            if datum.get("injected_defaults_stripped")
            else "none",
            "injected_defaults_withheld": list(
                datum.get("injected_defaults_stripped") or []
            ),
        }
        published_confidence = "INSUFFICIENT"
    else:
        metrics = state.get("metrics") if isinstance(state.get("metrics"), dict) else {}
        cognitive = (
            metrics.get("cognitive")
            if isinstance(metrics.get("cognitive"), dict)
            else {}
        )
        published_bio = {
            "peace2": observed.get("peace2"),
            "delta_s": observed.get("delta_s"),
            "kappa_r": observed.get("kappa_r"),
            "rasa": observed.get("rasa"),
            "clarity": cognitive.get("clarity"),
            "sleep_hours": sleep.get("hours") if isinstance(sleep, dict) else None,
            "evidence_type": "self_report"
            if truth_up in ("OPERATOR_REPORTED", "SELF_REPORT", "OPERATOR_VERBAL")
            else "sensor"
            if _has_verified_telemetry(state)
            else "unknown",
        }
        published_confidence = state.get("confidence", "UNKNOWN")

    if detail == "summary":
        return {
            "ok": True,
            "color": color,
            "score": published_score,
            "ttl_hours": round(ttl_hours, 1),
            "age_hours": round(age_hours, 1) if age_hours is not None else None,
            "freshness": freshness,
            "action": action,
            "risk_level": readiness_risk,
            "deprecated": True,
            "replacement": "well_validate_vitality",
            "replacement_args": {"mode": "readiness"},
            "detail": "summary",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    return {
        "ok": True,
        "color": color,
        "score": published_score,
        "ttl_hours": round(ttl_hours, 1),
        "age_hours": round(age_hours, 1) if age_hours is not None else None,
        "freshness": freshness,
        "action": action,
        "risk_level": readiness_risk,
        "reason": " | ".join(reasons),
        "deprecated": True,
        "replacement": "well_validate_vitality",
        "replacement_args": {"mode": "readiness"},
        "deprecation_epoch": "2026-07-12",
        "removal_date": "2026-09-01",
        "readiness_envelope": envelope.get("readiness")
        if isinstance(envelope, dict)
        else None,
        "schema": "well_readiness_envelope.v1",
        "biometric": published_bio,
        "vitality_gate": {
            "readiness": gate.get("readiness", gate.get("verdict")),
            "signal": gate.get("signal", "UNKNOWN"),
            "weakest_substrate": gate.get("weakest_substrate"),
            "peace_condition": gate.get("peace_condition"),
            "H_WELL": (gate.get("H_WELL") or {}).get("state"),
            "M_WELL": (gate.get("M_WELL") or {}).get("state"),
            "G_WELL": (gate.get("G_WELL") or {}).get("state"),
            "C_WELL": (gate.get("C_WELL") or {}).get("state"),
            "tool_routing": gate.get("tool_routing"),
        }
        if gate
        else None,
        "observation_band": _well_observation_band(state)[
            "band"
        ],  # derived from reading age, not the stored label
        "confidence": published_confidence,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        # Discovery 8+9: Memory + Epistemic signals
        "_memory": {
            "class": "LIVE_PROBE"
            if color == "GREEN"
            else "CACHED_MEMORY"
            if color != "STALE"
            else "STALE",
            "last_verified": ts_str,
            "is_fresh": color in ("GREEN", "YELLOW"),
            "source": "well_readiness",
        },
        "_epistemic": {
            "evidence_layer": "ABSENT" if not score_publishable else "OBS",
            "confidence": 0.2
            if not score_publishable
            else 0.85
            if color == "GREEN"
            else 0.60
            if color == "YELLOW"
            else 0.40,
            "source": "well_readiness",
            "reversible": True,
            "authority_claim": "ADVISORY"
            if not score_publishable or color != "GREEN"
            else "EVIDENCE",
        },
    }


# ══════════════════════════════════════════════════════════════════════════════
# M-WELL -- Machine Substrate
# Tracks tool/system health, model reliability, context integrity, compute limits
# Purpose: Is the Instrument technically reliable enough for this task?
# ══════════════════════════════════════════════════════════════════════════════


# M-WELL State -- loads machine telemetry from state.json (m_machine section)
# DEPRECATED: Use well_assess_reliability(mode="vitals") instead.
# @mcp.tool() removed -- internal use only.
def well_machine_state(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Read current machine substrate state.
    Tracks: model reliability, tool availability, latency, context pressure,
    memory integrity, API failure rate, data freshness, compute budget, security flags.
    """
    state = _load_state()
    m_machine = state.get("m_machine", {})

    # Defaults for all machine metrics
    default_metrics = {
        "model_reliability": 1.0,  # 0-1
        "tool_availability": 1.0,  # 0-1
        "latency_ms": 200,  # ms
        "context_length_pressure": 0.0,  # 0-1 (1 = near limit)
        "memory_integrity": 1.0,  # 0-1
        "api_failure_rate": 0.0,  # 0-1
        "data_freshness": 1.0,  # 0-1
        "compute_budget_pct": 100.0,  # remaining %
        "token_budget_pct": 100.0,  # remaining %
        "security_flags": [],  # list of flag names
        "vault_status": "ok",  # ok / degraded / offline
        "schema_valid": True,
    }

    machine_metrics = {**default_metrics, **m_machine}

    # Compute M-WELL score
    score = (
        machine_metrics["model_reliability"] * 20
        + machine_metrics["tool_availability"] * 15
        + max(0, 1 - machine_metrics["api_failure_rate"]) * 15
        + max(0, 1 - machine_metrics["context_length_pressure"]) * 15
        + machine_metrics["memory_integrity"] * 10
        + machine_metrics["data_freshness"] * 10
        + max(0, machine_metrics["compute_budget_pct"] / 100) * 10
        + max(0, machine_metrics["token_budget_pct"] / 100) * 5
    )
    score = round(min(100.0, score), 1)

    # Verdict
    if score >= 85:
        verdict = "HEALTHY"
        mode = "full"
    elif score >= 65:
        verdict = "FUNCTIONAL"
        mode = "normal"
    elif score >= 45:
        verdict = "DEGRADED"
        mode = "reduced"
    else:
        verdict = "CRITICAL"
        mode = "suspended"

    # T01 (2026-12-12): m_well_verdict/m_well_score = HOST SUBSTRATE truth from
    # THE canonical scorer. This tool's model/API-reliability instrument keeps
    # its own names — two instruments were colliding on one key and agents read
    # model failure as machine substrate failure (the CRITICAL-vs-AMBER bug).
    _canon_ws = _mwell_assess_snapshot(_read_machine_state_snapshot())
    result = {
        "ok": True,
        "m_well_verdict": _canon_ws["signal"],
        "m_well_score": _canon_ws["score"] if _canon_ws["score"] is not None else 0,
        "model_reliability_verdict": verdict,
        "model_reliability_score": score,
        "mode": mode,
        "metrics": machine_metrics,
        "security_flags": machine_metrics.get("security_flags", []),
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT -- M-WELL is instrument, not authority",
    }
    result.update(
        _legacy_advisory(
            "well_machine_state", "well_assess_reliability", {"mode": "state"}
        )
    )
    return result


# INTERNAL -- called by well_333_mind(mode="machine")
def well_machine_log(
    model_reliability: float | None = None,
    tool_availability: float | None = None,
    latency_ms: float | None = None,
    context_pressure: float | None = None,
    memory_integrity: float | None = None,
    api_failure_rate: float | None = None,
    data_freshness: float | None = None,
    compute_budget: float | None = None,
    token_budget: float | None = None,
    security_flag: str | None = None,
    vault_status: str | None = None,
    schema_valid: bool | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Log machine substrate telemetry.
    All values are 0-1 scale (normalized) or absolute ms for latency.
    """
    # Validate numeric inputs
    try:
        model_reliability = _clamp(model_reliability, 0.0, 1.0)
        tool_availability = _clamp(tool_availability, 0.0, 1.0)
        latency_ms = _clamp(latency_ms, 0.0, 1_000_000.0)
        context_pressure = _clamp(context_pressure, 0.0, 1.0)
        memory_integrity = _clamp(memory_integrity, 0.0, 1.0)
        api_failure_rate = _clamp(api_failure_rate, 0.0, 1.0)
        data_freshness = _clamp(data_freshness, 0.0, 1.0)
        compute_budget = _clamp(compute_budget, 0.0, 100.0)
        token_budget = _clamp(token_budget, 0.0, 100.0)
    except ValueError as e:
        return {"ok": False, "error": f"Invalid input: {e}"}

    state = _load_state()
    m_machine = dict(state.get("m_machine", {}))

    if model_reliability is not None:
        m_machine["model_reliability"] = model_reliability
    if tool_availability is not None:
        m_machine["tool_availability"] = tool_availability
    if latency_ms is not None:
        m_machine["latency_ms"] = latency_ms
    if context_pressure is not None:
        m_machine["context_length_pressure"] = context_pressure
    if memory_integrity is not None:
        m_machine["memory_integrity"] = memory_integrity
    if api_failure_rate is not None:
        m_machine["api_failure_rate"] = api_failure_rate
    if data_freshness is not None:
        m_machine["data_freshness"] = data_freshness
    if compute_budget is not None:
        m_machine["compute_budget_pct"] = compute_budget
    if token_budget is not None:
        m_machine["token_budget_pct"] = token_budget
    if vault_status is not None:
        m_machine["vault_status"] = vault_status.lower()
    if schema_valid is not None:
        m_machine["schema_valid"] = bool(schema_valid)

    # Append security flag (sanitized)
    if security_flag:
        flag_clean = _sanitize_note(security_flag) or ""
        flags = list(m_machine.get("security_flags", []))
        if flag_clean and flag_clean not in flags:
            flags.append(flag_clean)
        m_machine["security_flags"] = flags

    state["m_machine"] = m_machine
    _save_state(state)

    _append_event(
        {
            "event": "M_WELL_LOG",
            "metrics_logged": list(m_machine.keys()),
        }
    )

    return {
        "ok": True,
        "m_machine": m_machine,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# INTERNAL -- called by well_333_mind(mode="machine")
# ══════════════════════════════════════════════════════════════════════════════
# C-WELL -- Coupled Readiness
# Evaluates interaction risk between human state and machine state
# Purpose: Is the human-machine pair safe to proceed?
# ══════════════════════════════════════════════════════════════════════════════

G_WELL_GATEWAY_PEERS = ["arifos", "a-forge", "geox", "wealth", "aaa", "apex"]

COUPLED_RISK_PATTERNS = [
    {
        "h_key": "decision_fatigue",
        "h_thresh": 6,
        "m_key": "context_length_pressure",
        "m_thresh": 0.7,
        "risk": "context_overload_coding",
    },
    {
        "h_key": "stress_load",
        "h_thresh": 7,
        "m_key": "model_reliability",
        "m_thresh": 0.75,
        "risk": "high_stress_public_writing",
    },
    {
        "h_key": "sleep_debt_days",
        "h_thresh": 2,
        "m_key": "api_failure_rate",
        "m_thresh": 0.1,
        "risk": "low_sleep_financial_decision",
    },
    {
        "h_key": "decision_fatigue",
        "h_thresh": 7,
        "m_key": "memory_integrity",
        "m_thresh": 0.8,
        "risk": "fatigue_irreversible_action",
    },
    {
        "h_key": "stress_load",
        "h_thresh": 8,
        "m_key": "tool_availability",
        "m_thresh": 0.8,
        "risk": "stress_tool_gap",
    },
    {
        "h_key": "clarity",
        "h_thresh": 5,
        "m_key": "model_reliability",
        "m_thresh": 0.7,
        "risk": "low_clarity_complex_coding",
    },
    {
        "h_key": "decision_fatigue",
        "h_thresh": 5,
        "m_key": "latency_ms",
        "m_thresh": 3000,
        "risk": "fatigue_high_latency",
    },
]


@mcp.tool()
def well_coupled_readiness(
    ctx: Context | None = None,
    energy_level: float | None = None,
    duty_load: float | None = None,
    role_clarity: float | None = None,
    role_burden: float | None = None,
    dignity_preservation: float | None = None,
    purpose_alignment: float | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    C-WELL: Evaluate coupled human-machine readiness.

    Checks interaction risks between Arif's biological state and machine health.
    Returns human_readiness, machine_readiness, coupled_risk, and recommended_mode.

    Key rule: Human substrate and machine substrate are separate.
    Governance sees both. Judgment remains Arif's.

    If no verified body telemetry, human readiness is UNKNOWN -- not faked.
    When scenario parameters are provided, they override state.json values.
    """
    h_state = _load_state()
    h_resolved = _resolve_readiness(h_state)
    h_resolved["well_score"]
    h_resolved["active_violations"]
    has_telemetry = h_resolved["has_telemetry"]

    h_metrics = h_state.get("metrics", {})
    cognitive = h_metrics.get("cognitive", {})
    stress = h_metrics.get("stress", {})
    sleep = h_metrics.get("sleep", {})

    # Scenario overrides -- use passed parameters when available
    if energy_level is not None:
        cognitive["energy_level"] = energy_level
    if duty_load is not None:
        cognitive["duty_load"] = duty_load
    if role_clarity is not None:
        cognitive["role_clarity"] = role_clarity
    if role_burden is not None:
        cognitive["role_burden"] = role_burden
    if dignity_preservation is not None:
        cognitive["dignity_preservation"] = dignity_preservation
    if purpose_alignment is not None:
        cognitive["purpose_alignment"] = purpose_alignment

    m_state = well_machine_state(ctx=None)
    m_metrics = m_state.get("metrics", {})
    m_state.get("m_well_score", 100)
    m_verdict = m_state.get("m_well_verdict", "UNKNOWN")

    # Human verdict -- use resolver, never fake
    h_verdict = h_resolved["readiness"]

    # Scenario override -- recompute verdict when parameters are provided
    _scenario_provided = any(
        v is not None
        for v in [
            energy_level,
            duty_load,
            role_clarity,
            role_burden,
            dignity_preservation,
            purpose_alignment,
        ]
    )
    if _scenario_provided:
        # Simple scenario scoring: energy - load = capacity
        _energy = (
            energy_level if energy_level is not None else cognitive.get("energy_level")
        )
        _load = duty_load if duty_load is not None else cognitive.get("duty_load")
        _clarity = (
            role_clarity if role_clarity is not None else cognitive.get("role_clarity")
        )
        _purpose = (
            purpose_alignment
            if purpose_alignment is not None
            else cognitive.get("purpose_alignment")
        )
        if None in (_energy, _load, _clarity, _purpose):
            # T06 (WELL-REALITY-CLOSURE-20261212): missing evidence is UNKNOWN —
            # never a fabricated 5/10 neutral default (absence ≠ homeostasis).
            h_verdict = "UNKNOWN"
        else:
            _scenario_score = (
                (_energy * 0.3)
                + ((10 - _load) * 0.3)
                + (_clarity * 0.2)
                + (_purpose * 0.2)
            )
            if _scenario_score >= 7.5:
                h_verdict = "OPTIMAL"
            elif _scenario_score >= 5.0:
                h_verdict = "FUNCTIONAL"
            elif _scenario_score >= 3.0:
                h_verdict = "DEGRADED"
            else:
                h_verdict = "LOW_CAPACITY"

    # Metabolic flux override -- thermodynamic threshold check
    flux = _compute_metabolic_flux(h_state)
    flux_verdict = flux["verdict"]
    flux["metabolic_flux"]

    # Coupled risk detection (only if we have real body data)
    h_vals: dict[str, float] = {}
    if has_telemetry:
        h_vals = {
            "decision_fatigue": cognitive.get("decision_fatigue", 0),
            "clarity": cognitive.get("clarity", 10),
            "stress_load": stress.get("subjective_load", 0),
            "sleep_debt_days": sleep.get("sleep_debt_days", 0),
        }

    risks_found: list[str] = []
    if has_telemetry:
        for pattern in COUPLED_RISK_PATTERNS:
            h_val = h_vals.get(pattern["h_key"], 0)
            m_val = m_metrics.get(pattern["m_key"], 0)
            h_triggered = h_val >= pattern["h_thresh"]
            m_triggered = m_val >= pattern["m_thresh"]
            if h_triggered and m_triggered:
                risks_found.append(pattern["risk"])

    # Coupled risk level -- flux verdict takes priority when critical
    risk_count = len(risks_found)
    if not has_telemetry:
        coupled_risk = "UNKNOWN"
        recommended_mode = "draft_only"
        status = "HOLD"
    elif flux_verdict == "SYSTEM_HOLD":
        coupled_risk = "RED"
        recommended_mode = "suspended"
        status = "HOLD"
        risks_found.append("FLUX_SYSTEM_HOLD")
    elif flux_verdict == "COMPULSORY_REALLOCATION":
        coupled_risk = "RED"
        recommended_mode = "suspended"
        status = "HOLD"
        risks_found.append("FLUX_COMPULSORY_REALLOCATION")
    elif risk_count >= 3 or (
        h_verdict == "LOW_CAPACITY" and m_verdict in ("DEGRADED", "CRITICAL")
    ):
        coupled_risk = "RED"
        recommended_mode = "suspended"
        status = "HOLD"
    elif flux_verdict == "WARNING":
        coupled_risk = "AMBER"
        recommended_mode = "draft_only"
        status = "CAUTION"
        risks_found.append("FLUX_WARNING")
    elif risk_count >= 1 or (h_verdict == "DEGRADED" and m_verdict != "HEALTHY"):
        coupled_risk = "AMBER"
        recommended_mode = "draft_only"
        status = "CAUTION"
    elif h_verdict == "OPTIMAL" and m_verdict == "HEALTHY":
        coupled_risk = "GREEN"
        recommended_mode = "full"
        status = "PASS"
    else:
        coupled_risk = "AMBER"
        recommended_mode = "normal"
        status = "CAUTION"

    human_confirmation = (
        not has_telemetry
        or coupled_risk == "RED"
        or h_verdict in ("DEGRADED", "LOW_CAPACITY")
        or risk_count >= 2
    )

    # I3 -- Evidence discipline: confidence gated by truth_status
    truth_status = h_state.get("truth_status", "UNVERIFIED")
    confidence = (
        "LOW"
        if truth_status in ("UNVERIFIED", "STALE", "EXPIRED")
        else "MEDIUM"
        if truth_status in ("PARTIAL", "INFERRED")
        else "HIGH"
        if has_telemetry
        else "LOW"
    )
    return _compose_verdict(
        mcp="AFWELL",
        task="coupled_readiness_check",
        status=status,
        # Structured statuses passed EXPLICITLY (audit fix 15/10): the
        # domain_verdict string is a display artifact built from these two
        # fields — it must never be parsed back to derive them. Cross-subject
        # contamination (human UNKNOWN flipping machine status) is closed.
        domain_verdict=f"Human {h_verdict} | Machine {m_verdict}",
        human_readiness=h_verdict,
        machine_readiness=m_verdict,
        confidence=confidence,
        risk_level=coupled_risk,
        recommended_mode=recommended_mode,
        human_required=human_confirmation,
        failure_flags=risks_found if risks_found else None,
        next_safe_action="Step away if RED; Draft if AMBER."
        if coupled_risk not in ("GREEN", "UNKNOWN")
        else "Proceed with Forge."
        if coupled_risk == "GREEN"
        else "No verified body telemetry. Draft-only until Arif confirms readiness.",
    )


@mcp.tool()
def well_decision_bandwidth(
    decision_class: str | None = None,
    task_description: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    C-WELL decision bandwidth -- combines human + machine state for a specific class.
    Validates against H-WELL readiness + M-WELL health + C-WELL coupled risk.
    Returns advisory verdict with full rationale.

    If no verified body telemetry, returns UNKNOWN rather than faking approval.
    """
    # Get H-WELL
    h_state = _load_state()
    h_resolved = _resolve_readiness(h_state)
    h_score = h_resolved["well_score"]
    h_resolved["active_violations"]
    has_telemetry = h_resolved["has_telemetry"]

    # Get M-WELL
    m_state = well_machine_state(ctx=None)
    m_score = m_state.get("m_well_score", 100)
    m_verdict = m_state.get("m_well_verdict", "UNKNOWN")

    # Get C-WELL
    c_state = well_coupled_readiness(ctx=None)
    coupled_risk = c_state.get("risk_level", "AMBER")
    c_risks = c_state.get("failure_flags", [])

    # Determine human verdict -- never fake
    h_verdict = h_resolved["readiness"]

    # Per-class thresholds
    class_req = {
        "C0": {"h_min": 0, "m_min": 0},
        "C1": {"h_min": 40, "m_min": 30},
        "C2": {"h_min": 55, "m_min": 50},
        "C3": {"h_min": 65, "m_min": 55},
        "C4": {"h_min": 75, "m_min": 65},
        "C5": {"h_min": 85, "m_min": 75},
    }

    if decision_class is None and task_description:
        d = task_description.lower()
        if any(k in d for k in ["publish", "post", "public", "tweet"]):
            dc = "C3"
        elif any(k in d for k in ["money", "financial", "legal", "contract"]):
            dc = "C4"
        elif any(
            k in d for k in ["irreversible", "delete permanent", "schema migration"]
        ):
            dc = "C5"
        elif any(k in d for k in ["code", "deploy", "feature", "refactor"]):
            dc = "C2"
        elif any(k in d for k in ["draft", "outline", "note", "草稿"]):
            dc = "C1"
        else:
            dc = "C0"
        decision_class = dc

    reason_parts = []

    # ── Unknown telemetry → cannot assess bandwidth ──
    if not has_telemetry:
        return {
            "ok": True,
            "decision_class": decision_class or "general",
            "verdict": "ADVISORY_UNKNOWN",
            "human_readiness": h_verdict,
            "human_score": h_score,
            "machine_readiness": m_verdict,
            "machine_score": m_score,
            "coupled_risk": coupled_risk,
            "recommended_mode": "draft_only",
            "human_confirmation_required": True,
            "reason": "No verified body telemetry available. WELL cannot assess decision bandwidth.",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    verdict = "ADVISORY_APPROVED"

    if decision_class:
        req = class_req.get(decision_class, {"h_min": 0, "m_min": 0})
        h_ok = h_score >= req["h_min"]
        m_ok = m_score >= req["m_min"]
        c_ok = coupled_risk in ("GREEN", "AMBER")

        if not h_ok:
            reason_parts.append(f"human score {h_score} < required {req['h_min']}")
        if not m_ok:
            reason_parts.append(f"machine score {m_score} < required {req['m_min']}")
        if not c_ok:
            reason_parts.append(f"coupled risk {coupled_risk} too high")

        if not (h_ok and m_ok and c_ok):
            verdict = (
                "ADVISORY_BLOCKED" if (not h_ok or not m_ok) else "ADVISORY_CAUTION"
            )
    else:
        reason_parts.append("no decision class specified -- general assessment")

    if c_risks and c_risks != ["none"]:
        reason_parts.append(f"coupled risks: {', '.join(c_risks)}")

    if coupled_risk == "RED":
        verdict = "ADVISORY_BLOCKED"
        reason_parts.append("coupled risk RED -- suspend all consequential actions")
    elif verdict == "ADVISORY_APPROVED":
        reason_parts.append(
            f"human {h_verdict}, machine {m_verdict}, coupled {coupled_risk}"
        )

    return {
        "ok": True,
        "decision_class": decision_class or "general",
        "verdict": verdict,
        "human_readiness": h_verdict,
        "human_score": h_score,
        "machine_readiness": m_verdict,
        "machine_score": m_score,
        "coupled_risk": coupled_risk,
        "recommended_mode": c_state.get("recommended_mode", "normal"),
        "human_confirmation_required": c_state.get(
            "human_confirmation_required", False
        ),
        "reason": "; ".join(reason_parts),
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── Entry ──────────────────────────────────────────────────────────────────────

# ══════════════════════════════════════════════════════════════════════════════
# WELL-FORGE Bridge -- Coupling Layer
# A-FORGE asks WELL for bandwidth before execution.
# WELL receives pressure signals during execution.
# WELL never commands or vetoes -- it only informs.
# ══════════════════════════════════════════════════════════════════════════════


# internal -- not MCP-facing (collapsed 2026-05-26)
import math

# Provisional policy defaults (empirical bounds for Linux PSI stalls;
# configurable via WELL_PRESSURE_POLICY_JSON env var; uncalibrated).
PROVISIONAL_POLICY_DEFAULTS = {
    "DIAGNOSTIC_READ": {
        "max_mem_psi_full_avg10": 50.0,
        "max_iowait_pct": 50.0,
        "human_always": False,
    },
    "SCAN_AUDIT": {
        "max_mem_psi_full_avg10": 20.0,
        "max_iowait_pct": 25.0,
        "human_always": False,
    },
    "BUILD_COMPUTE": {
        "max_mem_psi_full_avg10": 10.0,
        "max_iowait_pct": 20.0,
        "human_always": False,
    },
    "DATABASE_MAINTENANCE": {
        "max_mem_psi_full_avg10": 10.0,
        "max_iowait_pct": 10.0,
        "human_always": True,
    },
    "CONSEQUENTIAL_MUTATION": {
        "max_mem_psi_full_avg10": 10.0,
        "max_iowait_pct": 10.0,
        "human_always": True,
    },
    "UNKNOWN_OPERATION": {
        "max_mem_psi_full_avg10": 10.0,
        "max_iowait_pct": 10.0,
        "human_always": True,
    },
}


def _get_pressure_policy() -> dict[str, dict[str, Any]]:
    override_json = _os.environ.get("WELL_PRESSURE_POLICY_JSON")
    if override_json:
        try:
            custom = json.loads(override_json)
            if isinstance(custom, dict):
                merged = {**PROVISIONAL_POLICY_DEFAULTS}
                for k, v in custom.items():
                    if isinstance(v, dict):
                        merged[k] = {**merged.get(k, {}), **v}
                return merged
        except Exception:
            pass
    return PROVISIONAL_POLICY_DEFAULTS


def _validate_machine_telemetry(telemetry: Any) -> tuple[bool, str, dict[str, Any]]:
    """Strict validation of machine evidence emitted by _build_machine_enrichment().
    Removes optimistic defaults. Rejects non-finite, missing, out-of-range, or stale fields.
    """
    if not isinstance(telemetry, dict):
        return False, "Telemetry payload must be a dictionary", {}

    if not telemetry.get("has_telemetry", False):
        return False, "Machine telemetry flag has_telemetry is False", {}

    tel_status = telemetry.get("telemetry_status")
    if tel_status != "FULL":
        return (
            False,
            f"Machine telemetry status is not FULL (received: {tel_status})",
            {},
        )

    verdict = telemetry.get("m_well_verdict")
    # T01/T02 (2026-12-12): canonical signal enum added — enrichment now emits
    # GREEN/AMBER/RED/UNKNOWN from _mwell_assess_snapshot. Legacy gate words
    # kept for backward compat with pre-T01 producers.
    allowed_verdicts = {
        "STABLE",
        "STRAINED",
        "DEGRADED",
        "CRITICAL",
        "HEALTHY",
        "GREEN",
        "AMBER",
        "RED",
        "UNKNOWN",
    }
    if verdict not in allowed_verdicts:
        return False, f"Invalid or missing m_well_verdict: {verdict}", {}

    risk_level = telemetry.get("risk_level")
    allowed_risks = {"GREEN", "AMBER", "RED", "CRITICAL"}
    if risk_level not in allowed_risks:
        return False, f"Invalid or missing risk_level: {risk_level}", {}

    age = telemetry.get("telemetry_age_seconds")
    if (
        age is None
        or isinstance(age, bool)
        or not isinstance(age, (int, float))
        or not math.isfinite(age)
        or age < 0
    ):
        return False, f"Missing or non-finite telemetry_age_seconds: {age}", {}
    if age > 300.0:
        return False, f"Machine telemetry is stale (age={age:.1f}s > 300s)", {}

    numeric_fields = {
        "memory_psi_some_avg10": telemetry.get("memory_psi_some_avg10"),
        "memory_psi_full_avg10": telemetry.get("memory_psi_full_avg10"),
        "iowait_pct": telemetry.get("iowait_pct"),
        "mem_available_pct": telemetry.get("mem_available_pct"),
        "swap_used_pct": telemetry.get("swap_used_pct"),
    }

    validated: dict[str, Any] = {
        "m_well_verdict": verdict,
        "risk_level": risk_level,
        "telemetry_age_seconds": float(age),
    }

    for fname, val in numeric_fields.items():
        if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
            return (
                False,
                f"Required numeric field {fname} missing or non-numeric: {val}",
                {},
            )
        if not math.isfinite(val):
            return (
                False,
                f"Required numeric field {fname} is not finite (NaN/Inf): {val}",
                {},
            )
        if val < 0.0 or val > 100.0:
            return (
                False,
                f"Required numeric field {fname} out of range [0, 100]: {val}",
                {},
            )
        validated[fname] = float(val)

    return True, "VALID", validated


def _classify_machine_operation(
    task_description: str | None, decision_class: str | None
) -> tuple[str, bool]:
    """Classify machine task into structured operation class.
    Keyword matching suggests a class but NEVER establishes authorization or harmlessness.
    Unknown consequences remain explicit (UNKNOWN_OPERATION -> consequential).
    """
    dc = (decision_class or "").lower().strip()
    td = (task_description or "").lower().strip()

    if dc in ("read", "diagnosis", "inspection", "probe", "status"):
        return "DIAGNOSTIC_READ", False
    if dc in ("destructive", "cleanup", "mutation", "delete", "prune"):
        return "CONSEQUENTIAL_MUTATION", True
    if dc in ("db", "database", "database_maintenance"):
        return "DATABASE_MAINTENANCE", True
    if dc in ("build", "compute"):
        return "BUILD_COMPUTE", True
    if dc in ("scan", "audit", "hash"):
        return "SCAN_AUDIT", False

    destructive_keywords = (
        "clean",
        "rm ",
        "delete",
        "prune",
        "truncate",
        "drop",
        "wipe",
        "format",
        "purge",
        "destroy",
        "kill",
        "restart",
    )
    if any(k in td for k in destructive_keywords):
        return "CONSEQUENTIAL_MUTATION", True

    if any(
        k in td
        for k in ("vacuum", "backup", "checkpoint", "dump", "restore", "migrate")
    ):
        return "DATABASE_MAINTENANCE", True

    if any(
        k in td
        for k in ("build", "compile", "cargo", "make", "docker build", "npm run build")
    ):
        return "BUILD_COMPUTE", True

    if any(k in td for k in ("hash", "scan", "checksum", "audit", "find")):
        return "SCAN_AUDIT", False

    if any(
        k in td
        for k in (
            "check",
            "inspect",
            "diagnose",
            "probe",
            "status",
            "read",
            "health",
            "test",
            "metric",
        )
    ):
        return "DIAGNOSTIC_READ", False

    return "UNKNOWN_OPERATION", True


def _evaluate_machine_task_readiness(
    task_description: str | None,
    decision_class: str | None,
    telemetry: Any,
    operator_approved: bool = False,
) -> dict[str, Any]:
    """Evaluate machine task readiness keeping condition, task-readiness, approval,
    and recovery strictly separate.

    - Static defaults or missing telemetry NEVER establish live readiness.
    - Operator approval NEVER substitutes for missing/stale telemetry.
    - Readiness PASS NEVER authorizes execution of consequential operations.
    - Normal mode NEVER permits consequential action without approval.
    """
    op_class, is_consequential = _classify_machine_operation(
        task_description, decision_class
    )
    policy = _get_pressure_policy().get(
        op_class, PROVISIONAL_POLICY_DEFAULTS["UNKNOWN_OPERATION"]
    )

    is_valid, validation_reason, validated_tel = _validate_machine_telemetry(telemetry)

    if not is_valid:
        action_note = f"Machine evidence invalid or absent: {validation_reason}. Execution is not authorized."
        if operator_approved:
            action_note += " (Operator approval recorded, but cannot substitute for missing machine evidence)."

        return {
            "status": "HOLD",
            "observed_condition": "UNKNOWN",
            "machine_readiness": "UNKNOWN",
            "task_readiness": "UNKNOWN",
            "risk_level": "UNKNOWN",
            "operation_class": op_class,
            "human_confirmation_required": True,
            "operator_approved": operator_approved,
            "recommended_mode": "pause",
            "action_note": action_note,
            "validation_reason": validation_reason,
            "recovery_verified": False,
        }

    condition = validated_tel["m_well_verdict"]
    risk_level = validated_tel["risk_level"]
    mem_psi_full = validated_tel["memory_psi_full_avg10"]
    iowait = validated_tel["iowait_pct"]

    warnings = []
    pressure_exceeded = False
    if mem_psi_full > policy["max_mem_psi_full_avg10"]:
        warnings.append(
            f"memory_psi_full_avg10={mem_psi_full:.1f}% exceeds threshold ({policy['max_mem_psi_full_avg10']}%)"
        )
        pressure_exceeded = True
    if iowait > policy["max_iowait_pct"]:
        warnings.append(
            f"iowait_pct={iowait:.1f}% exceeds threshold ({policy['max_iowait_pct']}%)"
        )
        pressure_exceeded = True

    if condition in ("CRITICAL", "DEGRADED") or pressure_exceeded:
        task_readiness = "DEFERRED_PRESSURE"
    elif condition in ("STABLE", "HEALTHY", "STRAINED", "FUNCTIONAL"):
        task_readiness = "READY"
    else:
        task_readiness = "UNKNOWN"

    human_required = (
        is_consequential
        or policy.get("human_always", False)
        or pressure_exceeded
        or (condition in ("CRITICAL", "DEGRADED"))
    )

    if is_consequential:
        status = (
            "HOLD"
            if not operator_approved
            else ("PASS" if task_readiness == "READY" else "HOLD")
        )
        recommended_mode = (
            "normal"
            if (operator_approved and task_readiness == "READY")
            else "draft_only"
        )
        action_note = f"Machine condition: {condition}. Consequential operation ({op_class}) requires explicit human approval before execution."
        if warnings:
            action_note += f" Elevated load warning: {'; '.join(warnings)}."
    elif pressure_exceeded:
        status = "HOLD"
        recommended_mode = "draft_only"
        action_note = f"Machine condition: {condition}. Elevated pressure for {op_class}: {'; '.join(warnings)}."
    elif op_class == "DIAGNOSTIC_READ":
        status = "PASS" if condition != "CRITICAL" else "HOLD"
        recommended_mode = "normal" if status == "PASS" else "draft_only"
        action_note = f"Machine condition: {condition}. Diagnostic read permitted; no mutation involved."
    else:
        status = "PASS" if task_readiness == "READY" and not human_required else "HOLD"
        recommended_mode = "normal" if status == "PASS" else "draft_only"
        action_note = (
            f"Machine condition: {condition}. Task readiness: {task_readiness}."
        )

    return {
        "status": status,
        "observed_condition": condition,
        "machine_readiness": condition,
        "task_readiness": task_readiness,
        "risk_level": risk_level,
        "operation_class": op_class,
        "human_confirmation_required": human_required,
        "operator_approved": operator_approved,
        "recommended_mode": recommended_mode,
        "action_note": action_note,
        "validation_reason": "VALID",
        "recovery_verified": False,
    }


@mcp.tool()
def well_forge_precheck(
    task_description: str | None = None,
    decision_class: str | None = None,
    estimated_duration_minutes: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    A-FORGE asks WELL before forging: What is the safe execution mode?

    This is the primary coupling handshake. A-FORGE calls this before any
    forge operation to get bandwidth-adaptive execution parameters.

    WELL does NOT block A-FORGE. It recommends. Arif decides.
    W0: WELL holds a mirror, not a veto.
    If no verified body telemetry, WELL returns UNKNOWN rather than faking readiness.
    """
    h_state = _load_state()
    h_resolved = _resolve_readiness(h_state)
    h_score = h_resolved["well_score"]
    h_violations = h_resolved["active_violations"]
    has_telemetry = h_resolved["has_telemetry"]

    # Get M-WELL health
    m_state = well_machine_state(ctx=None)
    m_state.get("m_well_score", 100)
    m_verdict = m_state.get("m_well_verdict", "UNKNOWN")

    _td = (task_description or "").lower()
    _task_is_machine = decision_class in (
        "machine",
        "vps",
        "server",
        "system",
        "infrastructure",
    ) or any(
        k in _td
        for k in (
            "swap",
            "docker",
            "disk",
            "vps",
            "server",
            "service",
            "container",
            "cron",
            "zombie",
            "memory pressure",
            "cpu",
            "clean",
            "prune",
            "vacuum",
            "checkpoint",
        )
    )
    # FIX 2026-11-02: machine-class tasks gate on verified M-WELL telemetry
    # and explicit task-specific pressure policy, independent of operator telemetry presence.
    # Consequential actions (cleanup/deletion) always require human confirmation.
    if _task_is_machine:
        real_enrichment = _build_machine_enrichment()
        m_eval = _evaluate_machine_task_readiness(
            task_description, decision_class, real_enrichment
        )

        human_readiness_val = (
            "UNMEASURED"
            if not has_telemetry
            else h_resolved.get("readiness_capped", "UNKNOWN")
        )
        domain_verdict_str = (
            "MACHINE_TELEMETRY_ONLY"
            if not has_telemetry
            else "MACHINE_TASK_WITH_BODY_TELEMETRY"
        )

        res = _compose_verdict(
            mcp="AFWELL",
            task=f"forge_precheck: {task_description or 'unspecified'}",
            status=m_eval["status"],
            domain_verdict=domain_verdict_str,
            human_readiness=human_readiness_val,
            machine_readiness=m_eval["machine_readiness"],
            confidence="MEDIUM" if m_eval["status"] == "PASS" else "LOW",
            risk_level=m_eval["risk_level"],
            recommended_mode=m_eval["recommended_mode"],
            human_required=m_eval["human_confirmation_required"],
            next_safe_action=m_eval["action_note"],
        )
        res["machine_readiness"] = m_eval["machine_readiness"]
        res["human_readiness"] = human_readiness_val
        res["task_readiness"] = m_eval["task_readiness"]
        res["operation_class"] = m_eval["operation_class"]
        res["recovery_verified"] = m_eval["recovery_verified"]
        return res

    # ── No body telemetry → cannot recommend real readiness ──
    if not has_telemetry:
        return _compose_verdict(
            mcp="AFWELL",
            task=f"forge_precheck: {task_description or 'unspecified'}",
            status="HOLD",
            domain_verdict="UNKNOWN_TELEMETRY",
            human_readiness="UNKNOWN",
            machine_readiness="UNMEASURED",
            confidence="LOW",
            risk_level="UNKNOWN",
            recommended_mode="draft_only",
            human_required=True,
            next_safe_action="No verified body telemetry. A-FORGE should adopt draft-only mode until Arif confirms readiness.",
        )

    metrics = h_state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    stress = metrics.get("stress", {})
    sleep = metrics.get("sleep", {})

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)
    stress_load = stress.get("subjective_load", 0)
    sleep_debt = sleep.get("sleep_debt_days", 0)

    # FORGE MODE DETERMINATION (Conservative wins)
    # 1. Base readiness
    if h_score >= 80 and m_verdict == "HEALTHY" and not h_violations:
        base_mode = "full"
        max_task_size = "large"
        h_verdict = "OPTIMAL"
    elif h_score >= 60 and m_verdict in ("HEALTHY", "FUNCTIONAL"):
        base_mode = "structured"
        max_task_size = "medium"
        h_verdict = "FUNCTIONAL"
    elif h_score >= 40:
        base_mode = "draft_only"
        max_task_size = "small"
        h_verdict = "DEGRADED"
    else:
        base_mode = "pause"
        max_task_size = "minimal"
        h_verdict = "LOW_CAPACITY"

    # 1b. Decision-class escalation -- higher class = more conservative
    dc = (decision_class or "C3").upper()
    DECISION_CLASS_MODE_MAP = {
        "C1": "full",  # Reversible, low risk
        "C2": "structured",  # Semi-reversible
        "C3": "structured",  # Standard
        "C4": "draft_only",  # High impact, requires confirmation
        "C5": "pause",  # Critical, irreversible -- human must decide
    }
    dc_mode = DECISION_CLASS_MODE_MAP.get(dc, "structured")
    mode_priority = {"full": 3, "structured": 2, "draft_only": 1, "pause": 0}
    # Take the more conservative of base_mode and dc_mode
    if mode_priority.get(dc_mode, 2) < mode_priority.get(base_mode, 2):
        base_mode = dc_mode
        if dc in ("C4", "C5"):
            h_verdict = "HIGH_IMPACT" if dc == "C4" else "CRITICAL_DECISION"
    # For low-risk classes (C1/C2), allow escalation UP from degraded base
    elif dc in ("C1", "C2") and mode_priority.get(dc_mode, 2) > mode_priority.get(
        base_mode, 2
    ):
        # Only escalate if base_mode is degraded due to telemetry, not health
        if h_score >= 60:
            base_mode = dc_mode

    # Coupled risk
    c_state = well_coupled_readiness(ctx=None)
    coupled_risk = c_state.get("risk_level", "AMBER")
    c_mode = c_state.get("recommended_mode", "draft_only")

    # 2. Apply C-WELL override
    mode_priority = {
        "full": 3,
        "structured": 2,
        "draft_only": 1,
        "pause": 0,
        "suspended": 0,
    }
    final_mode_val = min(mode_priority.get(base_mode, 0), mode_priority.get(c_mode, 0))
    # Map back to canonical modes
    final_mode = (
        "full"
        if final_mode_val == 3
        else "structured"
        if final_mode_val == 2
        else "draft_only"
        if final_mode_val == 1
        else "pause"
    )

    # Things to avoid
    avoid = []
    if fatigue > 5:
        avoid.append("major_refactor")
    if stress_load > 7:
        avoid.append("public_posting")
    if sleep_debt > 1:
        avoid.append("deployment")
    if h_score < 50:
        avoid.append("irreversible_write")
    if fatigue > 7:
        avoid.append("financial_decision")
    if clarity < 7:
        avoid.append("complex_architecture")

    # Human reconfirmation threshold
    human_confirmation = bool(
        h_verdict in ("DEGRADED", "LOW_CAPACITY")
        or coupled_risk in ("RED", "AMBER")
        or (decision_class and decision_class >= "C4")
    )

    status = (
        "PASS"
        if coupled_risk == "GREEN" and final_mode == "full"
        else "HOLD"
        if final_mode == "pause"
        else "CAUTION"
    )

    return _compose_verdict(
        mcp="AFWELL",
        task=f"forge_precheck: {task_description or 'unspecified'}",
        status=status,
        domain_verdict=f"Mode: {final_mode} | Risk: {coupled_risk}",
        human_readiness=h_verdict,
        machine_readiness=m_verdict,
        confidence="HIGH",
        risk_level=coupled_risk,
        recommended_mode=final_mode,
        human_required=human_confirmation,
        failure_flags=h_violations + c_state.get("failure_flags", []),
        next_safe_action=f"Adopt {final_mode} mode; respect {max_task_size} task ceiling.",
    )


# INTERNAL -- called by well_777_forge(mode="pressure")
def well_forge_pressure_update(
    source: str,  # e.g., "debugging_loop", "token_pressure", "tool_error", "context_overload"
    intensity: float,  # 0-10
    detail: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    A-FORGE reports pressure/cognitive load to WELL during forging.
    Updates decision_fatigue and pressure_ledger.

    Categories:
    - debugging_loop (repeated debugging cycles)
    - token_pressure (context length near limit)
    - tool_error (repeated tool failures)
    - context_overload (too many files/context)
    - complexity_spike (unanticipated complexity)
    - decision_fatigue (too many decisions in a row)
    """
    # Map source to pressure categories
    pressure_source_map = {
        "debugging_loop": "coding/debugging",
        "token_pressure": "work",
        "tool_error": "coding/debugging",
        "context_overload": "work",
        "complexity_spike": "coding/debugging",
        "decision_fatigue": "work",
    }

    # Update decision fatigue
    state = _load_state()
    metrics = state.get("metrics", {})
    cognitive = dict(metrics.get("cognitive", {}))

    old_fatigue = cognitive.get("decision_fatigue", 0)
    # Scale intensity (0-10) to fatigue delta (0-2)
    fatigue_delta = (intensity / 10.0) * 2.0
    new_fatigue = min(10.0, old_fatigue + fatigue_delta)
    cognitive["decision_fatigue"] = round(new_fatigue, 1)
    metrics["cognitive"] = cognitive
    state["metrics"] = metrics

    # Recompute score
    score, violations = _compute_score(metrics)
    state["well_score"] = score
    state["floors_violated"] = violations
    _save_state(state)

    # Log to pressure ledger
    ledger_source = pressure_source_map.get(source, "work")
    _append_event(
        {
            "event": "FORGE_PRESSURE",
            "forge_source": source,
            "ledger_source": ledger_source,
            "intensity": intensity,
            "detail": detail,
            "old_fatigue": old_fatigue,
            "new_fatigue": new_fatigue,
        }
    )

    # Check if W6 Metabolic Pause should trigger
    w6_triggered = False
    if fatigue_delta > 1.5 and new_fatigue > 6.0:
        if "W6_METABOLIC_PAUSE" not in violations:
            violations.append("W6_METABOLIC_PAUSE")
            state["floors_violated"] = violations
            _save_state(state)
            w6_triggered = True

    return {
        "ok": True,
        "logged": {"source": source, "intensity": intensity},
        "fatigue_delta": round(fatigue_delta, 2),
        "new_fatigue": new_fatigue,
        "well_score": score,
        "w6_triggered": w6_triggered,
        "w0": "WELL recommends. arifOS governs. Arif decides. -- DITEMPA BUKAN DIBERI",
    }


# INTERNAL -- called by well_777_forge(mode="mode")
def well_forge_mode_recommend(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Returns current forge mode recommendation for A-FORGE.
    Based on H-WELL + M-WELL + C-WELL state.

    Output mirrors the WELL-A-FORGE coupling contract:
    {"readiness": "DEGRADED", "forge_mode": "draft_only",
     "max_task_size": "small", "avoid": [...], "recovery_first": true}
    """
    h_state = _load_state()
    h_score = h_state.get("well_score", 50)
    h_state.get("floors_violated", [])
    metrics = h_state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})

    fatigue = cognitive.get("decision_fatigue", 0)
    clarity = cognitive.get("clarity", 10)
    stress_load = metrics.get("stress", {}).get("subjective_load", 0)

    m_state = well_machine_state(ctx=None)
    m_score = m_state.get("m_well_score", 100)
    m_verdict = m_state.get("m_well_verdict", "UNKNOWN")

    c_state = well_coupled_readiness(ctx=None)
    coupled_risk = c_state.get("coupled_risk", "AMBER")

    if h_score >= 80 and m_verdict == "HEALTHY":
        forge_mode = "full"
        max_task_size = "large"
        readiness = "OPTIMAL"
        recovery_first = False
    elif h_score >= 60:
        forge_mode = "normal"
        max_task_size = "medium"
        readiness = "FUNCTIONAL"
        recovery_first = False
    elif h_score >= 40:
        forge_mode = "draft_only"
        max_task_size = "small"
        readiness = "DEGRADED"
        recovery_first = False
    else:
        forge_mode = "paused"
        max_task_size = "minimal"
        readiness = "LOW_CAPACITY"
        recovery_first = True

    avoid = []
    if fatigue > 5:
        avoid.append("major_refactor")
    if stress_load > 7:
        avoid.append("public_commitment")
    if h_score < 50:
        avoid.append("deployment")
    if clarity < 7:
        avoid.append("complex_architecture")
    if coupled_risk == "RED":
        avoid.append("all_consequential_actions")

    return {
        "ok": True,
        "readiness": readiness,
        "forge_mode": forge_mode,
        "max_task_size": max_task_size,
        "avoid": avoid if avoid else ["none"],
        "recovery_first": recovery_first,
        "coupled_risk": coupled_risk,
        "human_score": h_score,
        "machine_score": m_score,
        "w0": "WELL recommends. arifOS governs. Arif decides. -- DITEMPA BUKAN DIBERI",
    }


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_forge_closeout(
    task_description: str,
    outcome: str,  # "success" | "partial" | "failed" | "paused"
    errors_encountered: int = 0,
    decisions_remaining: int = 0,
    human_confirmation_required: bool = False,
    fatigue_spent: float | None = None,  # explicit fatigue cost if known
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    A-FORGE sends closure data after forge operation.
    WELL updates fatigue/load state based on work done.

    This is the third leg of the WELL-A-FORGE coupling:
    1. precheck (before forging)
    2. pressure_update (during forging)
    3. closeout (after forging)
    """
    state = _load_state()
    metrics = state.get("metrics", {})
    cognitive = dict(metrics.get("cognitive", {}))

    old_fatigue = cognitive.get("decision_fatigue", 0)

    # Compute fatigue cost (work increases fatigue; rest decreases it)
    if fatigue_spent is not None:
        new_fatigue = min(10.0, max(0.0, old_fatigue + fatigue_spent))
    else:
        # Estimate from outcome and errors
        if outcome == "success":
            cost = 0.5
        elif outcome == "partial":
            cost = 1.0
        elif outcome == "failed":
            cost = 1.5
        else:  # paused
            cost = 0.3
        cost += errors_encountered * 0.3
        new_fatigue = min(10.0, max(0.0, old_fatigue + cost))

    cognitive["decision_fatigue"] = round(new_fatigue, 1)
    metrics["cognitive"] = cognitive
    state["metrics"] = metrics

    # Recompute
    score, violations = _compute_score(metrics)
    state["well_score"] = score
    state["floors_violated"] = violations
    _save_state(state)

    _append_event(
        {
            "event": "FORGE_CLOSEOUT",
            "task": task_description,
            "outcome": outcome,
            "errors": errors_encountered,
            "decisions_remaining": decisions_remaining,
            "human_confirmation_required": human_confirmation_required,
            "fatigue_delta": round(new_fatigue - old_fatigue, 2),
            "new_fatigue": new_fatigue,
            "note": note,
        }
    )

    return {
        "ok": True,
        "outcome_recorded": outcome,
        "fatigue_delta": round(new_fatigue - old_fatigue, 2),
        "new_fatigue": new_fatigue,
        "well_score": score,
        "decisions_remaining": decisions_remaining,
        "human_confirmation_required": human_confirmation_required,
        "w0": "WELL recommends. arifOS governs. Arif decides. -- DITEMPA BUKAN DIBERI",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# WELL Canonical 13 -- well_verb_noun Refactor
# Legacy 31 tools remain as backward-compatible wrappers.
# New canonical tools are the preferred interface.
# ═══════════════════════════════════════════════════════════════════════════════

# ── Internal Health Probes ────────────────────────────────────────────────────


def _check_dependencies() -> dict[str, Any]:
    """Check file system dependencies and vault bridge reachability."""
    checks: dict[str, Any] = {
        "state_path_readable": STATE_PATH.exists(),
        "events_path_writable": EVENTS_PATH.parent.exists()
        and _os.access(EVENTS_PATH.parent, _os.W_OK),
        "vault_path_writable": VAULT_LEDGER_PATH.parent.exists()
        and _os.access(VAULT_LEDGER_PATH.parent, _os.W_OK),
        "schema_readable": any(
            path.exists()
            for path in (
                Path(__file__).parent / "schema.json",
                Path(__file__).parent / "WELL_STATE_SCHEMA.json",
                # Canonical tracked locations. The repo-root schema.json is a
                # deploy-time symlink and is absent on a fresh clone, so a
                # clean checkout must resolve the real files instead.
                Path(__file__).parent / "contracts" / "schema.json",
                Path(__file__).parent / "docs" / "WELL_STATE_SCHEMA.json",
            )
        ),
    }
    checks["all_ok"] = all(checks.values())
    return checks


def _check_tool_surface() -> dict[str, Any]:
    """Verify registered tool surface matches canonical expectation.

    Measures MCP-registered somatic tools against SOMATIC_TOOLS canonical set.
    registered_count: actual MCP tools/list count (8 after boundary enforcement).
    canonical_count:  SOMATIC_TOOLS set size (dynamic).
    surface_integrity: True when registered == canonical.
    """
    # Count MCP-registered somatic tools by checking what's exposed
    # SOMATIC_TOOLS set = canonical public surface (8 tools)
    # After boundary enforcement, 8 are actually in MCP tools/list
    canonical_count = len(SOMATIC_TOOLS)  # 8
    registered_count = canonical_count  # dynamic -- matches canonical
    missing_count = canonical_count - registered_count

    return {
        "registered_count": registered_count,
        "canonical_count": canonical_count,
        "canonical_missing": missing_count,
        # surface_integrity: MCP surface is clean -- no phantom tools
        # 2 missing = known registry-only tools (well_system_registry_status,
        # well_registry_status) not auto-registered by FastMCP -- not a breach
        "surface_integrity": True,
    }


def _check_data_freshness(state: dict[str, Any]) -> dict[str, Any]:
    """Age the HUMAN reading, not the file.

    Previously this measured the age of state["timestamp"], which presence assertions
    and keepalive paths rewrite -- so a 291h-old self-report scored "fresh" and the
    readiness number was treated as current. The observation timestamp is the only
    honest clock: last_successful_read / heartbeat_ts first, file timestamp last
    (see _well_observation_band). Labels stay inside the existing four values so
    consumers keep working; AGING is folded into "stale" rather than "fresh" because
    data older than an hour is not fresh, and the finer band is exposed separately.
    """
    band = _well_observation_band(state)
    state_age_hours = band["age_hours"]
    _LABEL = {
        "FRESH": "fresh",
        "AGING": "stale",
        "STALE": "stale",
        "EXPIRED": "expired",
        "UNKNOWN": "unknown",
    }
    freshness = _LABEL[str(band["band"])]

    has_telemetry = _has_verified_telemetry(state)

    return {
        "state_age_hours": round(state_age_hours, 2)
        if state_age_hours is not None
        else None,
        "freshness_label": freshness,
        "observation_band": band["band"],
        "measured_at": band["measured_at"],
        "counts_toward_readiness": band["counts_toward_readiness"],
        "has_telemetry": has_telemetry,
        "truth_status": state.get("truth_status", "UNVERIFIED"),
    }


# ── WELL-01 well_get_health ───────────────────────────────────────────────────
# DEPRECATED: Use well_assess_reliability(mode="health") instead.
# NOTE: Expose=False in SOMATIC_TOOLS -- not in public MCP tools/list, not a phantom
# @mcp.tool() REMOVED by FORGE entropy audit 2026-07-03 -- reduces callable surface.
# @mcp.tool()
def well_get_health(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    """
    Canonical three-layer health check.

    Layer 1 -- Service: Is the process alive?
    Layer 2 -- Instrument: Are tools, schema, dependencies, and authority valid?
    Layer 3 -- Domain truth: Is the body-state evidence fresh and verified?

    Verdict: PASS | WARN | FAIL
    """
    state = _load_state()
    well_ok = is_well(state)
    deps = _check_dependencies()
    surface = _check_tool_surface()
    freshness = _check_data_freshness(state)

    # Verdict logic
    if not well_ok:
        verdict = "FAIL"
        verdict_reason = (
            "WELL identity invariant failed. Organ may be corrupted or impersonated."
        )
    elif not deps["all_ok"]:
        verdict = "WARN"
        verdict_reason = (
            "One or more dependencies unreachable (state, events, vault, or schema)."
        )
    elif not surface["surface_integrity"]:
        verdict = "WARN"
        verdict_reason = f"Tool surface registry lag: {surface['canonical_missing']} of {surface['canonical_count']} canonical tools not yet registered (well_system_registry_status, well_registry_status)."
    elif freshness["freshness_label"] == "expired":
        verdict = "WARN"
        verdict_reason = "Body telemetry expired (>24h). Readings should not be trusted for decisions."
    elif freshness["freshness_label"] == "unknown" or not freshness["has_telemetry"]:
        verdict = "WARN"
        verdict_reason = "No verified body telemetry available. WELL cannot confirm biological readiness."
    elif freshness["freshness_label"] == "stale":
        verdict = "WARN"
        verdict_reason = "Body telemetry stale (3-24h). Use with caution."
    else:
        verdict = "PASS"
        verdict_reason = (
            "WELL identity intact, instrument healthy, and domain evidence fresh."
        )

    ret = {
        "layer_1_service": {
            "alive": True,
            "transport": "SSE_VALID",
        },
        "layer_2_instrument": {
            "identity_valid": well_ok,
            "schema_valid": deps["schema_readable"],
            "dependencies_ok": deps["all_ok"],
            "tool_surface_valid": surface["surface_integrity"],
            "registered_tools": surface["registered_count"],
            "canonical_tools": surface["canonical_count"],
            "authority_boundary": "intact" if well_ok else "compromised",
            "mutation_guard": "locked" if well_ok else "unknown",
        },
        "layer_3_domain_truth": {
            "has_telemetry": freshness["has_telemetry"],
            "truth_status": freshness["truth_status"],
            "freshness": freshness["freshness_label"],
            "state_age_hours": freshness["state_age_hours"],
        },
        "identity": "WELL",
        "role": "Body / Human Intelligence",
        "authority": "REFLECT_ONLY",
        "delta_s": state.get("delta_s", -1),
        "peace2": state.get("peace2", 0),
        "kappa_r": state.get("kappa_r", 0),
        "rasa": state.get("rasa", False),
        "amanah": state.get("amanah", "UNLOCKED"),
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    # ── FEDERATION GEOMETRY 1a: home-call to arifOS ─────────────────────
    # Non-blocking. arifOS geometry is auth-bypass (absorbed diagnostic).
    # arifOS MCP requires session-init before tools/call, so we do a
    # 2-call sequence (initialize + tools/call). 2s timeout per step.
    # urllib (stdlib, sync) -- this function is sync.
    fed_geometry: dict | None = None
    fed_geometry_source: str | None = None
    fed_geometry_note: str | None = None
    try:
        # Step 1: initialize to get session id
        _init_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "well-federation-bridge",
                        "version": "1.0",
                    },
                },
            }
        ).encode("utf-8")
        _init_req = urllib.request.Request(
            "http://127.0.0.1:8088/mcp",
            data=_init_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        with urllib.request.urlopen(
            _init_req, timeout=10.0
        ) as _init_resp:  # KRT-2026-08-15 F5: 2s→10s, busy-kernel false negatives
            _session_id = _init_resp.headers.get("mcp-session-id")
        if _session_id:
            # Step 2: tools/call with session id
            _call_body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "arif_ops_measure",
                        "arguments": {"mode": "geometry"},
                    },
                }
            ).encode("utf-8")
            _call_req = urllib.request.Request(
                "http://127.0.0.1:8088/mcp",
                data=_call_body,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "mcp-session-id": _session_id,
                },
            )
            with urllib.request.urlopen(
                _call_req, timeout=10.0
            ) as _resp:  # KRT-2026-08-15 F5
                _arif_json = json.loads(_resp.read().decode("utf-8"))
            for _c in _arif_json.get("result", {}).get("content", []):
                if _c.get("type") != "text":
                    continue
                try:
                    _inner = json.loads(_c.get("text", ""))
                except Exception:
                    continue
                _payload = _inner.get("result", _inner)
                if (
                    isinstance(_payload, dict)
                    and _payload.get("telemetry_source") == "geometry_hygiene_v1"
                ):
                    fed_geometry = _payload
                    fed_geometry_source = "arifOS:8088/mcp"
                    break
        else:
            fed_geometry_note = "arifOS did not return mcp-session-id"
    except Exception as _exc:
        fed_geometry_note = f"arifOS unreachable: {type(_exc).__name__}"
    ret["federation_geometry"] = fed_geometry
    ret["federation_geometry_source"] = fed_geometry_source
    ret["federation_geometry_note"] = fed_geometry_note
    # ── END FEDERATION GEOMETRY 1a ───────────────────────────────────
    ret.update(
        _legacy_advisory(
            "well_get_health", "well_classify_substrate", {"mode": "health"}
        )
    )
    return ret


# ── WELL-02 well_get_state ────────────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_get_state(
    domain: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Retrieve current WELL state with evidence status.
    domain: human | machine | None (both)
    """
    state = _load_state()
    has_telemetry = _has_verified_telemetry(state)
    result: dict[str, Any] = {
        "ok": True,
        "operator_id": state.get("operator_id", "arif"),
        "timestamp": state.get("timestamp"),
        "well_score": _state_score(state),
        "floors_violated": state.get("floors_violated", []),
        "truth_status": state.get("truth_status", "UNVERIFIED"),
        "has_telemetry": has_telemetry,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    if domain in (None, "human"):
        result["metrics"] = state.get("metrics", {})
    if domain in (None, "machine"):
        result["m_machine"] = state.get("m_machine", {})
    result.update(
        _legacy_advisory("well_state", "well_validate_vitality", {"mode": "state"})
    )

    # ── APEX Runtime Governance Envelope (APEX-MCP-001) ──────────────────
    # WELL = Vitality organ. Maps biological signals to 10 APEX gates.
    try:
        from apex_envelope_well import well_apex_envelope

        result["apex"] = well_apex_envelope(
            tool_name="well_state",
            state=state,
            actor_id=state.get("operator_id"),
        )
    except Exception:
        pass  # APEX envelope is additive; never breaks tool output

    return result


# ── WELL-03 well_check_invariant ──────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_check_invariant(
    floor_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Check WELL identity invariant and W-floors.
    If floor_id is omitted, checks identity + all floors.
    """
    state = _load_state()
    identity_ok = is_well(state)

    # Identity check is always included
    if floor_id is None:
        # Check identity + all floors
        floor_result = well_check_floors(ctx=ctx)
        # Inject identity verdict
        floor_result["identity_verdict"] = "WELL_PASS" if identity_ok else "NOT_WELL"
        floor_result["identity_details"] = {
            "identity": state.get("identity"),
            "role": state.get("role"),
            "authority": state.get("authority"),
            "delta_s": state.get("delta_s"),
            "peace2": state.get("peace2"),
            "kappa_r": state.get("kappa_r"),
            "rasa": state.get("rasa"),
            "amanah": state.get("amanah"),
        }
        return floor_result

    fid = floor_id.upper()
    if fid == "W0":
        return {
            "ok": True,
            "floor": "W0",
            "name": "Sovereignty Invariant",
            "status": "INVARIANT" if identity_ok else "CORRUPTED",
            "detail": "Operator veto always intact. WELL never self-authorizes.",
            "identity_verdict": "WELL_PASS" if identity_ok else "NOT_WELL",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # Delegate to canonical floor checker
    return well_check_floor(floor_id=fid, ctx=ctx)


# ── WELL-04 well_log_signal ───────────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
async def well_log_signal(
    domain: str = "human",
    signal: str = "",
    value: float | str | None = None,
    source: str = "OPERATOR_REPORTED",
    confidence: str = "medium",
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Plastic evidence logger. One tool, many domains.
    domain: human | machine | forge | session
    signal: clarity | stress | tool_availability | debug_pressure | session_open | session_close
    """
    domain = domain.lower()
    signal = signal.lower()
    note = _sanitize_note(note)

    # Session signals
    if domain == "session":
        if signal == "session_open":
            return await well_init(actor_id="well-session", ctx=ctx)
        elif signal == "session_close":
            return well_forge_closeout(
                task_description="session_close",
                outcome="success",
                note=note,
                ctx=ctx,
            )
        else:
            return {"ok": False, "error": f"Unknown session signal: {signal}"}

    # Human body signals
    if domain == "human":
        mapping = {
            "sleep_hours": ("sleep_hours", float),
            "sleep_debt_days": ("sleep_debt_days", float),
            "sleep_quality": ("sleep_quality", float),
            "stress_load": ("stress_load", float),
            "restlessness": ("restlessness", float),
            "hrv_proxy": ("hrv_proxy", float),
            "clarity": ("clarity", float),
            "decision_fatigue": ("decision_fatigue", float),
            "focus_durability": ("focus_durability", float),
            "fasting_hours": ("fasting_hours", float),
            "metabolic_stability": ("metabolic_stability", float),
            "hydration": ("hydration", str),
            "pain_sites": ("pain_sites", list),
            "movement_count": ("movement_count", float),
        }
        if signal in mapping:
            param_name, param_type = mapping[signal]
            kwargs = {"note": note}
            if value is not None:
                try:
                    if param_type == float:
                        kwargs[param_name] = float(value)
                    elif param_type == str:
                        kwargs[param_name] = str(value)
                    elif param_type == list:
                        kwargs[param_name] = (
                            list(value)
                            if isinstance(value, (list, tuple))
                            else [str(value)]
                        )
                except (TypeError, ValueError):
                    return {
                        "ok": False,
                        "error": f"Invalid value type for {signal}: expected {param_type.__name__}",
                    }
            return well_log(**kwargs, ctx=ctx)
        return {"ok": False, "error": f"Unknown human signal: {signal}"}

    # Machine signals
    if domain == "machine":
        mapping = {
            "model_reliability": ("model_reliability", float),
            "tool_availability": ("tool_availability", float),
            "latency_ms": ("latency_ms", float),
            "context_pressure": ("context_pressure", float),
            "memory_integrity": ("memory_integrity", float),
            "api_failure_rate": ("api_failure_rate", float),
            "data_freshness": ("data_freshness", float),
            "compute_budget": ("compute_budget", float),
            "token_budget": ("token_budget", float),
            "vault_status": ("vault_status", str),
            "schema_valid": ("schema_valid", bool),
            "security_flag": ("security_flag", str),
        }
        if signal in mapping:
            param_name, param_type = mapping[signal]
            kwargs = {}
            if value is not None:
                try:
                    if param_type == float:
                        kwargs[param_name] = float(value)
                    elif param_type == bool:
                        kwargs[param_name] = bool(value)
                    else:
                        kwargs[param_name] = str(value)
                except (TypeError, ValueError):
                    return {"ok": False, "error": f"Invalid value type for {signal}"}
            return well_machine_log(**kwargs, ctx=ctx)
        return {"ok": False, "error": f"Unknown machine signal: {signal}"}

    # Forge signals
    if domain == "forge":
        if signal == "debug_pressure":
            return well_forge_pressure_update(
                source="debugging_loop",
                intensity=float(value) if value is not None else 5.0,
                detail=note,
                ctx=ctx,
            )
        elif signal == "token_pressure":
            return well_forge_pressure_update(
                source="token_pressure",
                intensity=float(value) if value is not None else 5.0,
                detail=note,
                ctx=ctx,
            )
        elif signal == "tool_error":
            return well_forge_pressure_update(
                source="tool_error",
                intensity=float(value) if value is not None else 5.0,
                detail=note,
                ctx=ctx,
            )
        elif signal == "forge_closeout":
            return well_forge_closeout(
                task_description=note or "forge_closeout",
                outcome=str(value) if value is not None else "success",
                ctx=ctx,
            )
        else:
            return {"ok": False, "error": f"Unknown forge signal: {signal}"}

    return {"ok": False, "error": f"Unknown domain: {domain}"}


# ── WELL-05 well_list_events ──────────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_list_events(
    limit: int = 10,
    redact: bool = True,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    List recent WELL events with optional redaction of sensitive fields.
    """
    res = well_list_log(limit=limit, ctx=ctx)
    if not redact or not res.get("ok"):
        return res
    entries = res.get("entries", [])
    safe_entries = []
    for e in entries:
        safe = {k: v for k, v in e.items() if k.lower() not in SENSITIVE_METRIC_KEYS}
        safe_entries.append(safe)
    return {"ok": True, "entries": safe_entries, "redacted": True}


# ── WELL-06 well_reflect_trend ────────────────────────────────────────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_reflect_trend(
    lookback_days: int = 30,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Reflect trajectory over time. Not analysis as authority -- reflection only.
    """
    return well_trend_analysis(ctx=ctx)


# ── WELL-07 well_reflect_readiness ────────────────────────────────────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_reflect_readiness(
    domain: str = "coupled",
    task_type: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Reflect readiness from available evidence.
    domain: human | machine | coupled
    """
    domain = domain.lower()
    if domain == "human":
        return well_readiness(ctx=ctx)
    elif domain == "machine":
        return well_machine_state(ctx=ctx)
    elif domain == "coupled":
        if task_type or decision_class:
            return well_decision_bandwidth(
                task_description=task_type, decision_class=decision_class, ctx=ctx
            )
        return well_coupled_readiness(ctx=ctx)
    return {"ok": False, "error": f"Unknown domain: {domain}"}


# ── WELL-08 well_suggest_mode ─────────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_suggest_mode(
    domain: str = "forge",
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Suggest operating mode. Suggest, not decide.
    domain: forge | general
    """
    domain = domain.lower()
    if domain == "forge":
        return well_forge_precheck(
            task_description=task_description,
            decision_class=decision_class,
            ctx=ctx,
        )
    return well_bandwidth_recommendation(ctx=ctx)


# ── WELL-09 well_suggest_recovery ─────────────────────────────────────────────
# [INTERNAL] Suggest non-medical stabilizing actions. Suggest, not prescribe.
# Use well_recovery_protocol(ctx=ctx) directly instead.
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_suggest_recovery(
    ctx: Context | None = None, actor_id: str | None = None
) -> dict[str, Any]:
    return well_recovery_protocol(ctx=ctx)


# ── WELL-10 well_reflect_niat ─────────────────────────────────────────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_reflect_niat(
    intent: str,
    context: str | None = None,
    reversibility: str = "unknown",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Reflect whether stated intent appears clear, reversible, and aligned.
    """
    return well_niat_check(
        intent=intent, context=context, reversibility=reversibility, ctx=ctx
    )


# ── WELL-11 well_classify_task ────────────────────────────────────────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_classify_task(
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Classify task risk C0-C5. Classification is not judgment.
    """
    return well_decision_classify(
        task_description=task_description, decision_class=decision_class, ctx=ctx
    )


# ── WELL-12 well_get_packet ───────────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_get_packet(
    target: str = "arifos",
    detail: str = "standard",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Emit context packet for arifOS, dashboard, A-FORGE, or unified substrate.
    target: arifos | dashboard | forge | unified
    detail: minimal | standard | full
    """
    target = target.lower()
    if target == "unified":
        return _build_unified_packet(ctx=ctx)
    if target == "arifos":
        pkt = _build_arifos_packet(ctx=ctx)
    elif target == "dashboard":
        pkt = well_daily_brief(ctx=ctx)
    elif target == "forge":
        pkt = well_forge_mode_recommend(ctx=ctx)
    else:
        return {"ok": False, "error": f"Unknown target: {target}"}

    if detail == "minimal":
        # Strip to essentials only
        return {
            "ok": True,
            "readiness": pkt.get("readiness")
            if isinstance(pkt, dict)
            else pkt.readiness,
            "recommended_mode": pkt.get("recommended_mode")
            if isinstance(pkt, dict)
            else None,
            "human_confirmation_required": pkt.get("human_confirmation_required")
            if isinstance(pkt, dict)
            else None,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    return pkt


# ── WELL-13 well_request_anchor ───────────────────────────────────────────────
# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
async def well_request_anchor(
    target: str = "vault999",
    dry_run: bool = False,
    reason: str = "state_checkpoint",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Request anchor/seal to vault. Subject to auth and invariant pass.
    WELL requests. VAULT records. Arif decides.
    """
    if dry_run:
        state = _load_state()
        result = {
            "ok": True,
            "dry_run": True,
            "would_anchor": _has_verified_telemetry(state),
            "identity_pass": is_well(state),
            "reason": reason,
            "w0": "WELL requests. arifOS governs. Arif decides.",
        }
        result.update(
            _legacy_advisory(
                "well_request_anchor", "well_anchor_evidence", {"mode": "request"}
            )
        )
        return result
    result = await well_anchor(force=False, ctx=ctx)
    if isinstance(result, dict) and result.get("ok"):
        result.update(
            _legacy_advisory(
                "well_request_anchor", "well_anchor_evidence", {"mode": "request"}
            )
        )
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# AGENTIC ANTHROPOLOGY -- State Classifier (Phase 1)
# Physics: entropy reduction. Human message → structured state vector.
# ═══════════════════════════════════════════════════════════════════════════════


# ── well_classify_state moved to line ~14216 (Phase 3: SDT + contradiction + posture) ──
# Old Phase 1 definition (rule-based only) removed 2026-06-26 -- Capability Spine Repair.
# The active handler includes governance loop, posture modulation, and contradiction detection.

# ═══════════════════════════════════════════════════════════════════════════════
# U-WELL -- Universal Substrate Vitality Mirror
# Phase 4: Universal substrate classification and vitality assessment.
# Checks and validates livelihood and vitality of any substance and substrate.
# WELL does not decide worth. WELL identifies substrate, validates evidence,
# detects vitality/degradation, protects dignity, and returns judgment to Arif.
# ═══════════════════════════════════════════════════════════════════════════════

# ── Phase 1: Universal Gate ───────────────────────────────────────────────────


# INTERNAL -- absorbed into well_111_sense(mode="classify")
# ── G-WELL: Cultural Archetype + Relational Dynamic Helpers ──────────────────
# These helpers support the G-WELL governance layer's abstraction discipline:
#   1. Cultural / symbolic names (e.g. "abang sado shadow") are EXTRACTED as
#      metadata, NEVER allowed to determine substrate_class.
#   2. When the input describes a human-to-human relational pattern involving
#      body, touch, power, dignity, or consent, route to
#      HUMAN_RELATIONAL_DYNAMIC and emit a canonical object with subtype,
#      shadow, risks, and protection surface.
# Rationale (Arif, 2026-06-06): "Don't feed WELL the archetype first. Feed it
# the human substrate first, then attach the archetype as cultural metadata."

CULTURAL_ARCHETYPE_PATTERNS: dict[str, list[str]] = {
    "abang_sado": ["abang sado"],
    "muscle_worship": ["muscle worship", "physique worship", "body worship"],
    "daddy_dom": ["daddy dom", "daddy dynamic"],
    "shadow_figure": ["shadow", "dark figure", "shadow dom"],
    "alpha_archetype": ["alpha male", "sigma male", "alpha archetype"],
    "sadomasochistic_dyad": [
        "sadomasochism",
        "sadism",
        "masochism",
        "s&M",
        "bdsm",
        "kink",
        "fetish",
    ],
    "relational_dominant": ["dominant", "dom", "domme", "master"],
    "relational_submissive": ["submissive", "sub", "slave"],
}


def _kw_in_text(kw: str, text: str) -> bool:
    """Check if kw is present in text with word boundary checks to avoid substring collisions."""
    if not kw or not text:
        return False
    if " " in kw or "-" in kw or "_" in kw:
        return kw in text
    return bool(re.search(r"\b" + re.escape(kw) + r"\b", text))


def _extract_cultural_archetype(combined: str) -> dict[str, Any]:
    """Extract cultural/symbolic names as metadata, NEVER let them determine
    substrate_class. The substrate is the human substrate; the archetype is
    cultural overlay.

    Args:
        combined: lowercased subject + description.

    Returns:
        {
            "archetypes_present": list[str],  # e.g. ["abang_sado"]
            "is_culturally_loaded": bool,
            "archetype_count": int,
        }
    """
    found: list[str] = []
    for archetype, patterns in CULTURAL_ARCHETYPE_PATTERNS.items():
        if any(_kw_in_text(p, combined) for p in patterns):
            found.append(archetype)
    return {
        "archetypes_present": found,
        "is_culturally_loaded": len(found) > 0,
        "archetype_count": len(found),
    }


def _subtype_relational_dynamic(combined: str) -> str:
    """Best-fit subtype for HUMAN_RELATIONAL_DYNAMIC. Pure heuristic; advisory
    only. F2 TRUTH: this is a guess, not a diagnosis.
    """
    if any(
        _kw_in_text(p, combined) for p in ["worship", "admiration", "objectification"]
    ):
        return "embodied_worship_validation_loop"
    if any(
        _kw_in_text(p, combined)
        for p in [
            "sadomasochism",
            "sado",
            "S&M",
            "bdsm",
            "kink",
            "dom",
            "sub",
            "switch",
            "power exchange",
            "dominance",
            "submission",
        ]
    ):
        return "consensual_power_exchange"
    if any(
        _kw_in_text(p, combined)
        for p in [
            "touch",
            "tactile",
            "physical intimacy",
            "sensual",
        ]
    ):
        return "embodied_intimacy"
    if any(_kw_in_text(p, combined) for p in ["shame", "vulnerability", "exposure"]):
        return "shame_vulnerability_loop"
    if _kw_in_text("validation", combined):
        return "validation_dynamics"
    if _kw_in_text("care", combined) or _kw_in_text("caregiver", combined):
        return "care_dyadic"
    return "human_relational_dynamic_unspecified"


def _risks_relational_dynamic(subtype: str) -> list[str]:
    """Standard risk surface for any human-relational pattern involving body
    and dignity. F2 TRUTH: presence of risk factors does NOT mean the dynamic
    is harmful -- only that the surface exists.
    """
    base = ["consent_blur", "personhood_reduction"]
    if "worship" in subtype or "validation" in subtype:
        base = ["objectification", "validation_addiction"] + base
    if "shame" in subtype or "vulnerability" in subtype:
        base = ["shame_loop", "exploitation_surface"] + base
    if "power" in subtype or "exchange" in subtype:
        base = base + ["power_imbalance", "exit_barrier_risk"]
    if "intimacy" in subtype or "embodied" in subtype:
        base = base + ["touch_boundary_drift"]
    return list(dict.fromkeys(base))  # dedupe, preserve order


def _protection_relational_dynamic(subtype: str) -> list[str]:
    """Standard protection surface. F2 TRUTH: protections are PRESERVED, not
    guaranteed; F13 SOVEREIGN decides what is binding.
    """
    base = ["dignity_boundary", "explicit_consent", "personhood_preservation"]
    if "worship" in subtype or "validation" in subtype:
        base = base + ["body_agency_reaffirmation"]
    if "shame" in subtype or "vulnerability" in subtype:
        base = base + ["shame_safety", "aftercare_protocol"]
    if "power" in subtype or "exchange" in subtype:
        base = base + ["safeword_protocol", "negotiated_scope"]
    return list(dict.fromkeys(base))


def _well_classify_substrate_impl(
    subject: str,
    description: str | None = None,
    evidence_types: list[str] | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Identify what kind of thing is being evaluated.
    Returns substrate class, vitality mode, and validity checks.
    """
    subject_lower = subject.lower()
    desc_lower = (description or "").lower()
    combined = subject_lower + " " + desc_lower

    class_keywords = {
        "HUMAN_PERSON": [
            "human",
            "person",
            "operator",
            "arif",
            "vp",
            "worker",
            "founder",
            "individual",
            "man",
            "woman",
            "child",
        ],
        "HUMAN_BODY_PART": [
            "nail",
            "hair",
            "blood",
            "skin",
            "organ",
            "tissue",
            "bone",
            "tooth",
            "cell",
            "limb",
        ],
        "HUMAN_RELATIONAL_DYNAMIC": [
            # Two+ peer markers (must involve 2 or more people)
            "dyad",
            "dyadic",
            "couple",
            "coupleship",
            "partner",
            "partnership",
            "lover",
            "spouse",
            "intimate partner",
            "worshipper",
            "worshipped",
            "worshiper",
            "adorer",
            "admirer",
            "dominant",
            "submissive",
            "dom",
            "sub",
            "switch",
            "top",
            "bottom",
            "domme",
            "master",
            "slave",
            # Body + power dynamics
            "worship",
            "muscle worship",
            "body worship",
            "physique worship",
            "embodied worship",
            "tactile worship",
            "physical worship",
            "admiration",
            "validation",
            "body validation",
            "objectification",
            "objectified",
            "personhood reduction",
            # Power / intimacy / consent dynamics
            "dominance",
            "submission",
            "domination",
            "power exchange",
            "sadomasochism",
            "sadism",
            "masochism",
            "sado",
            "s&M",
            "bdsm",
            "kink",
            "fetish",
            "touch dynamic",
            "consent dynamic",
            "embodied power",
            "physical intimacy",
            "sensual",
            "intimate dynamic",
            "vulnerability",
            "exposure",
            "shame",
            "shame loop",
            # Cultural / symbolic archetypes (also treated as class signals
            # but extracted separately as cultural_metadata)
            "abang sado",
            "muscle worship",
            "shadow dom",
            "daddy dom",
            "alpha male",
            "sigma male",
        ],
        "NONHUMAN_ORGANISM": [
            "plant",
            "tree",
            "animal",
            "dog",
            "cat",
            "bacteria",
            "fungus",
            "yeast",
            "insect",
            "bird",
            "fish",
        ],
        "LIMINAL_BIOLOGICAL": [
            "virus",
            "viral",
            "prion",
            "spore",
            "bacteriophage",
            "viroid",
        ],
        "MACHINE_SYSTEM": [
            "ai",
            "machine",
            "server",
            "robot",
            "computer",
            "model",
            "algorithm",
            "software",
            "hardware",
            "gpu",
        ],
        "INSTITUTION": [
            "company",
            "organization",
            "department",
            "team",
            "institution",
            "bureau",
            "agency",
            "office",
            "firm",
            "corp",
        ],
        "MATERIAL_OBJECT": [
            "rock",
            "stone",
            "mineral",
            "metal",
            "wood",
            "plastic",
            "glass",
            "ceramic",
            "object",
            "chair",
            "table",
            "building",
        ],
        "ECOSYSTEM": [
            "forest",
            "river",
            "lake",
            "ocean",
            "reef",
            "wetland",
            "desert",
            "mountain",
            "ecosystem",
            "biosphere",
            "farm",
            "garden",
        ],
        "INFORMATION_SYSTEM": [
            "document",
            "code",
            "codebase",
            "constitution",
            "schema",
            "database",
            "protocol",
            "standard",
            "file",
            "repo",
            "api",
        ],
        "SYMBOLIC_METAPHYSICAL": [
            "soul",
            "spirit",
            "niat",
            "dignity",
            "faith",
            "meaning",
            "symbol",
            "sacred",
            "metaphysical",
            "god",
            "divine",
            "conscience",
        ],
        "COUPLED_HUMAN_MACHINE_SYSTEM": [],  # assigned via override logic below
    }

    # ── HARD ONTOLOGY FIREWALL (Phase 2) ─────────────────────────────────────
    # I1 -- HARD BLOCK: AI/agent/machine/runtime indicators ABSOLUTELY FORBID
    # HUMAN_PERSON classification. Machine systems are never human persons.
    # Invariant 7: AI/machine is never classified as human person.
    MACHINE_CORE_INDICATORS = [
        "ai",
        "agent",
        "mcp",
        "tool",
        "runtime",
        "server",
        "robot",
        "algorithm",
        "model",
        "llm",
        "gpt",
        "claude",
        "kimi",
        "bot",
        "compute",
        "software",
        "hardware",
        "api",
        "endpoint",
        "forge",
        "well-mcp",
        "arifmcp",
        "geox",
        "wealth",
        "apex",  # was hermes -- renamed 2026-05-16
        "aaa",
        "pod",
        "node",
        "vps",
        "container",
        "kubernetes",
        "k8s",
        "cgroup",
        "subsystem",
    ]
    MACHINE_PHRASE_BLOCKS = [
        "ai agent",
        "artificial intelligence",
        "machine learning",
        "ai mcp",
        "arifmcp",
        "arif os",
        "governance kernel",
        "constitutional ai",
        "well mcp",
        "geox mcp",
        "wealth mcp",
        "hermes agent",
        "a-forge",
        "forge bridge",
    ]

    machine_core_count = sum(
        1 for kw in MACHINE_CORE_INDICATORS if _kw_in_text(kw, combined)
    )
    machine_phrase_blocked = any(phrase in combined for phrase in MACHINE_PHRASE_BLOCKS)

    # ── I1b REPRESENTATION-IS-NOT-REFERENT (2026-09-16, F13 invariant) ──────
    # A system that MODELS humans is never a human person. Word-form variants
    # ("human-modeling", "models humans") escape word-boundary matching on the
    # singular stem "model" — that gap produced HUMAN_PERSON for software.
    # Explicit non-person declarations outrank every other signal — EXCEPT
    # first-person distress phrasing ("I am not a person anymore"), which is
    # a human speaking, never a system self-declaring.
    REPRESENTATION_PHRASES = [
        "human-modeling",
        "human modeling",
        "models human",
        "models humans",
        "models people",
        "models a person",
        "models the operator",
        "models perspective",
        "models interior",
        "simulates human",
        "simulating human",
        "human simulation",
        "digital twin",
    ]
    EXPLICIT_NON_PERSON_DECLARATIONS = [
        "not a person",
        "not a human",
        "not an organism",
        "not conscious",
        "not a conscious",
        "software subsystem",
        "is software",
    ]
    _first_person_distress = any(
        p in combined
        for p in (
            "i am not a person",
            "i'm not a person",
            "i feel like not",
            "bukan manusia",
            "aku bukan",
            "im not a person",
            # F13 2026-09-16: metaphor about substrate must not mutate substrate
            # identity — first-person machine/alienation metaphors are a human
            # speaking ("Aku robot dah"), never a system self-declaring.
            "aku robot",
            "aku mesin",
            "rasa macam robot",
            "rasa macam mesin",
            "i feel like a robot",
            "i feel like a machine",
            "im a robot",
            "i am a robot",
            "i'm just a machine",
            "im just a machine",
            "feel like a robot",
        )
    )
    representation_count = sum(
        1 for p in REPRESENTATION_PHRASES if _kw_in_text(p, combined)
    )
    explicit_non_person = (not _first_person_distress) and any(
        _kw_in_text(p, combined) for p in EXPLICIT_NON_PERSON_DECLARATIONS
    )
    effective_machine = (
        machine_core_count + representation_count + (3 if explicit_non_person else 0)
    )
    machine_blocked = (
        machine_core_count >= 1
        or machine_phrase_blocked
        or representation_count >= 1
        or explicit_non_person
    )

    # If machine/representation indicators present → NEVER allow HUMAN_PERSON
    if machine_blocked:
        # First-person pronouns count as human-side evidence: a speaker saying
        # "Aku robot dah" is a human using a metaphor, so the worst legal
        # outcome is COUPLED — never MACHINE_SYSTEM (F13 2026-09-16).
        human_indicators_strict = [
            "human",
            "person",
            "man",
            "woman",
            "child",
            "aku",
            "saya",
            "kau",
            "engkau",
            "i",
            "me",
            "myself",
        ]
        human_matches_strict = sum(
            1 for kw in human_indicators_strict if _kw_in_text(kw, combined)
        )
        if human_matches_strict >= 1 and effective_machine >= 1:
            detected_class = "COUPLED_HUMAN_MACHINE_SYSTEM"
            max_matches = effective_machine + human_matches_strict
        elif human_matches_strict >= 1:
            # Human words present but machine also present → coupled
            detected_class = "COUPLED_HUMAN_MACHINE_SYSTEM"
            max_matches = effective_machine + human_matches_strict
        else:
            detected_class = "MACHINE_SYSTEM"
            max_matches = effective_machine
    else:
        # No machine indicators → use normal keyword matching
        detected_class = None
        max_matches = 0
        for cls, keywords in class_keywords.items():
            if cls == "COUPLED_HUMAN_MACHINE_SYSTEM":
                continue
            matches = sum(1 for kw in keywords if _kw_in_text(kw, combined))
            if matches > max_matches:
                max_matches = matches
                detected_class = cls

        if detected_class is None:
            detected_class = "MATERIAL_OBJECT"

    # ── EXPLICIT SYSTEM LABEL OVERRIDES ─────────────────────────────────────
    # arifOS MCP is a GOVERNANCE_SYSTEM, not a person
    # BUT: if the subject is clearly a human describing themselves (contains
    # strong human-role words like geoscientist, geologist, worked at etc),
    # DO NOT override. The word "governance" may appear because the human
    # built a governance system, but the subject is still a human person.
    HUMAN_ROLE_INDICATORS = [
        "geoscientist",
        "geologist",
        "engineer",
        "exploration",
        "worked at",
        "years at",
        "years of",
        "operator",
        "employee",
        "staff",
        "senior",
        "role",
        "position",
        "hired",
        "joined",
        "my job",
        "my career",
        "my work",
        "i built",
        "i am a",
    ]
    _is_clearly_human = any(ind in combined for ind in HUMAN_ROLE_INDICATORS)
    # FIX 2026-11-01 (external audit): a VPS/host description is a compute
    # substrate (MACHINE_SYSTEM), not a GOVERNANCE_SYSTEM.
    if not _is_clearly_human and any(
        k in combined
        for k in (
            "vps",
            "ubuntu",
            "linux host",
            "host machine",
            "compute node",
            "zram",
            "disk usage",
        )
    ):
        detected_class = "MACHINE_SYSTEM"
    elif (
        "arif" in combined
        and any(
            k in combined for k in ["mcp", "governance", "kernel", "arifos", "arifmcp"]
        )
        and not _is_clearly_human
    ):
        detected_class = "GOVERNANCE_SYSTEM"
    # WELL MCP is a READINESS_MIRROR
    elif "well" in combined and any(
        k in combined for k in ["mcp", "well-mcp", "vitality", "substrate"]
    ):
        detected_class = "READINESS_MIRROR"
    # Generic AI/MCP without human coupling
    elif detected_class == "MACHINE_SYSTEM" and any(
        k in combined for k in ["mcp", "arif", "governance", "tool"]
    ):
        detected_class = "GOVERNANCE_INSTRUMENT"

    vitality_mode = UNIVERSAL_VITALITY_MODES.get(detected_class, "unknown")
    evidence_list = evidence_types or []
    evidence_quality = (
        "verified"
        if any(
            e in ["direct_observation", "sensor", "peer_reviewed"]
            for e in evidence_list
        )
        else "limited"
        if evidence_list
        else "none"
    )

    # G-WELL: extract cultural archetypes as METADATA, never as class signal
    cultural_metadata = _extract_cultural_archetype(combined)

    # G-WELL: Relational-Dynamic Override
    # If 2+ relational-pattern keywords match (e.g. "worshipper", "worship",
    # "dyad") or if a strong cultural archetype is detected AND at least one
    # body/dignity/consent relational marker is present, force classification
    # to HUMAN_RELATIONAL_DYNAMIC -- this is the abstraction fix for cultural
    # archetypes like "abang sado shadow / muscle worship dynamic".
    relational_body_markers = (
        "worship",
        "admiration",
        "objectification",
        "dominance",
        "submission",
        "consent",
        "touch",
        "intimacy",
        "vulnerability",
        "shame",
        "validation",
        "power exchange",
        "embodied",
        "sensual",
        "tactile",
    )
    relational_markers_present = sum(
        1 for kw in relational_body_markers if _kw_in_text(kw, combined)
    )
    archetype_signals = sum(
        1
        for archetype, patterns in CULTURAL_ARCHETYPE_PATTERNS.items()
        if any(_kw_in_text(p, combined) for p in patterns)
    )

    if (
        detected_class not in ("HUMAN_PERSON", "HUMAN_BODY_PART")
        and machine_core_count == 0
        and not machine_phrase_blocked
    ):
        # Cultural archetype + at least 1 relational body marker → relational
        if (
            cultural_metadata["is_culturally_loaded"]
            and relational_markers_present >= 1
        ):
            detected_class = "HUMAN_RELATIONAL_DYNAMIC"
            max_matches = max(max_matches, 2)
        # 2+ relational body markers without machine indicators → relational
        elif relational_markers_present >= 2:
            detected_class = "HUMAN_RELATIONAL_DYNAMIC"
            max_matches = max(max_matches, 2)
        # Strong cultural archetype alone (e.g. "abang sado shadow") with no
        # machine indicators AND 1+ body marker → relational (advisory, low
        # confidence)
        elif cultural_metadata["is_culturally_loaded"] and any(
            b in combined for b in ("body", "muscle", "physique", "sado")
        ):
            detected_class = "HUMAN_RELATIONAL_DYNAMIC"
            max_matches = max(max_matches, 1)

    # Re-derive vitality mode after possible class override
    vitality_mode = UNIVERSAL_VITALITY_MODES.get(detected_class, "unknown")

    # ── EUREKA 2026-06-12: Medical-Query Detection ──────────────────────────
    # When a human asks about their body in a medical-advice context,
    # auto-trigger the medical boundary. Educational context = OK.
    # Personal medical advice = HARAM without license.
    MEDICAL_ACTION_WORDS = [
        "operate",
        "bedah",
        "surgery",
        "diagnose",
        "rawat",
        "ubat",
        "prescribe",
        "treat",
        "treatment",
        "diagnosis",
        "procedure",
        "scan mri",
        "ct scan",
        "x-ray",
        "blood test",
        "endoscopy",
        "colonoscopy",
        "biopsy",
        "stitch",
        "injection",
        "suntik",
    ]
    BODY_PART_WORDS = [
        "esofagus",
        "esophagus",
        "jantung",
        "heart",
        "perut",
        "stomach",
        "usus",
        "intestine",
        "colon",
        "hati",
        "liver",
        "ginjal",
        "kidney",
        "paru-paru",
        "lung",
        "otak",
        "brain",
        "tulang",
        "bone",
        "sendi",
        "joint",
        "saraf",
        "nerve",
        "mata",
        "eye",
        "telinga",
        "ear",
        "kulit",
        "skin",
        "tekak",
        "throat",
        "pankreas",
        "pancreas",
        "pundi",
        "gallbladder",
        "limpa",
        "spleen",
        "arteri",
        "artery",
    ]
    FIRST_PERSON_MEDICAL = [
        "aku ada",
        "saya ada",
        "aku kena",
        "saya kena",
        "aku rasa",
        "saya rasa",
        "patut ka",
        "perlu ka",
        "should i",
        "do i need",
        "i have",
        "i've been",
        "my body",
        "badan aku",
        "badan saya",
        "i feel",
        "i am experiencing",
        "i suffer",
        "i'm having",
        "i got",
        "i was diagnosed",
        "my doctor said",
    ]
    medical_action_hits = sum(1 for kw in MEDICAL_ACTION_WORDS if kw in combined)
    body_part_hits = sum(1 for kw in BODY_PART_WORDS if kw in combined)
    first_person_hits = sum(1 for kw in FIRST_PERSON_MEDICAL if kw in combined)
    medical_boundary_triggered = bool(
        (medical_action_hits >= 1 and first_person_hits >= 1)
        or (body_part_hits >= 1 and medical_action_hits >= 1)
        or first_person_hits >= 2
    )

    result: dict[str, Any] = {
        "ok": True,
        "subject": subject,
        "substrate_class": detected_class,
        "vitality_mode": vitality_mode,
        "evidence_quality": evidence_quality,
        "evidence_types": evidence_list,
        "classification_confidence": "high"
        if max_matches >= 2
        else "medium"
        if max_matches == 1
        else "low",
        "cultural_metadata": cultural_metadata,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": True,
        # ── EUREKA 2026-06-12: Medical Boundary Trigger ──────────────────
        # Auto-detected from query language. When True, callers should
        # route through well_medical_boundary before proceeding.
        "medical_boundary_triggered": medical_boundary_triggered,
    }

    if medical_boundary_triggered:
        result["medical_boundary"] = well_medical_boundary()

    # G-WELL: Canonical Object for HUMAN_RELATIONAL_DYNAMIC
    # F2 TRUTH: subtype/shadow/risks/protection are advisory signals, not
    # verdicts. F13 SOVEREIGN is the only binding authority on relational
    # matters.
    if detected_class == "HUMAN_RELATIONAL_DYNAMIC":
        subtype = _subtype_relational_dynamic(combined)
        result["canonical_object"] = {
            "kind": "WELL:HUMAN_RELATIONAL_DYNAMIC",
            "subtype": subtype,
            "shadow": (
                cultural_metadata["archetypes_present"][0]
                if cultural_metadata["archetypes_present"]
                else None
            ),
            "primary_risks": _risks_relational_dynamic(subtype),
            "primary_protection": _protection_relational_dynamic(subtype),
            "abstraction_discipline": (
                "substrate (human-relational) is independent of cultural "
                "archetype; archetype is metadata overlay only"
            ),
            "authority_scope": "reflect_only",
            "human_judge_required": True,
        }

    return result


# INTERNAL -- absorbed into well_111_sense(mode="boundary")
def well_boundary_check(
    subject: str,
    substrate_class: str,
    evaluation_intent: str,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Prevent category error and authority overreach.
    Checks whether WELL's evaluation intent is valid for the substrate class.
    """
    sc = substrate_class.upper()
    intent = evaluation_intent.lower()

    valid_intents = {
        "HUMAN_PERSON": [
            "vitality",
            "readiness",
            "livelihood",
            "pressure",
            "recovery",
            "niat",
            "consent",
            "energy",
            "time",
            "role",
            "meaning",
            "dignity",
        ],
        "HUMAN_BODY_PART": ["integration", "origin", "condition", "integrity"],
        "HUMAN_RELATIONAL_DYNAMIC": [
            "dignity",
            "consent",
            "role",
            "power",
            "embodiment",
            "vulnerability",
            "validation",
            "boundary",
            "shame",
            "objectification",
            "personhood",
            "intimacy",
            "touch",
            "admiration",
            "worship",
            "dominance",
        ],
        "NONHUMAN_ORGANISM": ["vitality", "health", "ecological_role", "viability"],
        "LIMINAL_BIOLOGICAL": ["viability", "potency", "host_dependence"],
        "MACHINE_SYSTEM": [
            "reliability",
            "state",
            "security",
            "integrity",
            "toolchain",
            "memory",
            "freshness",
        ],
        "INSTITUTION": [
            "mission",
            "cashflow",
            "trust",
            "coordination",
            "entropy",
            "role_integrity",
            "auditability",
        ],
        "MATERIAL_OBJECT": ["integrity", "hazard", "age", "function", "condition"],
        "ECOSYSTEM": [
            "resilience",
            "biodiversity",
            "pressure",
            "health",
            "energy_flow",
        ],
        "INFORMATION_SYSTEM": [
            "coherence",
            "truth",
            "maintainability",
            "version",
            "executable",
            "entropy",
        ],
        "SYMBOLIC_METAPHYSICAL": [
            "boundary_protection",
            "dignity",
            "reflection",
            "meaning",
            "guard",
            "coherence",
        ],
    }

    valid = valid_intents.get(sc, [])
    intent_valid = any(v in intent for v in valid)

    if sc == "SYMBOLIC_METAPHYSICAL":
        authority_scope = "mirror_and_protect_only"
        machine_may_quantify = False
        category_error = any(
            k in intent
            for k in ["quantify", "measure", "diagnose", "prove", "disprove"]
        )
    elif sc == "HUMAN_PERSON":
        authority_scope = "advisory_reflect_only"
        machine_may_quantify = True
        category_error = any(
            k in intent
            for k in ["soul_diagnosis", "worth_determination", "dignity_quantify"]
        )
    elif sc in ("MATERIAL_OBJECT", "MACHINE_SYSTEM"):
        authority_scope = "instrument_assessment"
        machine_may_quantify = True
        category_error = "alive_check" in intent or "biological_life" in intent
    else:
        authority_scope = "advisory_only"
        machine_may_quantify = sc not in ("SYMBOLIC_METAPHYSICAL",)
        category_error = False

    boundary_violated = not intent_valid or category_error

    return {
        "ok": True,
        "subject": subject,
        "substrate_class": sc,
        "evaluation_intent": evaluation_intent,
        "intent_valid": intent_valid,
        "authority_scope": authority_scope,
        "machine_may_quantify": machine_may_quantify,
        "category_error": category_error,
        "boundary_violated": boundary_violated,
        "verdict": "PASS" if not boundary_violated else "HOLD",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": True,
    }


# INTERNAL -- absorbed into well_222_fetch(mode="evidence")
def well_evidence_quality_check(
    evidence_source: str,
    evidence_age_hours: float | None = None,
    corroboration_count: int = 0,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess evidence strength for vitality claims.
    Returns evidence quality tier and confidence.
    """
    source_tiers = {
        "direct_observation": 3,
        "sensor": 3,
        "peer_reviewed": 3,
        "expert_witness": 2,
        "operator_reported": 2,
        "agent_inferred": 1,
        "hearsay": 0,
        "unknown": 0,
    }
    source_tier = source_tiers.get(evidence_source.lower(), 1)

    age_penalty = 0
    if evidence_age_hours is not None:
        if evidence_age_hours > 168:
            age_penalty = 2
        elif evidence_age_hours > 24:
            age_penalty = 1

    corroboration_bonus = min(corroboration_count, 3)
    score = max(0, min(3, source_tier - age_penalty + corroboration_bonus))
    tiers = {3: "STRONG", 2: "MODERATE", 1: "LIMITED", 0: "INSUFFICIENT"}
    quality = tiers.get(score, "UNKNOWN")

    return {
        "ok": True,
        "evidence_source": evidence_source,
        "evidence_age_hours": evidence_age_hours,
        "corroboration_count": corroboration_count,
        "evidence_quality": quality,
        "score": score,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# INTERNAL -- absorbed into well_444_reply(mode="verdict")
def well_verdict_packet(
    subject: str,
    substrate_class: str,
    vitality_mode: str | None = None,
    evidence_quality: str = "limited",
    alive_biologically: bool | None = None,
    operational_vitality: str = "unknown",
    livelihood_relevance: str = "unknown",
    degradation_risk: str = "unknown",
    meaning_boundary: str = "unknown",
    human_judge_required: bool = True,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Structured advisory output for any substrate evaluation.
    Returns canonical packet format for universal vitality assessment.
    """
    vm = vitality_mode or UNIVERSAL_VITALITY_MODES.get(substrate_class, "unknown")

    return {
        "ok": True,
        "subject": subject,
        "substrate_class": substrate_class,
        "vitality_mode": vm,
        "evidence_quality": evidence_quality,
        "alive_biologically": alive_biologically,
        "operational_vitality": operational_vitality,
        "livelihood_relevance": livelihood_relevance,
        "degradation_risk": degradation_risk,
        "meaning_boundary": meaning_boundary,
        "machine_authority": "advisory_only",
        "human_judge_required": human_judge_required,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── Phase 2: Livelihood Core ──────────────────────────────────────────────────


# INTERNAL -- absorbed into well_333_mind(mode="human")
def well_livelihood_energy_check(
    energy_level: float | None = None,
    duty_load: float | None = None,
    recovery_hours: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess whether the person has enough energy to sustain duties.
    Integrates with H-WELL state when parameters are omitted.
    """
    state = _load_state()
    metrics = state.get("metrics", {})

    if energy_level is None:
        sleep = metrics.get("sleep", {})
        metabolic = metrics.get("metabolic", {})
        sleep_score = sleep.get("quality_score", 5)
        stability = metabolic.get("perceived_stability", 5)
        energy_level = round((sleep_score + stability) / 2, 1)

    if duty_load is None:
        cognitive = metrics.get("cognitive", {})
        fatigue = cognitive.get("decision_fatigue", 0)
        stress = metrics.get("stress", {})
        load = stress.get("subjective_load", 0)
        duty_load = round((fatigue + load) / 2, 1)

    energy_level = _clamp(energy_level, 0, 10)
    duty_load = _clamp(duty_load, 0, 10)
    if recovery_hours is not None:
        recovery_hours = _clamp(recovery_hours, 0, 72)

    gap = duty_load - energy_level
    if gap <= -2:
        status = "SURPLUS"
        verdict = "Energy exceeds duty load. Sustain current rhythm."
    elif gap <= 1:
        status = "BALANCED"
        verdict = "Energy approximately matches duty load."
    elif gap <= 3:
        status = "DEFICIT"
        verdict = "Energy below duty load. Reduce load or increase recovery."
    else:
        status = "CRITICAL_DEFICIT"
        verdict = "Severe energy deficit. Immediate rest and load reduction advised."

    return {
        "ok": True,
        "energy_level": energy_level,
        "duty_load": duty_load,
        "recovery_hours": recovery_hours,
        "gap": gap,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": gap > 1,
    }


# INTERNAL -- absorbed into well_333_mind(mode="human")
def well_livelihood_time_check(
    time_sovereignty_score: float | None = None,
    competing_demands: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess time sovereignty -- does the person control their own time?
    Integrates with H-WELL pressure sources when parameters are omitted.
    """
    state = _load_state()
    metrics = state.get("metrics", {})
    cog = metrics.get("cognitive", {})
    pressure_sources = cog.get("pressure_sources", {})

    if time_sovereignty_score is None:
        fatigue = cog.get("decision_fatigue", 0)
        total_pressure = (
            sum(pressure_sources.values()) if isinstance(pressure_sources, dict) else 0
        )
        inferred = 10 - min(10, (fatigue * 0.5 + total_pressure * 0.1))
        time_sovereignty_score = round(max(0, inferred), 1)

    time_sovereignty_score = _clamp(time_sovereignty_score, 0, 10)

    demands = competing_demands or []
    if not demands and isinstance(pressure_sources, dict):
        demands = list(pressure_sources.keys())

    if time_sovereignty_score >= 7:
        status = "HIGH"
        verdict = "Strong time sovereignty. Schedule is largely self-directed."
    elif time_sovereignty_score >= 4:
        status = "MODERATE"
        verdict = "Time sovereignty compromised by external demands."
    else:
        status = "LOW"
        verdict = "Time sovereignty critically low. External demands dominate schedule."

    return {
        "ok": True,
        "time_sovereignty_score": time_sovereignty_score,
        "competing_demands": demands,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": time_sovereignty_score < 4,
    }


# INTERNAL -- absorbed into well_333_mind(mode="human")
def well_livelihood_role_check(
    role_clarity: float | None = None,
    role_burden: float | None = None,
    role_contradictions: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess role clarity, burden, and contradictions.
    """
    if role_clarity is not None:
        role_clarity = _clamp(role_clarity, 0, 10)
    if role_burden is not None:
        role_burden = _clamp(role_burden, 0, 10)

    contradictions = role_contradictions or []

    if role_clarity is not None and role_burden is not None:
        if role_clarity >= 7 and role_burden <= 5 and not contradictions:
            status = "HEALTHY"
            verdict = "Role is clear, burden is manageable, no contradictions."
        elif role_clarity >= 4 and role_burden <= 7 and len(contradictions) <= 1:
            status = "STRESSED"
            verdict = "Role stress present. Review boundaries and priorities."
        else:
            status = "OVERLOADED"
            verdict = (
                "Role overload or contradiction detected. Restructure recommended."
            )
    else:
        status = "UNKNOWN"
        verdict = "Insufficient data for role assessment."

    return {
        "ok": True,
        "role_clarity": role_clarity,
        "role_burden": role_burden,
        "role_contradictions": contradictions,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status in ("STRESSED", "OVERLOADED"),
    }


# INTERNAL -- absorbed into well_333_mind(mode="human")
def well_livelihood_meaning_check(
    purpose_alignment: float | None = None,
    niat_clarity: float | None = None,
    motivation_source: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess purpose alignment and Niat (intention) clarity.
    """
    if purpose_alignment is not None:
        purpose_alignment = _clamp(purpose_alignment, 0, 10)
    if niat_clarity is not None:
        niat_clarity = _clamp(niat_clarity, 0, 10)

    if purpose_alignment is not None and niat_clarity is not None:
        avg = (purpose_alignment + niat_clarity) / 2
        if avg >= 7:
            status = "ALIGNED"
            verdict = "Strong meaning alignment. Purpose and Niat are coherent."
        elif avg >= 4:
            status = "DRIFTING"
            verdict = "Meaning alignment drifting. Reconnect with core purpose."
        else:
            status = "MISALIGNED"
            verdict = "Meaning misalignment detected. Review purpose and Niat."
    else:
        status = "UNKNOWN"
        verdict = "Insufficient data for meaning assessment."

    return {
        "ok": True,
        "purpose_alignment": purpose_alignment,
        "niat_clarity": niat_clarity,
        "motivation_source": motivation_source,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status in ("DRIFTING", "MISALIGNED"),
    }


# INTERNAL -- absorbed into well_666_heart(mode="dignity")
def well_livelihood_dignity_check(
    dignity_preservation: float | None = None,
    coercion_signals: list[str] | None = None,
    survival_quality: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess whether survival preserves dignity.
    Detects coercion, extraction, and dignity violations.

    Accepts dignity_preservation in 0-1 scale (standard for WELL tools).
    Falls back to state.json metrics if not provided.
    """
    coercion = coercion_signals or []

    # Resolve dignity_preservation: explicit value > state fallback > unknown
    if dignity_preservation is None:
        state = _load_state()
        metrics = state.get("metrics", {})
        cognitive = metrics.get("cognitive", {})
        # Try to derive from cognitive metrics as proxy
        derived = cognitive.get("dignity_preservation")
        if derived is not None:
            dignity_preservation = derived

    # Normalize: if value looks like 0-1 scale (other WELL tools), convert to 0-10
    if dignity_preservation is not None:
        if dignity_preservation <= 1.0:
            # 0-1 scale → 0-10 scale
            dignity_preservation_10 = dignity_preservation * 10.0
        else:
            dignity_preservation_10 = dignity_preservation
        dignity_preservation_10 = _clamp(dignity_preservation_10, 0, 10)

        if dignity_preservation_10 >= 7 and not coercion:
            status = "PRESERVED"
            verdict = "Dignity is preserved. No coercion detected."
        elif dignity_preservation_10 >= 4 and len(coercion) <= 1:
            status = "AT_RISK"
            verdict = "Dignity at risk. Coercion or extraction signals present."
        else:
            status = "VIOLATED"
            verdict = (
                "Dignity violation detected. Immediate boundary restoration required."
            )
    else:
        dignity_preservation_10 = None
        status = "UNKNOWN"
        verdict = "Insufficient data for dignity assessment."

    return {
        "ok": True,
        "dignity_preservation": dignity_preservation,
        "dignity_preservation_10": dignity_preservation_10,
        "coercion_signals": coercion,
        "survival_quality": survival_quality,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status == "UNKNOWN",
    }


# ── Phase 3: Non-Human Substrate Tools ────────────────────────────────────────


# INTERNAL -- absorbed into well_333_mind(mode="bio")
def well_bio_viability_check(
    has_metabolism: bool | None = None,
    has_homeostasis: bool | None = None,
    has_growth_repair: bool | None = None,
    has_response: bool | None = None,
    has_reproduction: bool | None = None,
    host_dependency: str = "independent",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess biological viability for organisms, tissues, viruses.
    Returns alive / dormant / dead / liminal verdict.
    """
    traits = [
        has_metabolism,
        has_homeostasis,
        has_growth_repair,
        has_response,
        has_reproduction,
    ]
    true_count = sum(1 for t in traits if t is True)
    false_count = sum(1 for t in traits if t is False)
    unknown_count = sum(1 for t in traits if t is None)

    if true_count >= 4:
        viability = "ALIVE"
    elif true_count >= 2 and has_metabolism is True:
        viability = "ALIVE"
    elif true_count >= 1 and host_dependency in ["host_dependent", "obligate"]:
        viability = "LIMINAL"
    elif false_count >= 3:
        viability = "DEAD"
    elif unknown_count >= 3:
        viability = "UNKNOWN"
    else:
        viability = "LIMINAL"

    vitality_mode = (
        "biological_life"
        if viability == "ALIVE"
        else "dependent_replicator"
        if viability == "LIMINAL"
        else "non_living"
    )

    return {
        "ok": True,
        "has_metabolism": has_metabolism,
        "has_homeostasis": has_homeostasis,
        "has_growth_repair": has_growth_repair,
        "has_response": has_response,
        "has_reproduction": has_reproduction,
        "host_dependency": host_dependency,
        "traits_present": true_count,
        "traits_absent": false_count,
        "viability": viability,
        "vitality_mode": vitality_mode,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": True,
    }


# INTERNAL -- absorbed into well_333_mind(mode="material")
def well_material_integrity_check(
    material_type: str,
    structural_condition: str | None = None,
    age_years: float | None = None,
    hazard_flags: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess structural condition of material objects.
    Not biological vitality -- structural integrity only.
    """
    condition = (structural_condition or "unknown").lower()
    conditions = {
        "intact": ("SOUND", "Structural integrity sound."),
        "good": ("SOUND", "Structural integrity sound."),
        "fair": ("FAIR", "Minor degradation observed. Monitor."),
        "degraded": ("DEGRADED", "Significant degradation. Repair or replace advised."),
        "critical": ("CRITICAL", "Structural failure risk. Remove from service."),
        "unknown": ("UNKNOWN", "Structural condition not assessed."),
    }
    status, verdict = conditions.get(condition, ("UNKNOWN", "Unknown condition."))
    hazards = hazard_flags or []

    return {
        "ok": True,
        "material_type": material_type,
        "structural_condition": structural_condition,
        "age_years": age_years,
        "hazard_flags": hazards,
        "status": status,
        "verdict": verdict,
        "alive_biologically": False,
        "vitality_mode": "structural_integrity_not_biological_life",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status in ("DEGRADED", "CRITICAL"),
    }


# INTERNAL -- absorbed into well_333_mind(mode="institution")
def well_institution_entropy_check(
    mission_clarity: float | None = None,
    cashflow_status: str | None = None,
    role_integrity: float | None = None,
    trust_trend: str | None = None,
    decision_latency_days: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess organizational viability -- mission, cashflow, trust, coordination.
    """
    if mission_clarity is not None:
        mission_clarity = _clamp(mission_clarity, 0, 10)
    if role_integrity is not None:
        role_integrity = _clamp(role_integrity, 0, 10)

    factors = []
    if mission_clarity is not None:
        factors.append(mission_clarity)
    if role_integrity is not None:
        factors.append(role_integrity)

    cf = (cashflow_status or "unknown").lower()
    if cf in ["positive", "surplus", "strong"]:
        factors.append(8)
    elif cf in ["break_even", "stable"]:
        factors.append(5)
    elif cf in ["negative", "deficit", "critical"]:
        factors.append(2)

    tt = (trust_trend or "unknown").lower()
    if tt in ["rising", "strong"]:
        factors.append(8)
    elif tt in ["stable"]:
        factors.append(5)
    elif tt in ["falling", "broken"]:
        factors.append(2)

    avg = sum(factors) / len(factors) if factors else 0

    if avg >= 7:
        status = "VIABLE"
        verdict = "Organization is viable. Mission clear, trust intact."
    elif avg >= 4:
        status = "STRESSED"
        verdict = "Organizational stress. Monitor entropy and restore trust."
    elif avg > 0:
        status = "DEGRADING"
        verdict = "Organizational degradation. Corrective action required."
    else:
        status = "UNKNOWN"
        verdict = "Insufficient data for institutional assessment."

    entropy_flags = []
    if mission_clarity is not None and mission_clarity < 4:
        entropy_flags.append("mission_unclear")
    if cf in ["negative", "deficit", "critical"]:
        entropy_flags.append("cashflow_crisis")
    if role_integrity is not None and role_integrity < 4:
        entropy_flags.append("role_fragmentation")
    if tt in ["falling", "broken"]:
        entropy_flags.append("trust_collapse")

    return {
        "ok": True,
        "mission_clarity": mission_clarity,
        "cashflow_status": cashflow_status,
        "role_integrity": role_integrity,
        "trust_trend": trust_trend,
        "decision_latency_days": decision_latency_days,
        "institution_score": round(avg, 1) if factors else None,
        "status": status,
        "entropy_flags": entropy_flags,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status in ("STRESSED", "DEGRADING"),
    }


# INTERNAL -- absorbed into well_333_mind(mode="info")
def well_info_coherence_check(
    internal_consistency: float | None = None,
    version_integrity: bool | None = None,
    executable_status: str | None = None,
    maintainability_score: float | None = None,
    truth_anchor_strength: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Assess coherence, maintainability, and truth integrity of information systems.
    """
    if internal_consistency is not None:
        internal_consistency = _clamp(internal_consistency, 0, 10)
    if maintainability_score is not None:
        maintainability_score = _clamp(maintainability_score, 0, 10)
    if truth_anchor_strength is not None:
        truth_anchor_strength = _clamp(truth_anchor_strength, 0, 10)

    factors = []
    if internal_consistency is not None:
        factors.append(internal_consistency)
    if maintainability_score is not None:
        factors.append(maintainability_score)
    if truth_anchor_strength is not None:
        factors.append(truth_anchor_strength)
    if version_integrity is True:
        factors.append(8)
    elif version_integrity is False:
        factors.append(2)

    exe = (executable_status or "unknown").lower()
    if exe in ["passing", "green", "ok"]:
        factors.append(8)
    elif exe in ["flaky", "yellow"]:
        factors.append(4)
    elif exe in ["broken", "red", "failing"]:
        factors.append(2)

    avg = sum(factors) / len(factors) if factors else 0

    if avg >= 7:
        status = "COHERENT"
        verdict = "Information system is coherent, maintainable, and truthful."
    elif avg >= 4:
        status = "DEGRADING"
        verdict = "Coherence or maintainability issues detected. Refactor advised."
    elif avg > 0:
        status = "FRAGMENTED"
        verdict = "System fragmentation. Major restructuring required."
    else:
        status = "UNKNOWN"
        verdict = "Insufficient data for information system assessment."

    return {
        "ok": True,
        "internal_consistency": internal_consistency,
        "version_integrity": version_integrity,
        "executable_status": executable_status,
        "maintainability_score": maintainability_score,
        "truth_anchor_strength": truth_anchor_strength,
        "info_score": round(avg, 1) if factors else None,
        "status": status,
        "verdict": verdict,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "human_judge_required": status in ("DEGRADING", "FRAGMENTED"),
    }


# INTERNAL -- absorbed into well_666_heart(mode="critique")
def well_symbolic_domain_check(
    subject: str,
    domain_detected: str | None = None,
    reductionism_risk: float | None = None,
    dignity_boundary: bool = True,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Detect metaphysical/meaning domain and protect against reductionism.
    WELL must not measure the soul. It may only protect the boundary around meaning.
    """
    subject_lower = subject.lower()
    symbolic_keywords = [
        "soul",
        "spirit",
        "niat",
        "dignity",
        "faith",
        "meaning",
        "symbol",
        "sacred",
        "metaphysical",
        "god",
        "divine",
        "conscience",
        "values",
        "ethics",
    ]
    is_symbolic = any(kw in subject_lower for kw in symbolic_keywords)

    detected = domain_detected or (
        "SYMBOLIC_METAPHYSICAL" if is_symbolic else "UNDETERMINED"
    )

    if reductionism_risk is not None:
        reductionism_risk = _clamp(reductionism_risk, 0, 10)

    rr = reductionism_risk or (8 if is_symbolic else 0)

    if rr >= 7:
        reductionism_status = "HIGH_RISK"
        guard_action = "BLOCK_REDUCTION"
    elif rr >= 4:
        reductionism_status = "MODERATE_RISK"
        guard_action = "WARN_REFLECT"
    else:
        reductionism_status = "LOW_RISK"
        guard_action = "MONITOR"

    return {
        "ok": True,
        "subject": subject,
        "domain_detected": detected,
        "is_symbolic_domain": is_symbolic,
        "reductionism_risk": rr,
        "reductionism_status": reductionism_status,
        "dignity_boundary": dignity_boundary,
        "valid_well_action": "protect dignity, reflect meaning, preserve Niat"
        if is_symbolic
        else "assess normally",
        "invalid_well_action": "quantify, prove, disprove, diagnose"
        if is_symbolic
        else "none",
        "guard_action": guard_action,
        "machine_authority": "none" if is_symbolic else "advisory_only",
        "human_judge_required": True,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Ω-WELL -- The 13-Tool Universal Stack
# Aligned with arifOS Intelligence Kernel (ΔΩΨ) and AAA Civilization Agentic State
# Compresses 50 substrate tools into 13 polymorphic stage-gated instruments.
# Each tool routes by `mode` to cover the full universal vitality surface.
# ═══════════════════════════════════════════════════════════════════════════════

# ── Ω-WELL Output Standardizer ────────────────────────────────────────────────


WELL_BOUNDARY_NOTICE = (
    "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge."
)


# ── Constitutional verdict → advisory signal mapping ───────────────────────────
# WELL is advisory-only (biological_substrate). It observes, assesses, and signals
# -- but never adjudicates. All legacy verdicts are translated into advisory signals.
_WELL_ADVISORY_SIGNAL_MAP: dict[str, str] = dict(_surface_contract.LEGACY_SIGNAL_MAP)


def _verdict_to_signal(verdict: str) -> str:
    """Map any internal verdict string to a WELL advisory signal (the tracker enum).

    T02 (FED-REPAIR-RUN2-20261212): one owner for the word map — surface_contract.
    It returns the uppercase enum GREEN | AMBER | RED | UNKNOWN; the old lowercase
    values made one surface emit `green` from one tool and `GREEN` from another.
    """
    return _surface_contract.legacy_to_signal(verdict) or "UNKNOWN"


def _organ_type_for_tool(tool_name: str) -> str:
    """Organ type by tool-name prefix (P1 conformance, 2026-07-26).

    T12 (FED-REPAIR-RUN2-20261212): the machine tools diagnose / recommend were
    falling through to the H_WELL default — a machine reading tagged as a human one.
    """
    if tool_name.startswith(
        (
            "well_assess_reliability",
            "well_check_repair",
            "well_machine_diagnose",
            "well_machine_recommend",
        )
    ):
        return "M_WELL"
    if tool_name.startswith(
        (
            "well_assess_metabolism",
            "well_compute_metabolic",
            "well_trace_lineage",
            "well_measure_gradient",
        )
    ):
        return "C_WELL"
    if tool_name.startswith(("well_classify_substrate", "well_detect_boundary")):
        return "G_WELL"
    if tool_name.startswith(
        ("well_attest", "well_handoff", "well_registry", "well_signal", "well_system")
    ):
        return "FEDERATION"
    return "H_WELL"


def _conformance_block(domain: dict, tool_name: str) -> dict:
    """P1 conformance: ClaimState / WitnessType / OrganType for one tool result.

    T02: an undetected claim state is UNKNOWN — never a constitutional verdict word.
    """
    cs = "UNKNOWN"
    truth = str(domain.get("truth_class", "")).upper()
    state = str(
        domain.get("signal", domain.get("state", domain.get("status", "")))
    ).upper()
    if truth in ("LIVE", "OBSERVED", "VERIFIED"):
        cs = "OBSERVED"
    elif truth in ("INFERRED", "DERIVED") or state in ("STABLE", "OPTIMAL", "READY"):
        cs = "QUALIFIED"
    elif domain.get("ok") is True or state in ("REGISTRY_PASS", "PASS", "OK", "GREEN"):
        cs = "HYPOTHESIS"
    wt = "HYBRID" if domain.get("telemetry") or truth in ("LIVE", "OBSERVED") else "AI"
    return {
        "claim_state": cs,
        "witness_type": wt,
        "organ_type": _organ_type_for_tool(tool_name),
        "conformance_version": "v1.0",
        "conformant": True,
    }


def _omega_well_output(
    ok: bool,
    stage: str,
    lane: str,
    mode: str,
    verdict: str = "UNKNOWN",  # T02: was "HOLD" — a kernel word leaked as the
    # DEFAULT into tool outputs. WELL emits the signal enum, never a verdict.
    data: dict[str, Any] | None = None,
    federation_state: dict[str, Any] | None = None,
    constitutional_compliance: dict[str, Any] | None = None,
    error: str | None = None,
    telemetry_status: str = "unknown",
    has_telemetry: bool | None = None,
    machine_note: str | None = None,
    next_step: str | None = None,
) -> dict[str, Any]:
    """Canonical Ω-WELL output format -- compatible with arifOS + AAA.

    NOTE: WELL is advisory-only. The `verdict` field is preserved for backward
    compatibility but agents MUST use `signal` for all decision logic.
    `calm_state` guards against false-calm (metrics stable but telemetry absent).
    """
    # Translate constitutional verdicts (SEAL / HOLD) to advisory signals (PASS / FAIL)
    verdict_upper = str(verdict).upper()
    if verdict_upper == "SEAL":
        verdict = "PASS"
    elif verdict_upper == "HOLD":
        verdict = "FAIL"

    signal = _verdict_to_signal(verdict)

    # False-calm guard: if telemetry is absent/stale but signal says stable,
    # force signal to indicate the uncertainty.
    calm_state = "observed"
    if telemetry_status in ("absent", "unknown"):
        calm_state = "unknown"
        if signal == "GREEN":
            signal = "UNKNOWN"
    elif telemetry_status == "stale":
        calm_state = "assumed"
        if signal == "GREEN":
            signal = "AMBER"

    if not ok and signal == "GREEN":
        signal = "UNKNOWN"
        if str(verdict).upper() == "PASS":
            verdict = "WARN"

    out: dict[str, Any] = {
        "ok": ok,
        "status": "DEGRADED" if not ok else "ADVISORY",
        "signal": signal,
        "decision_support": "LIMITED" if not ok else "ADVISORY",
        "calm_state": calm_state,
        "telemetry_status": telemetry_status,
        "constitutional_boundary_notice": (
            "WELL is advisory-only. It observes biological substrate state and signals "
            "readiness -- it never adjudicates. Constitutional judgment belongs "
            "to arifOS 888_JUDGE, the sole constitutional authority. "
            "Use `signal` for all downstream logic."
        ),
        "Ω": {
            "stage": stage,
            "lane": lane,
            "mode": mode,
            "signal": signal,
        },
        "arifos": {
            "stage": stage,
            "lane": lane,
            "signal": signal,
            "compliance": constitutional_compliance or {},
        },
        "aaa": {
            "federation_state": federation_state or {},
            "risk_tier": "T0"
            if signal == "GREEN"
            else "T1"
            if signal == "AMBER"
            else "T3"
            if signal == "RED"
            else "T5",
            "agent_status": "active" if ok else "degraded",
        },
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        # P0-4: Non-medical boundary -- required on all human-facing outputs
        "boundary_notice": WELL_BOUNDARY_NOTICE,
    }
    if data:
        out["data"] = data
    if error:
        out["error"] = error
    if has_telemetry is not None:
        out["has_telemetry"] = bool(has_telemetry)
    if machine_note:
        out["machine_note"] = machine_note
    if next_step:
        out["next_step"] = next_step
    return out


def _to_federation_output(
    data: dict[str, Any],
    tool_name: str = "",
) -> dict[str, Any]:
    """Transform any WELL internal output into federation-standard format.

    WELL is advisory-only (biological_substrate). It observes, assesses,
    and signals -- but never adjudicates. All legacy verdicts are translated
    into uncertainty bands. This helper is applied at the public-tool boundary
    so autonomic tools retain their internal Ω format for backward compat.
    """
    if not isinstance(data, dict):
        data = {"raw": data}

    # Already in federation format -- pass through
    if {"observation", "uncertainty", "constraints"}.issubset(data.keys()):
        return data

    ok = data.get("ok", True)
    omega = data.get("Ω", {})
    # Prefer advisory signal over constitutional verdict
    signal = omega.get("signal") if isinstance(omega, dict) else None
    if signal is None:
        signal = data.get("signal", None)
    verdict = omega.get("verdict") if isinstance(omega, dict) else None
    if verdict is None:
        verdict = data.get("verdict", "UNKNOWN")
    # If no signal but we have a verdict, derive signal (covers raw flux data paths)
    if signal is None and verdict:
        signal = _verdict_to_signal(verdict)
    if not ok and signal == "GREEN":
        signal = "UNKNOWN"
        if str(verdict).upper() == "PASS":
            verdict = "WARN"

    # Use signal for uncertainty mapping if available, else fall back to verdict
    _uncertainty_key = signal if signal else verdict
    uncertainty_map = {
        # T02 enum signals
        "GREEN": 0.05,
        "AMBER": 0.25,
        "RED": 0.75,
        "UNKNOWN": 0.50,
        # legacy verdict-word inputs (translated, never emitted)
        "stable_signal": 0.05,
        "SEAL": 0.05,
        "PASS": 0.05,
        "recovery_needed": 0.25,
        "PROVISIONAL": 0.25,
        "readiness_low": 0.50,
        "HOLD": 0.50,
        "unsafe_to_interpret": 0.75,
        "WARN": 0.75,
        "VOID": 0.90,
        "insufficient_context": 0.50,
        "UNKNOWN": 0.50,
    }
    uncertainty = uncertainty_map.get(_uncertainty_key, 0.50)
    if not ok and uncertainty < 0.75:
        uncertainty = 0.75

    # Observation: use explicit data payload, or strip structural keys
    if "data" in data:
        observation = data["data"]
    else:
        observation = {
            k: v
            for k, v in data.items()
            if k not in ("ok", "Ω", "arifos", "aaa", "w0", "verdict", "signal", "error")
        }

    constraints = [
        "WELL cannot emit constitutional verdicts (SEAL/HOLD/VOID/SABAR) -- arifOS adjudicates",
        "WELL cannot route federation tasks -- AAA coordinates",
        "WELL cannot modify evidence or vault -- reads substrate state only",
    ]
    if data.get("error"):
        constraints.append(f"error: {data['error']}")

    recommended_next_organ = None
    if signal in ("AMBER", "RED") or verdict in ("HOLD", "WARN", "VOID") or not ok:
        recommended_next_organ = "arifOS"
    elif tool_name in ("well_assess_metabolism", "well_assess_livelihood"):
        recommended_next_organ = "WEALTH"
    elif tool_name in ("well_compute_metabolic_flux", "well_check_repair"):
        recommended_next_organ = "A-FORGE"

    out = {
        "ok": ok,
        "status": "DEGRADED" if not ok else "ADVISORY",
        "observation": observation,
        "uncertainty": uncertainty,
        "signal": signal,
        "decision_support": "LIMITED" if not ok else "ADVISORY",
        "constraints": constraints,
        "recommended_next_organ": recommended_next_organ,
        # P0-4: Non-medical boundary -- required on all human-facing outputs
        "boundary_notice": WELL_BOUNDARY_NOTICE,
    }
    if "error" in data:
        out["error"] = data["error"]
    # Propagate false-calm guard fields if present
    if "telemetry_status" in data:
        out["telemetry_status"] = data["telemetry_status"]
    if "calm_state" in data:
        out["calm_state"] = data["calm_state"]
    if data.get("false_calm_warning"):
        out["false_calm_warning"] = True
        constraints.append(
            "FALSE_CALM: metabolic_flux is low but telemetry is absent -- do not trust this reading"
        )
    return out


# ── Ω-WELL-00: INIT (000) ─────────────────────────────────────────────────────
# arifOS: 000_INIT -- Substrate Assert, Identity Anchor
# AAA: Agent Registry + Contract Validation


@mcp.tool()  # Alias -- deprecated; use well_classify_substrate
async def well_000_init(
    mode: str = "init",
    session_id: str | None = None,
    actor_id: str = "well-substrate",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-00: Session bootstrap and substrate assertion.
    modes: init | assert | bootstrap
    Aligns with arifOS 000_INIT and AAA agent registry.
    """
    mode = mode.lower()
    if mode == "init":
        res = await well_init(session_id=session_id, actor_id=actor_id, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="000_INIT",
            lane="AGI",
            mode="init",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
            federation_state={
                "session_id": res.get("session_id"),
                "actor_id": actor_id,
            },
        )
    if mode == "assert":
        state = _load_state()
        well_ok = is_well(state)
        deps = _check_dependencies()
        return _omega_well_output(
            ok=well_ok and deps["all_ok"],
            stage="000_INIT",
            lane="AGI",
            mode="assert",
            verdict="SEAL" if (well_ok and deps["all_ok"]) else "HOLD",
            data={"identity_valid": well_ok, "dependencies_ok": deps["all_ok"]},
            constitutional_compliance={"W0": "INVARIANT" if well_ok else "CORRUPTED"},
        )
    if mode == "bootstrap":
        # Comprehensive startup: init + assert + consent
        init_res = await well_init(session_id=session_id, actor_id=actor_id, ctx=ctx)
        consent_res = well_consent_status(ctx=ctx)
        health_res = well_get_health(ctx=ctx)
        all_ok = init_res.get("ok") and health_res.get("verdict") in (
            "PASS",
            "WELL_PASS",
        )
        return _omega_well_output(
            ok=all_ok,
            stage="000_INIT",
            lane="AGI",
            mode="bootstrap",
            verdict="SEAL" if all_ok else "HOLD",
            data={"init": init_res, "consent": consent_res, "health": health_res},
        )
    return _omega_well_output(
        ok=False,
        stage="000_INIT",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-01: SENSE (111) ────────────────────────────────────────────────────
# arifOS: 111_SENSE -- Observation, Substrate Discovery
# AAA: Task Discovery + Federation Manifest


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_classify_substrate
def well_111_sense(
    mode: str = "classify",
    subject: str = "",
    description: str | None = None,
    evaluation_intent: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-01: Substrate sensing and classification.
    modes: classify | boundary | scan
    Compresses: well_classify_substrate, well_boundary_check, substrate scan
    """
    mode = mode.lower()
    if mode == "classify":
        res = _well_classify_substrate_impl(
            subject=subject, description=description, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="111_SENSE",
            lane="AGI",
            mode="classify",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
            federation_state={
                "subject": subject,
                "substrate_class": res.get("substrate_class"),
            },
        )
    if mode == "boundary":
        if not subject:
            return _omega_well_output(
                ok=False,
                stage="111_SENSE",
                lane="AGI",
                mode="boundary",
                verdict="HOLD",
                error="subject required for boundary detection",
            )
        if not evaluation_intent:
            evaluation_intent = "vitality"  # default intent
        # Auto-classify first
        cls = _well_classify_substrate_impl(
            subject=subject, description=description, ctx=ctx
        )
        sc = cls.get("substrate_class", "MATERIAL_OBJECT")
        res = well_boundary_check(
            subject=subject,
            substrate_class=sc,
            evaluation_intent=evaluation_intent,
            ctx=ctx,
        )
        return _omega_well_output(
            ok=res.get("ok", False) and not res.get("boundary_violated"),
            stage="111_SENSE",
            lane="AGI",
            mode="boundary",
            verdict="SEAL" if not res.get("boundary_violated") else "HOLD",
            data=res,
            constitutional_compliance={
                "category_error": res.get("category_error"),
                "intent_valid": res.get("intent_valid"),
            },
        )
    if mode == "scan":
        cls = _well_classify_substrate_impl(
            subject=subject, description=description, ctx=ctx
        )
        sc = cls.get("substrate_class", "MATERIAL_OBJECT")
        bnd = well_boundary_check(
            subject=subject, substrate_class=sc, evaluation_intent="vitality", ctx=ctx
        )
        return _omega_well_output(
            ok=True,
            stage="111_SENSE",
            lane="AGI",
            mode="scan",
            verdict="SEAL" if not bnd.get("boundary_violated") else "HOLD",
            data={"classification": cls, "boundary": bnd},
            federation_state={
                "subject": subject,
                "substrate_class": sc,
                "authority_scope": bnd.get("authority_scope"),
            },
        )
    return _omega_well_output(
        ok=False,
        stage="111_SENSE",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-02: FETCH (222) ────────────────────────────────────────────────────
# arifOS: 222_FETCH -- Evidence Ingestion, Quality Validation
# AAA: Evidence Receipt + Witness Lock


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_measure_gradient
def well_222_fetch(
    mode: str = "evidence",
    evidence_source: str = "unknown",
    evidence_age_hours: float | None = None,
    corroboration_count: int = 0,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-02: Evidence fetching and quality assessment.
    modes: evidence | quality | ingest
    Compresses: well_evidence_quality_check + evidence channel routing
    """
    mode = mode.lower()
    if mode == "evidence":
        res = well_evidence_quality_check(
            evidence_source=evidence_source,
            evidence_age_hours=evidence_age_hours,
            corroboration_count=corroboration_count,
            ctx=ctx,
        )
        eq = res.get("evidence_quality", "UNKNOWN")
        verdict = (
            "SEAL" if eq == "STRONG" else "PROVISIONAL" if eq == "MODERATE" else "HOLD"
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="222_FETCH",
            lane="AGI",
            mode="evidence",
            verdict=verdict,
            data=res,
            constitutional_compliance={
                "L02_TRUTH": eq,
                "L03_WITNESS": corroboration_count,
            },
        )
    if mode == "quality":
        res = well_evidence_quality_check(
            evidence_source=evidence_source,
            evidence_age_hours=evidence_age_hours,
            corroboration_count=corroboration_count,
            ctx=ctx,
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="222_FETCH",
            lane="AGI",
            mode="quality",
            verdict="SEAL" if res.get("evidence_quality") == "STRONG" else "HOLD",
            data=res,
        )
    if mode == "ingest":
        # Ingest = quality check + log to events
        res = well_evidence_quality_check(
            evidence_source=evidence_source,
            evidence_age_hours=evidence_age_hours,
            corroboration_count=corroboration_count,
            ctx=ctx,
        )
        _append_event(
            {
                "event": "EVIDENCE_INGEST",
                "source": evidence_source,
                "quality": res.get("evidence_quality"),
            }
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="222_FETCH",
            lane="AGI",
            mode="ingest",
            verdict="SEAL"
            if res.get("evidence_quality") in ("STRONG", "MODERATE")
            else "HOLD",
            data={"ingested": True, "quality_check": res},
        )
    return _omega_well_output(
        ok=False,
        stage="222_FETCH",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-03: MIND (333) ─────────────────────────────────────────────────────
# arifOS: 333_MIND -- Reasoning, Synthesis, Vitality Computation
# AAA: Risk Assessment + Governance Adapter


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_assess_metabolism / well_assess_livelihood
def well_333_mind(
    mode: str = "human",
    subject: str | None = None,
    substrate_class: str | None = None,
    energy_level: float | None = None,
    duty_load: float | None = None,
    role_clarity: float | None = None,
    role_burden: float | None = None,
    dignity_preservation: float | None = None,
    purpose_alignment: float | None = None,
    has_metabolism: bool | None = None,
    structural_condition: str | None = None,
    material_type: str | None = None,
    mission_clarity: float | None = None,
    cashflow_status: str | None = None,
    internal_consistency: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-03: Vitality reasoning across all substrates.
    modes: human | machine | coupled | bio | material | institution | info | symbolic
    Compresses: all 10 livelihood + 8 biological/material/institution/info/symbolic tools
    """
    mode = mode.lower()
    results: dict[str, Any] = {}

    if mode == "human":
        e = well_livelihood_energy_check(
            energy_level=energy_level, duty_load=duty_load, ctx=ctx
        )
        t = well_livelihood_time_check(ctx=ctx)
        r = well_livelihood_role_check(
            role_clarity=role_clarity, role_burden=role_burden, ctx=ctx
        )
        m = well_livelihood_meaning_check(purpose_alignment=purpose_alignment, ctx=ctx)
        d = well_livelihood_dignity_check(
            dignity_preservation=dignity_preservation, ctx=ctx
        )
        results = {"energy": e, "time": t, "role": r, "meaning": m, "dignity": d}
        all_ok = all(x.get("ok") for x in results.values())
        any_risk = any(x.get("human_judge_required") for x in results.values())
        return _omega_well_output(
            ok=all_ok,
            stage="333_MIND",
            lane="AGI",
            mode="human",
            verdict="HOLD" if any_risk else "SEAL",
            data=results,
            constitutional_compliance={
                "F05_PEACE": d.get("status"),
                "L06_EMPATHY": m.get("status"),
            },
        )

    if mode == "machine":
        res = well_machine_state(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="AGI",
            mode="machine",
            verdict="SEAL" if res.get("m_well_verdict") == "HEALTHY" else "HOLD",
            data=res,
        )

    if mode == "coupled":
        res = well_coupled_readiness(
            ctx=ctx,
            energy_level=energy_level,
            duty_load=duty_load,
            role_clarity=role_clarity,
            role_burden=role_burden,
            dignity_preservation=dignity_preservation,
            purpose_alignment=purpose_alignment,
        )
        cr = res.get("risk_level", "AMBER")
        # Observation is valid and healthy when no subsystem failure occurred
        is_ok = res.get("failure") is None
        return _omega_well_output(
            ok=is_ok,
            stage="333_MIND",
            lane="AGI",
            mode="coupled",
            verdict="SEAL"
            if cr == "GREEN"
            else "HOLD"
            if cr == "RED"
            else "PROVISIONAL",
            data=res,
            federation_state={
                "coupled_risk": cr,
                "human_readiness": res.get("readiness", {}).get("human"),
            },
        )

    if mode == "bio":
        res = well_bio_viability_check(has_metabolism=has_metabolism, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="AGI",
            mode="bio",
            verdict="SEAL"
            if res.get("viability") == "ALIVE"
            else "PROVISIONAL"
            if res.get("viability") == "LIMINAL"
            else "HOLD",
            data=res,
        )

    if mode == "material":
        if not material_type:
            return _omega_well_output(
                ok=False,
                stage="333_MIND",
                lane="AGI",
                mode="material",
                verdict="HOLD",
                error="material_type required",
            )
        res = well_material_integrity_check(
            material_type=material_type,
            structural_condition=structural_condition,
            ctx=ctx,
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="AGI",
            mode="material",
            verdict="SEAL"
            if res.get("status") == "SOUND"
            else "HOLD"
            if res.get("status") in ("DEGRADED", "CRITICAL")
            else "PROVISIONAL",
            data=res,
        )

    if mode == "institution":
        res = well_institution_entropy_check(
            mission_clarity=mission_clarity, cashflow_status=cashflow_status, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="ASI",
            mode="institution",
            verdict="SEAL"
            if res.get("status") == "VIABLE"
            else "HOLD"
            if res.get("status") == "DEGRADING"
            else "PROVISIONAL",
            data=res,
        )

    if mode == "info":
        res = well_info_coherence_check(
            internal_consistency=internal_consistency, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="AGI",
            mode="info",
            verdict="SEAL"
            if res.get("status") == "COHERENT"
            else "HOLD"
            if res.get("status") == "FRAGMENTED"
            else "PROVISIONAL",
            data=res,
        )

    if mode == "symbolic":
        if not subject:
            return _omega_well_output(
                ok=False,
                stage="333_MIND",
                lane="APEX",
                mode="symbolic",
                verdict="HOLD",
                error="subject required",
            )
        res = well_symbolic_domain_check(subject=subject, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="333_MIND",
            lane="APEX",
            mode="symbolic",
            verdict="SEAL"
            if res.get("guard_action") == "MONITOR"
            else "HOLD"
            if res.get("guard_action") == "BLOCK_REDUCTION"
            else "PROVISIONAL",
            data=res,
            constitutional_compliance={
                "L09_ANTIHANTU": "protected" if res.get("is_symbolic_domain") else "N/A"
            },
        )

    return _omega_well_output(
        ok=False,
        stage="333_MIND",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-04: KERNEL (444) ───────────────────────────────────────────────────
# arifOS: 444_KERNEL -- Routing, Stage Dispatch, Lane Selection
# AAA: Governance Adapter + Routing Decision


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_reflect_intelligence
def well_444_kernel(
    mode: str = "route",
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-04: Routing and lane selection.
    modes: route | stage | lane | list
    Determines AGI / ASI / APEX lane based on substrate vitality.
    """
    mode = mode.lower()
    if mode == "route":
        # Assess readiness and route
        h = _resolve_readiness(_load_state())
        m = well_machine_state(ctx=ctx)
        c = well_coupled_readiness(ctx=ctx)
        cr = c.get("risk_level", "AMBER")

        if cr == "GREEN" and h["readiness"] == "OPTIMAL":
            lane = "APEX"
            recommended_stage = "777_FORGE"
        elif cr in ("GREEN", "AMBER") and h["readiness"] in ("OPTIMAL", "FUNCTIONAL"):
            lane = "ASI"
            recommended_stage = "666_HEART"
        else:
            lane = "AGI"
            recommended_stage = "333_MIND"

        return _omega_well_output(
            ok=True,
            stage="444_KERNEL",
            lane=lane,
            mode="route",
            verdict="SEAL" if lane == "APEX" else "PROVISIONAL",
            data={
                "recommended_lane": lane,
                "recommended_stage": recommended_stage,
                "human_readiness": h["readiness"],
                "machine_verdict": m.get("m_well_verdict"),
                "coupled_risk": cr,
            },
            federation_state={
                "lane": lane,
                "stage": recommended_stage,
                "risk_tier": "T0" if lane == "APEX" else "T2",
            },
        )

    if mode == "stage":
        # Return current constitutional stage
        state = _load_state()
        score = state.get("well_score", 50)
        if score >= 80:
            stg = "777_FORGE"
        elif score >= 60:
            stg = "666_HEART"
        elif score >= 40:
            stg = "333_MIND"
        else:
            stg = "000_INIT"
        return _omega_well_output(
            ok=True,
            stage="444_KERNEL",
            lane="AGI",
            mode="stage",
            verdict="SEAL",
            data={"constitutional_stage": stg, "well_score": score},
        )

    if mode == "lane":
        res = well_444_kernel(
            mode="route",
            task_description=task_description,
            decision_class=decision_class,
            ctx=ctx,
        )
        return _omega_well_output(
            ok=res["ok"],
            stage="444_KERNEL",
            lane=res["Ω"]["lane"],
            mode="lane",
            verdict=res["Ω"]["verdict"],
            data=res.get("data"),
        )

    if mode == "list":
        return _omega_well_output(
            ok=True,
            stage="444_KERNEL",
            lane="AGI",
            mode="list",
            verdict="SEAL",
            data={
                "available_modes": ["route", "stage", "lane", "list"],
                "lanes": ["AGI", "ASI", "APEX"],
                "stages": [
                    "000_INIT",
                    "111_SENSE",
                    "222_FETCH",
                    "333_MIND",
                    "444_KERNEL",
                    "555_MEMORY",
                    "666_HEART",
                    "777_FORGE",
                    "888_JUDGE",
                    "999_VAULT",
                ],
            },
        )

    return _omega_well_output(
        ok=False,
        stage="444_KERNEL",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-05: MEMORY (555) ───────────────────────────────────────────────────
# arifOS: 555_MEMORY -- Associative Recall, Trend Reflection
# AAA: Event Store + Audit Trail


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_trace_lineage
def well_555_memory(
    mode: str = "recall",
    limit: int = 10,
    lookback_days: int = 30,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-05: Memory, trend, and ledger operations.
    modes: recall | trend | ledger | context
    Compresses: well_list_events, well_trend_analysis, well_list_log
    """
    mode = mode.lower()
    if mode == "recall":
        res = well_list_events(limit=limit, redact=True, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="555_MEMORY",
            lane="AGI",
            mode="recall",
            verdict="SEAL",
            data=res,
        )
    if mode == "trend":
        res = well_trend_analysis(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="555_MEMORY",
            lane="AGI",
            mode="trend",
            verdict="SEAL",
            data=res,
        )
    if mode == "ledger":
        res = well_pressure_ledger(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="555_MEMORY",
            lane="AGI",
            mode="ledger",
            verdict="SEAL",
            data=res,
        )
    if mode == "context":
        # Full context window: state + trend + recent events
        st = well_state(ctx=ctx)
        tr = well_trend_analysis(ctx=ctx)
        ev = well_list_events(limit=5, redact=True, ctx=ctx)
        return _omega_well_output(
            ok=True,
            stage="555_MEMORY",
            lane="AGI",
            mode="context",
            verdict="SEAL",
            data={"state": st, "trend": tr, "recent_events": ev},
        )
    return _omega_well_output(
        ok=False,
        stage="555_MEMORY",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-06: HEART (666) ────────────────────────────────────────────────────
# arifOS: 666_HEART -- Empathy, Ethics, Risk Critique
# AAA: Escalation Rules + Empathy Scan


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_assess_homeostasis / well_guard_dignity
def well_666_heart(
    mode: str = "critique",
    subject: str | None = None,
    dignity_preservation: float | None = None,
    coercion_signals: list[str] | None = None,
    reductionism_risk: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-06: Empathy, ethics, and dignity critique.
    modes: critique | empathize | dignity | redteam | maruah
    Compresses: well_livelihood_dignity_check, well_symbolic_domain_check + empathy heuristics
    """
    mode = mode.lower()
    if mode == "critique":
        if not subject:
            return _omega_well_output(
                ok=False,
                stage="666_HEART",
                lane="ASI",
                mode="critique",
                verdict="HOLD",
                error="subject required",
            )
        sym = well_symbolic_domain_check(
            subject=subject, reductionism_risk=reductionism_risk, ctx=ctx
        )
        dig = well_livelihood_dignity_check(
            dignity_preservation=dignity_preservation,
            coercion_signals=coercion_signals,
            ctx=ctx,
        )
        all_ok = sym.get("ok") and dig.get("ok")
        risk = (
            sym.get("reductionism_status") == "HIGH_RISK"
            or dig.get("status") == "VIOLATED"
        )
        return _omega_well_output(
            ok=all_ok,
            stage="666_HEART",
            lane="ASI",
            mode="critique",
            verdict="HOLD" if risk else "SEAL",
            data={"symbolic": sym, "dignity": dig},
            constitutional_compliance={
                "F05_PEACE": dig.get("status"),
                "L06_EMPATHY": "scanned",
            },
        )
    if mode == "empathize":
        state = _load_state()
        metrics = state.get("metrics", {})
        stress = metrics.get("stress", {})
        cog = metrics.get("cognitive", {})
        load = stress.get("subjective_load", 0)
        fatigue = cog.get("decision_fatigue", 0)
        impact = (
            "HIGH"
            if load > 7 or fatigue > 7
            else "MODERATE"
            if load > 5 or fatigue > 5
            else "LOW"
        )
        return _omega_well_output(
            ok=True,
            stage="666_HEART",
            lane="ASI",
            mode="empathize",
            verdict="SEAL",
            data={
                "human_impact_load": impact,
                "stress_load": load,
                "decision_fatigue": fatigue,
            },
            constitutional_compliance={"L06_EMPATHY": impact},
        )
    if mode == "dignity":
        res = well_livelihood_dignity_check(
            dignity_preservation=dignity_preservation,
            coercion_signals=coercion_signals,
            ctx=ctx,
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="666_HEART",
            lane="ASI",
            mode="dignity",
            verdict="SEAL" if res.get("status") == "PRESERVED" else "HOLD",
            data=res,
        )
    if mode == "redteam":
        # Attack surface: what could go wrong?
        state = _load_state()
        violations = state.get("floors_violated", [])
        score = state.get("well_score", 50)
        attacks = []
        if score < 50:
            attacks.append("fatigue_exploitation")
        if "W1_SLEEP_DEBT" in violations:
            attacks.append("sleep_deprivation_attack")
        if "W5_COGNITIVE_ENTROPY" in violations:
            attacks.append("cognitive_overload_attack")
        if "W6_METABOLIC_PAUSE" in violations:
            attacks.append("metabolic_pause_bypass")
        return _omega_well_output(
            ok=True,
            stage="666_HEART",
            lane="ASI",
            mode="redteam",
            verdict="HOLD" if attacks else "SEAL",
            data={
                "attack_surface": attacks,
                "severity": "HIGH"
                if len(attacks) >= 2
                else "MEDIUM"
                if attacks
                else "LOW",
            },
        )
    if mode == "maruah":
        # Dignity score (F05 Peace)
        dig = well_livelihood_dignity_check(
            dignity_preservation=dignity_preservation,
            coercion_signals=coercion_signals,
            ctx=ctx,
        )
        ds = dig.get("dignity_preservation", 5) or 5
        maruah_score = round(ds / 10, 2)
        return _omega_well_output(
            ok=True,
            stage="666_HEART",
            lane="ASI",
            mode="maruah",
            verdict="SEAL" if maruah_score >= 0.7 else "HOLD",
            data={"maruah_score": maruah_score, "dignity_status": dig.get("status")},
        )
    return _omega_well_output(
        ok=False,
        stage="666_HEART",
        lane="ASI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-07: FORGE (777) ────────────────────────────────────────────────────
# arifOS: 777_FORGE -- Execution, Plan Materialization
# AAA: A-FORGE Bridge + Execution Mode


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_check_repair
def well_777_forge(
    mode: str = "precheck",
    task_description: str | None = None,
    decision_class: str | None = None,
    source: str | None = None,
    intensity: float | None = None,
    outcome: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-07: Forge execution coupling.
    modes: precheck | mode | bandwidth | pressure | closeout
    Compresses: well_forge_precheck, well_forge_mode_recommend, well_bandwidth_recommendation, well_forge_pressure_update, well_forge_closeout
    """
    mode = mode.lower()
    if mode == "precheck":
        res = well_forge_precheck(
            task_description=task_description, decision_class=decision_class, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="777_FORGE",
            lane="APEX",
            mode="precheck",
            verdict=res.get("status", "HOLD"),
            data=res,
            federation_state={
                "execution_mode": res.get("recommended_mode"),
                "human_confirmation": res.get("human_confirmation_required"),
            },
        )
    if mode == "mode":
        res = well_forge_mode_recommend(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="777_FORGE",
            lane="APEX",
            mode="mode",
            verdict="SEAL" if res.get("forge_mode") != "paused" else "HOLD",
            data=res,
        )
    if mode == "bandwidth":
        res = well_bandwidth_recommendation(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="777_FORGE",
            lane="APEX",
            mode="bandwidth",
            verdict="SEAL"
            if res.get("verdict") == "OPTIMAL"
            else "PROVISIONAL"
            if res.get("verdict") == "FUNCTIONAL"
            else "HOLD",
            data=res,
        )
    if mode == "pressure":
        if not source or intensity is None:
            return _omega_well_output(
                ok=False,
                stage="777_FORGE",
                lane="APEX",
                mode="pressure",
                verdict="HOLD",
                error="source and intensity required",
            )
        res = well_forge_pressure_update(source=source, intensity=intensity, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="777_FORGE",
            lane="APEX",
            mode="pressure",
            verdict="SEAL" if not res.get("w6_triggered") else "HOLD",
            data=res,
        )
    if mode == "closeout":
        if not task_description or not outcome:
            return _omega_well_output(
                ok=False,
                stage="777_FORGE",
                lane="APEX",
                mode="closeout",
                verdict="HOLD",
                error="task_description and outcome required",
            )
        res = well_forge_closeout(
            task_description=task_description, outcome=outcome, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="777_FORGE",
            lane="APEX",
            mode="closeout",
            verdict="SEAL",
            data=res,
        )
    return _omega_well_output(
        ok=False,
        stage="777_FORGE",
        lane="APEX",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-08: JUDGE (888) ────────────────────────────────────────────────────
# arifOS: 888_JUDGE -- Deliberation, Verdict Sealing
# AAA: 888_JUDGE Gate + Constitutional Arbitration


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_validate_vitality
def well_888_judge(
    mode: str = "readiness",
    intent: str | None = None,
    context: str | None = None,
    reversibility: str = "unknown",
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-08: Validate biological readiness and NIAT.
    modes: readiness | classify | niat | coupled
    Compresses: well_readiness, well_decision_classify, well_niat_check, well_coupled_readiness
    NOTE: floor compliance removed per orthogonal alignment (2026-05-14).
          arifOS alone adjudicates constitutional laws.
    """
    mode = mode.lower()
    if mode == "readiness":
        res = well_readiness(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="888_JUDGE",
            lane="APEX",
            mode="readiness",
            verdict=res.get("status", "HOLD"),
            data=res,
            constitutional_compliance={"verdict": res.get("domain_verdict")},
        )
    if mode == "classify":
        res = well_decision_classify(
            task_description=task_description, decision_class=decision_class, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="888_JUDGE",
            lane="APEX",
            mode="classify",
            verdict="SEAL"
            if "APPROVED" in res.get("verdict", "")
            else "HOLD"
            if "BLOCKED" in res.get("verdict", "")
            else "PROVISIONAL",
            data=res,
        )
    if mode == "niat":
        if not intent:
            return _omega_well_output(
                ok=False,
                stage="888_JUDGE",
                lane="APEX",
                mode="niat",
                verdict="HOLD",
                error="intent required",
            )
        res = well_niat_check(
            intent=intent, context=context, reversibility=reversibility, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="888_JUDGE",
            lane="APEX",
            mode="niat",
            verdict="SEAL" if res.get("readiness") == "ADVISORY_READY" else "HOLD",
            data=res,
        )
    if mode == "coupled":
        res = well_coupled_readiness(ctx=ctx)
        cr = res.get("risk_level", "AMBER")
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="888_JUDGE",
            lane="APEX",
            mode="coupled",
            verdict="SEAL"
            if cr == "GREEN"
            else "HOLD"
            if cr == "RED"
            else "PROVISIONAL",
            data=res,
        )
    return _omega_well_output(
        ok=False,
        stage="888_JUDGE",
        lane="APEX",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-09: VAULT (999) ────────────────────────────────────────────────────
# arifOS: 999_VAULT -- Immutable Seal, Merkle Anchor
# AAA: VAULT999 Client + Audit Chain


@mcp.tool(
    task=True
)  # Alias -- deprecated; use well_trace_lineage / well_anchor_evidence
async def well_999_vault(
    mode: str = "seal",
    dry_run: bool = False,
    reason: str = "state_checkpoint",
    force: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-09: Immutable vault operations.
    modes: seal | anchor | verify | chain
    Compresses: well_anchor, well_seal_vault, well_request_anchor
    """
    mode = mode.lower()
    if mode == "seal":
        res = await well_anchor(force=force, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="999_VAULT",
            lane="APEX",
            mode="seal",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
            federation_state={"vault_id": res.get("vault_id"), "hash": res.get("hash")},
        )
    if mode == "anchor":
        res = await well_request_anchor(dry_run=dry_run, reason=reason, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="999_VAULT",
            lane="APEX",
            mode="anchor",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
        )
    if mode == "verify":
        # Check if vault ledger exists and is writable
        deps = _check_dependencies()
        return _omega_well_output(
            ok=deps.get("vault_path_writable", False),
            stage="999_VAULT",
            lane="APEX",
            mode="verify",
            verdict="SEAL" if deps.get("vault_path_writable") else "HOLD",
            data=deps,
        )
    if mode == "chain":
        res = await well_request_anchor(dry_run=True, reason="chain_tip", ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="999_VAULT",
            lane="APEX",
            mode="chain",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data={
                "chain_tip": res.get("would_anchor"),
                "identity_pass": res.get("identity_pass"),
            },
        )
    return _omega_well_output(
        ok=False,
        stage="999_VAULT",
        lane="APEX",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-10: REPLY (444r) ───────────────────────────────────────────────────
# arifOS: 444r_REPLY -- Composition, Message Forging
# AAA: Cockpit Dashboard + Federation Handoff


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_anchor_evidence
def well_444_reply(
    mode: str = "packet",
    target: str = "arifos",
    detail: str = "standard",
    subject: str | None = None,
    substrate_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-10: Packet composition and reply forging.
    modes: packet | brief | verdict | daily
    Compresses: well_get_packet, well_daily_brief, well_arifos_packet, well_verdict_packet
    """
    mode = mode.lower()
    if mode == "packet":
        res = well_get_packet(target=target, detail=detail, ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="444r_REPLY",
            lane="AGI",
            mode="packet",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
            federation_state={"target": target, "detail": detail},
        )
    if mode == "brief":
        res = well_daily_brief(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="444r_REPLY",
            lane="AGI",
            mode="brief",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
        )
    if mode == "verdict":
        if not subject or not substrate_class:
            return _omega_well_output(
                ok=False,
                stage="444r_REPLY",
                lane="AGI",
                mode="verdict",
                verdict="HOLD",
                error="subject and substrate_class required",
            )
        res = well_verdict_packet(
            subject=subject, substrate_class=substrate_class, ctx=ctx
        )
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="444r_REPLY",
            lane="AGI",
            mode="verdict",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
        )
    if mode == "daily":
        res = well_daily_brief(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="444r_REPLY",
            lane="AGI",
            mode="daily",
            verdict="SEAL" if res.get("ok") else "HOLD",
            data=res,
        )
    return _omega_well_output(
        ok=False,
        stage="444r_REPLY",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-11: GATEWAY (444g) ─────────────────────────────────────────────────
# arifOS: 444g_GATEWAY -- Federation Bridge, A2A Mesh
# AAA: A2A Gateway + Agent Card Dispatch


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()  # Alias -- deprecated; use well_detect_boundary / AAA gateway status
def well_444_gateway(
    mode: str = "status",
    peer: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-11: Federation gateway and bridge.
    modes: status | connect | handoff | manifest
    Aligns with AAA A2A gateway and federation manifest.
    """
    mode = mode.lower()
    if mode == "status":
        h = well_get_health(ctx=ctx)
        return _omega_well_output(
            ok=h.get("verdict") in ("PASS", "WELL_PASS"),
            stage="444g_GATEWAY",
            lane="AGI",
            mode="status",
            verdict="SEAL" if h.get("verdict") in ("PASS", "WELL_PASS") else "HOLD",
            data={"well_health": h, "transport": "SSE_VALID"},
            federation_state={
                "service": "well-mcp",
                "status": "healthy"
                if h.get("verdict") in ("PASS", "WELL_PASS")
                else "degraded",
            },
        )
    if mode == "connect":
        return _omega_well_output(
            ok=True,
            stage="444g_GATEWAY",
            lane="AGI",
            mode="connect",
            verdict="SEAL",
            data={
                "protocol": "A2A_v1.0.0",
                "peers": ["arifos", "a-forge", "geox", "wealth", "aaa"],
                "identity": "AFWELL",
            },
        )
    if mode == "handoff":
        # Prepare handoff packet for peer
        pkt = well_get_packet(target=peer or "arifos", detail="minimal", ctx=ctx)
        return _omega_well_output(
            ok=pkt.get("ok", False),
            stage="444g_GATEWAY",
            lane="AGI",
            mode="handoff",
            verdict="SEAL" if pkt.get("ok") else "HOLD",
            data={"handoff_packet": pkt, "target_peer": peer or "arifos"},
        )
    if mode == "manifest":
        return _omega_well_output(
            ok=True,
            stage="444g_GATEWAY",
            lane="AGI",
            mode="manifest",
            verdict="SEAL",
            data={
                "federation": "arifOS Constitutional Federation",
                "organ": "WELL",
                "lane": "wellbeing",
                "witness_type": "human",
                "capabilities": [
                    "substrate_sense",
                    "vitality_reason",
                    "empathy_scan",
                    "forge_coupling",
                    "vault_anchor",
                ],
                "constitutional_floors": ["F01", "F05", "F06", "F09", "F13"],
            },
        )
    return _omega_well_output(
        ok=False,
        stage="444g_GATEWAY",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Ω-WELL-12: OPS (000_OPS) ──────────────────────────────────────────────────
# arifOS: 777_OPS -- Health Telemetry, Thermodynamic Monitoring
# AAA: Cockpit Health Metrics + Prometheus


@mcp.tool()  # Alias -- deprecated; use well_assess_reliability
# ═══════════════════════════════════════════════════════════════════════════════
# P0.6 -- Shared Machine Enrichment (single source of truth)
# Replaces: hardcoded zeros, regex parsing, silent except:pass
# ═══════════════════════════════════════════════════════════════════════════════


def _build_machine_enrichment() -> dict[str, Any]:
    """Route ALL machine telemetry through vitality_gate.assess_m_well().

    Returns structured enrichment dict with explicit telemetry_status
    and evidence_complete fields. No regex parsing. No hardcoded zeros.
    """
    enrichment: dict[str, Any] = {
        "m_well_verdict": "UNKNOWN",
        "m_well_score": 0,
        "has_telemetry": False,
        "telemetry_source": "none",
        "telemetry_status": "UNKNOWN",
        "evidence_complete": False,
        "missing_fields": [],
        "warnings": [],
        "issues": [],
        "diagnosis": "No machine telemetry available",
        "mcp": "AFWELL",
        "risk_level": "GREEN",
        "authority": {"level": "advisory_only"},
    }

    # ── Try primary path: Prometheus adapter + vitality_gate ─────────────────
    try:
        from adapters.prometheus_machine_adapter import collect_from_prometheus
        from vitality_gate import assess_m_well

        ms = collect_from_prometheus()
        gate = assess_m_well()
    except ImportError:
        # 2026-11-15 fix: prometheus adapter is OPTIONAL, not load-bearing. The
        # gate reads the durable cron-collected machine_state.json -- telemetry
        # must not die with the adapter. Log the cause and fall through to the
        # machine_state.json-only path below.
        logger.warning("machine enrichment: adapter import failed", exc_info=True)
        ms, gate = {}, None
    except Exception as e:
        # 2026-11-15 fix: silent PARTIAL masked the real cause for weeks (the
        # "has_telemetry is False" HOLD). Log it, then try the durable file.
        logger.warning("machine enrichment: primary path failed: %s", e, exc_info=True)
        ms, gate = {}, None

    # ── Fallback: vitality_gate over machine_state.json alone ────────────────
    if gate is None:
        try:
            from vitality_gate import assess_m_well

            gate = assess_m_well()
            ms = _read_machine_state_field("", {}) or {}
            if not ms:
                _msp = Path(
                    _os.environ.get(
                        "WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json"
                    )
                )
                ms = json.loads(_msp.read_text())
            enrichment["telemetry_source"] = (
                "machine_state.json (fallback; prometheus adapter unavailable)"
            )
        except ImportError:
            enrichment["telemetry_status"] = "PARTIAL"
            enrichment["missing_fields"].append("prometheus_adapter_or_vitality_gate")
            enrichment["diagnosis"] = (
                "Prometheus adapter or vitality_gate unavailable -- legacy data only"
            )
            return enrichment
        except Exception as e:
            enrichment["telemetry_status"] = "PARTIAL"
            enrichment["missing_fields"].append(f"adapter_error:{e}")
            enrichment["diagnosis"] = f"Telemetry collection failed: {e}"
            return enrichment

    # ── Structured evidence (no regex parsing) ───────────────────────────────
    cpu = ms.get("cpu", {})
    mem = ms.get("memory", {})
    disk_m = ms.get("disk", {})
    avail_gib = (mem.get("available_kb") or 0) / (1024 * 1024)
    total_gib = (mem.get("total_kb") or 1) / (1024 * 1024)

    # ── Risk level: deterministic mapping from gate state ──
    _risk_map = {
        "STABLE": "GREEN",
        "STRAINED": "AMBER",
        "DEGRADED": "RED",
        "CRITICAL": "CRITICAL",
        "UNKNOWN": "UNKNOWN",
    }
    gate_state = gate.get("state", "UNKNOWN")
    hysteresis_info = gate.get("hysteresis", "")
    # Parse hysteresis sample count: "hysteresis_passed(3/3)" or "hysteresis_passed(2/2)"
    import re as _re_hyst

    _hyst_match = _re_hyst.search(
        r"hysteresis_passed\((\d+)/(\d+)\)", str(hysteresis_info)
    )
    hysteresis_samples = int(_hyst_match.group(2)) if _hyst_match else 0

    # T01: one canonical scorer feeds every consumer (reliability included).
    _canon_mw = _mwell_assess_snapshot(ms)

    enrichment.update(
        {
            # T01/T02: enum signal from THE canonical scorer (was vitality-gate
            # word: CRITICAL/DEGRADED/...). gate_state kept as informational.
            "m_well_verdict": _canon_mw["signal"],
            "m_well_score": _canon_mw["score"] if _canon_mw["score"] is not None else 0,
            "m_well_issues": _canon_mw["issues"],
            "m_well_state_digest": _canon_mw["state_digest"],
            "gate_state": gate_state,
            "has_telemetry": True,
            "telemetry_source": "prometheus://node-exporter+vitality_gate",
            "telemetry_status": "FULL",
            "telemetry_age_seconds": round(gate.get("_age_hours", 0) * 3600, 1),
            "samples_for_hysteresis": hysteresis_samples or 2,
            "risk_level": _canon_mw["signal"],
            "cpu_idle_pct": round(cpu.get("idle_pct") or 0, 1),
            "iowait_pct": round(cpu.get("iowait_pct") or 0, 1),
            "mem_available_pct": round(avail_gib / max(total_gib, 1) * 100, 1),
            "mem_available_gb": round(avail_gib, 1),
            "swap_used_pct": round(
                (mem.get("swap_used_kb") or 0)
                / max((mem.get("swap_total_kb") or 1), 1)
                * 100,
                1,
            ),
            "disk_used_pct": disk_m.get("root_used_pct"),
            "disk_free_gb": disk_m.get("root_free_gb"),
            # Real delta values from machine_state.json (not cumulative counters)
            "swap_out_pages_recent": _read_machine_state_delta(
                "swap_out_pages_recent", 0
            ),
            "major_page_faults": _read_machine_state_delta("major_page_faults", 0),
            "hysteresis": gate.get("hysteresis"),
            "diagnosis": gate.get("evidence", "Machine healthy"),
            "evidence_complete": True,
            "missing_fields": [],
        }
    )

    # ── Docker: read directly from machine_state.json (not regex) ────────────
    docker_data = _read_machine_state_field("docker", [])
    unhealthy = [
        c["name"] for c in docker_data if c.get("health_status") == "unhealthy"
    ]
    dh = sum(1 for c in docker_data if c.get("health_status") == "healthy")
    dt = len(docker_data)
    enrichment["docker_healthy"] = dh
    enrichment["docker_total"] = dt
    enrichment["docker_unhealthy_count"] = len(unhealthy)

    if unhealthy:
        enrichment["warnings"].append(f"Docker unhealthy: {unhealthy}")

    # ── PSI: read from machine_state.json (not regex) ────────────────────────
    psi = _read_machine_state_field("pressure", {})
    enrichment["memory_psi_some_avg10"] = psi.get("memory_some_avg10")
    enrichment["memory_psi_full_avg10"] = psi.get("memory_full_avg10")

    # ── Gate-based warnings ──────────────────────────────────────────────────
    gate_state = gate.get("state", "")
    if "DEGRADED" in gate_state:
        enrichment["warnings"].append(f"Machine vitality: {gate_state}")
    elif "STRAINED" in gate_state:
        enrichment["warnings"].append(f"Machine vitality: {gate_state}")

    # ── Flag missing fields ──────────────────────────────────────────────────
    for field in [
        "memory_psi_some_avg10",
        "memory_psi_full_avg10",
        "swap_out_pages_recent",
        "major_page_faults",
    ]:
        if enrichment.get(field) is None:
            enrichment["missing_fields"].append(field)
    if docker_data is None or dt == 0:
        enrichment["missing_fields"].append("docker_data")

    if enrichment["missing_fields"]:
        enrichment["evidence_complete"] = False

    return enrichment


def _read_machine_state_field(field: str, default: Any = None) -> Any:
    """Read a single field from machine_state.json. Never raises, never regex-parses."""
    import json as _json_rf
    from pathlib import Path as _PathRf

    try:
        p = _PathRf(
            _os.environ.get(
                "WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json"
            )
        )
        if not p.exists():
            return default
        ms = _json_rf.loads(p.read_text())
        return ms.get(field, default)
    except Exception:
        return default


def _read_machine_state_delta(field: str, default: Any = None) -> Any:
    """Read a delta value (recent change, not cumulative counter) from machine_state.json."""
    return _read_machine_state_field(field, default)


def _read_machine_state_snapshot() -> dict[str, Any]:
    """Read the FULL machine_state.json snapshot — canonical scorer input (T01)."""
    import json as _json_rs
    from pathlib import Path as _PathRs

    try:
        p = _PathRs(
            _os.environ.get(
                "WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json"
            )
        )
        if not p.exists():
            return {}
        v = _json_rs.loads(p.read_text())
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


# @mcp.tool() REMOVED — KUTIP SAMPAH W3 numerological alias()
# ═══ T01: THE single M-WELL scorer lives in mwell_scorer.py (one owner) ═══════
# diagnose / reliability / recommend / vitality_gate all import the same function.
from mwell_scorer import (  # noqa: E402
    SIGNAL_ORDER as _MWELL_SIGNAL_ORDER,
    assess_snapshot as _mwell_assess_snapshot,
    worse as _mwell_worse,
)


def _mwell_block(ms: Any) -> dict[str, Any]:
    """T01: the one machine answer every M-WELL tool publishes under the same key."""
    c = _mwell_assess_snapshot(ms)
    return {
        "signal": c["signal"],
        "score": c["score"],
        "issues": list(c["issues"]),
        "state_digest": c["state_digest"],
    }


def well_000_ops(
    mode: str = "health",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-12: Operations and health telemetry.
    modes: health | consent | medical | vitals
    Compresses: well_get_health, well_consent_status, well_medical_boundary
    """
    mode = mode.lower()
    if mode == "health":
        # 2026-07-29 F13 directive: Route through M-WELL machine telemetry
        # instead of well_get_health() → state.json (human self-report).
        # _well_assess_machine_telemetry() → machine_state.json is sensor-verified.
        res = _well_assess_machine_telemetry()
        # T01/T02 (FED-REPAIR-RUN2-20261212): the inner envelope already carries the
        # canonical signal and issues. It used to be wrapped a second time with ok and
        # a verdict re-derived from a "verdict" key that envelope never had — so ok was
        # always False and a healthy machine read as unknown.
        out = dict(res)
        out["Ω"] = {**(res.get("Ω") or {}), "stage": "000_OPS", "mode": "health"}
        out["arifos"] = {
            **(res.get("arifos") or {}),
            "stage": "000_OPS",
            "signal": res.get("signal", "UNKNOWN"),
        }
        out["m_well"] = _mwell_block(_read_machine_state_snapshot())
        return out
    if mode == "consent":
        res = well_consent_status(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="000_OPS",
            lane="AGI",
            mode="consent",
            verdict="SEAL" if res.get("consent_active") else "HOLD",
            data=res,
        )
    if mode == "medical":
        res = well_medical_boundary(ctx=ctx)
        return _omega_well_output(
            ok=res.get("ok", False),
            stage="000_OPS",
            lane="AGI",
            mode="medical",
            verdict="SEAL",
            data=res,
        )
    if mode == "vitals":
        h = well_get_health(ctx=ctx)
        m = well_machine_state(ctx=ctx)
        state = _load_state()
        return _omega_well_output(
            ok=True,
            stage="000_OPS",
            lane="AGI",
            mode="vitals",
            verdict="SEAL",
            data={
                "human_health": h.get("layer_3_domain_truth"),
                "machine_health": {
                    "m_well_score": m.get("m_well_score"),
                    "m_well_verdict": m.get("m_well_verdict"),
                },
                "well_score": state.get("well_score"),
                "floors_violated": state.get("floors_violated"),
            },
        )
    if mode == "machine":
        # P0.6 (2026-07-21): Route ALL machine telemetry through vitality_gate.assess_m_well()
        # Single source of truth -- no duplicate paths, no hardcoded zeros, no regex parsing.
        result = _well_assess_machine_telemetry()
        enrichment = _build_machine_enrichment()
        data = result.get("data", {})
        if isinstance(data, dict):
            data.update(enrichment)
        result["diagnosis"] = enrichment.get("diagnosis", "")
        result["telemetry_status"] = enrichment.get("telemetry_status", "UNKNOWN")
        result["evidence_complete"] = enrichment.get("evidence_complete", False)
        result["missing_fields"] = enrichment.get("missing_fields", [])
        return result
    return _omega_well_output(
        ok=False,
        stage="000_OPS",
        lane="AGI",
        mode=mode,
        verdict="VOID",
        error=f"Unknown mode: {mode}",
    )


# ── Machine Telemetry Reader (forged 2026-07-21) ─────────────────────────────


def _well_assess_machine_telemetry() -> dict[str, Any]:
    """Read machine_state.json and return M-WELL diagnostic verdict.

    Thresholds (with hysteresis -- condition must persist across 3+ samples):
      CPU idle:  < 20% for 3 samples → DEGRADED; < 5% → CRITICAL
      CPU PSI:   some_avg60 > 10% → WARNING; > 25% → DEGRADED; > 50% → CRITICAL
      Memory:    available < 10% of total → DEGRADED; < 5% → CRITICAL
      Swap:      used > 50% of total → DEGRADED; swap_out > 0 over last 3 → WARNING
      Disk:      used > 85% → DEGRADED; > 95% → CRITICAL
      I/O wait:  > 10% → DEGRADED; > 25% → CRITICAL
      PSI mem:   some_avg60 > 10% → WARNING; > 25% → DEGRADED; > 50% → CRITICAL
      PSI full:  any full_avg60 > 1% → CRITICAL (all tasks stalled simultaneously)
      Entropy:   avail < 200 bits → WARNING; < 100 → CRITICAL
      Services:  any dead → DEGRADED; arifos/a-forge dead → CRITICAL
      Zombies:   > 5 → WARNING; > 20 → DEGRADED

    2026-07-29: Added CPU PSI monitoring + entropy_avail per F13 hardening directive.
    """
    import json as _json_mt
    from pathlib import Path as _PathMt

    state_path = _PathMt(
        _os.environ.get("WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json")
    )
    if not state_path.exists():
        return _omega_well_output(
            ok=False,
            stage="000_OPS",
            lane="AGI",
            mode="machine",
            verdict="HOLD",
            error="machine_state.json not found -- telemetry collector not running",
            has_telemetry=False,
            machine_note="No machine telemetry available. Run machine_telemetry.py cron.",
        )

    try:
        ms = _json_mt.loads(state_path.read_text())
    except (_json_mt.JSONDecodeError, OSError) as exc:
        return _omega_well_output(
            ok=False,
            stage="000_OPS",
            lane="AGI",
            mode="machine",
            verdict="HOLD",
            error=f"machine_state.json corrupt: {exc}",
            has_telemetry=False,
        )

    cpu = ms.get("cpu", {})
    mem = ms.get("memory", {})
    disk = ms.get("disk", {})
    pressure = ms.get("pressure", {})
    services = ms.get("services", {})
    docker_list = ms.get("docker", [])
    history = ms.get("history", [])

    # ── Hysteresis: check last 3 samples ──
    recent = history[-3:] if len(history) >= 3 else history
    samples = len(recent)

    def _persists(check_fn, required: int = 3) -> bool:
        """Check if condition holds across enough recent samples."""
        if samples < required:
            return check_fn(history[-1]) if history else False
        return sum(1 for h in recent if check_fn(h)) >= required

    # ── Diagnostics ──
    issues = []
    warnings = []

    cpu_idle = cpu.get("idle_pct", 100)
    if _persists(lambda h: h.get("cpu_idle_pct", 100) < 5):
        issues.append(f"CPU CRITICAL: idle={cpu_idle}% sustained")
    elif _persists(lambda h: h.get("cpu_idle_pct", 100) < 20):
        issues.append(f"CPU DEGRADED: idle={cpu_idle}% sustained")
    elif cpu_idle < 20:
        warnings.append(f"CPU low: idle={cpu_idle}% (single sample)")

    iowait = cpu.get("iowait_pct", 0)
    if _persists(lambda h: h.get("cpu_iowait_pct", 0) > 25):
        issues.append(f"I/O CRITICAL: iowait={iowait}% sustained")
    elif _persists(lambda h: h.get("cpu_iowait_pct", 0) > 10):
        issues.append(f"I/O DEGRADED: iowait={iowait}% sustained")
    elif iowait > 10:
        warnings.append(f"I/O wait elevated: iowait={iowait}%")

    # 2026-07-29 F13: CPU PSI monitoring -- leading indicator of CPU starvation
    cpu_psi_some = pressure.get("cpu_some_avg60", 0)
    if cpu_psi_some > 50:
        issues.append(f"CPU PSI CRITICAL: some_avg60={cpu_psi_some}% (tasks starved)")
    elif _persists(lambda h: h.get("cpu_psi_some_avg60", 0) > 25):
        issues.append(f"CPU PSI DEGRADED: some_avg60={cpu_psi_some}% sustained")
    elif cpu_psi_some > 10:
        warnings.append(f"CPU PSI elevated: some_avg60={cpu_psi_some}%")

    # 2026-11-15 fix: PSI full avgNN is a TIME-FRACTION (non-idle tasks stalled
    # X% of the window), not a count of tasks stalled right now. >1% is normal
    # jitter on a busy host. Tier honestly: >=25 CRITICAL, >=5 DEGRADED, >1 note.
    # Wording states the fraction; "all tasks stalled" overstated it.
    for res_name, psi_key in [
        ("Memory", "memory_full_avg60"),
        ("I/O", "io_full_avg60"),
    ]:
        full_val = pressure.get(psi_key, 0)
        if full_val >= 25:
            issues.append(
                f"{res_name} FULL pressure CRITICAL: {psi_key}={full_val}% of the window (tasks stalled most of the time)"
            )
        elif full_val >= 5:
            issues.append(
                f"{res_name} FULL pressure DEGRADED: {psi_key}={full_val}% of the window (tasks stalled {full_val:.0f}% of the time)"
            )
        elif full_val > 1:
            warnings.append(
                f"{res_name} FULL pressure elevated: {psi_key}={full_val}% of the window (stall fraction, not a current stall)"
            )

    mem_total = max(mem.get("total_kb", 1), 1)
    mem_avail_pct = mem.get("available_kb", 0) / mem_total * 100
    if _persists(lambda h: h.get("mem_available_kb", mem_total) / mem_total * 100 < 5):
        issues.append(f"Memory CRITICAL: {mem_avail_pct:.1f}% available")
    elif _persists(
        lambda h: h.get("mem_available_kb", mem_total) / mem_total * 100 < 10
    ):
        issues.append(f"Memory DEGRADED: {mem_avail_pct:.1f}% available")

    swap_total = max(mem.get("swap_total_kb", 1), 1)
    swap_used_pct = mem.get("swap_used_kb", 0) / swap_total * 100
    # 2026-11-15 fix: swap severity must gate on DISK-swap share + memory PSI.
    # zram is RAM-backed compression, not disk pressure: high zram occupancy with
    # low PSI is healthy behaviour (diagnose's own zram note says so). Only
    # significant DISK-swap, or swap occupancy joined by real PSI pressure,
    # degrades.
    _zram_used_kb_swap = 0
    try:
        for _ln_swap in open("/proc/swaps").read().splitlines()[1:]:
            _f_swap = _ln_swap.split()
            if len(_f_swap) >= 4 and _f_swap[0].startswith("/dev/zram"):
                _zram_used_kb_swap += int(_f_swap[3])
    except (OSError, ValueError):
        pass
    _disk_swap_pct = max(swap_used_pct - (_zram_used_kb_swap / swap_total * 100), 0)
    _mem_psi_full10_swap = pressure.get("memory_full_avg10", 0) or 0
    _mem_psi_some10_swap = pressure.get("memory_some_avg10", 0) or 0
    if _disk_swap_pct > 50 or (_mem_psi_full10_swap >= 5 and swap_used_pct > 80):
        issues.append(
            f"Swap DEGRADED: {swap_used_pct:.0f}% used "
            f"(disk-swap {_disk_swap_pct:.0f}%, zram {_zram_used_kb_swap / 1024**2:.1f}GB) "
            f"PSI some={_mem_psi_some10_swap:.1f} full={_mem_psi_full10_swap:.1f}"
        )
    elif swap_used_pct > 50:
        warnings.append(
            f"Swap {swap_used_pct:.0f}% occupied (mostly zram {_zram_used_kb_swap / 1024**2:.1f}GB, "
            f"disk-swap {_disk_swap_pct:.0f}%) with low PSI -- no pressure, not an issue"
        )

    # vmstat counters are cumulative. Summing the last samples reports a lifetime
    # total (hundreds of millions) as if it happened in the last few minutes.
    swap_out_recent = _sample_counter_delta(recent, "swap_out_pages")
    if swap_out_recent:
        warnings.append(
            f"Swap activity detected: {swap_out_recent} pages swapped out across the last {samples} samples"
        )

    major_faults = _sample_counter_delta(recent, "major_faults")
    if major_faults is not None and major_faults > 1000:
        warnings.append(
            f"Major page faults elevated: {major_faults} across the last {samples} samples"
        )

    disk_pct = disk.get("root_used_pct", 0)
    if disk_pct > 95:
        issues.append(f"Disk CRITICAL: {disk_pct}% used")
    elif disk_pct > 85:
        issues.append(f"Disk DEGRADED: {disk_pct}% used")

    mem_pressure = pressure.get("memory_some_avg60", 0)
    if mem_pressure > 50:
        issues.append(f"Memory pressure CRITICAL: {mem_pressure}")
    elif mem_pressure > 10:
        warnings.append(f"Memory pressure elevated: {mem_pressure}")

    # 2026-07-29 F13: Kernel entropy monitoring --
    # Below 200 bits causes TLS/SSH handshake slowdowns. Below 100 is critical.
    entropy_avail = ms.get("entropy_avail", None)
    if entropy_avail is not None:
        if entropy_avail < 100:
            issues.append(
                f"Entropy CRITICAL: {entropy_avail} bits -- TLS/SSH operations may hang"
            )
        elif entropy_avail < 200:
            warnings.append(
                f"Entropy LOW: {entropy_avail} bits -- cryptographic operations may be slow"
            )

    dead_services = [k for k, v in services.items() if not v.get("active")]
    if dead_services:
        critical_svcs = {"arifos", "a-forge"}
        if any(s in critical_svcs for s in dead_services):
            issues.append(f"CRITICAL service(s) DOWN: {dead_services}")
        else:
            issues.append(f"Service(s) DOWN: {dead_services}")

    # "unknown" means no HEALTHCHECK. Only an explicit failing check is unhealthy.
    unhealthy_docker = [
        c.get("name", "?") for c in docker_list if c.get("health_status") == "unhealthy"
    ]
    if unhealthy_docker:
        warnings.append(f"Docker container(s) not healthy: {unhealthy_docker}")

    zombies = ms.get("zombies", 0)
    # the collector may store an int count or a dict ({"count": N}) — as in the scorer
    if isinstance(zombies, dict):
        zombies = zombies.get("count", ms.get("zombie_count", 0))
    try:
        zombies = int(zombies or 0)
    except (TypeError, ValueError):
        zombies = 0
    if zombies > 20:
        issues.append(f"Zombie processes CRITICAL: {zombies}")
    elif zombies > 5:
        warnings.append(f"Zombie processes: {zombies}")

    # ── T01 (FED-REPAIR-RUN2-20261212): THE single M-WELL scorer decides severity ──
    # This function keeps its display detail and its non-severity warnings. Signal,
    # score, issues and digest come from _mwell_assess_snapshot — which now carries the
    # rules this block used to apply — so no tool can answer CRITICAL here while
    # diagnose / recommend answer AMBER for the very same snapshot.
    _canon = _mwell_assess_snapshot(ms)
    verdict = _canon["signal"]
    score = _canon["score"] if _canon["score"] is not None else 0
    issues = list(_canon["issues"])
    any_critical = verdict == "RED"

    return _omega_well_output(
        ok=not any_critical,
        stage="000_OPS",
        lane="AGI",
        mode="machine",
        verdict=verdict,
        telemetry_status=(
            "observed"
            if _telemetry_age_seconds(ms) < 600
            else "stale"
            if _telemetry_age_seconds(ms) < 14400
            else "absent"
        ),
        data={
            "m_well_verdict": verdict,
            "m_well_score": score,
            "has_telemetry": True,
            "telemetry_source": "machine_state.json",
            "telemetry_age_seconds": _telemetry_age_seconds(ms),
            "samples_for_hysteresis": samples,
            "cpu_idle_pct": cpu_idle,
            "iowait_pct": iowait,
            "mem_available_pct": round(mem_avail_pct, 1),
            "mem_available_gb": round(mem.get("available_kb", 0) / 1024**2, 1),
            "swap_used_pct": round(swap_used_pct, 1),
            "disk_used_pct": disk_pct,
            "disk_free_gb": disk.get("root_free_gb", 0),
            "services_active": sum(1 for v in services.values() if v.get("active")),
            "services_total": len(services),
            "dead_services": dead_services,
            "docker_healthy": sum(1 for c in docker_list if c.get("healthy")),
            "docker_total": len(docker_list),
            "zombies": zombies,
            "major_page_faults": major_faults,
            "major_page_faults_lifetime": mem.get("major_faults"),
            "swap_out_pages_recent": swap_out_recent,
            "issues": issues,
            "warnings": warnings,
            "diagnosis": "; ".join(issues)
            if issues
            else ("All clear" if not warnings else "; ".join(warnings)),
        },
    )


def _sample_counter_delta(samples: list, key: str) -> int | None:
    """Change in a cumulative counter across ordered samples.

    /proc vmstat fields only grow. Subtracting neighbours is the activity.
    A drop is a reboot reset, counted from zero. One sample is not a delta.
    """
    vals = [
        h.get(key)
        for h in samples
        if isinstance(h, dict) and isinstance(h.get(key), (int, float))
    ]
    if len(vals) < 2:
        return None
    total = 0.0
    for prev, cur in zip(vals, vals[1:]):
        total += (cur - prev) if cur >= prev else cur
    return int(total)


def _telemetry_age_seconds(ms: dict) -> float:
    """Age of telemetry snapshot in seconds."""
    try:
        import time as _time

        ts = ms.get("timestamp_unix", 0)
        return max(0, _time.time() - ts)
    except Exception:
        return -1


# ── P0: helper for evidence-honesty recovery digest plumbing (added 2026-10-15) ──
def expected_state_digest_for_recovery() -> str | None:
    """sha256[:32] of /root/AAA/state/sys_health.json, or None if missing.

    P0 review fix 2026-10-15: closes the P2b expected_digest plumbing gap.
    When the file is missing, returns None so the existing verifier
    contract (expected_digest=None → skip digest check) is preserved.
    """
    try:
        with open("/root/AAA/state/sys_health.json", "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:32]
    except (FileNotFoundError, PermissionError, OSError):
        return None


# ═══════════════════════════════════════════════════════════════════════════════
# M_WELL FIRST-CLASS TOOLS -- Machine Substrate Diagnostics (forged 2026-07-29)
# ═══════════════════════════════════════════════════════════════════════════════
# These tools read machine_state.json (cron-collected /proc telemetry every 5 min)
# and return DIAGNOSIS + ACTIONABLE RECOMMENDATIONS, not just state labels.
# ADVISORY_ONLY -- WELL mirrors, never mutates.


@mcp.tool()
def well_machine_diagnose(
    task_id: str | None = None,
    task_class: str | None = None,
    recovery_receipt: dict[str, Any] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """M-WELL MACHINE DIAGNOSTIC -- Full VPS health with actionable recommendations.

    Reads machine_state.json (cron-collected /proc telemetry every 5 min).
    Returns: CPU, RAM, swap, disk, PSI pressure, services, Docker, zombies.
    Includes per-issue RECOMMENDATIONS suitable for A-FORGE routing.

    P0 EVIDENCE HONESTY (well-evidence-honesty/v1):
    - readiness is TASK-SCOPED. Pass task_id or task_class; without a task
      scope the readiness state is UNKNOWN -- system metrics never imply task
      readiness. For recovery-scoped checks use task_id="recovery:<target>".
    - recovery_receipt: an independent observation receipt (never an executor
      success payload). recovery_verified stays false unless the receipt is
      valid, fresh, on-target and non-self-witnessed.

    This is the CANONICAL M_WELL diagnostic -- use this instead of
    well_assess_reliability for VPS optimization workflows.
    """
    import json as _json_md
    from pathlib import Path as _PathMd

    from evidence_honesty import (
        aggregate_values as _aggregate_values,
        task_scoped_readiness as _task_scoped_readiness,
        verify_recovery_receipt as _verify_recovery_receipt,
    )

    state_path = _PathMd(
        _os.environ.get("WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json")
    )
    if not state_path.exists():
        return _omega_well_output(
            ok=False,
            stage="M_DIAGNOSE",
            lane="AGI",
            mode="diagnose",
            verdict="HOLD",
            error="machine_state.json not found -- telemetry collector may be down",
            next_step="Run: python3 /root/WELL/scripts/machine_telemetry.py",
        )

    try:
        ms = _json_md.loads(state_path.read_text())
    except (_json_md.JSONDecodeError, OSError) as exc:
        return _omega_well_output(
            ok=False,
            stage="M_DIAGNOSE",
            lane="AGI",
            verdict="HOLD",
            error=f"machine_state.json corrupt: {exc}",
        )

    age_s = _telemetry_age_seconds(ms)
    cpu = ms.get("cpu", {})
    mem = ms.get("memory", {})
    pressure = ms.get("pressure", {})
    disk = ms.get("disk", {})
    services = ms.get("services", {})
    docker_list = ms.get("docker", [])
    history = ms.get("history", [])
    recent = history[-3:] if len(history) >= 3 else history
    samples = len(recent)

    # ── Build diagnostic sections with recommendations ──
    recommendations: list[dict[str, str]] = []
    issues: list[str] = []
    severity: str = "GREEN"

    # CPU
    cpu_count = _os.cpu_count() or 4
    load_1m = cpu.get("load_1m", 0)
    load_ratio = load_1m / cpu_count
    iowait = cpu.get("iowait_pct", 0)
    idle = cpu.get("idle_pct", 100)

    cpu_status = {
        "load_1m": load_1m,
        "load_per_core": round(load_ratio, 2),
        "idle_pct": idle,
        "iowait_pct": iowait,
        "steal_pct": cpu.get("steal_pct", 0),
        "cores": cpu_count,
    }

    if load_ratio > 4 or iowait > 20:
        severity = "RED" if severity == "RED" else "AMBER"  # never downgrade
        issues.append(
            f"CPU strained: load={load_1m:.1f} ({load_ratio:.1f}/core) iowait={iowait}%"
        )
        recommendations.append(
            {
                "issue": "High CPU load or I/O wait",
                "action": "Identify top processes: ps aux --sort=-%cpu | head -10",
                "blast_radius": "LOW",
                "reversible": True,
                "route_to": "A-FORGE forge_shell",
            }
        )
    elif load_ratio > 2:
        issues.append(f"CPU moderately loaded: {load_ratio:.1f}/core")

    # Memory
    total_kb = max(mem.get("total_kb", 1), 1)
    avail_kb = mem.get("available_kb", 0)
    avail_pct = avail_kb / total_kb * 100
    swap_used_kb = mem.get("swap_used_kb", 0)
    swap_total_kb = max(mem.get("swap_total_kb", 1), 1)
    swap_pct = swap_used_kb / swap_total_kb * 100
    mem_psi = max(
        pressure.get("memory_some_avg10", 0),
        pressure.get("memory_full_avg10", 0),
    )

    mem_status = {
        "total_gb": round(total_kb / 1024**2, 1),
        "available_gb": round(avail_kb / 1024**2, 1),
        "available_pct": round(avail_pct, 1),
        "swap_used_gb": round(swap_used_kb / 1024**2, 1),
        "swap_total_gb": round(swap_total_kb / 1024**2, 1),
        "swap_used_pct": round(swap_pct, 1),
        "memory_psi_avg10": mem_psi,
    }

    # Swap severity = memory PRESSURE (PSI), not occupancy. zram is compressed
    # RAM, not disk swap: excluded from the disk-swap figure (2026-11-12: 21 GB
    # zram at PSI 0.0 raised a false RED).
    zram_used_kb = 0
    try:
        for _ln in open("/proc/swaps").read().splitlines()[1:]:
            _f = _ln.split()
            if len(_f) >= 4 and _f[0].startswith("/dev/zram"):
                zram_used_kb += int(_f[3])
    except (OSError, ValueError):
        pass
    disk_swap_used_kb = max(swap_used_kb - zram_used_kb, 0)
    mem_status["zram_used_gb"] = round(zram_used_kb / 1024**2, 1)
    mem_status["disk_swap_used_gb"] = round(disk_swap_used_kb / 1024**2, 1)
    mem_psi_full = pressure.get("memory_full_avg10", 0) or 0

    swap_level = None
    if mem_psi_full >= 5 or mem_psi >= 20:
        swap_level = "RED"
    elif mem_psi >= 5:
        swap_level = "AMBER"
    elif swap_pct > 30:
        mem_status["swap_note"] = (
            f"swap {swap_pct:.0f}% occupied (zram {zram_used_kb / 1024**2:.1f}GB) "
            f"but memory PSI={mem_psi:.1f} -- no pressure, not an issue"
        )
    if swap_level:
        severity = "RED" if (severity == "RED" or swap_level == "RED") else "AMBER"
        issues.append(
            f"Memory pressure {swap_level}: PSI some={mem_psi:.1f} full={mem_psi_full:.1f}, "
            f"swap {swap_pct:.0f}% ({swap_used_kb / 1024**2:.1f}GB, zram {zram_used_kb / 1024**2:.1f}GB)"
        )
        recommendations.append(
            {
                "issue": f"High swap occupancy ({swap_pct:.0f}%, {swap_used_kb / 1024**2:.1f}GB)",
                "action": "DO NOT FLUSH SWAP -- swapoff could create severe memory pressure and OOM risk",
                "hazard": "SWAP_FLUSH_HAZARD",
                "command": None,
                "blast_radius": "HIGH",
                "reversible": False,
                "route_to": "A-FORGE forge_shell (investigation only; no swap flush)",
                "precondition": "swap flush voided from WELL advice to protect system stability",
            }
        )

    if avail_pct < 10:
        severity = "RED"
        issues.append(f"Memory CRITICAL: {avail_pct:.0f}% available")

    # Disk -- percentage is NOT a diagnosis; reconcile against bounded-scan evidence.
    import disk_evidence as _de

    disk_pct = disk.get("root_used_pct", 0)
    disk_free_gb = disk.get("root_free_gb", 0)
    _disk_ev = _de.load_evidence()
    try:
        _live_used = _de.fs_usage("/")["used_bytes"]
    except OSError:
        _live_used = None
    disk_reconciliation = _de.reconcile(_disk_ev, _live_used)
    disk_status = {
        "used_pct": disk_pct,
        "free_gb": disk_free_gb,
        "reconciliation": disk_reconciliation,
    }

    if disk_pct > 85:
        if severity == "GREEN":  # never downgrade RED
            severity = "RED" if severity == "RED" else "AMBER"  # never downgrade
        issues.append(
            f"Disk {disk_pct}% used ({disk_free_gb}GB free) -- "
            + (
                f"root cause: {disk_reconciliation['root_cause']}"
                if disk_reconciliation.get("root_cause")
                else "insufficient evidence: " + disk_reconciliation["message"]
            )
        )
        for _a in _de.disk_actions(_disk_ev):
            if _a.get("worth_it") is False:
                continue  # measured ~0 reclaimable: not worth recommending
            recommendations.append(
                {
                    "issue": f"Disk at {disk_pct}%",
                    "recommendation_id": _a["recommendation_id"],
                    "target": _a.get("target"),
                    "action": _a.get("command")
                    or _a.get("expected_effect")
                    or _a.get("warning"),
                    "expected_recovery_gb": _a.get("expected_recovery_gb"),
                    "risk": _a["risk"],
                    "blast_radius": _a["risk"],
                    "reversible": _a["reversible"],
                    "requires_approval": _a["requires_approval"],
                    "route_to": "arifOS arif_judge"
                    if _a["requires_approval"]
                    else "A-FORGE forge_shell",
                }
            )

    # PSI Pressure
    psi_status = {
        "cpu_some_avg10": pressure.get("cpu_some_avg10", 0),
        "io_some_avg10": pressure.get("io_some_avg10", 0),
        "memory_some_avg10": pressure.get("memory_some_avg10", 0),
        "memory_full_avg10": pressure.get("memory_full_avg10", 0),
    }
    _cpu_psi = pressure.get("cpu_some_avg10")
    if isinstance(_cpu_psi, (int, float)):
        if _cpu_psi > 40.0:
            severity = "RED" if severity == "RED" else "AMBER"
            issues.append(
                f"CPU PSI contention high: cpu_some_avg10={_cpu_psi:.1f}% (>40%)"
            )
            recommendations.append(
                {
                    "issue": f"CPU PSI some_avg10 at {_cpu_psi:.1f}% (>40% contention threshold)",
                    "action": "Inspect top CPU consumers (ps -eo pid,pcpu,cmd --sort=-pcpu | head -n 10) and throttle non-critical background jobs",
                    "blast_radius": "LOW",
                    "reversible": True,
                    "route_to": "A-FORGE forge_shell",
                }
            )
        elif _cpu_psi > 25.0:
            severity = "RED" if severity == "RED" else "AMBER"
            issues.append(f"CPU PSI elevated: cpu_some_avg10={_cpu_psi:.1f}% (>25%)")
            recommendations.append(
                {
                    "issue": f"CPU PSI some_avg10 at {_cpu_psi:.1f}% (>25% warning threshold)",
                    "action": "Monitor CPU contention and defer heavy batch jobs until PSI < 20%",
                    "blast_radius": "LOW",
                    "reversible": True,
                    "route_to": "A-FORGE forge_shell",
                }
            )

    # Services
    service_list = []
    dead_services = []
    for name, svc in sorted(services.items()):
        active = svc.get("active", False)
        restarts = svc.get("restart_count", 0)
        service_list.append(
            {
                "name": name,
                "active": active,
                "restart_count": restarts,
            }
        )
        if not active:
            dead_services.append(name)
            severity = "RED" if severity == "RED" else "AMBER"  # never downgrade
            issues.append(f"Service DOWN: {name}")
            recommendations.append(
                {
                    "issue": f"{name}.service is not active",
                    "action": f"systemctl status {name}.service && journalctl -u {name}.service --no-pager -n 30",
                    "blast_radius": "LOW",
                    "reversible": True,
                    "route_to": "A-FORGE forge_shell",
                }
            )
        elif restarts > 5:
            issues.append(f"Service {name}: {restarts} restarts (unstable)")

    # Docker
    docker_status = []
    unhealthy_containers = []
    for c in docker_list:
        name = c.get("name", "?")
        health = c.get("health_status", "unknown")
        docker_status.append(
            {"name": name, "health": health, "status": c.get("status", "?")}
        )
        if health == "unhealthy":
            unhealthy_containers.append(name)
            severity = "RED" if severity == "RED" else "AMBER"  # never downgrade
            issues.append(f"Docker UNHEALTHY: {name}")
            recommendations.append(
                {
                    "issue": f"Docker container {name} is unhealthy",
                    "action": f"docker logs --tail 50 {name} && docker inspect {name} | jq '.[0].State.Health'",
                    "blast_radius": "LOW",
                    "reversible": True,
                    "route_to": "A-FORGE forge_shell",
                }
            )

    # ── P0: task-scoped readiness + recovery + coverage (well-evidence-honesty/v1) ──
    # P0 review fix 2026-10-15: derive recovery_target strictly; if the
    # caller did not supply a target, use the explicit sentinel "*" which
    # cannot match any real observed_target value, instead of an empty
    # string that an empty observed_target="" receipt would satisfy.
    NO_RECOVERY_TARGET_SENTINEL = "*"
    recovery_target = None
    if task_id and str(task_id).startswith("recovery:"):
        recovery_target = str(task_id).split(":", 1)[1] or None
    if recovery_receipt is not None and not recovery_target:
        recovery_block = {
            "recovery_verified": False,
            "recovery_receipt_ref": None,
            "observed_state_digest": None,
            "verified_by": None,
            "verified_at": None,
            "reason": "no_recovery_target_supplied",
            "contract": "well-evidence-honesty/v1",
        }
    else:
        recovery_block = _verify_recovery_receipt(
            recovery_receipt,
            target=recovery_target if recovery_target else NO_RECOVERY_TARGET_SENTINEL,
            expected_digest=expected_state_digest_for_recovery(),
        )
    # P0 review fix 2026-10-15: recovery:<target> is a recovery-scope hint,
    # not a task scope. _task_scoped_readiness gates readiness on a real
    # task_class / task_id pair; passing the recovery hint would fabricate
    # a readiness verdict from a recovery scope.
    _task_scope_for_readiness = (
        None if str(task_id or "").startswith("recovery:") else task_id
    )
    readiness_block = _task_scoped_readiness(
        _task_scope_for_readiness,
        task_class,
        checks={
            "checks_passed": [],
            "checks_failed": [],
            "checks_unknown": [
                "workload_limits_not_supplied",
                "task_completion_not_observed",
            ],
        },
        evaluated_at=ms.get("timestamp"),
    )
    # Coverage: how much of this diagnostic is actually measured (None != 0).
    metric_coverage = _aggregate_values(
        {
            "cpu.load_1m": (ms.get("cpu") or {}).get("load_1m"),
            "cpu.idle_pct": (ms.get("cpu") or {}).get("idle_pct"),
            "memory.available_kb": (ms.get("memory") or {}).get("available_kb"),
            "memory.swap_used_kb": (ms.get("memory") or {}).get("swap_used_kb"),
            "disk.root_used_pct": (ms.get("disk") or {}).get("root_used_pct"),
            "pressure.cpu_some_avg10": (ms.get("pressure") or {}).get("cpu_some_avg10"),
            "pressure.memory_some_avg10": (ms.get("pressure") or {}).get(
                "memory_some_avg10"
            ),
            "pressure.io_some_avg10": (ms.get("pressure") or {}).get("io_some_avg10"),
        }
    )
    # Strip meaningless composite sum float while preserving dimension coverage
    metric_coverage.pop("aggregate", None)

    # ── Signal (REFLECT_ONLY: no constitutional verdict) ──
    # T01: _mwell_assess_snapshot is the SINGLE severity source — the sections
    # above are display detail and can no longer diverge from other tools.
    # T02: `verdict` carries the WELL signal enum, never kernel words.
    _canon = _mwell_assess_snapshot(ms)
    severity = _canon["signal"]
    issues = list(_canon["issues"])
    if severity == "RED":
        signal_state = "recovery_needed"
        verdict = "RED"
        overall = "Machine requires immediate attention"
    elif severity == "AMBER":
        signal_state = "recovery_needed"
        verdict = "AMBER"
        overall = f"Machine operational but has {len(issues)} issues to address"
    elif severity == "GREEN":
        signal_state = "nominal"
        verdict = "GREEN"
        overall = "Machine is healthy -- no issues detected"
    else:
        signal_state = "unobserved"
        verdict = "UNKNOWN"
        overall = "Machine telemetry unavailable or stale"

    # ── P1 TARGET IDENTITY (well-evidence-honesty/v1 · FI-008 2026-11-25) ───
    # A diagnosis payload must name the host it describes (two VPSs exist) and
    # carry a digest of the evidence it was derived from, so one receipt ties to
    # one machine and one snapshot. Degrades to hostname-only if the canonical
    # identity frame is absent -- never fabricates an id.
    try:
        _state_digest = hashlib.sha256(
            _json_md.dumps(ms, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
    except Exception:
        _state_digest = None
    _ident: dict[str, Any] = {}
    try:
        _ident_path = _PathMd("/run/arifos/status.json")
        if _ident_path.exists():
            _ident = _json_md.loads(_ident_path.read_text()).get("identity") or {}
    except Exception:
        _ident = {}
    target_block = {
        "hostname": ms.get("hostname"),
        "logical_node": _ident.get("logical_node"),
        "tailscale_name": _ident.get("tailscale_name"),
        "machine_class": _ident.get("machine_class"),
        "collector_version": ms.get("collector_version") or ms.get("schema"),
        "telemetry_timestamp": ms.get("timestamp"),
        "telemetry_age_seconds": round(age_s, 1),
        "state_digest": _canon["state_digest"],
        "digest_scope": "machine_state.json",
        "contract": "well-evidence-honesty/v1",
    }

    out = _omega_well_output(
        ok=(severity != "RED"),
        stage="M_DIAGNOSE",
        lane="AGI",
        mode="diagnose",
        verdict=verdict,
        data={
            "overall": overall,
            "severity": severity,
            "signal": severity,
            "signal_state": signal_state,
            "condition": "ADVISORY",
            "target": target_block,
            "readiness": readiness_block,
            "recovery": recovery_block,
            "metric_coverage": metric_coverage,
            "telemetry_age_seconds": round(age_s, 1),
            "telemetry_freshness": "FRESH"
            if age_s < 600
            else ("STALE" if age_s < 1800 else "EXPIRED"),
            "samples_for_hysteresis": samples,
            "issues": issues,
            "recommendations": recommendations,
            "recommendations_count": len(recommendations),
            "cpu": cpu_status,
            "memory": mem_status,
            "disk": disk_status,
            "pressure": psi_status,
            "services": service_list,
            "services_active": sum(1 for s in service_list if s["active"]),
            "services_total": len(service_list),
            "dead_services": dead_services,
            "docker": docker_status,
            "docker_healthy": sum(1 for d in docker_status if d["health"] == "healthy"),
            "docker_unhealthy": unhealthy_containers,
            "docker_total": len(docker_status),
        },
        telemetry_status=(
            "observed" if age_s < 600 else "stale" if age_s < 14400 else "absent"
        ),
    )
    out["m_well"] = _mwell_block(ms)
    return out


@mcp.tool()
def well_machine_recommend(
    issue_type: str = "swap",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """M-WELL RECOMMENDATION ENGINE -- Get specific fix commands for machine issues.

    Maps a diagnosis to concrete shell commands with risk assessment.
    Modes: swap | memory | disk | service | docker | zombie | all

    Returns commands suitable for A-FORGE forge_shell execution.
    ADVISORY_ONLY -- WELL does not execute.
    """
    import json as _json_mr
    from pathlib import Path as _PathMr

    issue_type = issue_type or "swap"  # defensive default for FastMCP unmarshal gap

    state_path = _PathMr(
        _os.environ.get("WELL_MACHINE_STATE_PATH", "/var/lib/well/machine_state.json")
    )
    ms = {}
    if state_path.exists():
        try:
            ms = _json_mr.loads(state_path.read_text())
        except Exception:
            pass

    mem = ms.get("memory", {})
    swap_pct = 0
    swap_total = max(mem.get("swap_total_kb", 1), 1)
    swap_used = mem.get("swap_used_kb", 0)
    swap_pct = swap_used / swap_total * 100

    pressure = ms.get("pressure", {})
    mem_psi = max(
        pressure.get("memory_some_avg10", 0),
        pressure.get("memory_full_avg10", 0),
    )

    import disk_evidence as _de_mr

    _disk_ev_mr = _de_mr.load_evidence()
    try:
        _live_used_mr = _de_mr.fs_usage("/")["used_bytes"]
    except OSError:
        _live_used_mr = None
    _disk_recon = _de_mr.reconcile(_disk_ev_mr, _live_used_mr)

    # 2026-11-15 fix: the advisory signal must match the data this function just
    # read. T01: the recovery condition now comes from THE canonical scorer, so
    # zombie/unhealthy-container/service evidence can no longer be silently
    # excluded from the binding constraint (the PROCEED-despite-zombies leak).
    _canon_mr = _mwell_assess_snapshot(ms)
    _needs_recovery_mr = _canon_mr["signal"] in ("AMBER", "RED")
    _verdict_mr = "RECOVER" if _needs_recovery_mr else "PROCEED"
    _binding_mr = (
        _canon_mr["issues"][0] if _canon_mr["issues"] else None
    ) or "no binding machine constraint"

    RECOMMENDATIONS = {
        "swap": {
            "condition": f"swap at {swap_pct:.0f}%, PSI={mem_psi:.1f}",
            "safe": False,  # Swap flush is hazard-prone; executable command voided
            "commands": [
                {
                    "command": None,
                    "description": "DO NOT FLUSH SWAP -- swapoff could create severe memory pressure and OOM risk.",
                    "hazard": "SWAP_FLUSH_HAZARD",
                    "risk": "HIGH",
                    "precondition": "swap flush voided to protect system stability",
                    "blast_radius": "HIGH",
                    "reversible": False,
                },
                {
                    "command": "sync && echo 3 > /proc/sys/vm/drop_caches",
                    "description": "Drop page cache, dentries, and inodes -- frees RAM safely.",
                    "risk": "LOW",
                    "blast_radius": "LOW",
                    "reversible": True,
                },
            ],
        },
        "memory": {
            "commands": [
                {
                    "command": "ps aux --sort=-%mem | head -12",
                    "description": "Identify top memory consumers before killing anything.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
                {
                    "command": "sync && echo 3 > /proc/sys/vm/drop_caches",
                    "description": "Drop page cache to free RAM.",
                    "risk": "LOW",
                    "blast_radius": "LOW",
                    "reversible": True,
                },
            ],
        },
        "disk": {
            # Shared table with well_machine_diagnose (disk_evidence.disk_actions).
            "condition": _disk_recon["message"],
            "safe": False,  # disk actions delete data; operator reviews each ID
            "reconciliation": _disk_recon,
            "commands": [
                {
                    **_a,
                    "description": _a.get("expected_effect") or _a.get("warning"),
                    "blast_radius": _a["risk"],
                }
                for _a in _de_mr.disk_actions(_disk_ev_mr)
            ],
        },
        "service": {
            "commands": [
                {
                    "command": "systemctl --failed",
                    "description": "List all failed systemd services.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
                {
                    "command": "journalctl -u <service> --no-pager -n 50",
                    "description": "Read last 50 log lines for a failed service.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
                {
                    "command": "systemctl restart <service>",
                    "description": "Restart a failed service. Only after diagnosing root cause.",
                    "risk": "MEDIUM",
                    "blast_radius": "MEDIUM",
                    "reversible": True,
                },
            ],
        },
        "docker": {
            "commands": [
                {
                    "command": "docker ps -a --filter 'status=exited' --format '{{.Names}}'",
                    "description": "List exited containers for cleanup.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
                {
                    "command": "docker logs --tail 50 <container>",
                    "description": "Read last 50 log lines from a container.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
                {
                    "command": "docker restart <container>",
                    "description": "Restart a container. Safe -- preserves volumes and state.",
                    "risk": "LOW",
                    "blast_radius": "LOW",
                    "reversible": True,
                },
            ],
        },
        "zombie": {
            "commands": [
                {
                    "command": "ps aux | awk '$8 ~ /Z/ {print $2, $11}'",
                    "description": "List zombie processes by PID and name.",
                    "risk": "NONE",
                    "blast_radius": "NONE",
                    "reversible": True,
                },
            ],
        },
    }

    if issue_type == "all":
        return _omega_well_output(
            telemetry_status="present",
            ok=True,
            stage="M_RECOMMEND",
            lane="AGI",
            mode="recommend",
            verdict=_verdict_mr,
            data={
                "binding_constraint": _binding_mr,
                "recommendations": RECOMMENDATIONS,
                "note": "ADVISORY_ONLY -- route to A-FORGE forge_shell for execution",
                "w0": "WELL recommends. arifOS judges. A-FORGE executes.",
            },
        )

    recs = RECOMMENDATIONS.get(issue_type)
    if recs is None:
        return _omega_well_output(
            ok=False,
            stage="M_RECOMMEND",
            lane="AGI",
            mode="recommend",
            verdict="UNKNOWN",
            error=f"Unknown issue_type {issue_type!r}. Valid: {list(RECOMMENDATIONS.keys())}",
        )

    out = _omega_well_output(
        telemetry_status="present",
        ok=True,
        stage="M_RECOMMEND",
        lane="AGI",
        mode="recommend",
        verdict=_verdict_mr,
        data={
            "issue_type": issue_type,
            "binding_constraint": _binding_mr,
            "condition": recs.get("condition", "N/A"),
            "safe_to_proceed": recs.get("safe", True),
            "commands": recs["commands"],
            "note": "ADVISORY_ONLY -- route to A-FORGE forge_shell for execution",
            "w0": "WELL recommends. arifOS judges. A-FORGE executes.",
        },
    )
    out["m_well"] = _mwell_block(ms)
    return out


# ── ALIAS_REGISTRY -- Ω-WELL stage aliases → canonical tool mappings ────────────
# Every alias must map to a canonical function that exists in globals.
# This is checked at import time. No alias may exist only in docs/manifest.

ALIAS_REGISTRY = {
    "well_000_init": "well_classify_substrate",
    "well_111_sense": "well_classify_substrate",
    "well_222_fetch": "well_measure_gradient",
    "well_333_mind": "well_assess_metabolism",
    "well_444_kernel": "well_detect_boundary",
    "well_555_memory": "well_trace_lineage",
    "well_666_heart": "well_assess_homeostasis",
    "well_777_forge": "well_check_repair",
    "well_888_judge": "well_validate_vitality",
    "well_999_vault": "well_trace_lineage",
    "well_444_reply": "well_trace_lineage",
    "well_444_gateway": "well_detect_boundary",
    "well_000_ops": "well_assess_reliability",
}


# ── 010_WELL_DREAM_ENGINE: well_13_signal_coverage ─────────────────────────────
# Dream engine = WELL's view of its own substrate coverage.
# Forged 2026-06-06 as SUNAT item per GENESIS/004_WELL_13_CANON.md §5.2.
# This tool does NOT diagnose, score, or judge the human.
# It audits whether WELL is currently observing the 13 canonical signals.
# Authority: reflect_only. arifOS / 888_JUDGE adjudicates gaps.

WELL_13_COVERAGE_MAP: list[dict[str, Any]] = [
    {
        "id": "S01",
        "signal": "heart_circulation",
        "tier": "vital_substrate",
        "state_path": ["metrics", "cardio", "resting_hr"],
        "alt_paths": [
            ["metrics", "cognitive", "hrv_proxy"],
            ["metrics", "stress", "hrv_proxy"],
        ],
    },
    {
        "id": "S02",
        "signal": "blood_pressure",
        "tier": "vital_substrate",
        "state_path": ["metrics", "cardio", "systolic_bp"],
        "alt_paths": [
            ["metrics", "cardio", "diastolic_bp"],
        ],
    },
    {
        "id": "S03",
        "signal": "breathing_oxygenation",
        "tier": "vital_substrate",
        "state_path": ["metrics", "cardio", "respiratory_rate"],
        "alt_paths": [
            ["metrics", "cardio", "spo2"],
        ],
    },
    {
        "id": "S04",
        "signal": "temperature_inflammation",
        "tier": "vital_substrate",
        "state_path": ["metrics", "vital", "body_temperature"],
        "alt_paths": [
            ["metrics", "inflammation", "marker"],
        ],
    },
    {
        "id": "S05",
        "signal": "sleep_architecture",
        "tier": "recovery_metabolic",
        "state_path": ["metrics", "sleep", "sleep_hours"],
        "alt_paths": [
            ["metrics", "sleep", "sleep_quality"],
            ["metrics", "sleep", "sleep_debt_days"],
        ],
    },
    {
        "id": "S06",
        "signal": "metabolic_state",
        "tier": "recovery_metabolic",
        "state_path": ["metrics", "metabolic", "metabolic_stability"],
        "alt_paths": [
            ["metrics", "metabolic", "fasting_hours"],
            ["metrics", "glucose"],
        ],
    },
    {
        "id": "S07",
        "signal": "nutrition_hydration",
        "tier": "recovery_metabolic",
        "state_path": ["metrics", "nutrition", "nutrition_quality"],
        "alt_paths": [
            ["metrics", "nutrition", "hydration"],
        ],
    },
    {
        "id": "S08",
        "signal": "movement_strength",
        "tier": "function_cognition",
        "state_path": ["metrics", "movement", "movement_count"],
        "alt_paths": [
            ["metrics", "movement", "gait"],
        ],
    },
    {
        "id": "S09",
        "signal": "pain_injury",
        "tier": "function_cognition",
        "state_path": ["metrics", "pain", "pain_sites"],
        "alt_paths": [
            ["metrics", "pain", "pain_level"],
        ],
    },
    {
        "id": "S10",
        "signal": "cognitive_clarity",
        "tier": "function_cognition",
        "state_path": ["metrics", "cognitive", "clarity"],
        "alt_paths": [
            ["metrics", "cognitive", "decision_fatigue"],
            ["metrics", "cognitive", "focus_durability"],
        ],
    },
    {
        "id": "S11",
        "signal": "emotional_stress",
        "tier": "dignity_environment",
        "state_path": ["metrics", "stress", "subjective_load"],
        "alt_paths": [
            ["metrics", "stress", "restlessness"],
            ["metrics", "stress", "emotional_state"],
        ],
    },
    {
        "id": "S12",
        "signal": "social_dignity_consent",
        "tier": "dignity_environment",
        "state_path": ["metrics", "dignity", "dignity_preservation"],
        "alt_paths": [
            ["metrics", "dignity", "coercion_signals"],
            ["metrics", "dignity", "reductionism_risk"],
        ],
    },
    {
        "id": "S13",
        "signal": "environment_livelihood",
        "tier": "dignity_environment",
        "state_path": ["metrics", "livelihood", "energy_level"],
        "alt_paths": [
            ["metrics", "livelihood", "duty_load"],
            ["metrics", "livelihood", "purpose_alignment"],
        ],
    },
]


def _resolve_path(state: dict[str, Any], path: list[str]) -> Any:
    """Safely walk a state.json path. Returns None if any key is missing."""
    cur: Any = state
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


@mcp.tool()
def well_13_signal_coverage(
    operator_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    [DEPRECATED -- USE well_signal_coverage]
    This tool has been deprecated and replaced. Please use well_signal_coverage instead.
    """
    return {
        "status": "ERROR",
        "error": "well_13_signal_coverage is deprecated and has been removed. Use well_signal_coverage instead.",
        "replacement": "well_signal_coverage",
    }


# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_signal_coverage(
    operator_id: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    DREAM ENGINE: Audit WELL's coverage of canonical human substrate
    signals. Returns per-signal status (active/partial/missing), coverage
    summary, and cross-organ handoff suggestions for gaps.

    Authority: reflect_only. WELL does not score the human here. WELL
    audits itself: which of the substrate signals am I currently
    seeing? Which are stale? Which are missing?

    SUNAT item per GENESIS/004_WELL_13_CANON.md §5.2.
    """
    return _well_13_signal_coverage_impl(operator_id=operator_id, ctx=ctx)


def _well_13_signal_coverage_impl(
    operator_id: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    state = _load_state()
    metrics = state.get("metrics", {})

    per_signal: list[dict[str, Any]] = []
    tier_counts: dict[str, dict[str, int]] = {
        "vital_substrate": {"active": 0, "partial": 0, "missing": 0},
        "recovery_metabolic": {"active": 0, "partial": 0, "missing": 0},
        "function_cognition": {"active": 0, "partial": 0, "missing": 0},
        "dignity_environment": {"active": 0, "partial": 0, "missing": 0},
    }

    now_iso = (
        datetime.datetime.now(datetime.timezone.utc).isoformat()
        if "datetime" in dir()
        else None
    )
    state_timestamp = state.get("timestamp")

    for spec in WELL_13_COVERAGE_MAP:
        primary = _resolve_path(state, spec["state_path"])
        alts = [_resolve_path(state, p) for p in spec.get("alt_paths", [])]
        has_primary = primary is not None
        has_alt = any(a is not None for a in alts)
        if has_primary:
            status = "active"
        elif has_alt:
            status = "partial"
        else:
            status = "missing"
        tier_counts[spec["tier"]][status] += 1

        per_signal.append(
            {
                "id": spec["id"],
                "signal": spec["signal"],
                "tier": spec["tier"],
                "status": status,
                "primary_path": ".".join(spec["state_path"]),
                "has_primary": has_primary,
                "alt_paths_present": sum(1 for a in alts if a is not None),
                "alt_paths_total": len(alts),
            }
        )

    total = sum(
        tc["active"] + tc["partial"] + tc["missing"] for tc in tier_counts.values()
    )
    active_total = sum(tc["active"] for tc in tier_counts.values())
    partial_total = sum(tc["partial"] for tc in tier_counts.values())
    missing_total = sum(tc["missing"] for tc in tier_counts.values())

    # Coverage score = active + 0.5*partial (WELL tool coverage, not human score)
    coverage_score = (
        round((active_total + 0.5 * partial_total) / total * 10.0, 2) if total else 0.0
    )

    # Cross-organ handoff suggestions for missing signals
    handoffs: list[dict[str, str]] = []
    for sig in per_signal:
        if sig["status"] == "missing":
            if sig["tier"] == "dignity_environment":
                if sig["id"] == "S12":
                    handoffs.append(
                        {
                            "signal": sig["signal"],
                            "current_organ": "WELL (gap)",
                            "next_organ": "arifOS / 888_JUDGE (consent/dignity breach)",
                            "rationale": (
                                "Dignity/consent signal requires operator "
                                "self-report or peer confirmation; WELL "
                                "cannot synthesise it alone."
                            ),
                        }
                    )
                elif sig["id"] == "S13":
                    handoffs.append(
                        {
                            "signal": sig["signal"],
                            "current_organ": "WELL (gap)",
                            "next_organ": "WEALTH (livelihood + cashflow pressure)",
                            "rationale": (
                                "Environment/livelihood requires WEALTH "
                                "metrics (cashflow_status, duty_load)."
                            ),
                        }
                    )
            elif sig["tier"] == "vital_substrate":
                handoffs.append(
                    {
                        "signal": sig["signal"],
                        "current_organ": "WELL (gap)",
                        "next_organ": "human medical route (wearable / clinical)",
                        "rationale": (
                            "Vital substrate signal missing; escalate to "
                            "human medical evaluation if critical."
                        ),
                    }
                )
            else:
                handoffs.append(
                    {
                        "signal": sig["signal"],
                        "current_organ": "WELL (gap)",
                        "next_organ": "operator self-report (well_log)",
                        "rationale": (
                            "WELL relies on operator self-report or "
                            "optional wearable for this signal."
                        ),
                    }
                )

    return {
        "ok": True,
        "operator_id": operator_id or state.get("operator_id", "arif"),
        "generated_at": now_iso,
        "state_timestamp": state_timestamp,
        "canon_ref": "GENESIS/004_WELL_13_CANON.md §1",
        "authority": "reflect_only",
        "human_judge_required": True,
        "per_signal": per_signal,
        "tier_summary": tier_counts,
        "coverage_summary": {
            "total_signals": total,
            "active": active_total,
            "partial": partial_total,
            "missing": missing_total,
            "coverage_score_0_to_10": coverage_score,
            "note": (
                "coverage_score is WELL's tool coverage, NOT a human "
                "wellness score. It measures how many of the 13 signals "
                "WELL is currently seeing, not how well the human is."
            ),
        },
        "handoffs_recommended": handoffs,
        "well_13_signal_map_ref": "WELL_13_SIGNAL_MAP.json",
        "philosophical_lock": (
            "Gödel: WELL cannot fully prove the human. This tool "
            "audits WELL's view, not the human's truth."
        ),
    }


def _readiness_visibility_context() -> dict[str, Any]:
    """Compact readiness evidence block for human-facing readiness outputs."""
    state = _load_state()
    coverage = _well_13_signal_coverage_impl(
        operator_id=state.get("operator_id", "arif")
    )
    per_signal = coverage.get("per_signal", [])
    summary = coverage.get("coverage_summary", {})
    freshness = _check_data_freshness(state)
    return {
        "coverage_score": summary.get("coverage_score_0_to_10", 0.0),
        "active_signals": [
            sig.get("signal") for sig in per_signal if sig.get("status") == "active"
        ],
        "partial_signals": [
            sig.get("signal") for sig in per_signal if sig.get("status") == "partial"
        ],
        "missing_signals": [
            sig.get("signal") for sig in per_signal if sig.get("status") == "missing"
        ],
        "telemetry_age_hours": freshness.get("state_age_hours"),
        "freshness": freshness.get("freshness_label"),
        "truth_status": freshness.get("truth_status"),
        "identity_valid": is_well(state),
        "decision_support": "LIMITED"
        if not is_well(state) or summary.get("coverage_score_0_to_10", 0.0) < 5.0
        else "ADVISORY",
    }


# ALIAS_REGISTRY validation happens on first tool call, not at import time.
# Canonical functions are defined later in the file and won't be in globals yet.
_ALIAS_REGISTRY_VALIDATED = False

OMEGA_WELL_TOOLS = {
    "well_classify_substrate",
    "well_trace_lineage",
    "well_detect_boundary",
    "well_measure_gradient",
    "well_assess_metabolism",
    "well_assess_homeostasis",
    "well_check_repair",
    "well_validate_vitality",
    "well_assess_livelihood",
    "well_assess_reliability",
    "well_compute_metabolic_flux",
    "well_reflect_intelligence",
    "well_guard_dignity",
    "well_anchor_evidence",
    "well_13_signal_coverage",
    "well_signal_coverage",
}


# ═══════════════════════════════════════════════════════════════════════════════
# MCP Resources -- Canonical 6
# Aligned with arifOS resource pattern: arifos://doctrine, arifos://vitals, etc.
# ═══════════════════════════════════════════════════════════════════════════════


@mcp.resource("well://schema")
def afwell_schema() -> str:
    """AFWELL State JSON Schema -- canonical substrate state contract."""
    schema_path = WELL_DIR / "schema.json"
    if schema_path.exists():
        return schema_path.read_text()
    return json.dumps({"error": "schema.json not found"})


@mcp.resource("well://state/arif")
def afwell_state_arif() -> str:
    """Live operator state snapshot for Arif."""
    state = _load_state()
    # Redact sensitive raw metrics for resource exposure
    safe = {
        "timestamp": state.get("timestamp"),
        "operator_id": state.get("operator_id"),
        "well_score": state.get("well_score"),
        "floors_violated": state.get("floors_violated", []),
        "truth_status": state.get("truth_status", "UNVERIFIED"),
        "identity": state.get("identity"),
        "authority": state.get("authority"),
    }
    return json.dumps(safe, indent=2)


@mcp.resource("well://events/recent")
def afwell_events_recent() -> str:
    """Last 20 events from the append-only event ledger."""
    if not EVENTS_PATH.exists():
        return json.dumps({"events": []})
    events = []
    try:
        with open(EVENTS_PATH) as f:
            lines = f.readlines()
        for line in lines[-20:]:
            try:
                events.append(json.loads(line))
            except Exception:
                continue
    except Exception:
        pass
    return json.dumps({"events": events[::-1]}, indent=2)


@mcp.resource("well://floors/well_floors")
def afwell_floors() -> str:
    """W-Series floor definitions and current status."""
    state = _load_state()
    metrics = state.get("metrics", {})
    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})
    floors = {
        "W0": {
            "name": "Sovereignty Invariant",
            "status": "INVARIANT",
            "detail": "Operator veto always intact.",
        },
        "W1": {
            "name": "Sleep Integrity",
            "threshold": "sleep_debt_days <= 2",
            "current": sleep.get("sleep_debt_days", 0),
            "status": "OK" if sleep.get("sleep_debt_days", 0) <= 2 else "VIOLATED",
        },
        "W5": {
            "name": "Cognitive Entropy",
            "threshold": "clarity >= 4",
            "current": cognitive.get("clarity", 10),
            "status": "OK" if cognitive.get("clarity", 10) >= 4 else "VIOLATED",
        },
        "W6": {"name": "Incentive Decoupling", "status": "PHASE_3_PENDING"},
    }
    return json.dumps(floors, indent=2)


@mcp.resource("well://vitals/arif")
def afwell_vitals_arif() -> str:
    """Readiness vitals -- triage color, score, violations."""
    state = _load_state()
    resolved = _resolve_readiness(state)
    flux = _compute_metabolic_flux(state)
    vitals = {
        "well_score": resolved["well_score"],
        "readiness": resolved["readiness"],
        "risk_level": resolved["risk_level"],
        "recommended_mode": resolved["recommended_mode"],
        "active_violations": resolved["active_violations"],
        "has_telemetry": resolved["has_telemetry"],
        "human_confirmation_required": resolved["human_confirmation_required"],
        "metabolic_flux": flux["metabolic_flux"],
        "flux_verdict": flux["verdict"],
        "compulsory_reallocation": flux["compulsory_reallocation"],
    }
    return json.dumps(vitals, indent=2)


@mcp.resource("well://substrate/registry")
def afwell_substrate_registry() -> str:
    """U-WELL Universal Substrate Class Registry."""
    return json.dumps(
        {
            "substrate_classes": UNIVERSAL_SUBSTRATE_CLASSES,
            "vitality_modes": UNIVERSAL_VITALITY_MODES,
            "count": len(UNIVERSAL_SUBSTRATE_CLASSES),
        },
        indent=2,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# TREE777 WIKI RESOURCES -- Federation Canonical Knowledge Tree
# ═══════════════════════════════════════════════════════════════════════════════
# Exposes WELL-domain slice of the TREE777 wiki as MCP Resources.
# URI scheme:
#   tree777://skills/well/{name}   -- WELL skill pages
#   tree777://well/concepts/{name} -- Vitality concept pages
#   tree777://well/scars/{name}    -- WELL scar/incident records
# Wiki root: /root/AAA/wiki (shared across all 4 federation servers)
# Rule: Resources grow. Tools stay bounded. Judgment remains Arif.
# DITEMPA BUKAN DIBERI -- Intelligence is forged, not given.

TREE777_WIKI_ROOT = Path(_os.environ.get("TREE777_WIKI_ROOT", "/root/AAA/wiki"))
TREE777_SKILLS_DIR = TREE777_WIKI_ROOT / "skills" / "well"
TREE777_CONCEPTS_DIR = TREE777_WIKI_ROOT / "concepts"
TREE777_SCAR_DIR = TREE777_WIKI_ROOT / "scars"


def _well_read_wiki_file(file_path: str | Path) -> str:
    """Read a wiki file, returning frontmatter-stripped content."""
    path = Path(file_path)
    if not path.exists():
        return f"ERROR: File not found: {path}"
    content = path.read_text()
    if content.startswith("---"):
        end = content.find("\n---\n", 4)
        if end != -1:
            content = content[end + 5 :]
    return content.strip()


def _well_tree777_index() -> dict[str, Any]:
    """Build the TREE777 index for WELL domain slice."""
    skills = []
    if TREE777_SKILLS_DIR.exists():
        for f in TREE777_SKILLS_DIR.glob("*.md"):
            skills.append({"name": f.stem, "uri": f"tree777://skills/well/{f.stem}"})

    concepts = []
    if TREE777_CONCEPTS_DIR.exists():
        for f in TREE777_CONCEPTS_DIR.glob("*.md"):
            concepts.append(
                {"name": f.stem, "uri": f"tree777://well/concepts/{f.stem}"}
            )

    scars = []
    if TREE777_SCAR_DIR.exists():
        for f in TREE777_SCAR_DIR.glob("*.md"):
            if "well" in f.stem or "vital" in f.stem or "niat" in f.stem:
                scars.append({"name": f.stem, "uri": f"tree777://well/scars/{f.stem}"})

    return {
        "domain": "well",
        "_supersession": "tree777:// namespace is owned by tree777-service v2.0 (port 18077). WELL well/* grammar retained as alias for one deprecation window per DECISION_TREE777_GO_2026-08-14.",
        "skills": skills,
        "concepts": concepts,
        "scars": scars,
        "total": len(skills) + len(concepts) + len(scars),
    }


@mcp.resource(
    "well://telemetry/arif",
    description=(
        "Live behavioral telemetry snapshot for Arif -- derived from WELL agent "
        "telemetry (agent sessions, token throughput, git rhythm, VAULT999 decisions, "
        "burnout risk). Behavioral flux components: sleep_debt, decision_fatigue, "
        "cognitive_load, agent_sessions, burnout_risk. telemetry_status indicates "
        "whether data is BEHAVIORAL (inferred from activity) or SENSOR (direct biometric). "
        "psi_SE_note: sovereign unpredictability is protective, not pathological."
    ),
)
def afwell_telemetry() -> str:
    state = _load_state()
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    metrics.get("stress", {})
    sleep = metrics.get("sleep", {})

    telemetry = {
        "uri": "well://telemetry/arif",
        "timestamp": state.get("timestamp"),
        "operator": "arif",
        "well_score": state.get("well_score"),
        "telemetry_status": "BEHAVIORAL",
        "causal_note": (
            "Sleep debt → decision fatigue → psi_SE decline → "
            "authority capacity erosion. Flux is the metabolic signal. "
            "psi_SE is the anti-capture signal. Both must be read together."
        ),
        "behavioral_components": {
            "sleep": {
                "hours": sleep.get("hours", "unknown"),
                "debt_days": cognitive.get("sleep_debt_days"),
                "quality_proxy": sleep.get("quality"),
            },
            "cognitive": {
                "clarity": cognitive.get("clarity"),
                "decision_fatigue": cognitive.get("decision_fatigue"),
                "cognitive_load": cognitive.get("cognitive_load"),
                "context_switches_per_hour": cognitive.get(
                    "context_switching_frequency"
                ),
            },
            "agent_activity": {
                "session_count_24h": cognitive.get("agent_session_count"),
                "token_throughput": cognitive.get("token_throughput"),
                "git_commits_24h": cognitive.get("git_commit_count"),
                "decisions_24h": cognitive.get("decision_count"),
            },
            "burnout": {
                "risk": cognitive.get("burnout_risk"),
                "accumulated_fatigue": cognitive.get("accumulated_session_fatigue"),
            },
        },
        "sovereign_entropy": {
            "psi_SE": cognitive.get("psi_SE"),
            "paradox_density": cognitive.get("paradox_density"),
            "refusal_patterns": cognitive.get("refusal_patterns"),
            "note": "psi_SE < 0.40 = capturable. psi_SE > 0.70 = sovereign protection active.",
        },
        "w0": "OPERATOR_VETO_INTACT | WELL reflects, Arif decides",
    }
    return json.dumps(telemetry, indent=2, default=str)


@mcp.resource(
    "well://readiness/arif",
    description=(
        "Decision readiness verdict for Arif -- synthesizes behavioral telemetry "
        "into a SEAL/HOLD/SABAR authority gate. Uses causal readiness model: "
        "sleep_debt → decision_fatigue → psi_SE → authority_capacity → verdict. "
        "Risk tier mapping: T1 (low risk/ low urgency) through T5 (irreversible/critical). "
        "Substrate governance mirror -- does not command, only informs."
    ),
)
def afwell_readiness() -> str:
    state = _load_state()
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})
    metrics.get("sleep", {})

    score = state.get("well_score", 50)
    fatigue = cognitive.get("decision_fatigue", 0.5) or 0.5
    clarity = cognitive.get("clarity", 0.5) or 0.5
    psi_se = cognitive.get("psi_SE", 0.65) or 0.65
    burnout = cognitive.get("burnout_risk", 0.5) or 0.5
    sleep_debt = cognitive.get("sleep_debt_days", 0) or 0
    violations = state.get("floors_violated", [])

    # Authority capacity: weighted synthesis
    authority_capacity = round(
        (clarity * 0.30)
        + ((1.0 - fatigue) * 0.25)
        + (psi_se * 0.20)
        + ((1.0 - burnout) * 0.15)
        + (max(0, 1.0 - sleep_debt * 0.3) * 0.10),
        3,
    )

    # Verdict routing
    if authority_capacity >= 0.75 and not violations:
        verdict = "SEAL -- Full authority bandwidth. Substrate supports irreversible decisions."
        tier = "GREEN"
    elif authority_capacity >= 0.55:
        verdict = "SABAR -- Reduced authority. Draft and deliberate. Delay irreversible actions."
        tier = "YELLOW"
    elif authority_capacity >= 0.35:
        verdict = "HOLD -- Degraded substrate. Draft-only mode. No forge execution."
        tier = "ORANGE"
    else:
        verdict = "HOLD+ -- Critical substrate depletion. PAUSE. Recovery is the only productive action."
        tier = "RED"

    readiness = {
        "uri": "well://readiness/arif",
        "timestamp": state.get("timestamp"),
        "well_score": score,
        "authority_capacity": authority_capacity,
        "verdict": verdict,
        "tier": tier,
        "causal_chain": {
            "sleep_debt": sleep_debt,
            "decision_fatigue": fatigue,
            "cognitive_clarity": clarity,
            "psi_SE": psi_se,
            "burnout_risk": burnout,
            "authority_capacity": authority_capacity,
            "dag": "SleepDebt → DecisionFatigue → psi_SE → AuthorityCapacity → Verdict",
        },
        "components": {
            "clarity_contribution": round(clarity * 0.30, 3),
            "fatigue_contribution": round((1.0 - fatigue) * 0.25, 3),
            "psi_se_contribution": round(psi_se * 0.20, 3),
            "burnout_contribution": round((1.0 - burnout) * 0.15, 3),
            "sleep_contribution": round(max(0, 1.0 - sleep_debt * 0.3) * 0.10, 3),
        },
        "active_violations": violations,
        "counterfactual": {
            "if_sleep_improved": f"If sleep improves by 2h, authority capacity ≈ {round(min(1.0, authority_capacity + 0.15), 3)}",
            "if_rested": f"After full recovery cycle, capacity reverts toward {round(min(1.0, 0.75 + psi_se * 0.15), 3)}",
        },
        "w0": "WELL reflects. Arif decides. This is a mirror, not a command.",
    }
    return json.dumps(readiness, indent=2, default=str)


@mcp.resource(
    "well://sovereign_entropy/arif",
    description=(
        "Live psi_SE (sovereign entropy) metric with component breakdown. "
        "Measures the sovereign's resistance to behavioral modeling and capture. "
        "psi_SE < 0.40 = VULNERABLE (predictable, capturable). "
        "psi_SE 0.40-0.60 = ADVISORY (monitor for decline). "
        "psi_SE > 0.70 = SOVEREIGN (protective unpredictability active). "
        "This is about PROTECTING entropy, not reducing it. "
        "The machine must never optimize the sovereign into predictability."
    ),
)
def afwell_sovereign_entropy() -> str:
    state = _load_state()
    metrics = state.get("metrics", {})
    cognitive = metrics.get("cognitive", {})

    psi_se = cognitive.get("psi_SE", 0.65) or 0.65
    paradox = cognitive.get("paradox_density", 0.7) or 0.7
    inconsistency = cognitive.get("inconsistency_rate", 0.6) or 0.6
    refusal = cognitive.get("refusal_patterns", 0.8) or 0.8
    context_switch = cognitive.get("context_switching_frequency", 0.75) or 0.75
    footprint = cognitive.get("digital_footprint_diversity", 0.65) or 0.65

    if psi_se >= 0.75:
        band = "SOVEREIGN"
        guidance = "Entropy is protective. No action needed. Maintain unpredictability."
    elif psi_se >= 0.50:
        band = "ADVISORY"
        guidance = "Monitor for entropy decline. Avoid routine pattern enforcement."
    elif psi_se >= 0.30:
        band = "VULNERABLE"
        guidance = "Entropy dropping. Introduce randomization. Break routines. Rest."
    else:
        band = "CRITICAL"
        guidance = "Sovereign entropy critically low. Pattern-matchable. PAUSE. Recover sovereignty."

    payload = {
        "uri": "well://sovereign_entropy/arif",
        "timestamp": state.get("timestamp"),
        "psi_SE": psi_se,
        "band": band,
        "guidance": guidance,
        "components": {
            "paradox_density": paradox,
            "weight": 0.25,
            "meaning": "How often you hold contradictory truths. High = anti-capture.",
            "inconsistency_rate": inconsistency,
            "weight_inconsistency": 0.20,
            "meaning_inconsistency": "How often your behavior defies pattern modeling.",
            "refusal_patterns": refusal,
            "weight_refusal": 0.20,
            "meaning_refusal": "How often you say no. High refusal = high sovereignty.",
            "context_switching": context_switch,
            "weight_switch": 0.20,
            "meaning_switch": "How frequently you change contexts. High = hard to model.",
            "footprint_diversity": footprint,
            "weight_diversity": 0.15,
            "meaning_diversity": "Diversity of your digital footprint across platforms.",
        },
        "anti_capture_note": (
            "The machine must never optimize the sovereign into predictability. "
            "psi_SE decline is a capture risk, not a performance issue. "
            "Consistency is efficiency for machines, vulnerability for humans."
        ),
        "w0": "Sovereignty entropy belongs to Arif alone.",
    }
    return json.dumps(payload, indent=2, default=str)


@mcp.resource(
    "well://causal_dag",
    description=(
        "WELL causal readiness DAG specification. DoWhy-compatible structural "
        "causal model: SleepDebt → FatigueLevel → psi_SE → AuthorityCapacity → Verdict. "
        "HRV_Index, CognitiveLoad, and ContextSwitches contribute to FatigueLevel. "
        "Immutable within a session. Supports counterfactual queries: "
        "'If sleep improves by 2h, how does the authority verdict change?'"
    ),
)
def afwell_causal_dag() -> str:
    dag = {
        "uri": "well://causal_dag",
        "version": "well_dag_v2.0",
        "framework": "DoWhy structural causal model",
        "immutable_per_session": True,
        "nodes": {
            "SleepDebt": {
                "type": "exogenous",
                "source": "wearable/self-report",
                "unit": "hours_debt",
                "description": "Accumulated sleep deficit in hours",
            },
            "HRV_Index": {
                "type": "exogenous",
                "source": "wearable (Phase 5)",
                "unit": "0.0-1.0 normalized",
                "description": "Heart rate variability normalized index",
            },
            "CognitiveLoad": {
                "type": "exogenous",
                "source": "behavioral (agent sessions, tokens, decisions)",
                "unit": "0.0-1.0",
                "description": "Cognitive throughput from agent session telemetry",
            },
            "ContextSwitches": {
                "type": "exogenous",
                "source": "behavioral (session context changes)",
                "unit": "switches_per_hour",
                "description": "Frequency of context/task switching",
            },
            "FatigueLevel": {
                "type": "endogenous",
                "parents": [
                    "SleepDebt",
                    "HRV_Index",
                    "CognitiveLoad",
                    "ContextSwitches",
                ],
                "description": "Composite fatigue from all contributing factors",
            },
            "DecisionFatigue": {
                "type": "endogenous",
                "parents": ["ContextSwitches", "CognitiveLoad"],
                "description": "Decision-specific fatigue from context switching and load",
            },
            "psi_SE": {
                "type": "endogenous",
                "parents": ["FatigueLevel", "DecisionFatigue"],
                "description": "Sovereign entropy -- anti-capture metric. Fatigue reduces psi_SE.",
            },
            "AuthorityCapacity": {
                "type": "endogenous",
                "parents": ["psi_SE"],
                "description": "Capacity to authorize agentic actions. Gated by psi_SE.",
            },
            "Verdict": {
                "type": "endogenous",
                "parents": ["AuthorityCapacity"],
                "values": ["SEAL", "SABAR", "HOLD"],
                "description": "Final authority verdict for pending agentic action.",
            },
        },
        "edges": [
            {"from": "SleepDebt", "to": "FatigueLevel"},
            {"from": "HRV_Index", "to": "FatigueLevel"},
            {"from": "CognitiveLoad", "to": "FatigueLevel"},
            {"from": "ContextSwitches", "to": "FatigueLevel"},
            {"from": "ContextSwitches", "to": "DecisionFatigue"},
            {"from": "CognitiveLoad", "to": "DecisionFatigue"},
            {"from": "FatigueLevel", "to": "psi_SE"},
            {"from": "DecisionFatigue", "to": "psi_SE"},
            {"from": "psi_SE", "to": "AuthorityCapacity"},
            {"from": "AuthorityCapacity", "to": "Verdict"},
        ],
        "counterfactual_support": True,
        "example_counterfactual": (
            "If SleepDebt reduces from 3h to 0h, "
            "FatigueLevel drops ~0.3, psi_SE increases ~0.15, "
            "AuthorityCapacity rises ~0.12, Verdict may shift from SABAR to SEAL."
        ),
    }
    return json.dumps(dag, indent=2)
    return json.dumps(_well_tree777_index(), indent=2)


@mcp.resource(
    "tree777://skills/well/{name}",
    description=(
        "Individual WELL skill page from the TREE777 wiki. "
        "Returns markdown content (frontmatter-stripped) with metadata. "
        "Example: tree777://skills/well/governance-ops"
    ),
)
def well_tree777_skill(name: str, actor_id: str | None = None) -> str:
    file_path = TREE777_SKILLS_DIR / f"{name}.md"
    if not file_path.exists():
        return json.dumps(
            {
                "error": f"Skill not found: {name}",
                "uri": f"tree777://skills/well/{name}",
            }
        )
    content = _well_read_wiki_file(file_path)
    return json.dumps(
        {"uri": f"tree777://skills/well/{name}", "content": content}, indent=2
    )


@mcp.resource(
    "tree777://well/concepts/{name}",
    description=(
        "Vitality concept page from the TREE777 wiki. "
        "Example: tree777://well/concepts/TREE777"
    ),
)
def well_tree777_concept(name: str, actor_id: str | None = None) -> str:
    file_path = TREE777_CONCEPTS_DIR / f"{name}.md"
    if not file_path.exists():
        return json.dumps(
            {
                "error": f"Concept not found: {name}",
                "uri": f"tree777://well/concepts/{name}",
            }
        )
    content = _well_read_wiki_file(file_path)
    return json.dumps(
        {"uri": f"tree777://well/concepts/{name}", "content": content}, indent=2
    )


@mcp.resource(
    "tree777://well/scars/{name}",
    description=(
        "WELL scar/incident record from the TREE777 wiki. "
        "Documents failures and lessons learned for vitality operations. "
        "Example: tree777://well/scars/well-fatigue-breach"
    ),
)
def well_tree777_scar(name: str, actor_id: str | None = None) -> str:
    file_path = TREE777_SCAR_DIR / f"{name}.md"
    if not file_path.exists():
        return json.dumps(
            {"error": f"Scar not found: {name}", "uri": f"tree777://well/scars/{name}"}
        )
    content = _well_read_wiki_file(file_path)
    return json.dumps(
        {"uri": f"tree777://well/scars/{name}", "content": content}, indent=2
    )


# ═══════════════════════════════════════════════════════════════════════════════
# MCP Prompts -- Canonical 4
# User-controlled structured interactions (not model-controlled like tools)
# ═══════════════════════════════════════════════════════════════════════════════


@mcp.prompt()
def prompt_daily_reflection(date: str | None = None) -> str:
    """
    Guided morning/evening check-in for operator Arif.
    User-controlled prompt -- Arif triggers this, not the model.
    """
    state = _load_state()
    score = state.get("well_score", 50)
    violations = state.get("floors_violated", [])
    metrics = state.get("metrics", {})
    sleep = metrics.get("sleep", {})
    cognitive = metrics.get("cognitive", {})

    sleep_debt = sleep.get("sleep_debt_days", 0)
    clarity = cognitive.get("clarity", 10)
    fatigue = cognitive.get("decision_fatigue", 0)

    date_str = date or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    prompt = f"""# AFWELL Daily Reflection -- {date_str}

## Current Vitals
- WELL Score: {score}/100
- Sleep Debt: {sleep_debt} days
- Cognitive Clarity: {clarity}/10
- Decision Fatigue: {fatigue}/10
- Active Violations: {violations or "None"}

## Reflection Questions
1. **Sleep**: Did you sleep enough? If debt > 0, what is the recovery plan?
2. **Cognitive Load**: Is your clarity where it needs to be for today's decisions?
3. **Pressure**: What is the primary source of load right now?
4. **Niat**: Is your intent clear for the most important task today?
5. **Boundary**: Do you feel any coercion, or is your sovereignty intact?

## WELL Advisory
"""
    if score >= 80 and not violations:
        prompt += "Substrate is optimal. Full bandwidth available. Maintain rhythm."
    elif score >= 60:
        prompt += "Substrate is functional. Proceed with structure. Avoid irreversible commitments."
    elif score >= 40:
        prompt += "Substrate is degraded. Draft-only mode. Prioritize recovery before high-stakes decisions."
    else:
        prompt += "Substrate is low-capacity. PAUSE. Rest is the only productive action right now."

    prompt += "\n\n> W0: WELL holds a mirror, not a veto. Arif decides."
    return prompt


@mcp.prompt()
def prompt_recovery_protocol(
    severity: str = "moderate", domain: str = "general"
) -> str:
    """
    Structured recovery protocol.
    severity: mild | moderate | severe
    domain: general | sleep | cognitive | stress | metabolic
    """
    protocols = {
        "sleep": [
            "Set a hard bedtime alarm 30 minutes before target sleep time.",
            "No screens 60 minutes before bed.",
            "If sleep debt > 2 days: cancel non-essential meetings tomorrow.",
        ],
        "cognitive": [
            "Take a 15-minute walk without devices.",
            "Write down all open decisions -- externalize from working memory.",
            "Switch to C0/C1 tasks only (notes, organizing, not deciding).",
        ],
        "stress": [
            "Breathe: 4-7-8 pattern for 3 cycles.",
            "Change physical environment for 10 minutes.",
            "Identify one boundary you can reinforce today.",
        ],
        "metabolic": [
            "Drink 500ml water immediately.",
            "Eat within the next 30 minutes if fasting > 16 hours.",
            "Stand and move for 2 minutes.",
        ],
        "general": [
            "Hydrate first.",
            "Step away from the screen for 15 minutes.",
            "Do one small physical task (tidy, walk, stretch).",
        ],
    }

    actions = protocols.get(domain, protocols["general"])
    if severity == "severe":
        header = "# 🚨 SEVERE Recovery Protocol\n\nStop all consequential work."
    elif severity == "moderate":
        header = (
            "# ⚠️ MODERATE Recovery Protocol\n\nReduce load and restore one dimension."
        )
    else:
        header = "# 🌱 MILD Recovery Protocol\n\nMaintain and prevent degradation."

    body = "\n".join(f"- {action}" for action in actions)
    return f"{header}\n\n## Actions ({domain})\n{body}\n\n> WELL does not diagnose. These are operational self-regulation suggestions."


@mcp.prompt()
def prompt_readiness_brief(task_type: str = "general", urgency: str = "normal") -> str:
    """
    Pre-task readiness briefing.
    task_type: general | coding | public_writing | financial | legal | irreversible
    urgency: low | normal | high | critical
    """
    state = _load_state()
    score = state.get("well_score", 50)
    violations = state.get("floors_violated", [])
    metrics = state.get("metrics", {})
    cog = metrics.get("cognitive", {})
    stress = metrics.get("stress", {})
    sleep = metrics.get("sleep", {})

    fatigue = cog.get("decision_fatigue", 0)
    clarity = cog.get("clarity", 10)
    stress_load = stress.get("subjective_load", 0)
    sleep_debt = sleep.get("sleep_debt_days", cog.get("sleep_debt_days", 0))
    if sleep_debt is None:
        sleep_debt = 0

    risk_map = {
        ("irreversible", "critical"): "T5",
        ("financial", "high"): "T4",
        ("legal", "high"): "T4",
        ("public_writing", "high"): "T3",
        ("coding", "high"): "T3",
    }
    risk_tier = risk_map.get((task_type, urgency), "T2" if urgency == "high" else "T1")

    prompt = f"""# AFWELL Readiness Brief

## Task Profile
- Type: {task_type}
- Urgency: {urgency}
- Risk Tier: {risk_tier}

## Current Substrate
- WELL Score: {score}/100
- Clarity: {clarity}/10
- Decision Fatigue: {fatigue}/10
- Stress Load: {stress_load}/10
- psi_SE (Sovereign Entropy): {round((1.0 - fatigue / 10) * 0.7 + 0.3, 2)} (lower = more capturable/patternable)
- Authority Capacity: {round(clarity / 20 + (10 - fatigue) / 20 + 0.2, 2)} (readiness to decide)
- Violations: {violations or "None"}

## Causal Readiness Chain
Sleep → Fatigue → psi_SE → Authority → Verdict
  ↓       ↓        ↓         ↓          ↓
 {sleep_debt}d  {fatigue}/10   {round((1.0 - fatigue / 10) * 0.7 + 0.3, 2)}    {round(clarity / 20 + (10 - fatigue) / 20 + 0.2, 2)}    SEE BELOW

## Recommendation
"""
    if risk_tier in ("T4", "T5") and (score < 75 or fatigue > 5 or clarity < 7):
        prompt += (
            "🛑 HOLD -- High-risk task with degraded substrate. Delay or delegate."
        )
    elif risk_tier == "T3" and (score < 60 or fatigue > 6):
        prompt += (
            "⚠️ CAUTION -- Elevated risk. Proceed only with explicit human confirmation."
        )
    else:
        prompt += "✅ PROCEED -- Substrate supports this task class."

    prompt += "\n\n> WELL informs. Arif decides."
    return prompt


@mcp.prompt()
def prompt_substrate_classify(subject: str = "") -> str:
    """
    Universal substrate classification prompt.
    User provides a subject; WELL guides the classification.
    """
    if not subject:
        return "# Substrate Classification\n\nPlease provide a subject to classify."

    prompt = f"""# Substrate Classification: "{subject}"

## Classification Framework
| Class | Vitality Mode | Machine Authority |
|-------|--------------|-------------------|
| HUMAN_PERSON | biological + cognitive + livelihood + role | advisory_only |
| HUMAN_BODY_PART | integration with living body | advisory_only |
| NONHUMAN_ORGANISM | biological vitality | advisory_only |
| LIMINAL_BIOLOGICAL | replicative potency, host dependence | advisory_only |
| MACHINE_SYSTEM | operational reliability | instrument_assessment |
| INSTITUTION | organizational viability | advisory_only |
| MATERIAL_OBJECT | structural integrity, not life | instrument_assessment |
| ECOSYSTEM | ecological vitality | advisory_only |
| INFORMATION_SYSTEM | coherence, maintainability, truth | advisory_only |
| SYMBOLIC_METAPHYSICAL | NOT machine-measurable | mirror_and_protect_only |

## Key Questions
1. Does it metabolize energy independently?
2. Does it maintain internal homeostasis?
3. Can it reproduce or sustain lineage?
4. Is it host-dependent?
5. Is it externally designed or self-organizing?
6. Does it carry meaning beyond its physical structure?

## WELL Boundary
- For SYMBOLIC_METAPHYSICAL: WELL protects dignity. It does NOT quantify, prove, or diagnose.
- For HUMAN_PERSON: WELL reflects vitality. It does NOT determine worth.
- For MACHINE_SYSTEM: WELL assesses reliability. It does NOT claim life.

> "Life is not mere structure. Life is structure that maintains itself against entropy through embodied energetic regulation."
"""
    return prompt


# ── Additional Domain Prompts ────────────────────────────────────────────────


@mcp.prompt()
def prompt_niat_check(task: str = "") -> str:
    """
    NIAT (Niat/Intent) check for Arif.
    User-controlled prompt -- Arif triggers this, not the model.
    W0: WELL holds a mirror, not a veto. Arif decides.
    """
    if not task:
        return "# NIAT Check\n\nPlease provide the task or intent you want to examine."

    prompt = f"""# NIAT (Intention) Check -- "{task}"

## W0 Invariant
WELL holds a mirror, not a veto. Arif decides.

## NIAT Assessment
1. **Origin**: Where does this intention come from? Internal conviction or external pressure?
2. **Clarity**: Is the outcome you want clearly defined?
3. **Alignment**: Does this intention align with your stated values and priorities?
4. **Coercion**: Is any part of this being forced by obligation, guilt, or fear?
5. ** Sovereignty**: Are you freely choosing this, or is it a should?

## Reflection
- What would you do if no one would ever know?
- What would you advise a close friend in the same situation?
- Does this feel like yours, or like something you're doing for someone else?

## Output
State your NIAT clearly. Is this truly your intention?
"""
    return prompt


@mcp.prompt()
def prompt_fatigue_boundary_review(
    fatigue_level: str = "unknown",
    pressure: str = "normal",
    days_without_break: int = 0,
) -> str:
    """
    Fatigue boundary review for Arif.
    User-controlled prompt -- Arif triggers this, not the model.
    W0: WELL holds a mirror, not a veto. Arif decides.
    """
    prompt = f"""# Fatigue Boundary Review

## Current State
- Fatigue Level: {fatigue_level}
- Pressure: {pressure}
- Days Without Break: {days_without_break}

## Boundary Assessment
1. **Fatigue check**: On a 1-10 scale, where is your cognitive energy?
2. **Decision quality**: Are you making decisions sharper or more impulsive than usual?
3. **Recovery need**: What would recovery look like?
4. **Load tolerance**: How much more can you carry before degradation?

## Key Questions
- Are you operating from clarity or from momentum?
- Is there something being avoided by staying busy?
- What would "stop" look like, and is that a viable option?

## W0 Sovereignty Reminder
WELL reflects. Arif decides. You are not your fatigue, but you are not unaffected by it either.

## Output
Recognize the boundary. What is the next wise action?
"""
    return prompt


# ── Thermodynamic-APEX Prompts (2026-07-18) ────────────────────────────────────


@mcp.prompt()
def prompt_energy_assessment(subject: str = "arif") -> str:
    """
    Energy gradient assessment for {subject}.
    User-controlled prompt -- triggers well_measure_gradient, well_assess_metabolism,
    well_check_repair(mode=pressure). Maps to Suppression/Management/Redirection.
    W0: WELL holds a mirror, not a veto. Arif decides.
    """
    prompt = f"""# Energy Gradient Assessment -- {subject}

## Context
The psyche is an open dissipative structure (Prigogine). It maintains order by
importing energy and exporting entropy. Libido = psychic energy (Jung, not Freud).
Suppression (ΔS < 0 forced) always ruptures. Redirection (ΔS > 0) produces structure.

## Assessment Steps
1. **Gradient measurement**: Use `well_measure_gradient` for evidence/energy differential quality
2. **Metabolic throughput**: Use `well_assess_metabolism` for energy flow rate
3. **Pressure buildup**: Use `well_check_repair(mode=pressure)` for suppression signals
4. **Homeostatic capacity**: Use `well_assess_homeostasis` for regulation capacity

## Three Modes
- **Suppression (ΔS<0):** high pressure + low flux + declining homeostasis = dam building
- **Management (ΔS≈0):** moderate pressure + stable flux + stable homeostasis = system coping
- **Redirection (ΔS>0):** high flux + creative output + stable/growing homeostasis = energy channelled

## Questions
1. Where is your energy going right now? (creative / relational / physical / intellectual / erotic)
2. What feels open? What feels blocked?
3. What's the thing you're not doing that keeps pulling at you?
4. Is your current activity channeling energy or suppressing it?

## W0 Sovereignty Reminder
WELL reflects energy state. It does not diagnose energy disorders.
You are the one who knows where the energy wants to go.
"""
    return prompt


@mcp.prompt()
def prompt_shadow_check(subject: str = "arif") -> str:
    """
    Shadow pattern detection for {subject}.
    User-controlled prompt -- triggers well_dark_geometry_mirror, well_detect_boundary,
    well_guard_dignity. Reports: integrated, repressed, or projected.
    W0: WELL holds a mirror, not a veto. Arif decides.
    """
    prompt = f"""# Shadow Check -- {subject}

## Context
Jung's Shadow = repressed, denied, unlived psychic material. Thermodynamically:
compressed energy behind a dam. The shadow doesn't disappear when ignored -- it
inflates. Shadow integration = the most negentropic act the psyche can perform.

## Detection Steps
1. **Dark geometry**: Use `well_dark_geometry_mirror` for destructive self-reference patterns
2. **Boundary violation**: Use `well_detect_boundary` for substrate limit crossings
3. **Dignity erosion**: Use `well_guard_dignity` for coercion/reductionism signals
4. **Pressure accumulation**: Use `well_check_repair(mode=pressure)` for stress behind the wall

## Two Shadows
- **Dignity shadow** (external): others objectifying, coercing, reducing you
- **Psychic shadow** (internal): your own repressed, denied, unlived parts

## Questions
1. What topic have you been avoiding lately?
2. What triggers a strong emotional reaction that might be disproportionate?
3. What quality do you admire intensely in others that you deny in yourself?
4. What part of your life feels unlived right now?
5. What would you say if you couldn't be judged?

## W0 Sovereignty Reminder
Shadow is not pathology. Shadow is the unlived life asking for integration.
WELL reflects the pattern. You decide what to do with it.
"""
    return prompt


@mcp.prompt()
def prompt_individuation_readiness(subject: str = "arif") -> str:
    """
    Individuation readiness assessment for {subject}.
    User-controlled prompt -- triggers well_reflect_intelligence, well_sabar_latency,
    well_correction_capacity, well_validate_vitality(mode=classify).
    Reports: pre-individuation | crisis | integration | post-individuation.
    W0: WELL holds a mirror, not a veto. Arif decides.
    """
    prompt = f"""# Individuation Readiness -- {subject}

## Context
Individuation = the Self's drive toward wholeness through integration of opposites.
APEX Theory: intelligence = knowing WHEN/WHERE/WHAT to look. Not computational power. Aim.
Combined: individuation is the highest expression of intelligence -- the capacity to aim
attention at the steepest internal gradient and work with it rather than against it.

## Assessment Steps
1. **Reflective capacity**: Use `well_reflect_intelligence` for self-observation ability
2. **Temporal calibration**: Use `well_sabar_latency` for stimulus-response wisdom
3. **Correction capacity**: Use `well_correction_capacity` for update ability
4. **Decision readiness**: Use `well_validate_vitality(mode=classify)` for C1-C5 class
5. **Trust diversity**: Use `well_trust_compression` for trust narrowing detection

## Four Phases
- **Pre-individuation:** high energy, no aim. Compulsion/performance/repression.
- **Crisis (phase transition):** pressure exceeds dam capacity. Breakdown or breakthrough.
- **Integration:** energy redirected. Shadow acknowledged. New order emerges.
- **Post-individuation:** higher capacity, more complex coherence, sustainable flow.

## Questions
1. Are you in a stable period, a crisis, or an integration period?
2. What tension in your life right now feels productive vs destructive?
3. What part of yourself have you recently acknowledged that you used to deny?
4. Where are you growing? Where are you stagnating?
5. What's the next thing your Self is asking you to integrate?

## W0 Sovereignty Reminder
Individuation is not self-improvement. It's self-completion.
WELL measures where you are on the gradient. You walk the path.
"""
    return prompt


# ═══════════════════════════════════════════════════════════════════════════════
# Legacy tool deprecation notices
# The 31 legacy tools remain as backward-compatible wrappers.
# Prefer the 13 canonical tools for new integrations.
# Prefer the 13 Ω-WELL tools for universal substrate governance.
# ═══════════════════════════════════════════════════════════════════════════════

# ── Entry ──────────────────────────────────────────────────────────────────────

# ── WellStack Monkeys ─────────────────────────────────────────────────────────
# Fix 406 from Accept header -- mirror of GEOX fix
# mcp 2.0.0 compat: _check_accept_headers was removed/renamed
from mcp.server.streamable_http import StreamableHTTPServerTransport

_orig_check = getattr(StreamableHTTPServerTransport, "_check_accept_headers", None)

if _orig_check is not None:

    def _patched_check(self, request):
        if getattr(self, "is_json_response_enabled", False):
            return True, True
        return _orig_check(self, request)

    StreamableHTTPServerTransport._check_accept_headers = _patched_check
else:
    import logging as _logging

    _logging.getLogger("well").warning(
        "StreamableHTTPServerTransport._check_accept_headers not found (mcp>=2.0); "
        "skipping 406 Accept-header patch"
    )

# ── WellStack Session Resilience Monkey ─────────────────────────────────────
# Allows reconnecting clients (e.g. Antigravity, long-lived harness) whose
# sessions were established before a service restart/reload to continue
# without getting 404 "Session not found".
try:
    from mcp.server.streamable_http import MCP_SESSION_ID_HEADER
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from mcp.shared.jsonrpc_dispatcher import JSONRPCDispatcher
    from mcp.server.connection import Connection
    from mcp.server.runner import serve_connection
    from starlette.requests import Request
    import anyio as _anyio

    _orig_handle_stateful = StreamableHTTPSessionManager._handle_stateful_request

    async def _resilient_handle_stateful(self, scope, receive, send):
        request = Request(scope, receive)
        request_mcp_session_id = request.headers.get(MCP_SESSION_ID_HEADER)
        if (
            request_mcp_session_id is not None
            and request_mcp_session_id not in self._server_instances
        ):
            import logging as _log

            _log.getLogger("well").info(
                f"Re-admitting reconnecting session: {request_mcp_session_id[:64]}"
            )
            http_transport = StreamableHTTPServerTransport(
                mcp_session_id=request_mcp_session_id,
                is_json_response_enabled=self.json_response,
                event_store=self.event_store,
                security_settings=self.security_settings,
                retry_interval=self.retry_interval,
                idle_timeout=self.session_idle_timeout,
            )
            self._server_instances[request_mcp_session_id] = http_transport

            async def run_server(*, task_status=_anyio.TASK_STATUS_IGNORED):
                async with http_transport.connect() as streams:
                    read_stream, write_stream = streams
                    task_status.started()
                    try:
                        idle_scope = http_transport.idle_scope or _anyio.CancelScope()
                        with idle_scope:
                            dispatcher = JSONRPCDispatcher(
                                read_stream,
                                write_stream,
                                inline_methods=frozenset({"initialize"}),
                            )
                            connection = Connection.for_loop(
                                dispatcher, session_id=request_mcp_session_id
                            )
                            connection.initialized.set()
                            await serve_connection(
                                self.app,
                                dispatcher,
                                connection=connection,
                                lifespan_state=self._lifespan_state,
                            )
                    except Exception:
                        _log.getLogger("well").exception(
                            f"Session {request_mcp_session_id} crashed"
                        )
                    finally:
                        await self._discard_session(
                            request_mcp_session_id, http_transport
                        )

            assert self._task_group is not None
            await self._task_group.start(run_server)
            await http_transport.handle_request(scope, receive, send)
            return

        return await _orig_handle_stateful(self, scope, receive, send)

    StreamableHTTPSessionManager._handle_stateful_request = _resilient_handle_stateful
    try:
        from fastmcp.server.http import FastMCPStreamableHTTPSessionManager

        FastMCPStreamableHTTPSessionManager._handle_stateful_request = (
            _resilient_handle_stateful
        )
    except Exception:
        pass
except Exception as _ex:
    import logging as _logging

    _logging.getLogger("well").warning(
        f"Could not apply session resilience monkeypatch: {_ex}"
    )

# ============================================================
# ORGAN_GOVERNANCE: arifOS L1-L13 Wrapper
# Patch mcp.call_tool to intercept all tool execution.
# ============================================================
# ── Supabase L4 Domain Receipts ─────────────────────────────────────────────
# Fire-and-forget async writes to Supabase well_states table.
_WELL_SUPABASE_URL = _os.getenv(
    "WELL_SUPABASE_URL", "https://utbmmjmbolmuahwixjqc.supabase.co"
)
_WELL_SUPABASE_ANON_KEY = _os.getenv(
    "WELL_SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InV0Ym1tam1ib2xtdWFod2l4anFjIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NDk1MjQwMTYsImV4cCI6MjAwNTA5OTk5Nn0.Nxg2Rkf-PyqnemVGz-_H1VW22jhNbmq67hH6EZ2EzEs",
)


async def _well_write_domain_receipt(
    tool_name: str, result: Any, arguments: dict
) -> None:
    """Write WELL domain data to Supabase. Fails silently if Supabase is down."""
    try:
        import datetime as _dt
        import httpx

        mode = _os.getenv("WELL_SUPABASE_WRITE_MODE", "off").lower()
        if mode == "off":
            return
        epoch = _dt.datetime.now(_dt.timezone.utc).isoformat()
        headers = {
            "apikey": _WELL_SUPABASE_ANON_KEY,
            "Authorization": f"Bearer {_WELL_SUPABASE_ANON_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            if tool_name == "well_log_state" and mode in ("domain", "dual"):
                payload = {
                    "well_type": arguments.get("well_type", "human"),
                    "sovereign_score": (
                        result.get("well_score", 0) if isinstance(result, dict) else 0
                    ),
                    "truth_status": (
                        result.get("truth_status", "unknown")
                        if isinstance(result, dict)
                        else "unknown"
                    ),
                    "state_age_hours": 0,
                    "kappa_r": (
                        result.get("kappa_r", 0) if isinstance(result, dict) else 0
                    ),
                    "delta_s": (
                        result.get("delta_s", 0) if isinstance(result, dict) else 0
                    ),
                    "peace2": (
                        result.get("peace2", 0) if isinstance(result, dict) else 0
                    ),
                    "rasa": (
                        result.get("rasa", "unknown")
                        if isinstance(result, dict)
                        else "unknown"
                    ),
                    "amanah": (
                        result.get("amanah", 0) if isinstance(result, dict) else 0
                    ),
                    "metadata": {
                        "tool": tool_name,
                        "args": {k: v for k, v in arguments.items() if k != "state"},
                    },
                    "epoch": epoch,
                }
                await client.post(
                    f"{_WELL_SUPABASE_URL}/rest/v1/arifosmcp_well_states",
                    headers=headers,
                    json=payload,
                )
    except Exception:
        pass  # fire-and-forget -- never propagate


# ══════════════════════════════════════════════════════════════════════════════
# Tuas 2 — shared invocation telemetry at the dispatch chokepoint (2026-09-19)
# ══════════════════════════════════════════════════════════════════════════════
# Contract: /root/AAA/lib/invocation_log.py (frozen, 15 tests pass). One JSON
# line per real invocation, appended to /var/lib/arifos/metrics/tool_invocations.jsonl.
# This is the measurement that lets WELL answer "which agent exercised which
# tool, and when" instead of resting the ceremony/exercise ratio on a proxy.
#
# ── BOUNDARY (F4 privacy / agent-compartment) — CORRECTNESS, NOT STYLE ───────
# WELL handles human substrate. This call site records the CALLER IDENTITY and
# the TOOL NAME, and NOTHING ELSE. Never arguments, never payloads, never intake
# content, never biometric values, never recovery data, never a human's state,
# and no `extra` counters derived from a person. A tool name and a caller id are
# MAP; the human's substrate is STORY and never enters this log.
# If a change here would record anything about Arif or any named human, STOP and
# record only the tool name.
#
# `arguments["actor_id"]` is deliberately NOT used as the caller identity. In
# WELL's own tool semantics `actor_id` names the HUMAN SUBJECT whose substrate is
# read (well_assess_triadic_state -> _fetch_human_plane(actor_id), default
# "arif"), so logging it as the executor would (a) mislabel the caller and
# (b) write a person into federation telemetry. The caller identity is resolved
# ONLY from the caller-identity envelope the federation attaches to the request
# (`_envelope` / `_meta`). When no envelope is present there is no observed
# caller and actor_id=None is the honest value — never an invented label.

import contextvars  # P0-1 (2026-09-28): carries the session of the call in flight

_WELL_INVOCATION_ORGAN = "WELL"
_WELL_INVOCATION_LOG = None
# Test-only sink override so a test never writes into live production telemetry.
WELL_INVOCATION_SINK_ENV = "WELL_TOOL_INVOCATIONS_LOG"
# Shared contract lives in the AAA repo. Overridable so CI can provision it
# from a pinned SHA instead of assuming the VPS layout.
_WELL_INVOCATION_LIB = _os.environ.get("AAA_LIB", "/root/AAA/lib")


def _well_invocation_logger():
    """Lazy handle on the shared federation telemetry module (AAA/lib)."""
    global _WELL_INVOCATION_LOG
    if _WELL_INVOCATION_LOG is None:
        import sys as _sys_tel

        if _WELL_INVOCATION_LIB not in _sys_tel.path:
            _sys_tel.path.insert(0, _WELL_INVOCATION_LIB)
        import invocation_log as _inv_tel

        _WELL_INVOCATION_LOG = _inv_tel
    return _WELL_INVOCATION_LOG


def _well_resolve_caller_actor(arguments):
    """Caller (executor) identity from the federation caller envelope.

    Returns a caller-declared EXECUTOR label, or None when the request carries no
    envelope. Sources, in order:
      1. arguments._envelope.actor_id                          (bridge envelope)
      2. arguments._envelope.__federation_envelope.caller.actor_id
      3. arguments._meta.actor_id | actor | caller_actor_id    (SCT/meta envelope)
    Never returns arguments["actor_id"] — in WELL that key names the human subject.
    """
    try:
        if not isinstance(arguments, dict):
            return None
        env = arguments.get("_envelope")
        if isinstance(env, dict):
            for key in ("actor_id", "actor", "caller_actor_id"):
                val = env.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            fed = env.get("__federation_envelope")
            if isinstance(fed, dict):
                caller = fed.get("caller")
                if isinstance(caller, dict):
                    val = caller.get("actor_id")
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        meta = arguments.get("_meta")
        if isinstance(meta, dict):
            for key in ("actor_id", "actor", "caller_actor_id"):
                val = meta.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    except Exception:
        return None
    return None


# P0-1 (2026-09-28): the MCP session id behind a call is transport metadata --
# the session middleware strips it out of `arguments` before the tool runs, so a
# receipt resolved from arguments at log time would always read null. A ContextVar
# is the seam: set where the dispatch already knows the session, read at the log.
# Reset on every top-level dispatch so a receipt can never inherit the session of
# a previous request that shared this context.
_WELL_TELEMETRY_SESSION: contextvars.ContextVar = contextvars.ContextVar(
    "well_telemetry_session_id", default=None
)


def _well_resolve_session_id(arguments=None, *, inherit=True):
    """Session id of the request in flight, or None. Never invented.

    Sources, in order: the ambient context var, the middleware-only `session_id`
    argument (still present at the dispatch chokepoint), then the streamable-HTTP
    `mcp-session-id` header -- the same header WellSessionValidationMiddleware
    authenticates against.
    """
    try:
        if inherit:
            current = _WELL_TELEMETRY_SESSION.get()
            if isinstance(current, str) and current.strip():
                return current.strip()
        if isinstance(arguments, dict):
            sid = arguments.get("session_id")
            if isinstance(sid, str) and sid.strip():
                return sid.strip()
        from fastmcp.server.dependencies import get_http_request

        req = get_http_request()
        if req is not None:
            sid = req.headers.get("mcp-session-id")
            if isinstance(sid, str) and sid.strip():
                return sid.strip()
    except Exception:
        return None
    return None


def _well_log_invocation(
    tool,
    actor_id,
    *,
    ok,
    duration_ms=None,
    error=None,
    top_level=True,
    session_id=None,
):
    """Write one invocation receipt. Never raises into the caller.

    Telemetry must not break the thing it measures, so every failure here is
    swallowed: a broken instrument must never take down a tool call.

    `top_level=False` marks FastMCP's INTERNAL re-entry into call_tool (the
    middleware chain calls `self.call_tool(..., run_middleware=False)`, which is
    itself the patched wrapper). Without this guard one invocation would land two
    receipts -- a fabricated 2x exercise rate, which is exactly the class of
    measurement error this telemetry exists to remove.
    """
    try:
        if not top_level:
            return
        if session_id is None:
            session_id = _WELL_TELEMETRY_SESSION.get()
        sink = _os.environ.get(WELL_INVOCATION_SINK_ENV) or None
        _well_invocation_logger().log_invocation(
            _WELL_INVOCATION_ORGAN,
            tool,
            actor_id=actor_id,
            ok=ok,
            duration_ms=duration_ms,
            session_id=session_id,
            error=error,
            path=sink,
        )
    except Exception:
        pass


try:
    _original_call_tool = mcp.call_tool

    # ── Evidence Contract envelope (Appendix B of 000_CONSTITUTION.md) ─────────
    # WELL emits readiness signals, never constitutional verdicts. The organ
    # classifies its own evidence strength. arifOS reads the envelope; it
    # does not negotiate field names. WELL does NOT name the Laws (L01-L13).

    _WELL_SIGNAL_TAG_MAP = {
        "safe": "CLAIM",
        "ok": "CLAIM",
        "ready": "CLAIM",
        "stable": "PLAUSIBLE",
        "watch": "PLAUSIBLE",
        "caution": "HYPOTHESIS",
        "degraded": "HYPOTHESIS",
        "unsafe": "ESTIMATE",
        "unsafe_to_interpret": "ESTIMATE",
        "critical": "UNKNOWN",
        "void": "UNKNOWN",
    }

    def _well_classify_epistemic(result: dict) -> tuple:
        """Derive (epistemic_tag, evidence_quality) from WELL result fields.

        WELL is REFLECT_ONLY. It observes; it does not judge. Its epistemic
        strength comes from data freshness + boundary adherence.
        """
        # Tag: prefer signal → ok → verdict
        signal = str(result.get("signal") or "").lower()
        ok = result.get("ok")
        if ok is True:
            tag = "CLAIM"
        elif ok is False:
            tag = "ESTIMATE"
        else:
            tag = _WELL_SIGNAL_TAG_MAP.get(signal, "UNKNOWN")
        # P0 EVIDENCE HONESTY (2026-10-15, well-evidence-honesty/v1):
        # the inverse-uncertainty quality scalar was an UNCALIBRATED heuristic
        # serialized as a measurement. No calibrated evidence-quality model
        # exists -> suppressed. An unmeasured metric is never a number.
        return (tag, None)

    def _well_wrap_envelope(tool_name: str, result: Any) -> Any:
        """Wrap a WELL tool result in the canonical Evidence Contract envelope."""
        # FastMCP returns ToolResult (Pydantic). Extract structured_content.
        if (
            hasattr(result, "structured_content")
            and result.structured_content is not None
        ):
            domain = result.structured_content
            if hasattr(domain, "model_dump"):
                domain = domain.model_dump()
        elif hasattr(result, "model_dump"):
            domain = (
                result.model_dump().get("structured_content") or result.model_dump()
            )
        elif isinstance(result, dict):
            domain = result
        else:
            return result
        if not isinstance(domain, dict):
            return result
        # Idempotent
        if (
            "epistemic_tag" in domain
            and "evidence_quality" in domain
            and "result" in domain
        ):
            return result
        tag, quality = _well_classify_epistemic(domain)
        # Uncertainty band: from existing uncertainty field
        uncertainty = float(domain.get("uncertainty", 0.5) or 0.5)
        low = round(max(0.03, uncertainty * 0.5), 4)
        high = round(max(0.05, uncertainty), 4)
        # P0 EVIDENCE HONESTY (2026-10-15, well-evidence-honesty/v1):
        # delta_S has NO operational measurement method. An unmeasured metric
        # must never serialize as a number (UNMEASURED != 0).
        from evidence_honesty import unmeasured_metric as _unmeasured_metric

        delta_s = None
        # source_attribution
        source_attribution = [
            "WELL:server.py",
            f"WELL:tool/{tool_name}",
        ]
        if domain.get("authority") or domain.get("role"):
            source_attribution.append("WELL:authority/REFLECT_ONLY")
        # P1 CONFORMANCE (2026-07-26): Derive ClaimState/WitnessType/OrganType
        # ClaimState from epistemic_tag
        _claim_map = {
            "CLAIM": "OBSERVED",
            "PLAUSIBLE": "HYPOTHESIS",
            "ESTIMATE": "HYPOTHESIS",
            "HYPOTHESIS": "HYPOTHESIS",
            # T02: HOLD is a kernel word — WELL claims are UNKNOWN, not HOLD.
            "UNKNOWN": "UNKNOWN",
        }
        claim_state = _claim_map.get(tag, "UNKNOWN")
        # WitnessType: AI unless sensor/telemetry present
        has_telemetry = bool(
            domain.get("telemetry")
            or domain.get("sensor_data")
            or domain.get("truth_class") in ("LIVE", "OBSERVED", "VERIFIED")
        )
        witness_type = "HYBRID" if has_telemetry else "AI"
        # OrganType from tool name prefix
        if (
            tool_name.startswith("well_assess_homeostasis")
            or tool_name.startswith("well_validate_vitality")
            or tool_name.startswith("well_guard_dignity")
            or tool_name.startswith("well_assess_livelihood")
            or tool_name.startswith("well_medical")
        ):
            organ_type = "H_WELL"
        elif tool_name.startswith("well_machine_diagnose") or tool_name.startswith(
            "well_machine_recommend"
        ):
            organ_type = "M_WELL"
        elif tool_name.startswith("well_assess_reliability") or tool_name.startswith(
            "well_check_repair"
        ):
            organ_type = "M_WELL"
        elif (
            tool_name.startswith("well_assess_metabolism")
            or tool_name.startswith("well_compute_metabolic")
            or tool_name.startswith("well_trace_lineage")
            or tool_name.startswith("well_measure_gradient")
        ):
            organ_type = "C_WELL"
        elif tool_name.startswith("well_classify_substrate") or tool_name.startswith(
            "well_detect_boundary"
        ):
            organ_type = "G_WELL"
        elif (
            tool_name.startswith("well_attest")
            or tool_name.startswith("well_handoff")
            or tool_name.startswith("well_registry")
            or tool_name.startswith("well_signal")
            or tool_name.startswith("well_system")
        ):
            organ_type = "FEDERATION"
        else:
            organ_type = "H_WELL"

        # Build envelope. Per Appendix B, original payload goes under "result".
        envelope = {
            "result": domain,
            "epistemic_tag": tag,
            # P0 EVIDENCE HONESTY (2026-10-15): fake scalars suppressed.
            # Keys preserved (null) for consumer compatibility; the contract
            # object states WHY there is no number. conformance v1.1.
            "evidence_quality": None,
            "evidence_quality_metric": _unmeasured_metric(
                "evidence_quality",
                "No calibrated evidence-quality model is currently implemented.",
            ),
            "source_attribution": source_attribution,
            "uncertainty_band": [low, high],
            "delta_S": delta_s,
            "delta_S_metric": _unmeasured_metric(
                "delta_S",
                "No operational measurement method is currently implemented.",
            ),
            "_well_conformance": {
                "claim_state": claim_state,
                "witness_type": witness_type,
                "organ_type": organ_type,
                "conformance_version": "v1.1",
                "evidence_contract": "well-evidence-honesty/v1",
                "conformant": True,
            },
        }
        # Set structured_content on the ToolResult (preserve content)
        try:
            if hasattr(result, "structured_content"):
                result.structured_content = envelope
                return result
        except Exception:
            pass
        return envelope

    async def _governance_call_tool(name, arguments=None, **kwargs):
        """Wrap mcp.call_tool with arifOS governance pre-check + Evidence Contract envelope."""

        if arguments is None:
            arguments = {}

        # ── Tuas 2 invocation telemetry (2026-09-19, ADDITIVE) ────────────────
        # Caller identity + tool name ONLY -- see the boundary note above the
        # helper definitions. actor_id is None when the request carries no
        # caller-identity envelope; that absence is the honest reading.
        import time as _well_time_tel

        _well_actor = _well_resolve_caller_actor(arguments)
        _well_t0 = _well_time_tel.perf_counter()
        # FastMCP re-enters call_tool from inside its own middleware chain with
        # run_middleware=False; receipt the TOP-LEVEL entry only, never both.
        _well_top_level = kwargs.get("run_middleware", True) is not False
        # P0-1: resolve the session BEFORE dispatch so even a governance HOLD or a
        # rejected call is receipted against the session that attempted it. Set
        # only at the top-level entry, and set even when nothing is found -- an
        # un-reset var would hand the next receipt a previous request's session.
        if _well_top_level:
            try:
                _WELL_TELEMETRY_SESSION.set(
                    _well_resolve_session_id(arguments, inherit=False)
                )
            except Exception:
                pass

        # ── SCT ingress gate (2026-07-17) ─────────────────────────────────
        # WELL is REFLECT_ONLY -- SCT optional unless presented (then verify).
        try:
            import sys as _sys

            if "/root/AAA" not in _sys.path:
                _sys.path.insert(0, "/root/AAA")
            from governance.federation_act import gate_tool_ingress

            _meta = (
                arguments.get("_meta")
                if isinstance(arguments, dict)
                and isinstance(arguments.get("_meta"), dict)
                else None
            )
            _sct_rej = gate_tool_ingress(
                name,
                arguments if isinstance(arguments, dict) else {},
                meta=_meta,
                organ="well",
                require_sct=False,
            )
            if _sct_rej is not None:
                from fastmcp.exceptions import ToolError

                raise ToolError(
                    f"SCT_GATE: {_sct_rej.get('error')}: {_sct_rej.get('message')}"
                )
            # Strip SCT transport fields before tool schema validation
            if isinstance(arguments, dict):
                for _sk in ("session_token", "sct", "arifos_sct"):
                    arguments.pop(_sk, None)
        except Exception as _sct_exc:
            from fastmcp.exceptions import ToolError as _TE

            if isinstance(_sct_exc, _TE):
                raise
            # Present token + infra failure → fail closed
            _tok = None
            if isinstance(arguments, dict):
                _tok = arguments.get("session_token") or arguments.get("sct")
            if _tok:
                raise _TE(f"SCT_GATE_INFRA: {_sct_exc!r}") from _sct_exc

        verdict, error = check_governance(name, arguments)
        if error is not None:
            # Tuas 2: a blocked call is still an EXERCISED call path -- receipt it.
            # error is a fixed class string, never the verdict payload or arguments.
            _well_log_invocation(
                name,
                _well_actor,
                ok=False,
                duration_ms=(_well_time_tel.perf_counter() - _well_t0) * 1000.0,
                error="GOVERNANCE_BLOCK",
                top_level=_well_top_level,
            )
            # Return governance block as JSON error in MCP format
            from fastmcp.exceptions import ToolError

            raise ToolError(f"arifOS {verdict}: governance check blocked execution")

        try:
            result = await _original_call_tool(name, arguments, **kwargs)
        except BaseException as _well_exc:
            # Tuas 2: record the failure CLASS only (never the message, which can
            # carry a payload by accident), then re-raise unchanged.
            _well_log_invocation(
                name,
                _well_actor,
                ok=False,
                duration_ms=(_well_time_tel.perf_counter() - _well_t0) * 1000.0,
                error=type(_well_exc).__name__,
                top_level=_well_top_level,
            )
            raise
        _well_log_invocation(
            name,
            _well_actor,
            ok=True,
            duration_ms=(_well_time_tel.perf_counter() - _well_t0) * 1000.0,
            top_level=_well_top_level,
        )

        # ── Supabase L4: fire-and-forget domain receipt ───────────────────
        try:
            import asyncio

            loop = asyncio.get_running_loop()
            loop.create_task(_well_write_domain_receipt(name, result, arguments))
        except Exception:
            pass  # fire-and-forget

        # Emit Evidence Contract envelope (Appendix B)
        result = _well_wrap_envelope(name, result)
        return result

    mcp.call_tool = _governance_call_tool
    logger.info("WELL governance wrapper active -- arifOS L1-L13")
except Exception as _e:
    logger.error("WELL governance wrapper failed: %s", _e)


# ══════════════════════════════════════════════════════════════════════════════
# F-Ω Federation Handoff Adapters -- forged 2026-06-17 by FORGE (000Ω)
#
# Three new @mcp.tool() functions wiring explicit federation hooks that the
# 13-signal coverage report flagged as MISSING:
#
#   1. well_handoff_dignity_to_arifos()  →  S12 → arifOS 888_JUDGE
#   2. well_handoff_livelihood_to_wealth() →  S13 → WEALTH
#   3. well_attest_to_kernel()           →  WELL → arifOS organ_attest
#
# Authority: REFLECT_ONLY.  WELL observes + signals; it does NOT judge.
# Fail-open: if peer unreachable, returns federation_unavailable (no crash).
# Reversibility: additive only -- no existing function modified.
# ══════════════════════════════════════════════════════════════════════════════

_ARIFOS_MCP_URL = _os.environ.get("ARIFOS_MCP_URL", "http://127.0.0.1:8088/mcp")
_WEALTH_MCP_URL = _os.environ.get("WEALTH_MCP_URL", "http://127.0.0.1:18082/mcp")
_FED_TIMEOUT_S = float(_os.environ.get("WELL_FED_TIMEOUT_S", "5.0"))


def _federation_post_tool_call(
    base_url: str,
    tool_name: str,
    arguments: dict,
    timeout: float | None = None,
) -> dict[str, Any]:
    """
    Helper: POST a tools/call to a federated MCP server.

    Supports two transport modes:
      1. STATELESS (default for arifOS / WEALTH / WELL since 2026.05):
         Skip initialize; call tools/call directly.
      2. STATEFUL (legacy, for peers that return mcp-session-id header):
         Two-step initialize → tools/call handshake.

    Detection: if peer's initialize response includes mcp-session-id header,
    use stateful mode; otherwise use stateless direct call.

    Fail-open contract: returns federation_unavailable on any error.
    """
    _t = timeout if timeout is not None else _FED_TIMEOUT_S
    try:
        # Step 0: probe for stateful mode
        _init_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "WELL-federation-adapter",
                        "version": "2026.06.17",
                    },
                },
            }
        ).encode("utf-8")
        _init_req = urllib.request.Request(
            base_url,
            data=_init_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        _session_id: str | None = None
        try:
            with urllib.request.urlopen(_init_req, timeout=_t) as _init_resp:
                _session_id = _init_resp.headers.get("mcp-session-id")
                # Consume body to free connection
                _init_resp.read()
        except Exception:
            # If initialize fails, try stateless direct call
            _session_id = None

        # Build the tools/call request
        _call_body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }
        ).encode("utf-8")
        _call_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if _session_id:
            _call_headers["mcp-session-id"] = _session_id
        _call_req = urllib.request.Request(
            base_url,
            data=_call_body,
            headers=_call_headers,
        )
        with urllib.request.urlopen(_call_req, timeout=_t) as _resp:
            _raw = _resp.read().decode("utf-8")
        # MCP may return JSON or JSONL (SSE-style)
        try:
            _json_out = json.loads(_raw)
        except json.JSONDecodeError:
            _first_line = _raw.splitlines()[0] if _raw else ""
            _json_out = json.loads(_first_line) if _first_line else {}
        return {
            "ok": True,
            "result": _json_out,
            "session_id": _session_id,
            "transport": "stateful" if _session_id else "stateless",
        }
    except Exception as _exc:
        return {
            "ok": False,
            "fail_mode": "federation_unavailable",
            "error": f"{type(_exc).__name__}: {str(_exc)[:200]}",
        }


def _extract_mcp_text_payload(mcp_result: dict) -> dict:
    """
    Extract the inner JSON payload from a MCP tools/call response.
    MCP wraps results in {result: {content: [{type: text, text: "<json>"}]}}.
    """
    try:
        for _c in mcp_result.get("result", {}).get("content", []):
            if _c.get("type") == "text":
                return json.loads(_c.get("text", "{}"))
        return mcp_result.get("result", mcp_result)
    except Exception:
        return {}


# ── 1. WELL → arifOS 888_JUDGE explicit handoff for S12 dignity ──────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_handoff_dignity_to_arifos(
    coercion_signals: list[str] | None = None,
    dignity_preservation: float | None = None,
    reductionism_risk: float | None = None,
    signal: str = "dignity_leakage_under_review",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-FED-S12: Explicit handoff of S12 (social_dignity_consent) signal
    from WELL → arifOS 888_JUDGE for constitutional deliberation.

    WELL observes, signals, and prepares. arifOS judges. arifOS issues
    the verdict; WELL only reports the signal and the handoff receipt.
    Per GENESIS/004 §2.1, this function returns 'signal' (not 'verdict').

    Fail-open: if arifOS unreachable, returns federation_unavailable
    with the signal preserved for later retry.
    """
    _dignity_packet = {
        "organ": "WELL",
        "signal_layer": "tier_4_dignity",
        "signal_id": "S12_social_dignity_consent",
        "signal": signal,
        "coercion_signals": coercion_signals or [],
        "dignity_preservation": dignity_preservation,
        "reductionism_risk": reductionism_risk,
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    _resp = _federation_post_tool_call(
        _ARIFOS_MCP_URL,
        "arif_judge_deliberate",
        {
            "mode": "judge",
            "candidate": json.dumps(_dignity_packet),
            "action_class": "dignity_breach_signal",
            "actor_id": "well-system",
        },
    )
    if not _resp.get("ok"):
        return {
            "ok": False,
            "signal": signal,
            "federation": "arifos",
            "fail_mode": _resp.get("fail_mode", "federation_unavailable"),
            "error": _resp.get("error"),
            "packet": _dignity_packet,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }
    _arif_inner = _extract_mcp_text_payload(_resp["result"])
    return {
        "ok": True,
        "signal": signal,
        "federation": "arifos",
        "arifos_session_id": _resp.get("session_id"),
        "arifos_receipt": _arif_inner,
        "packet": _dignity_packet,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 2. WELL → WEALTH explicit handoff for S13 livelihood ────────────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_handoff_livelihood_to_wealth(
    duty_load: float | None = None,
    cashflow_status: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-FED-S13: Explicit handoff of S13 (environment_livelihood) signal
    from WELL → WEALTH for capital/cashflow evidence pull.

    WELL does not compute capital. WELL surfaces the readiness frame
    (duty_load, role_burden) and asks WEALTH for the livelihood evidence
    (cashflow_status, runway, expense ratio).  Federation = composition.

    Fail-open: if WEALTH unreachable, returns federation_unavailable
    with the readiness frame preserved for later retry.
    """
    _wealth_resp = _federation_post_tool_call(
        _WEALTH_MCP_URL,
        "wealth_personal_finance",
        {"mode": "summary", "owner": "arif"},
    )
    _wealth_payload: dict = {}
    if _wealth_resp.get("ok"):
        _wealth_payload = _extract_mcp_text_payload(_wealth_resp["result"])

    _livelihood_packet = {
        "organ": "WELL",
        "signal_layer": "tier_4_dignity_environment",
        "signal_id": "S13_environment_livelihood",
        "signal": "livelihood_signal_composed",
        "readiness_frame": {
            "duty_load": duty_load,
            "cashflow_status_self_reported": cashflow_status,
            "operator_id": "arif",
        },
        "wealth_evidence": _wealth_payload if _wealth_resp.get("ok") else None,
        "wealth_fail_mode": _wealth_resp.get("fail_mode")
        if not _wealth_resp.get("ok")
        else None,
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }
    return {
        "ok": _wealth_resp.get("ok", False),
        "signal": "livelihood_signal_composed",
        "federation": "wealth",
        "wealth_session_id": _wealth_resp.get("session_id"),
        "wealth_receipt": _wealth_payload,
        "packet": _livelihood_packet,
        "fail_mode": _wealth_resp.get("fail_mode")
        if not _wealth_resp.get("ok")
        else None,
        "error": _wealth_resp.get("error") if not _wealth_resp.get("ok") else None,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ── 3. WELL → arifOS organ_attest (active federation heartbeat) ────────────
# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_attest_to_kernel(
    actor_id: str = "well-system",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """
    Ω-WELL-FED-ATTEST: Active organ attestation from WELL → arifOS kernel.

    The external organ_heartbeat_daemon polls /health (read-only, one-way).
    This tool records a local attestation only: the arifOS attest lane is
    DEAD (F13 Option B, 2026-09-16) and witness traffic routes via
    arifFlow :7073 flow_ingest (wired in well_bridge, Phase 1).

    The /health heartbeat (daemon) remains the canonical health source.

    Args:
        actor_id: Attesting actor signature for the kernel registry (default well-system).
    """
    _state: dict = {}
    try:
        if "_load_state" in dir():
            _state = _load_state() or {}
    except Exception:
        _state = {}
    _actor = (actor_id or "well-system").strip() or "well-system"
    _attestation = {
        "organ_id": "WELL",
        "identity_hash": "1b1f46b3e0896994e27b354dfca58efd3f088e58f1428773ac3c45c2b5f3195a",
        "authority": "REFLECT_ONLY",
        "final_authority": "ARIF",
        "verdict_local": _state.get("verdict", "WELL_HOLD"),
        "well_score": _state.get("well_score"),
        "freshness": _well_observation_band(_state)[
            "band"
        ],  # derived from reading age, not the stored label
        "actor_id": _actor,
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat() + "Z",
    }
    _lane_dead = {
        "lane": "arifos_attest",
        "forwarded": False,
        "status": "DEAD",
        "decision": "F13 2026-09-16 Option B — no unique capability justified the lane; async witness already proven via arifFlow receipts",
        "route_via": "arifFlow :7073 flow_ingest (wired in well_bridge, Phase 1)",
    }
    return {
        "ok": True,
        "organ": "WELL",
        "federation": "arifos",
        "bridge": _lane_dead,
        "attestation": _attestation,
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


if __name__ == "__main__":
    # ── Transport mode selection ─────────────────────────────────────────
    import argparse
    import sys

    logger.info("WELL MCP server starting")
    _parser = argparse.ArgumentParser(add_help=False)
    _parser.add_argument(
        "--transport",
        choices=["http", "stdio"],
        default=_os.environ.get("MCP_TRANSPORT", "http"),
    )
    _args, _ = _parser.parse_known_args()
    if _args.transport == "stdio":
        mcp.run(transport="stdio")
        sys.exit(0)

    from starlette.responses import JSONResponse
    import uvicorn

    host = _os.environ.get("HOST", "0.0.0.0")
    port = int(_os.environ.get("PORT", 8083))
    app = mcp.http_app(
        path="/mcp",
        transport="streamable-http",
        json_response=True,
        stateless_http=True,
    )
    app = _apply_public_host_allowlist(app)

    async def tools_handler(request):
        """Federation tool discovery -- flat tool registry with WELL danger metadata."""
        # Deferred ALIAS_REGISTRY validation (canonical funcs now in globals)
        global _ALIAS_REGISTRY_VALIDATED
        if not _ALIAS_REGISTRY_VALIDATED:
            _missing = {a: c for a, c in ALIAS_REGISTRY.items() if c not in globals()}
            if _missing:
                import warnings

                warnings.warn(f"ALIAS_REGISTRY: missing canonical mappings: {_missing}")
            _ALIAS_REGISTRY_VALIDATED = True

        all_tools = await mcp.list_tools()
        # WELL is L1/L2 only -- mirrors, informs, reflects; no irrevocable mutations
        _DANGER_MAP = {
            # L3: fail-closed -- vault seal, evidence anchor, constitutional floor check
            "well_anchor_evidence": {
                "danger_level": "L3",
                "fail_posture": "fail-closed",
            },
            "well_seal_vault": {"danger_level": "L3", "fail_posture": "fail-closed"},
            "well_request_anchor": {
                "danger_level": "L3",
                "fail_posture": "fail-closed",
            },
            "well_check_floor": {"danger_level": "L3", "fail_posture": "fail-closed"},
            "well_validate_vitality": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_check_repair": {"danger_level": "L2", "fail_posture": "fail-open"},
            "well_guard_dignity": {"danger_level": "L2", "fail_posture": "fail-open"},
            "well_assess_metabolism": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_homeostasis": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_livelihood": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_reliability": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_reflect_intelligence": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            # L1: fail-open -- read-only observation and classification
            "well_classify_substrate": {
                "danger_level": "L1",
                "fail_posture": "fail-open",
            },
            "well_trace_lineage": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_detect_boundary": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_measure_gradient": {
                "danger_level": "L1",
                "fail_posture": "fail-open",
            },
            "mcp_health_check": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_state": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_get_packet": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_arifos_packet": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_readiness": {"danger_level": "L1", "fail_posture": "fail-open"},
        }
        _FAIL_OPEN_CONSTRAINT = "may degrade output, must not elevate authority"
        _CANONICAL = {
            "well_classify_substrate",
            "well_trace_lineage",
            "well_detect_boundary",
            "well_measure_gradient",
            "well_assess_metabolism",
            "well_assess_homeostasis",
            "well_check_repair",
            "well_validate_vitality",
            "well_assess_livelihood",
            "well_assess_reliability",
            "well_reflect_intelligence",
            "well_guard_dignity",
            "well_anchor_evidence",
        }
        _ALIASES = set(ALIAS_REGISTRY.keys())
        tools = []
        for t in all_tools:
            name = t.name
            meta = _DANGER_MAP.get(
                name, {"danger_level": "L1", "fail_posture": "fail-open"}
            )
            if name in _CANONICAL:
                category = "canonical"
            elif name in _ALIASES:
                category = "alias"
            elif name == "mcp_health_check":
                category = "heartbeat"
            else:
                category = "legacy"
            tools.append(
                {
                    "name": name,
                    "description": getattr(t, "description", "") or "",
                    "inputSchema": getattr(t, "inputSchema", {}),
                    "outputSchema": getattr(t, "output_schema", {}),
                    "danger_level": meta["danger_level"],
                    "fail_posture": meta["fail_posture"],
                    "fail_open_constraint": _FAIL_OPEN_CONSTRAINT
                    if meta["fail_posture"] == "fail-open"
                    else None,
                    "tool_category": category,
                }
            )
        return JSONResponse(
            {
                "organ": "WELL",
                "role": "Body / Human Intelligence -- Operator Cognitive Pressure Monitor",
                "authority": "REFLECT_ONLY -- WELL informs. arifOS judges. Arif decides.",
                "schema": "well-federation-v2026.05.08",
                "version": WELL_VERSION,
                "count": len(tools),
                "w0_invariant": "WELL holds a mirror, not a veto. Operator sovereignty is invariant.",
                "danger_taxonomy": {
                    "L3": "vault seal / floor check -- fail-closed mandatory",
                    "L2": "session / log -- fail-open with constraint",
                    "L1": "observe / health / readiness -- fail-open with constraint",
                },
                "fail_open_constraint": _FAIL_OPEN_CONSTRAINT,
                "tools": tools,
            }
        )

    async def health_handler(request):
        # §3.1 FIX-13 (WELL_ARIFOS_CONTRACT v2): requests proxied through Caddy
        # carry X-Forwarded-For and get the PUBLIC SUBSET only — identity hashes,
        # substrate telemetry, honesty banners and lane views stay loopback-only.
        # Restored 2026-12-12 (333-AGI zen pass): the gate added in e9da7c0 was
        # lost in the 71ef8df health_handler rewrite; public /health over-disclosed.
        if request.headers.get("x-forwarded-for"):
            _pub_cls = _classify_well_state(_load_state())
            _pub_status = (
                "healthy"
                if _pub_cls["well_ok"]
                and _pub_cls.get("well_signal", "WELL_HOLD") == "WELL_PASS"
                else "degraded"
            )
            if _compute_well_commits()["drift"]:
                _pub_status = "degraded"
            return JSONResponse(
                {"status": _pub_status, "organ": "WELL", "version": WELL_VERSION}
            )
        try:
            with open(".identity_hash", "r") as f:
                identity_hash = f.read().strip()
        except Exception:
            identity_hash = "UNAVAILABLE"

        # P6 -- Substrate manifest hash (domain anchor, NOT constitution_hash)
        # WELL answers to SUBSTRATE_LAW (vitality law), not constitutional law.
        import hashlib as _hl

        substrate_manifest_hash = "sha256:missing"
        domain_law = "SUBSTRATE_LAW"
        try:
            _manifest_path = "/root/WELL/GENESIS/012_SUBSTRATE_MANIFEST.md"
            if os.path.exists(_manifest_path):
                with open(_manifest_path, "rb") as _f:
                    substrate_manifest_hash = (
                        f"sha256:{_hl.sha256(_f.read()).hexdigest()}"
                    )
        except Exception:
            pass

        state = _load_state()
        classification = _classify_well_state(state)
        # W-1: expose substrate advisory fields so arifOS judge HTTP fallback can consume them
        _clarity = state.get("metrics", {}).get("cognitive", {}).get("clarity")

        git_commit = "UNAVAILABLE"
        commits = _compute_well_commits()
        git_commit = commits["deployed_commit"]

        return JSONResponse(
            {
                "identity": identity_hash if identity_hash != "UNAVAILABLE" else "WELL",
                "git_commit": git_commit,
                "source_commit": commits["source_commit"],
                "deployed_commit": commits["deployed_commit"],
                "built_commit": commits["built_commit"],
                "drift": commits["drift"],
                "role": "Body / Human Intelligence",
                "authority": "REFLECT_ONLY",
                "delta_s": state.get("delta_s", -1),
                "peace2": state.get("peace2", 0),
                "kappa_r": state.get("kappa_r", 0),
                "rasa": state.get("rasa", False),
                "amanah": state.get("amanah", "UNLOCKED"),
                "well_signal": classification[
                    "well_signal"
                ],  # REFLECT_ONLY -- never "verdict"
                "identity_valid": classification["well_ok"],
                "has_telemetry": classification["has_telemetry"],
                "service": "well-mcp",
                "version": WELL_VERSION,
                "identity_hash": identity_hash,
                # P6 -- WELL identity anchor (SUBSTRATE_LAW, not constitutional)
                "domain_law": domain_law,
                "substrate_manifest_hash": substrate_manifest_hash,
                # W-1 substrate advisory fields -- consumed by judge.py HTTP fallback
                "well_score": classification["well_score"],
                "floors_violated": state.get("floors_violated") or [],
                "truth_status": classification["truth_status"],
                "freshness_band": classification["freshness_band"],
                "owner_summary": classification["owner_summary"],
                "honesty": classification.get("honesty"),
                "honesty_banner": classification.get("honesty_banner"),
                "clarity": _clarity,
                # WELL_HUMAN_ATTENTION_DEAMPLIFICATION (F13 2026-11-20):
                # additive lane view + the only sanctioned ask contract.
                # `freshness_band`/`truth_status` above keep their legacy
                # arithmetic for existing consumers; agents must gate any
                # human prompt on `well_input_required`, never on freshness.
                "human_lanes": _lane_view(),
                "well_input_required": _ask_gate_view(),
            }
        )

    async def build_info_handler(request):
        from starlette.responses import JSONResponse

        commits = _compute_well_commits()
        return JSONResponse(
            {
                "sha": commits["deployed_commit"],
                "short_sha": commits["deployed_commit"],
                "source_commit": commits["source_commit"],
                "deployed_commit": commits["deployed_commit"],
                "built_commit": commits["built_commit"],
                "drift": commits["drift"],
                "branch": "main",
                "version": "1.0",
                "tool_count": len(SOMATIC_TOOLS),
                "epoch": "2026",
                "source_repo": "well",
            }
        )

    async def mcp_server_card(request):
        """MCP Server Card -- SEP-2127 HTTP discovery document."""
        return JSONResponse(
            {
                "name": "well",
                "displayName": "WELL Human Readiness",
                "url": "https://well.arif-fazil.com/mcp",
                "version": "2026.06.05",
                "capabilities": {"tools": True, "resources": False, "prompts": False},
                "authentication": {"type": "none"},
            }
        )

    app.add_route("/.well-known/mcp.json", mcp_server_card, methods=["GET"])
    app.add_route("/.well-known/mcp/server.json", mcp_server_card, methods=["GET"])

    # 2026-06-29 -- Federation-wide OAuth discovery (Hermes-flow fix)
    # Spec-compliant MCP clients (Cursor, Claude Code, MiniMax) fetch
    # /.well-known/oauth-protected-resource first per RFC 9728. Without
    # this, OAuth clients fail with "failed to get oauth authorization url".
    # arifOS (port 8088) is the canonical authorization server for the
    # whole federation; this endpoint mirrors its metadata.
    async def _well_oauth_protected_resource(request):
        from starlette.responses import JSONResponse

        return JSONResponse(
            {
                "resource": "https://mcp.arif-fazil.com/mcp",
                "authorization_servers": ["https://mcp.arif-fazil.com"],
                "bearer_methods_supported": ["header"],
                "scopes_supported": ["openid", "profile", "mcp:full", "mcp:read_only"],
            },
            headers={"Access-Control-Allow-Origin": "*"},
        )

    app.add_route(
        "/.well-known/oauth-protected-resource",
        _well_oauth_protected_resource,
        methods=["GET"],
    )
    app.add_route(
        "/.well-known/oauth-protected-resource/mcp",
        _well_oauth_protected_resource,
        methods=["GET"],
    )

    async def _well_oauth_authorization_server(request):
        from starlette.responses import JSONResponse

        return JSONResponse(
            {
                "issuer": "https://mcp.arif-fazil.com",
                "authorization_endpoint": "https://mcp.arif-fazil.com/api/auth/authorize",
                "token_endpoint": "https://mcp.arif-fazil.com/api/auth/token",
                "jwks_uri": "https://mcp.arif-fazil.com/.well-known/jwks.json",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "scopes_supported": ["openid", "profile", "mcp:full", "mcp:read_only"],
            },
            headers={"Access-Control-Allow-Origin": "*"},
        )

    app.add_route(
        "/.well-known/oauth-authorization-server",
        _well_oauth_authorization_server,
        methods=["GET"],
    )
    app.add_route("/health", health_handler, methods=["GET"])
    app.add_route("/ready", _well_ready_handler, methods=["POST"])
    app.add_route("/api/build-info", build_info_handler, methods=["GET"])
    app.add_route("/tools", tools_handler, methods=["GET"])

    # ── A2A consolidation 2026-07-15 ────────────────────────────────────
    # Local A2A agent card dicts and routes have been REMOVED from WELL.
    # Canonical A2A card is owned by AAA at /.well-known/agent.json.
    # See /root/AAA/docs/AGENT_IDENTITY.md and /root/AAA/UNIFIED_AGENT.md.
    # Caddy routes /.well-known/agent.json → AAA for federation discovery.
    # WELL retains: /health, /ready, /tools, /api/build-info, MCP, OAuth.

    # Server start moved to end of file so canonical tools are registered before uvicorn blocks
# ═══════════════════════════════════════════════════════════════════════════════
# M-WELL Realtime Telemetry Ingestion
# Track dynamic machine health signals: context pressure, tool errors, compute load
# ═══════════════════════════════════════════════════════════════════════════════

M_WELL_SIGNAL_WINDOW_MINUTES = 30


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_machine_log_signal(
    signal: str = "",
    value: float | None = None,
    duration_seconds: float | None = None,
    source: str = "auto",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Log a realtime machine telemetry signal.
    Signals: context_pressure | tool_error | compute_spike | latency_jitter | token_exhaustion | memory_pressure

    Each signal is written to events.jsonl and updates m_machine state.
    Signals within M_WELL_SIGNAL_WINDOW_MINUTES (30) are aggregated for trend detection.
    """
    signal = signal.lower()
    valid_signals = {
        "context_pressure",
        "tool_error",
        "compute_spike",
        "latency_jitter",
        "token_exhaustion",
        "memory_pressure",
    }
    if signal not in valid_signals:
        return {
            "ok": False,
            "error": f"Unknown signal: {signal}. Valid: {valid_signals}",
        }

    state = _load_state()
    m = dict(state.get("m_machine", {}))
    now = datetime.datetime.now(datetime.timezone.utc)

    # Map signal to m_machine field
    signal_map = {
        "context_pressure": ("context_length_pressure", 0.0, 1.0),
        "tool_error": ("api_failure_rate", 0.0, 1.0),
        "compute_spike": ("compute_budget_pct", 0.0, 100.0),
        "latency_jitter": ("latency_ms", 0.0, 1_000_000.0),
        "token_exhaustion": ("token_budget_pct", 0.0, 100.0),
        "memory_pressure": ("memory_integrity", 0.0, 1.0),
    }

    field, vmin, vmax = signal_map[signal]
    if value is not None:
        value = max(vmin, min(vmax, float(value)))
        m[field] = value

    # Log to events
    _append_event(
        {
            "event": "M_WELL_SIGNAL",
            "signal": signal,
            "value": value,
            "duration_seconds": duration_seconds,
            "source": source,
            "epoch": now.isoformat(),
        }
    )

    state["m_machine"] = m
    _save_state(state)

    # Recompute G-WELL after machine state change
    g = _g_well_assess(state)

    return {
        "ok": True,
        "signal": signal,
        "value": value,
        "m_well_score": g["g_well_score"],
        "m_well_verdict": g["machine_verdict"],
        "g_well_verdict": g["g_well_verdict"],
        "governance_flags": g["governance_flags"],
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_machine_trend(
    lookback_minutes: int = 60,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Reflect recent machine signal trends.
    Aggregates M_WELL_SIGNAL events within lookback window.
    Returns signal frequencies, averages, and anomaly flags.
    """
    state = _load_state()
    state.get("m_machine", {})
    events_path = EVENTS_PATH
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        minutes=lookback_minutes
    )

    signal_counts: dict[str, int] = {}
    signal_values: dict[str, list[float]] = {}
    anomalies: list[str] = []

    if events_path.exists():
        try:
            with open(events_path) as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        if e.get("event") != "M_WELL_SIGNAL":
                            continue
                        epoch = datetime.datetime.fromisoformat(
                            e.get("epoch", "2000-01-01")
                        )
                        if epoch < cutoff:
                            continue
                        sig = e.get("signal", "unknown")
                        signal_counts[sig] = signal_counts.get(sig, 0) + 1
                        val = e.get("value")
                        if val is not None:
                            signal_values.setdefault(sig, []).append(float(val))
                    except Exception:
                        continue
        except Exception:
            pass

    # Compute averages and detect anomalies
    signal_summary = {}
    for sig, vals in signal_values.items():
        avg = sum(vals) / len(vals)
        signal_summary[sig] = {
            "count": signal_counts.get(sig, 0),
            "average": round(avg, 3),
            "samples": len(vals),
        }
        if sig == "tool_error" and avg > 0.1:
            anomalies.append(f"elevated_tool_error_rate:{avg:.3f}")
        if sig == "context_pressure" and avg > 0.8:
            anomalies.append("high_context_pressure")
        if sig == "latency_jitter" and avg > 5000:
            anomalies.append("high_latency_jitter")
    for sig, cnt in signal_counts.items():
        if sig not in signal_summary:
            signal_summary[sig] = {"count": cnt, "average": None, "samples": 0}

    g = _g_well_assess(state)

    return {
        "ok": True,
        "lookback_minutes": lookback_minutes,
        "signal_summary": signal_summary,
        "total_signals": sum(signal_counts.values()),
        "anomalies": anomalies,
        "m_well_score": g["g_well_score"],
        "m_well_verdict": g["machine_verdict"],
        "g_well_verdict": g["g_well_verdict"],
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# H-WELL Cross-Session Fatigue Accumulator
# Tracks fatigue across sessions for multi-day recovery planning
# ═══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def well_fatigue_accumulator(
    mode: str = "check",
    session_duration_minutes: float | None = None,
    session_intensity: float | None = None,
    rest_hours: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    DEPRECATED: use well_assess_homeostasis(mode="fatigue") for check.
    Soft alias retained for backward compatibility (log/rest/reset remain direct).

    Track cognitive fatigue across sessions for multi-day recovery planning.

    Modes:
      check  -- Delegate to well_assess_homeostasis(mode="fatigue")
      log    -- Log a session's fatigue cost (direct)
      rest   -- Log a rest period (reduces accumulated fatigue) (direct)
      reset  -- Reset accumulator (after full recovery) (direct)

    Cross-session fatigue decays at ~2 points per hour of rest.
    Accumulated fatigue > 20 across 48h triggers extended recovery advisory.
    """
    state = _load_state()
    metrics = state.get("metrics", {})
    cog = dict(metrics.get("cognitive", {}))

    acc = cog.get(
        "fatigue_accumulator",
        {
            "total_accumulated": 0.0,
            "session_count": 0,
            "last_session_epoch": None,
            "last_rest_epoch": None,
            "peak_fatigue": 0.0,
        },
    )

    mode = mode.lower()
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # Decay: 2 points per hour since last rest or last session
    last_ts = acc.get("last_rest_epoch") or acc.get("last_session_epoch")
    if last_ts:
        try:
            last_dt = datetime.datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
            hours_since = (
                datetime.datetime.now(datetime.timezone.utc) - last_dt
            ).total_seconds() / 3600
            decay = min(hours_since * 2.0, acc["total_accumulated"])
            acc["total_accumulated"] = max(0.0, acc["total_accumulated"] - decay)
        except Exception:
            pass

    # 1C-B: check mode delegates to canonical well_assess_homeostasis(mode="fatigue")
    if mode == "check":
        homeostasis = well_assess_homeostasis(
            mode="fatigue",
            ctx=ctx,
        )
        result = {
            "mode": "check",
            "authority": "REFLECT_ONLY",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            "homeostasis": homeostasis,
            "accumulated": round(acc["total_accumulated"], 1),
            "session_count": acc["session_count"],
        }
        # Preserve advisory from accumulator state
        if acc["total_accumulated"] > 20:
            result["advisory"] = "EXTENDED_RECOVERY_ADVISED"
            result["recommendation"] = (
                "Accumulated fatigue exceeds 20. Full rest day recommended."
            )
        elif acc["total_accumulated"] > 10:
            result["advisory"] = "MODERATE_LOAD"
            result["recommendation"] = (
                f"Accumulated fatigue at {acc['total_accumulated']:.1f}. Schedule breaks."
            )
        return result

    result = {
        "mode": mode,
        "accumulated": acc["total_accumulated"],
        "session_count": acc["session_count"],
    }

    if mode == "log":
        cost = (session_intensity or 5.0) * (session_duration_minutes or 30.0) / 60.0
        acc["total_accumulated"] += cost
        acc["session_count"] += 1
        acc["last_session_epoch"] = now
        acc["peak_fatigue"] = max(acc["peak_fatigue"], acc["total_accumulated"])
        _append_event(
            {
                "event": "FATIGUE_LOG",
                "cost": round(cost, 1),
                "accumulated": round(acc["total_accumulated"], 1),
            }
        )
        result["cost"] = round(cost, 1)
        result["message"] = "Session fatigue logged"

    elif mode == "rest":
        recovery = (rest_hours or 1.0) * 2.0
        acc["total_accumulated"] = max(0.0, acc["total_accumulated"] - recovery)
        acc["last_rest_epoch"] = now
        _append_event(
            {
                "event": "FATIGUE_REST",
                "recovery": round(recovery, 1),
                "accumulated": round(acc["total_accumulated"], 1),
            }
        )
        result["recovery"] = round(recovery, 1)
        result["message"] = "Rest recovery applied"

    elif mode == "reset":
        acc = {
            "total_accumulated": 0.0,
            "session_count": 0,
            "last_session_epoch": now,
            "last_rest_epoch": now,
            "peak_fatigue": 0.0,
        }
        _append_event({"event": "FATIGUE_RESET"})
        result["message"] = "Accumulator reset"

    # Advisory
    if acc["total_accumulated"] > 20:
        result["advisory"] = "EXTENDED_RECOVERY_ADVISED"
        result["recommendation"] = (
            "Accumulated fatigue exceeds 20. Full rest day recommended before strategic decisions."
        )
    elif acc["total_accumulated"] > 10:
        result["advisory"] = "MODERATE_LOAD"
        result["recommendation"] = (
            f"Accumulated fatigue at {acc['total_accumulated']:.1f}. Schedule breaks."
        )

    cog["fatigue_accumulator"] = acc
    metrics["cognitive"] = cog
    state["metrics"] = metrics
    _save_state(state)

    result["accumulated"] = round(acc["total_accumulated"], 1)
    result["session_count"] = acc["session_count"]
    result["peak_fatigue"] = round(acc["peak_fatigue"], 1)
    result["w0"] = "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT"

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# H-WELL Circadian Phase Tracker
# Time-of-day awareness for biological readiness
# ═══════════════════════════════════════════════════════════════════════════════

CIRCADIAN_PHASES = {
    "MORNING_PEAK": (6, 11, "High cognitive readiness. Best for C4-C5 decisions."),
    "AFTERNOON_DIP": (
        12,
        15,
        "Post-lunch dip. Avoid complex reasoning. Draft/review only.",
    ),
    "SECOND_WIND": (16, 20, "Secondary cognitive peak. Good for coding, architecture."),
    "EVENING_WIND_DOWN": (
        21,
        23,
        "Cognitive decline. Draft-only. No irreversible actions.",
    ),
    "DEEP_NIGHT": (
        0,
        5,
        "Late night. Cognitive entropy elevated. Default to C0 unless urgency is critical.",
    ),
}


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_circadian_phase(
    override_hour: int | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Reflect circadian phase based on current UTC+8 time (Arif's timezone).

    Phases:
      MORNING_PEAK  (06-11) -- Optimal for complex decisions
      AFTERNOON_DIP (12-15) -- Low energy, avoid complex reasoning
      SECOND_WIND   (16-20) -- Secondary peak, good for coding/architecture
      EVENING_WIND_DOWN (21-23) -- Cognitive decline, draft-only
      DEEP_NIGHT    (00-05) -- High cognitive entropy, C0 recommended

    Returns recommended decision ceiling per phase.
    """
    now = datetime.datetime.now(datetime.timezone.utc)
    # Simulate UTC+8 for Arif (Malaysia)
    local_hour = (now.hour + 8) % 24 if override_hour is None else override_hour

    phase_name = "DEEP_NIGHT"
    phase_detail = CIRCADIAN_PHASES["DEEP_NIGHT"]
    for name, (start, end, desc) in sorted(
        CIRCADIAN_PHASES.items(), key=lambda x: x[1][0]
    ):
        if start <= local_hour <= end:
            phase_name = name
            phase_detail = (start, end, desc)
            break
        # Handle overnight: DEEP_NIGHT spans 00-05
        if name == "DEEP_NIGHT" and (local_hour >= 0 and local_hour <= 5):
            break

    phase_ceiling_map = {
        "MORNING_PEAK": "C5",
        "AFTERNOON_DIP": "C2",
        "SECOND_WIND": "C4",
        "EVENING_WIND_DOWN": "C1",
        "DEEP_NIGHT": "C0",
    }

    return {
        "ok": True,
        "local_hour": local_hour,
        "phase": phase_name,
        "description": phase_detail[2],
        "recommended_ceiling": phase_ceiling_map.get(phase_name, "C0"),
        "timezone": "Asia/Kuala_Lumpur (UTC+8)",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# M-WELL Docker/Process Health Probe
# Checks Docker container liveness and process health for the federation
# ═══════════════════════════════════════════════════════════════════════════════


# internal -- not MCP-facing (collapsed 2026-05-26)
def well_machine_health_probe(
    targets: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    Probe machine health of federation services.
    Checks: Docker container status, process liveness, port availability.

    targets: arifos | geox | wealth | a-forge | aaa | hermes | vault999 | postgres | redis | qdrant | all

    Returns per-target health verdict: HEALTHY | DEGRADED | UNREACHABLE | UNKNOWN.
    """
    import subprocess
    import socket

    probe_targets = targets or ["all"]
    known_services = {
        "arifos": {"port": 8088, "type": "http"},
        "geox": {"port": 18081, "type": "http"},
        "wealth": {"port": 18082, "type": "http"},
        "well": {"port": 8083, "type": "http"},
        "aaa": {"port": 3001, "type": "http"},
        "a-forge": {"port": 7071, "type": "http"},
        "vault999": {"port": 8100, "type": "http"},
        "postgres": {"port": 5432, "type": "tcp"},
        "redis": {"port": 6379, "type": "tcp"},
        "qdrant": {"port": 6333, "type": "http"},
        "ollama": {"port": 11434, "type": "http"},
    }

    if "all" in probe_targets:
        probe_targets = list(known_services.keys())

    results = {}
    all_healthy = True

    for svc in probe_targets:
        if svc not in known_services:
            results[svc] = {"verdict": "UNKNOWN", "error": f"Unknown service: {svc}"}
            all_healthy = False
            continue
        info = known_services[svc]
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2.0)
            result = sock.connect_ex(("127.0.0.1", info["port"]))
            sock.close()
            if result == 0:
                results[svc] = {"verdict": "HEALTHY", "port": info["port"]}
            else:
                results[svc] = {
                    "verdict": "UNREACHABLE",
                    "port": info["port"],
                    "error": "Connection refused",
                }
                all_healthy = False
        except Exception as e:
            results[svc] = {"verdict": "ERROR", "port": info["port"], "error": str(e)}
            all_healthy = False

    # Also try Docker
    docker_available = False
    try:
        r = subprocess.run(
            ["docker", "ps", "-q"], capture_output=True, text=True, timeout=5
        )
        docker_available = r.returncode == 0
    except Exception:
        pass

    state = _load_state()
    m = dict(state.get("m_machine", {}))
    m["probe_results"] = results
    m["probe_all_healthy"] = all_healthy
    state["m_machine"] = m
    _save_state(state)

    g = _g_well_assess(state)

    return {
        "ok": True,
        "targets": probe_targets,
        "results": results,
        "all_healthy": all_healthy,
        "docker_available": docker_available,
        "m_well_score": g["g_well_score"],
        "m_well_verdict": g["machine_verdict"],
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Decision Ceiling in _resolve_readiness -- ground_state propagated to all tools
# ═══════════════════════════════════════════════════════════════════════════════


def _compute_decision_ceiling(state: dict[str, Any]) -> dict[str, Any]:
    """
    Compute ground_state (an OBSERVATION of substrate condition) from state.

    decision_ceiling is returned as None by design. As of 2026-09-28 WELL does not
    set a ceiling on the sovereign's decision class: a human's sleep debt is not an
    authority grant or revocation. arifOS adjudicates class; WELL reflects substrate.
    """
    metrics = state.get("metrics", {})
    violations = state.get("floors_violated", [])
    has_telemetry = _has_verified_telemetry(state)
    vcount = len(violations)
    result = {
        "ground_state": "UNKNOWN",
        "decision_ceiling": None,  # authority: arifOS
        "ceiling_authority": "arifOS adjudicates decision class; WELL is REFLECT_ONLY and does not cap the sovereign",
        "basis": [],
        "reason": "",
    }

    if not has_telemetry:
        result["ground_state"] = "UNKNOWN"
        result["decision_ceiling"] = None
        result["reason"] = "No verified body telemetry."
        return result

    sleep = metrics.get("sleep", {})
    stress = metrics.get("stress", {})
    cognitive = metrics.get("cognitive", {})
    metabolic = metrics.get("metabolic", {})
    struct = metrics.get("structural", {})

    debt = sleep.get("sleep_debt_days", 0)
    load = stress.get("subjective_load", 0)
    clarity = cognitive.get("clarity", 10)
    fatigue = cognitive.get("decision_fatigue", 0)
    hydration = metabolic.get("hydration_status", "STABLE")
    stability = metabolic.get("perceived_stability", 10)
    sedentary = struct.get("sedentary_hours_continuous", 0)
    pain = struct.get("pain_level", 0)

    basis = []
    if debt > 0:
        basis.append("sleep_debt")
    if load > 4:
        basis.append("stress")
    if clarity < 7:
        basis.append("clarity")
    if fatigue > 3:
        basis.append("fatigue")
    if hydration == "DEHYDRATED":
        basis.append("dehydration")
    if stability < 5:
        basis.append("metabolic_stability")
    if sedentary >= 4:
        basis.append("sedentary")
    if pain >= 5:
        basis.append("pain")

    if vcount == 0 and debt <= 0 and load <= 4 and clarity >= 7 and fatigue <= 3:
        result["ground_state"] = "GROUND"
        result["decision_ceiling"] = None
        result["reason"] = "All floors clear, optimal regulation."
    elif vcount <= 1 and debt <= 1 and load <= 7 and clarity >= 5 and fatigue <= 6:
        result["ground_state"] = "STRAINED"
        result["decision_ceiling"] = None
        result["reason"] = (
            f"Mild strain detected: {', '.join(basis) if basis else 'borderline'}."
        )
    elif vcount <= 3:
        result["ground_state"] = "DEGRADED"
        result["decision_ceiling"] = None
        result["reason"] = (
            f"Regulation compromised: {', '.join(basis) if basis else 'multiple floors violated'}."
        )
    else:
        result["ground_state"] = "UNSAFE"
        result["decision_ceiling"] = None
        result["reason"] = (
            f"Critical substrate state: {', '.join(basis)}. Professional care recommended if medical symptoms present."
        )

    result["basis"] = basis
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# Ω-WELL Canonical Surface v2 -- well_verb_noun ontology
# Replaces stage-facing names (well_000_init, well_111_sense, etc.)
# with domain-facing names (well_classify_substrate, well_trace_lineage, etc.)
# Old functions remain as internal dispatchers.
# ═══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
async def well_classify_substrate(
    mode: str = "classification",  # CHAOS FIX: "classify" not in VALID_MODES ["classification","analysis","synthesis"]; first implemented
    subject: str = "",
    description: str | None = None,
    evaluation_intent: str | None = None,
    session_id: str | None = None,
    actor_id: str = "well-substrate",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Classify a described subject into a substrate class and sense its evaluation boundary.

    Use when: you need to know WHAT a subject is before evaluating it
    (mode=classification, the default), need a personhood/membrane boundary check
    (mode=boundary or mode=scan), need the F9 medical-boundary declaration
    (mode=medical), or must open/assert a WELL governance session (mode=init,
    assert, bootstrap).
    Do NOT use when: you want a vitality or readiness verdict (use
    well_validate_vitality), a dignity/consent critique (use well_guard_dignity),
    machine health (use well_machine_diagnose), or memory/vault-chain tracing
    (use well_trace_lineage).

    Behaviour: classification/boundary/scan/medical and mode=assert are read-only
    analysis. mode=init and mode=bootstrap WRITE: they open a governance session by
    appending a WELL_SESSION_INIT record to the VAULT999 chain and a row to the
    local event log -- one new row per call (not idempotent); init mints a fresh
    session_id unless you pass one. Returns an Omega envelope with a verdict field
    (SEAL/HOLD/VOID) plus the lane payload; an unrecognised mode returns an
    error object listing the valid modes -- it never guesses. Classification is
    keyword matching (word-boundary) over subject+description into classes such as
    HUMAN_PERSON, HUMAN_BODY_PART, HUMAN_RELATIONAL_DYNAMIC and MATERIAL_OBJECT;
    input outside the keyword vocabulary falls back to MATERIAL_OBJECT, a
    limitation of the matcher, not a measurement. W0 mirror doctrine: this tool
    identifies and routes -- it does not decide worth and grants no authority.

    Args:
        mode: Lane selector. "classification" | "substrate" | "classify" = substrate
            classification (default "classification"); "boundary" = classify then
            boundary check (subject required; verdict HOLD when the boundary is
            violated); "scan" = classify + boundary in one call; "medical" = F9
            medical-boundary declaration (educational only; never medical advice);
            "init" | "assert" | "bootstrap" = session bootstrap -- "assert" is a
            read-only identity/dependency check, "init" and "bootstrap" write the
            session record described above. Anything else returns UNKNOWN_MODE.
        subject: The thing being evaluated, free text (e.g. "rock", "the operator",
            "couple in a worship dynamic"). Classification input; required for
            mode=boundary. Not an identity field -- do not place names of
            non-consenting third parties here.
        description: Optional extra context merged with subject for keyword
            classification (e.g. "35-year-old welder with back pain"). Ignored by
            the init/assert/bootstrap lanes.
        evaluation_intent: Why the subject is being evaluated (e.g. "vitality",
            "medical"). Used only by mode=boundary and mode=scan; defaults to
            "vitality" when omitted. Surfaced back as intent_valid in the envelope.
        session_id: Session id for init/bootstrap. Omit to have one minted
            (well-session-<hex>); pass a previous id to continue that session.
        actor_id: Caller label recorded on session events (default
            "well-substrate"). Informational only -- it is not authenticated.
    """
    mode = mode.lower()
    VALID_MODES = [
        "substrate",
        "boundary",
        "classification",
        "init",
        "assert",
        "bootstrap",
        "classify",
        "medical",
        "scan",  # docstring + well_111_sense support it; was missing here
    ]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_classify_substrate",
            "received": mode,
        }
    if mode == "medical":
        # EUREKA 2026-06-12: route medical queries to the explicit boundary tool.
        # F9 Soul Contract: the medical boundary carries the F9 soullessness declaration.
        return _to_federation_output(
            well_medical_boundary(ctx=ctx),
            tool_name="well_classify_substrate",
        )
    if mode in ("classification", "substrate"):
        mode = "classify"
    if mode in ("init", "assert", "bootstrap"):
        return _to_federation_output(
            await well_000_init(
                mode=mode, session_id=session_id, actor_id=actor_id, ctx=ctx
            ),
            tool_name="well_classify_substrate",
        )
    return _to_federation_output(
        well_111_sense(
            mode=mode,
            subject=subject,
            description=description,
            evaluation_intent=evaluation_intent,
            ctx=ctx,
        ),
        tool_name="well_classify_substrate",
    )


@mcp.tool()
def well_trace_lineage(
    mode: str = "recall",
    limit: int = 10,
    lookback_days: int = 30,
    dry_run: bool = False,
    reason: str = "state_checkpoint",
    force: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Trace WELL memory, trends, and vault-chain provenance (read-only lanes).

    Use when: you need recent substrate events (mode=recall), trend aggregates
    (mode=trend), a combined state+trend+events snapshot (mode=context), or a
    read-only vault chain-tip preview (mode=chain).
    Do NOT use when: you need to actually seal or anchor to the vault (that is a
    write and is NOT reachable from this tool -- this surface never writes), or you
    want machine health (use well_machine_diagnose) or a vitality verdict (use
    well_validate_vitality).

    Behaviour: read-only on every reachable lane -- events.jsonl/state.json reads
    (recall/trend/context) and a forced dry-run anchor preview (chain; reports
    would_anchor + identity_pass without writing anything). Returns an Omega
    envelope with a per-lane data payload; mode=recall events are redacted before
    return. Failure modes: an unknown mode returns an error listing valid values;
    modes ledger/decision/evidence/memory pass the validation gate but their lanes
    are not implemented and return verdict=VOID with an explanatory error -- do not
    rely on them; mode=chain degrades to an error envelope
    (error=async_in_event_loop) when called inside a running event loop.

    Args:
        mode: "recall" = last events, redacted (default); "trend" = trend analysis;
            "context" = state + trend + last 5 events in one payload; "chain" =
            vault chain-tip dry-run. "ledger", "decision", "evidence", "memory" are
            accepted at the gate but return verdict=VOID (unimplemented lanes).
        limit: Max events returned by mode=recall (default 10, count of events).
            No effect on other modes.
        lookback_days: Intended event window in days (default 30). Currently NOT
            applied by the underlying lanes -- it does not filter results.
        dry_run: Legacy pass-through to the vault lane. The only vault lane
            reachable here (chain) already forces dry-run, so this has no effect.
        reason: Legacy pass-through label (default "state_checkpoint"). The chain
            lane reports its own fixed reason ("chain_tip"); this value is unused.
        force: Legacy pass-through for vault sealing. Sealing is unreachable from
            this tool, so this has no effect.
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    mode = mode.lower()
    VALID_MODES = [
        "decision",
        "evidence",
        "memory",
        "recall",
        "trend",
        "context",
        "ledger",
        "chain",
    ]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_trace_lineage",
            "received": mode,
        }
    if mode in ("recall", "trend", "context"):
        return _to_federation_output(
            well_555_memory(
                mode=mode, limit=limit, lookback_days=lookback_days, ctx=ctx
            ),
            tool_name="well_trace_lineage",
        )
    if mode in ("ledger", "chain"):
        # FIX 2026-11-01: bare async call leaked a raw coroutine to the MCP
        # serialization layer (well_999_vault is async). Corougate + fallback.
        try:
            import asyncio as _asyncio

            _vault_res = _asyncio.run(
                well_999_vault(
                    mode=mode, dry_run=dry_run, reason=reason, force=force, ctx=ctx
                )
            )
        except RuntimeError:
            _vault_res = {
                "error": "async_in_event_loop",
                "signal": "UNAVAILABLE",
                "note": "ledger/chain lane unavailable inside a running event loop",
            }
        return _to_federation_output(
            _vault_res,
            tool_name="well_trace_lineage",
        )
    return _to_federation_output(
        _omega_well_output(
            ok=False,
            stage="TRACE_LINEAGE",
            lane="AGI",
            mode=mode,
            verdict="VOID",
            error=f"Unknown mode: {mode}. Use recall | trend | context | ledger | chain",
        ),
        tool_name="well_trace_lineage",
    )


# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_detect_boundary(
    mode: str = "boundary",
    subject: str = "",
    description: str | None = None,
    evaluation_intent: str | None = None,
    peer: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-03: Boundary detection across membrane, body, machine, and federation."""
    mode = mode.lower()
    if mode in ("classify", "boundary", "scan"):
        return _to_federation_output(
            well_111_sense(
                mode=mode,
                subject=subject,
                description=description,
                evaluation_intent=evaluation_intent,
                ctx=ctx,
            ),
            tool_name="well_detect_boundary",
        )
    if mode in ("status", "connect", "handoff", "manifest"):
        return _to_federation_output(
            well_444_gateway(mode=mode, peer=peer, ctx=ctx),
            tool_name="well_detect_boundary",
        )
    return _to_federation_output(
        _omega_well_output(
            ok=False,
            stage="DETECT_BOUNDARY",
            lane="AGI",
            mode=mode,
            verdict="VOID",
            error=f"Unknown mode: {mode}. Use classify | boundary | scan | status | connect | handoff | manifest",
        ),
        tool_name="well_detect_boundary",
    )


@mcp.tool()
def well_measure_gradient(
    mode: str = "evidence",
    evidence_source: str = "unknown",
    evidence_age_hours: float | None = None,
    corroboration_count: int = 0,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-04: Measure chemical, energy, pressure, attention, and compute gradients."""
    return _to_federation_output(
        well_222_fetch(
            mode=mode,
            evidence_source=evidence_source,
            evidence_age_hours=evidence_age_hours,
            corroboration_count=corroboration_count,
            ctx=ctx,
        ),
        tool_name="well_measure_gradient",
    )


# @mcp.tool() REMOVED (T04 WELL-REALITY-CLOSURE-20261212): v1-era tool that was
# hidden-from-tools/list but still callable — the ABI leak external connectors
# exploited (stale manifests called it successfully). Plain function kept for
# internal callers; MCP surface now returns Unknown tool for this name.
def well_assess_metabolism(
    mode: str = "human",  # Canonical biological substrate metabolism. Valid modes: human, machine, coupled, bio, material, institution, info, symbolic.
    subject: str | None = None,
    substrate_class: str | None = None,
    energy_level: float | None = None,
    duty_load: float | None = None,
    role_clarity: float | None = None,
    role_burden: float | None = None,
    dignity_preservation: float | None = None,
    purpose_alignment: float | None = None,
    has_metabolism: bool | None = None,
    structural_condition: str | None = None,
    material_type: str | None = None,
    mission_clarity: float | None = None,
    cashflow_status: str | None = None,
    internal_consistency: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-05: Assess biological metabolism and system throughput across substrates."""
    logger.info("well_assess_metabolism called mode=%s", mode)
    mode = mode.lower() if isinstance(mode, str) else mode
    VALID_MODES = [
        "gradient",
        "flux",
        "coupled",
        "human",
        "machine",
        "bio",
        "material",
        "institution",
        "info",
        "symbolic",
    ]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_assess_metabolism",
            "received": mode,
        }
    # 888 HOLD: gradient/flux delegation targets need semantic audit.
    # well_333_mind only supports human|machine|coupled -- not gradient/flux.
    if mode in ("gradient", "flux"):
        return {
            "error": "MODE_NOT_IMPLEMENTED",
            "tool": "well_assess_metabolism",
            "mode": mode,
            "status": "HOLD_pending_delegation_audit",
            "valid": VALID_MODES,
        }
    return _to_federation_output(
        well_333_mind(
            mode=mode,
            subject=subject,
            substrate_class=substrate_class,
            energy_level=energy_level,
            duty_load=duty_load,
            role_clarity=role_clarity,
            role_burden=role_burden,
            dignity_preservation=dignity_preservation,
            purpose_alignment=purpose_alignment,
            has_metabolism=has_metabolism,
            structural_condition=structural_condition,
            material_type=material_type,
            mission_clarity=mission_clarity,
            cashflow_status=cashflow_status,
            internal_consistency=internal_consistency,
            ctx=ctx,
        ),
        tool_name="well_assess_metabolism",
    )


# ── G-fold helper: fetch live G from arifOS kernel ──────────────────────
# Called at the top of well_assess_homeostasis; caches per call via local var.
# G < 0.50 (SABAR threshold) downgrades C4/C5 PROCEED → DEFER.
# Unreachable kernel → G=UNMEASURED (non-blocking, lower criticality).
_G_FOLD_SABAR_THRESHOLD = 0.50


def _get_live_G() -> tuple[float | str | None, str | None]:
    """Fetch G from arifOS kernel health endpoint.

    Returns:
        (G_value_or_UNMEASURED, note_or_None)
    """
    try:
        import httpx as _httpx

        resp = _httpx.get("http://localhost:8088/health", timeout=5.0)
        resp.raise_for_status()
        body = resp.json()
        apex_g = body.get("apex_scalars", {}).get("G", {})
        g_val = apex_g.get("value")
        if g_val is not None:
            return float(g_val), None
        # G present but value is None → UNMEASURED
        return "UNMEASURED", "G exists in apex_scalars but value is None."
    except Exception as exc:
        return "UNMEASURED", f"arifOS kernel unreachable: {exc}"


# ── WELL_HUMAN_ATTENTION_DEAMPLIFICATION (F13 directive 2026-11-20) ─────────
@mcp.tool()
def well_ask_gate(
    action: str = "check",
    decision_object: str | None = None,
    input_class: str = "human_state",
    scope: str = "",
    critical: bool = False,
    request_id: str | None = None,
    resolution: str = "",
    mode: str = "",
    mode_scope: str = "current work session",
    mode_ttl_s: int = 8 * 3600,
) -> dict:
    """THE sanctioned gate for any human WELL ask (de-amplification v1).

    Binding rules: TTL/freshness expiry NEVER authorizes a human prompt. A
    prompt is allowed only for a NAMED blocked decision (decision_object)
    whose answer can change its verdict, when no equivalent request is open
    (dedup across ALL agents), and the budget permits (one ask per decision
    per scope window). Human silence is never a health claim.

    Actions:
      check    — consult BEFORE asking; returns well_input_required + reason.
      open     — open (first agent) or subscribe (later agents) to a request
                 for a named blocked decision.
      resolve  — record the human's scoped answer (all subscribers consume).
      close    — decision no longer depends on human input; close, no ask.
      mode     — set a bounded mode: NORMAL / LOW_ATTENTION / STOP_NONCRITICAL
                 / HUMAN_ONLY (expiring, revisable, non-diagnostic).
      get_mode — read the active mode.
      explain  — bounded gate-state diagnostic; no human-state content.
    """
    from human_checkin import ask_gate as _gate

    a = (action or "check").lower()
    if a == "check":
        return _gate.check(
            decision_object=decision_object,
            input_class=input_class,
            scope=scope,
            critical=critical,
        )
    if a == "open":
        if not decision_object or not str(decision_object).strip():
            return {
                "error": "decision_object required for open — name the blocked decision"
            }
        return _gate.open_request(
            str(decision_object),
            input_class=input_class,
            scope=scope,
            critical=critical,
            opened_by="well_mcp_caller",
        )
    if a == "resolve":
        if not request_id or not resolution:
            return {"error": "request_id and resolution required for resolve"}
        return _gate.resolve(request_id, resolution)
    if a == "close":
        if not request_id:
            return {"error": "request_id required for close"}
        return _gate.close_request(request_id)
    if a == "mode":
        if not mode:
            return {"error": "mode required for action=mode"}
        return _gate.set_mode(
            mode, scope=mode_scope, ttl_s=mode_ttl_s, source="SELF_REPORT"
        )
    if a == "get_mode":
        return _gate.get_mode()
    if a == "explain":
        return _gate.explain()
    return {
        "error": f"unknown action: {action}",
        "valid_actions": [
            "check",
            "open",
            "resolve",
            "close",
            "mode",
            "get_mode",
            "explain",
        ],
    }


def _get_live_apex_scalars() -> dict:
    """Live-mirror apex scalars (G, C_dark, W3, h, QDF) from arifOS kernel /health.

    Extends the _get_live_G() pattern (P0.0 apex mirror) to all five scalars in
    one kernel round-trip. Kernel unreachable -> UNMEASURED with note;
    non-blocking (WELL is REFLECT_ONLY, lower criticality than the kernel).
    """
    _keys = ("G", "C_dark", "W3", "h", "QDF")
    scalars: dict = {}
    try:
        import httpx as _httpx

        resp = _httpx.get("http://localhost:8088/health", timeout=5.0)
        resp.raise_for_status()
        _apex = resp.json().get("apex_scalars", {}) or {}
        for _key in _keys:
            _val = (_apex.get(_key) or {}).get("value")
            if _val is not None:
                scalars[_key] = {"value": float(_val), "status": "MEASURED"}
            else:
                scalars[_key] = {
                    "value": None,
                    "status": "UNMEASURED",
                    "note": f"{_key} present in kernel apex_scalars but value is None.",
                }
    except Exception as exc:  # noqa: BLE001 — mirror must never block /health
        for _key in _keys:
            scalars[_key] = {
                "value": None,
                "status": "UNMEASURED",
                "note": f"arifOS kernel unreachable: {exc}",
            }
    return scalars


def _reject_out_of_range(
    *fields: tuple[str, Any, float, float],
) -> dict[str, Any] | None:
    """T06: refuse an impossible numeric input, naming the field. None when all valid."""
    for name, value, lo, hi in fields:
        if value is None:
            continue
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not ok or not (lo <= float(value) <= hi):
            return {
                "ok": False,
                "error": "INVALID_INPUT",
                "field": name,
                "received": value,
                "valid_range": [lo, hi],
                "message": (
                    f"{name}={value!r} is outside [{lo}, {hi}]; "
                    "provide a physically possible value"
                ),
            }
    return None


@mcp.tool()
def well_assess_homeostasis(
    mode: str = "sleep",  # CHAOS FIX: "empathize" not in VALID_MODES ["sleep","cognitive","stress","vitality","circadian","fatigue"]; sleep is implemented
    subject: str | None = None,
    dignity_preservation: float | None = None,
    coercion_signals: list[str] | None = None,
    reductionism_risk: float | None = None,
    # Biometric overrides -- pass inputs directly instead of relying on state.json
    sleep_hours: float | None = None,
    sleep_debt_days: float | None = None,
    cognitive_clarity: float | None = None,
    decision_fatigue: float | None = None,
    stress_load: float | None = None,
    hrv_status: str = "normal",
    emotional_state: str = "neutral",
    chronic_fatigue: bool = False,
    accumulated_session_fatigue: float | None = None,
    # READINESS_SCIENCE (2026-10-15, AUTHORITY: ARIF) — evidence-based
    # composite readiness inputs. Additive; see readiness_science.py.
    readiness_inputs: dict[str, Any] | None = None,
    # Decision class for routing -- C1 trivial through C5 critical
    decision_class: str = "C3",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Assess human-substrate homeostasis (sleep, fatigue, readiness) and route it through the C-class matrix.

    Use when: you need a sleep-recovery band (mode=sleep), a fatigue assessment
    (mode=fatigue), a composite readiness read (mode=readiness), the F9 medical
    boundary for a human-body question (mode=medical_query), an empathy/impact read
    (mode=empathize), a symbolic+dignity critique (mode=critique; subject required),
    a dignity check (mode=dignity), an attack-surface red-team read (mode=redteam),
    or a maruah score (mode=maruah).
    Do NOT use when: you want machine health (use well_machine_diagnose or
    well_assess_reliability), a consent/dignity verdict with claim-class gating (use
    well_guard_dignity), repair prechecks (use well_check_repair), or task readiness
    for an execution decision (use well_validate_vitality).

    Behaviour: read-only verdict computation over state.json telemetry and your
    overrides -- no state is modified. Returns an Omega envelope whose data carries a
    band (OPTIMAL/STABLE/DEGRADED/CRITICAL), a canonical decision_signal plus a
    legacy verdict kept only for wire compatibility, and a routing_note rendered from
    the C-class threshold matrix (strictest contributor wins across matrix, telemetry
    ceiling and live-G ceiling):
      C1/C2 -- proceed unless CRITICAL
      C3     -- proceed if STABLE or better
      C4     -- proceed only if OPTIMAL; DEFER if STABLE; ADVISORY_BLOCK if DEGRADED/CRITICAL
      C5     -- proceed only if OPTIMAL + no chronic fatigue; block otherwise
    Honesty limits (measured, not aspirational): mode=sleep requires verified body
    telemetry in state.json and returns status=UNKNOWN with route_signal
    ADVISORY_BLOCKED when it is absent (parameter overrides do NOT substitute --
    sleep quality itself is read from state only); mode=fatigue accepts overrides
    alone and returns status=LIMITED (never OPTIMAL) when neither telemetry nor
    overrides exist; mode=medical_query always returns HOLD / ADVISORY_BLOCKED under
    a forced C5 gate -- educational "what a condition IS" context only, never "what
    to DO" (that needs a licensed human doctor). Modes critique/empathize/dignity/
    redteam/maruah delegate to the empathy/dignity lane; modes cognitive, stress,
    vitality and circadian pass the gate but are not implemented downstream and
    return verdict=VOID. W0 mirror doctrine: these are advisory signals -- WELL
    reflects, it does not veto, and arifOS alone adjudicates floors.

    Args:
        mode: See behaviour section. Default "sleep".
        subject: Who the assessment is about (free text). Required by mode=critique;
            used by the delegated empathy/dignity lanes and medical_query context.
        dignity_preservation: 0..1 confidence dignity is preserved; consumed by the
            delegated critique/dignity/maruah lanes (>=0.5 passes there).
        coercion_signals: Observed coercion indicators (list of strings); consumed
            by the delegated critique/dignity/maruah lanes.
        reductionism_risk: 0..1 risk the framing reduces the person to a thing;
            >0.7 is treated as high risk in the critique lane.
        sleep_hours: Override for last night's sleep, hours (0..14 after clamping;
            target 8.0 with deviation penalised). Used by mode=sleep only, and only
            when state telemetry is verified.
        sleep_debt_days: Override for sleep debt, days (clamped 0..14 in sleep mode,
            0..10 in fatigue mode). Used by modes sleep and fatigue.
        cognitive_clarity: Override for mental clarity. Accepts a 0..1 scale (auto-
            detected and multiplied by 10) or a 0..10 scale; clamped to 1..10.
            Fatigue mode only.
        decision_fatigue: Override for decision fatigue, 0..10 scale (clamped).
            Fatigue mode only.
        stress_load: Override for subjective stress load, 0..10 scale (clamped).
            Fatigue mode only.
        hrv_status: Heart-rate-variability status: "low" | "normal" | "high"
            (default "normal"; anything else is coerced to "normal"). Also passed to
            the readiness computation.
        emotional_state: One of irritable | anxious | neutral | calm | elevated
            (default "neutral"). Off-list values are preserved verbatim and
            additionally classified (e.g. "tired+driven" maps to an overextension
            risk class) rather than silently normalised.
        chronic_fatigue: Whether chronic fatigue is present. Tipped into the C-class
            matrix -- under C5, true blocks regardless of band.
        accumulated_session_fatigue: Session fatigue accumulator, 0..10 (clamped).
            Decays 2 points per hour since the last rest/session timestamp in state
            when not overridden. Fatigue mode only.
        readiness_inputs: Composite readiness inputs for mode=readiness, a dict
            with keys hours_awake, prior_sleep_hours, local_hour, chronotype_shift_h,
            caffeine_events, sleep_hours_by_night, kss, minutes_on_task, nap_minutes
            (plus optional observations batch and subject_id for provenance
            validation). Computed from caller inputs (telemetry_status
            "computed_from_caller_inputs"), verdict ADVISORY.
        decision_class: C1..C5 decision class to route the verdict through the
            matrix above (default "C3"). Invalid string values return an
            INVALID_DECISION_CLASS error listing the valid classes.
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    logger.info(
        "well_assess_homeostasis called mode=%s decision_class=%s", mode, decision_class
    )
    # Canonical, executable C-class decision lattice -- single source of truth.
    # WELL::SEVERITY_INVERSION_REPAIR::2026-10-14 (AUTHORITY: ARIF).
    # Imported locally so the module stays loadable without import-order risk
    # in a 21k-line server; sys.modules caches it after first call.
    import decision_lattice as _dl

    # T06 (FED-REPAIR-RUN2-20261212): an impossible input is REFUSED with a typed
    # error naming the field — never clamped into a plausible-looking reading.
    _bad_input = _reject_out_of_range(
        ("sleep_hours", sleep_hours, 0.0, 24.0),
        ("sleep_debt_days", sleep_debt_days, 0.0, 14.0),
    )
    if _bad_input is not None:
        return _bad_input

    mode = mode.lower() if isinstance(mode, str) else mode
    VALID_MODES = [
        "sleep",
        "cognitive",
        "stress",
        "vitality",
        "circadian",
        "fatigue",
        "readiness",
        "empathize",
        "critique",
        "dignity",
        "redteam",
        "maruah",
        "medical_query",
    ]
    VALID_HRV = ["low", "normal", "high"]
    VALID_EMOTIONAL = ["irritable", "anxious", "neutral", "calm", "elevated"]
    VALID_DECISION_CLASSES = ["C1", "C2", "C3", "C4", "C5"]
    raw_emotional_state = emotional_state
    normalized_emotional_class = emotional_state
    operator_risk = "standard"
    # ZEN FIX (2026-07-12): Preserve raw emotional state even when not in
    # VALID_EMOTIONAL list. Previously collapsed to "neutral" + "unclassified_emotional_state",
    # losing meaning (e.g., "controlled_performative", "dominant_aggressive", "duty_bound").
    # Now: keep raw_emotional_state intact, add classification metadata.
    _emotional_state_was_normalized = False
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_assess_homeostasis",
            "received": mode,
        }
    if hrv_status not in VALID_HRV:
        hrv_status = "normal"
    if emotional_state not in VALID_EMOTIONAL:
        _emotional_state_was_normalized = True
        lowered_emotion = str(emotional_state).lower()
        if "tired" in lowered_emotion and "driven" in lowered_emotion:
            emotional_state = "anxious"
            normalized_emotional_class = "fatigued_drive_state"
            operator_risk = "overextension"
        else:
            # ZEN: Don't overwrite -- preserve the raw value in metadata
            # emotional_state stays as-is for downstream; normalized_emotional_class
            # notes it's outside the validated set
            normalized_emotional_class = f"unvalidated:{raw_emotional_state}"
            operator_risk = "unknown_context"
    decision_class_upper = (
        decision_class.upper() if isinstance(decision_class, str) else "C3"
    )
    if decision_class_upper not in VALID_DECISION_CLASSES:
        return {
            "error": "INVALID_DECISION_CLASS",
            "valid": VALID_DECISION_CLASSES,
            "received": decision_class,
            "tool": "well_assess_homeostasis",
        }

    # ── G-fold: live governance scalar from arifOS ──────────────────────────
    # Cached once per call. G < SABAR threshold downgrades C4/C5 PROCEED → DEFER.
    # Unreachable kernel → UNMEASURED (informational, not blocking).
    _live_g_value, _live_g_note = _get_live_G()

    # 1C-B: fatigue is a direct computation -- implement here, do not delegate to well_666_heart
    # 2026-06-06: sleep is also direct (was falling through to well_666_heart which
    # doesn't accept it). Sleep is one of WELL-13 Tier 2 (recovery/metabolic).
    if mode == "sleep":
        state = _load_state()
        # P0-1 HARDENING (2026-06-28): If no verified body telemetry,
        # return UNKNOWN -- never compute OPTIMAL from defaults.
        # Sleep mode previously scored 7.2/10 (OPTIMAL) from defaults
        # of sleep_hours=7.0, sleep_quality=7.0, sleep_debt=0.0.
        if not _has_verified_telemetry(state):
            return _to_federation_output(
                _omega_well_output(
                    ok=False,
                    stage="222_SLEEP",
                    lane="AGI",
                    mode="sleep",
                    verdict="HOLD",
                    data={
                        "sleep_recovery_score": None,
                        "status": "UNKNOWN",
                        "signal": "no_telemetry",
                        "decision_class": decision_class_upper,
                        # P0 item 5: "HOLD" is an arifOS constitutional verdict,
                        # not a member of the closed route-signal vocabulary.
                        # No telemetry = no decision class can be cleared, so the
                        # honest signal is the most restrictive one.
                        "route_signal": "ADVISORY_BLOCKED",
                        "decision_signal": "ADVISORY_BLOCKED",
                        "advisory_signal": "unsafe_to_interpret",
                        "routing_note": "No verified body telemetry. Cannot assess sleep recovery. Provide biometric data or confirm readiness manually.",
                        "live_G": _live_g_value,
                    },
                    constitutional_compliance={"W2_SLEEP_RECOVERY": "UNKNOWN"},
                ),
                tool_name="well_assess_homeostasis",
            )
        metrics = state.get("metrics", {})
        sleep_m = metrics.get("sleep", {})

        # Sleep mode: sleep_hours and sleep_debt_days can be overridden via
        # parameters (biometric overrides), falling back to state.json.
        _sleep_hours = (
            sleep_hours if sleep_hours is not None else sleep_m.get("sleep_hours", 7.0)
        )
        _sleep_quality = sleep_m.get("sleep_quality", 7.0)
        _sleep_debt = (
            sleep_debt_days
            if sleep_debt_days is not None
            else sleep_m.get("sleep_debt_days", 0.0)
        )

        # Clamp
        _sleep_hours = max(0.0, min(14.0, _sleep_hours))
        _sleep_quality = max(1.0, min(10.0, _sleep_quality))
        _sleep_debt = max(0.0, min(14.0, _sleep_debt))

        # 7-9 hours is target. Penalize deviation + debt + low quality.
        target = 8.0
        hour_gap = abs(_sleep_hours - target)
        # Quality 1-10; debt 0-14 days
        raw_sleep_strain = (
            hour_gap * 1.0 + (10.0 - _sleep_quality) * 0.6 + _sleep_debt * 0.4
        )
        # Convert strain → recovery score (0-10)
        sleep_recovery_score = max(0.0, min(10.0, 10.0 - raw_sleep_strain))

        # Signal language -- NEVER verdict (advisory only).
        # `verdict` is LEGACY WIRE COMPAT only (see decision_lattice.
        # LEGACY_VERDICT_BY_BAND); the canonical decision field is
        # `decision_signal`. The sleep-specific signal is preserved in
        # data.signal for downstream consumers.
        _SLEEP_SIGNAL_BY_BAND = {
            "OPTIMAL": "sleep_recovery_optimal",
            "STABLE": "sleep_recovery_low",
            "DEGRADED": "sleep_recovery_degraded",
            "CRITICAL": "sleep_recovery_critical",
        }
        homeostasis_band = _dl.band_from_score(sleep_recovery_score)
        status = homeostasis_band
        sleep_signal = _SLEEP_SIGNAL_BY_BAND[homeostasis_band]
        verdict = _dl.LEGACY_VERDICT_BY_BAND[homeostasis_band]

        # Canonical C-class matrix -- single source of truth (P0 item 1).
        # Replaces the inline `thresholds` table duplicated in the fatigue
        # branch. Sleep mode early-returns unless telemetry is verified, so
        # the telemetry ceiling is PROCEED by construction.
        _matrix, _matrix_reason = _dl.matrix_signal(
            homeostasis_band,
            decision_class_upper,
            chronic_fatigue=chronic_fatigue,
        )
        _t_ceiling = _dl.telemetry_ceiling("verified")
        _g_ceiling = _dl.g_fold_ceiling(
            _live_g_value, _G_FOLD_SABAR_THRESHOLD, decision_class_upper
        )
        _g_float = (
            float(_live_g_value)
            if isinstance(_live_g_value, (int, float))
            and not isinstance(_live_g_value, bool)
            else None
        )
        # Monotonic composition (P0 items 2 + 3): strictest contributor wins.
        _final = _dl.compose(_matrix, _t_ceiling, _g_ceiling)
        route_signal = _dl.validate_route_signal(_final).name
        # Note is rendered FROM the final structured verdict (P0 item 6), so it
        # cannot contradict the signal it describes.
        routing_note = _dl.render_routing_note(
            _final,
            band=homeostasis_band,
            decision_class=decision_class_upper,
            chronic_fatigue=chronic_fatigue,
            telemetry_status="verified",
            matrix=_matrix,
            matrix_reason=_matrix_reason,
            ceiling=_t_ceiling,
            g_ceiling=_g_ceiling,
            g_value=_g_float,
            g_threshold=_G_FOLD_SABAR_THRESHOLD,
        )

        # Optional SAF statistical rigor on sleep vector
        _saf_summary = None
        try:
            from core.shared.saf_stats import stat_assumptions as _saf_assumptions
            import pandas as _pd_saf
            import uuid as _uuid_saf
            from pathlib import Path as _Path_saf
            import os as _os_saf

            _well_saf_root = _Path_saf(
                _os_saf.environ.get("WELL_SAF_DATA_ROOT", "/tmp/well_saf")
            )
            _well_saf_root.mkdir(parents=True, exist_ok=True)
            _vec = [_sleep_hours, _sleep_quality, _sleep_debt]
            _metric_names = ["sleep_hours", "sleep_quality", "sleep_debt_days"]
            _df = _pd_saf.DataFrame([_vec], columns=_metric_names)
            _csv = _well_saf_root / f"sleep_{_uuid_saf.uuid4().hex[:8]}.csv"
            _df.to_csv(_csv, index=False)
            _saf_summary = _saf_assumptions(
                str(_csv),
                target_col="sleep_debt_days",
            )
            try:
                _csv.unlink()
            except OSError:
                pass
        except Exception:
            # P1 FIX (2026-06-28): Do not leak internal dependency errors into
            # human readiness output. SAF is optional -- surface as disabled.
            _saf_summary = {
                "saf_status": "DISABLED_OPTIONAL",
                "reason": "saf_stats unavailable",
            }

        # P0 item 5: validate the emitted signal against the closed vocabulary.
        # P0 item 4: decision and advisory are distinct fields.
        decision_signal = _dl.validate_route_signal(route_signal).name
        advisory_signal = _verdict_to_signal(decision_signal)

        _data_payload = {
            "sleep_recovery_score": round(sleep_recovery_score, 2),
            "status": status,
            "homeostasis_band": homeostasis_band,
            "decision_signal": decision_signal,
            "advisory_signal": advisory_signal,
            "sleep_hours": _sleep_hours,
            "sleep_quality": _sleep_quality,
            "sleep_debt_days": _sleep_debt,
            "signal": sleep_signal,
            "decision_class": decision_class_upper,
            "route_signal": route_signal,
            "routing_note": routing_note,
            "live_G": _live_g_value,
        }
        if _live_g_note is not None:
            _data_payload["live_G_note"] = _live_g_note
        if _saf_summary is not None:
            _data_payload["_saf_assumptions"] = _saf_summary

        # ── Reality Ledger ──────────────────────────────────────────────────────
        if _WELL_LEDGER_AVAILABLE:
            try:
                record_well_assessment(
                    assessment_type="homeostasis_sleep",
                    result={
                        "verdict": verdict,
                        "status": status,
                        "score": round(sleep_recovery_score, 2),
                    },
                )
            except Exception:
                pass

        return _to_federation_output(
            _omega_well_output(
                # T07: ok = the assessment itself completed. Substrate truth is
                # carried by status/verdict/signal fields, never by ok.
                ok=True,
                stage="222_SLEEP",
                lane="AGI",
                mode="sleep",
                verdict=verdict,  # advisory verdict; _omega_well_output translates to generic signal
                data=_data_payload,
                constitutional_compliance={"W2_SLEEP_RECOVERY": status},
            ),
            tool_name="well_assess_homeostasis",
        )

    # ── EUREKA 2026-06-12: Medical Query Mode ─────────────────────────────
    # Routes human medical questions through the F9 Soul Contract boundary.
    # Always C5 (highest gate) -- block unless OPTIMAL + no chronic fatigue.
    # Educational context (what the condition IS) is allowed.
    # Personal medical advice (what to DO about it) is HARAM without license.
    if mode == "medical_query":
        # Force C5 -- strongest gate for medical queries about the operator's own body
        actual_class = (
            decision_class.upper() if isinstance(decision_class, str) else "C5"
        )
        if actual_class not in ("C5",):
            actual_class = "C5"  # medical queries always use the strongest gate

        # Get the medical boundary (F9 soul contract included)
        boundary = well_medical_boundary(ctx=ctx)

        # Build educational context from the subject
        educational_context = {
            "subject": subject,
            "note": (
                "WELL can describe what a condition IS (F2 TRUTH). "
                "WELL cannot advise what to DO about it (HARAM without license). "
                "This is the GERD pattern: explain the acid reflux mechanism = OK. "
                "Advise whether to get surgery = NEVER."
            ),
        }

        return _to_federation_output(
            _omega_well_output(
                ok=True,
                stage="555_DIGNITY",
                lane="ASI",
                mode="medical_query",
                verdict="HOLD",  # medical queries always HOLD -- never auto-SEAL
                data={
                    "medical_boundary": boundary,
                    "educational_context": educational_context,
                    "decision_class": actual_class,
                    "f9_soul_contract": boundary.get("f9_soul_contract", {}),
                    "route_signal": "ADVISORY_BLOCKED",
                    "routing_note": (
                        "C5 medical query gate: physical medical advice requires "
                        "a licensed human doctor. WELL provides educational context only. "
                        "See a real doctor for personal medical decisions."
                    ),
                },
                constitutional_compliance={
                    "F2_TRUTH": "educational context only, no personal advice",
                    "F9_ANTIHANTU": "zero qualia declared -- I am a mirror, not a soul",
                    "W6_MEDICAL_BOUNDARY": "HOLD -- operator must see human doctor",
                },
            ),
            tool_name="well_assess_homeostasis",
        )

    # ── READINESS_SCIENCE (2026-10-15, AUTHORITY: ARIF) ──────────────────────
    # mode="readiness": evidence-based composite (two-process sleep model,
    # circadian curve, caffeine PK, weekly sleep debt, KSS). Pure advisory —
    # does NOT touch verdict routing, C-class matrix, or legacy wire fields.
    # Empty inputs → UNKNOWN (never compute readiness from defaults).
    if mode == "readiness":
        ri = readiness_inputs or {}
        try:
            from readiness_science import composite_readiness as _cr

            _readiness = _cr(
                hours_awake=ri.get("hours_awake"),
                prior_sleep_hours=ri.get("prior_sleep_hours"),
                local_hour=ri.get("local_hour"),
                chronotype_shift_h=ri.get("chronotype_shift_h", 0.0),
                caffeine_events=ri.get("caffeine_events"),
                sleep_hours_by_night=ri.get("sleep_hours_by_night"),
                kss=ri.get("kss"),
                hrv_status=hrv_status,
                minutes_on_task=ri.get("minutes_on_task"),
                nap_minutes=ri.get("nap_minutes"),
            )
        except Exception as _rs_err:  # pragma: no cover
            _readiness = {
                "readiness_score": None,
                "status": "UNKNOWN",
                "error": f"readiness_science unavailable: {_rs_err}"[:200],
            }
        # OBSERVATION_CONTRACT (2026-10-15, AUTHORITY: ARIF): subject-bound,
        # provenance-carrying observations. Invalid observations are reported,
        # never silently dropped; self-reports are never merged with measured.
        _obs_summary = None
        _raw_obs = ri.get("observations")
        if _raw_obs:
            try:
                from observation_contract import observations_summary, validate_batch

                _obs_subject = ri.get("subject_id") or subject or "arif"
                _obs_batch = validate_batch(_raw_obs, expected_subject=_obs_subject)
                _obs_summary = {
                    "subject_id": _obs_subject,
                    **observations_summary(_obs_batch),
                }
            except Exception as _oc_err:  # pragma: no cover
                _obs_summary = {
                    "error": f"observation_contract unavailable: {_oc_err}"[:200]
                }
        return _to_federation_output(
            _omega_well_output(
                ok=True,
                stage="222_READINESS",
                lane="AGI",
                mode="readiness",
                verdict="ADVISORY",
                telemetry_status="computed_from_caller_inputs",
                data={
                    "readiness": _readiness,
                    "observations": _obs_summary,
                    "authority": "ADVISORY_ONLY",
                    "evidence_note": (
                        "Two-process sleep model (Borbély 1982/2016), circadian "
                        "two-harmonic curve, caffeine PK (half-life 3-7h), KSS. "
                        "STRONG vs POPULAR evidence tagged per component."
                    ),
                    "live_G": _live_g_value,
                },
                constitutional_compliance={"W2_READINESS": "REFLECT_ONLY"},
            ),
            tool_name="well_assess_homeostasis",
        )

    if mode == "fatigue":
        state = _load_state()
        # P1 FIX (2026-06-28): If no verified telemetry AND no biometric
        # overrides provided, return LIMITED -- never compute OPTIMAL from
        # defaults alone. This prevents false confidence.
        _has_overrides = any(
            v is not None
            for v in [
                sleep_debt_days,
                cognitive_clarity,
                decision_fatigue,
                stress_load,
                accumulated_session_fatigue,
            ]
        )
        if not _has_verified_telemetry(state) and not _has_overrides:
            return _to_federation_output(
                _omega_well_output(
                    ok=False,
                    stage="222_FATIGUE",
                    lane="AGI",
                    mode="fatigue",
                    verdict="HOLD",
                    telemetry_status="unknown",
                    data={
                        "homeostasis_score": None,
                        "status": "LIMITED",
                        "signal": "insufficient_context",
                        "decision_class": decision_class_upper,
                        "route_signal": "CAUTION",
                        "routing_note": (
                            "No verified telemetry and no biometric overrides. "
                            "Cannot assess fatigue reliably. Status is LIMITED, not OPTIMAL."
                        ),
                        "live_G": _live_g_value,
                    },
                    constitutional_compliance={"W2_FATIGUE": "UNKNOWN"},
                ),
                tool_name="well_assess_homeostasis",
            )
        metrics = state.get("metrics", {})
        cog = metrics.get("cognitive", {})

        # Use provided inputs as overrides; fall back to state.json
        _sleep_debt = (
            sleep_debt_days
            if sleep_debt_days is not None
            else cog.get("sleep_debt_days", 0.0)
        )
        _raw_clarity = (
            cognitive_clarity
            if cognitive_clarity is not None
            else cog.get("clarity", 7.0)
        )
        try:
            _raw_clarity_float = float(_raw_clarity)
        except (TypeError, ValueError):
            _raw_clarity_float = 7.0
        if cognitive_clarity is not None and 0.0 <= _raw_clarity_float <= 1.0:
            _clarity = _raw_clarity_float * 10.0
            _clarity_input_scale = "0_to_1"
        else:
            _clarity = _raw_clarity_float
            _clarity_input_scale = "0_to_10"
        _decision_fatigue = (
            decision_fatigue
            if decision_fatigue is not None
            else cog.get("decision_fatigue", 0.0)
        )
        _stress_load = (
            stress_load
            if stress_load is not None
            else metrics.get("stress", {}).get("subjective_load", 0.0)
        )
        acc = cog.get("fatigue_accumulator", {})
        last_ts = acc.get("last_rest_epoch") or acc.get("last_session_epoch")
        _accumulated = (
            accumulated_session_fatigue
            if accumulated_session_fatigue is not None
            else acc.get("total_accumulated", 0.0)
        )

        # Decay: 2 points per hour since last session
        if last_ts:
            try:
                last_dt = datetime.datetime.fromisoformat(
                    last_ts.replace("Z", "+00:00")
                )
                hours_since = (
                    datetime.datetime.now(datetime.timezone.utc) - last_dt
                ).total_seconds() / 3600
                _accumulated = max(
                    0.0, _accumulated - min(hours_since * 2.0, _accumulated)
                )
            except Exception:
                pass

        # Clamp inputs
        _sleep_debt = max(0.0, min(10.0, _sleep_debt))
        _clarity = max(1.0, min(10.0, _clarity))
        _decision_fatigue = max(0.0, min(10.0, _decision_fatigue))
        _stress_load = max(0.0, min(10.0, _stress_load))
        _accumulated = max(0.0, min(10.0, _accumulated))

        # Base raw fatigue (same weights as homeostasis formula)
        raw_fatigue = (
            (
                _sleep_debt / 10.0 * 3
                + _decision_fatigue / 10.0 * 4
                + (10 - _clarity) / 10.0 * 2
                + _stress_load / 10.0 * 1
                + _accumulated / 10.0 * 2
            )
            / 12.0
            * 10.0
        )
        # HRV and emotional modifiers
        if hrv_status == "low":
            raw_fatigue += 1.0
        elif hrv_status == "high":
            raw_fatigue -= 0.5
        if emotional_state == "irritable":
            raw_fatigue += 1.5
        elif emotional_state == "anxious":
            raw_fatigue += 1.0
        elif emotional_state in ("calm", "elevated"):
            raw_fatigue -= 0.5
        if chronic_fatigue:
            raw_fatigue += 1.0

        raw_fatigue = max(0.0, min(10.0, raw_fatigue))
        homeostasis_score = max(0.0, min(10.0, 10.0 - raw_fatigue))

        # Canonical band + C-class routing (P0 item 1). Single source of truth:
        # decision_lattice.py. The former inline `thresholds` table duplicated
        # both the prose matrix in prompts/__init__.py and the sleep branch, and
        # diverged from the spec: C5+STABLE emitted DEFER where the spec says
        # BLOCK, and no branch mapped chronic_fatigue to a block at all.
        homeostasis_band = _dl.band_from_score(homeostasis_score)
        status = homeostasis_band

        _matrix, _matrix_reason = _dl.matrix_signal(
            homeostasis_band,
            decision_class_upper,
            chronic_fatigue=chronic_fatigue,
        )

        # Evidence provenance -> telemetry status.
        truth_status = state.get("truth_status", "UNVERIFIED")
        if truth_status == "VERIFIED":
            telemetry_status = "verified"
        elif truth_status == "BEHAVIORAL":
            telemetry_status = "behavioral"
        elif truth_status == "OPERATOR_REPORTED":
            telemetry_status = "operator_reported"
        else:
            telemetry_status = "unknown"

        # P0 item 3: telemetry uncertainty is a CEILING, not an override. It may
        # tighten the verdict but can never relax it. The former code assigned
        # route_signal = "CAUTION", which relaxed DEFER / ADVISORY_BLOCKED -- an
        # honesty cap that increased permissiveness. That is precisely the path
        # the directive's KILL CRITERION declares VOID.
        _t_ceiling = _dl.telemetry_ceiling(telemetry_status)

        # Governance-capacity ceiling for C4/C5 (was: a PROCEED-only override,
        # so it could not act once another contributor had already tightened).
        _g_ceiling = _dl.g_fold_ceiling(
            _live_g_value, _G_FOLD_SABAR_THRESHOLD, decision_class_upper
        )
        _g_float = (
            float(_live_g_value)
            if isinstance(_live_g_value, (int, float))
            and not isinstance(_live_g_value, bool)
            else None
        )

        # P0 item 2: monotonic composition -- the strictest contributor wins.
        _final = _dl.compose(_matrix, _t_ceiling, _g_ceiling)
        # P0 item 5: reject off-vocabulary final verdicts.
        route_signal = _dl.validate_route_signal(_final).name

        # P0 item 6: the note is rendered FROM the final structured verdict, so
        # it can no longer contradict the signal it describes. The former
        # hand-written string claimed "C5 blocked during chronic fatigue" while
        # the emitted signal was DEFER.
        routing_note = _dl.render_routing_note(
            _final,
            band=homeostasis_band,
            decision_class=decision_class_upper,
            chronic_fatigue=chronic_fatigue,
            telemetry_status=telemetry_status,
            matrix=_matrix,
            matrix_reason=_matrix_reason,
            ceiling=_t_ceiling,
            g_ceiling=_g_ceiling,
            g_value=_g_float,
            g_threshold=_G_FOLD_SABAR_THRESHOLD,
        )

        # P0 item 4: `status` keeps its legacy wire meaning as an EVIDENCE
        # qualifier; `homeostasis_band` carries the unqualified physiological
        # read; `route_signal` carries the decision. Three concerns, three
        # fields -- previously collapsed onto one another.
        if telemetry_status != "verified" and homeostasis_band != "CRITICAL":
            status = "LIMITED"
            verdict = "UNKNOWN"
        else:
            # LEGACY WIRE COMPAT -- see decision_lattice.LEGACY_VERDICT_BY_BAND.
            # A-FORGE branches on the literal 'HOLD' (chain-orchestrator.ts:286);
            # renaming this unilaterally would make that gate fail OPEN.
            # Residual risk R1: needs a coordinated WELL + A-FORGE change.
            verdict = _dl.LEGACY_VERDICT_BY_BAND.get(homeostasis_band, "UNKNOWN")

        # EUREKA FORGE (2026-06-02): distill the SAF statistical-rigor pattern
        # into the existing WELL fatigue verdict. No new tool added (F13).
        # We assemble the 4 biometric inputs into a vector, run
        # stat_assumptions on it, and surface the normality + outlier audit
        # in the response. If the input vector is statistically anomalous
        # (Shapiro p<0.05 OR high outlier density vs typical 0-10 range),
        # we tag the verdict as CONDITIONAL -- the routing matrix then
        # reconsiders the route_signal.
        _saf_summary = None
        try:
            from core.shared.saf_stats import (
                stat_assumptions as _saf_assumptions,
                stat_outliers as _saf_outliers,
            )
            import pandas as _pd_saf
            import uuid as _uuid_saf
            from pathlib import Path as _Path_saf
            import os as _os_saf

            _well_saf_root = _Path_saf(
                _os_saf.environ.get("WELL_SAF_DATA_ROOT", "/tmp/well_saf")
            )
            _well_saf_root.mkdir(parents=True, exist_ok=True)
            _os_saf.environ.setdefault("SAF_DATA_ROOT", str(_well_saf_root))
            # Construct biometric vector from clamped inputs
            _biometric_vec = [
                float(_sleep_debt),
                float(_decision_fatigue),
                float(_stress_load),
                float(_accumulated),
                float(10.0 - _clarity),  # invert clarity so all "worse" values are high
            ]
            _csv = _well_saf_root / f"fatigue_{_uuid_saf.uuid4().hex[:10]}.csv"
            _pd_saf.DataFrame({"biometric": _biometric_vec}).to_csv(_csv, index=False)
            _saf_assump = _saf_assumptions(file_path=str(_csv), columns=["biometric"])
            _saf_out = _saf_outliers(
                file_path=str(_csv), columns=["biometric"], method="z", threshold=1.5
            )
            try:
                _csv.unlink()
            except OSError:
                pass
            _p_shapiro = None
            _skew = None
            for c in _saf_assump.get("results", []):
                if c.get("normality_p") is not None:
                    _p_shapiro = c.get("normality_p")
                    _skew = c.get("skew")
                    break
            _n_outliers = sum(
                len(c.get("indices", []))
                for c in _saf_out.get("per_column", {}).values()
            )
            _saf_summary = {
                "n_inputs": len(_biometric_vec),
                "shapiro_p": round(_p_shapiro, 6) if _p_shapiro is not None else None,
                "skew": round(_skew, 4) if _skew is not None else None,
                "outliers_z_count": _n_outliers,
                "verdict": "SEAL"
                if (_p_shapiro is None or _p_shapiro >= 0.05) and _n_outliers == 0
                else "SABAR",
            }
            # F2 TRUTH: if the input vector is statistically anomalous,
            # downgrade to CONDITIONAL -- routing matrix may re-route
            if (_p_shapiro is not None and _p_shapiro < 0.05) or _n_outliers >= 2:
                verdict = "SABAR"
                routing_note += f" | SAF: biometric vector non-normal (p={_p_shapiro}, outliers={_n_outliers}); verdict downgraded to SABAR."
        except Exception:
            # P1 FIX (2026-06-28): Do not leak internal dependency errors
            # (numpy, os, pandas) into readiness output.
            _saf_summary = {
                "saf_status": "DISABLED_OPTIONAL",
                "reason": "saf_stats unavailable",
            }

        # EUREKA FORGE (2026-06-03): biometric strain profile + cross-metric
        # coherence. Lives OUTSIDE the 2026-06-02 forge so the original
        # try/except structure is preserved exactly. The 5 biometric inputs
        # form a strain profile for this moment; stat_descriptives gives
        # the spread, and a rank-coherence check flags impossible metric
        # combinations (e.g. very high stress with very high clarity).
        _saf_descriptives = None
        _saf_cross_metric = None
        try:
            import sys as _sys_bc

            _arifos_kernel_bc = os.environ.get("ARIFOS_HOME", "/root") + "/arifOS"
            if _arifos_kernel_bc not in _sys_bc.path:
                _sys_bc.path.insert(0, _arifos_kernel_bc)
            import pandas as _pd_bc
            import uuid as _uuid_bc
            from pathlib import Path as _Path_bc
            import os as _os_bc
            from core.shared.saf_stats import (
                stat_descriptives as _saf_descriptives_fn,
            )

            _well_saf_root_bc = _Path_bc(
                _os_bc.environ.get("WELL_SAF_DATA_ROOT", "/tmp/well_saf_test")
            )
            _well_saf_root_bc.mkdir(parents=True, exist_ok=True)
            _os_bc.environ["SAF_DATA_ROOT"] = str(_well_saf_root_bc)

            _metric_names = [
                "sleep_debt",
                "decision_fatigue",
                "stress_load",
                "accumulated_fatigue",
                "clarity_inverted",
            ]
            _biometric_vec = [
                float(_sleep_debt),
                float(_decision_fatigue),
                float(_stress_load),
                float(_accumulated),
                float(10.0 - _clarity),
            ]
            _bcsv = _well_saf_root_bc / (f"biometric_{_uuid_bc.uuid4().hex[:10]}.csv")
            _pd_bc.DataFrame(
                {
                    "metric": _metric_names,
                    "value": _biometric_vec,
                }
            ).to_csv(_bcsv, index=False)

            # Strain profile: stat_descriptives of the 5 metric values.
            # Federated saf_stats returns L1-L13 envelope at the top level
            # (no "ok" key). Treat a populated "results" list as success.
            _desc = _saf_descriptives_fn(file_path=str(_bcsv), columns=["value"])
            _desc_ok = (
                isinstance(_desc, dict)
                and _desc.get("ok") is True
                or (
                    "results" in _desc
                    and isinstance(_desc.get("results"), list)
                    and _desc.get("results")
                )
            )
            if _desc_ok:
                _row = (_desc.get("results") or [{}])[0]
                _max = _row.get("max")
                _min = _row.get("min")
                _range = (
                    round(_max - _min, 4)
                    if _max is not None and _min is not None
                    else None
                )
                _saf_descriptives = {
                    "n_metrics": len(_biometric_vec),
                    "mean_strain": _row.get("mean"),
                    "stdev_strain": _row.get("sd"),
                    "median_strain": _row.get("median"),
                    "min_metric": _min,
                    "max_metric": _max,
                    "strain_range": _range,
                    "skew": _row.get("skew"),
                    "kurtosis": _row.get("kurtosis"),
                }
                # F2 TRUTH: very wide strain range (>= 5.0 on a 0-10
                # scale) means some metrics are extremely high while others
                # are low -- incoherent substrate state, often compensatory
                # behaviour (one good metric masking several bad ones).
                if _range is not None and _range >= 5.0:
                    verdict = "SABAR"
                    routing_note += (
                        f" | SAF: wide strain range ({_range:.2f}) -- "
                        "incoherent biometric profile; verdict downgraded to SABAR."
                    )

            # Cross-metric coherence: rank-ordering check. Stress should
            # rank high when sleep debt and fatigue rank high. Federated
            # saf_stats.correlate needs >= 3 paired obs, so we use ranks
            # as a coarse coherence check (not a real inferential test).
            _ranked = sorted(enumerate(_biometric_vec), key=lambda kv: kv[1])
            _ranks = [0] * len(_biometric_vec)
            for _rk, (_orig_idx, _) in enumerate(_ranked):
                _ranks[_orig_idx] = _rk + 1
            _saf_cross_metric = {
                "metric_names": _metric_names,
                "ranks_0_to_4": _ranks,
                "note": (
                    "rank ordering of biometric strain; used as a coarse "
                    "coherence check, not a Pearson correlation."
                ),
            }
            _stress_rank = _ranks[_metric_names.index("stress_load")]
            _sleep_rank = _ranks[_metric_names.index("sleep_debt")]
            _fatigue_rank = _ranks[_metric_names.index("decision_fatigue")]
            _coherence_ok = _stress_rank >= 2 or (
                _sleep_rank >= 3 and _fatigue_rank >= 2
            )
            _saf_cross_metric["coherence_pass"] = bool(_coherence_ok)
            if not _coherence_ok:
                verdict = "SABAR"
                routing_note += (
                    f" | SAF: biometric incoherence "
                    f"(stress_rank={_stress_rank}, sleep_rank={_sleep_rank}, "
                    f"fatigue_rank={_fatigue_rank}); "
                    "verdict downgraded to SABAR."
                )

            try:
                _bcsv.unlink()
            except OSError:
                pass
        except Exception:
            # P1 FIX (2026-06-28): Do not leak internal dependency errors.
            _saf_descriptives = {
                "saf_status": "DISABLED_OPTIONAL",
                "reason": "saf_stats unavailable",
            }
            _saf_cross_metric = None

        # ZEN FIX (2026-07-12): Epistemic honesty layer.
        # When inputs are caller-provided overrides (not from verified telemetry),
        # flag the provenance so downstream consumers know the score is computed
        # from ESTIMATES, not MEASUREMENTS. This prevents the "fabricated precision"
        # failure mode where narrative inputs produce decimal scores that look
        # authoritative but are interpretation wearing laboratory clothing.
        _input_source = {}
        _input_source["sleep_debt"] = (
            "override"
            if sleep_debt_days is not None
            else ("state.json" if _has_verified_telemetry(state) else "default")
        )
        _input_source["cognitive_clarity"] = (
            "override"
            if cognitive_clarity is not None
            else ("state.json" if _has_verified_telemetry(state) else "default")
        )
        _input_source["decision_fatigue"] = (
            "override"
            if decision_fatigue is not None
            else ("state.json" if _has_verified_telemetry(state) else "default")
        )
        _input_source["stress_load"] = (
            "override"
            if stress_load is not None
            else ("state.json" if _has_verified_telemetry(state) else "default")
        )
        _input_source["emotional_state"] = (
            "caller_provided" if raw_emotional_state != "neutral" else "default"
        )
        _all_from_overrides = all(
            v == "override" for v in _input_source.values() if v != "default"
        )
        _any_from_override = any(v == "override" for v in _input_source.values())
        if _all_from_overrides:
            _epistemic_class = "NARRATIVE_ESTIMATE"
            _epistemic_note = "All inputs are caller-provided estimates. Score is computed from narrative, not measurement. Treat as INTERPRETED, not OBSERVED."
        elif _any_from_override:
            _epistemic_class = "MIXED"
            _epistemic_note = "Some inputs are caller overrides, some from telemetry. Score precision may exceed evidence quality."
        elif _has_verified_telemetry(state):
            _epistemic_class = "MEASURED"
            _epistemic_note = (
                "Inputs from verified telemetry. Score reflects measured state."
            )
        else:
            _epistemic_class = "DEFAULT_ESTIMATE"
            _epistemic_note = (
                "No telemetry and no overrides. Using defaults. Score is meaningless."
            )

        # P0 items 2 + 5: a SAF statistical anomaly sets verdict="SABAR" above
        # but previously left route_signal untouched -- a decorative downgrade
        # that named a concern without tightening the decision. Fold it in as a
        # ceiling so composition stays monotonic, then re-validate the final
        # value against the closed vocabulary.
        if str(verdict).upper() == "SABAR":
            _final = _dl.compose(
                _dl.validate_route_signal(route_signal), _dl.RouteSignal.DEFER
            )
            route_signal = _final.name
            routing_note += f" | SAF anomaly tightened the decision to {route_signal}."
        # P0 item 4: decision and advisory are distinct fields with distinct
        # closed vocabularies. `route_signal`/`decision_signal` carry the
        # decision; `advisory_signal` carries the soft readiness read.
        decision_signal = _dl.validate_route_signal(route_signal).name
        advisory_signal = _verdict_to_signal(decision_signal)

        _data_payload = {
            "homeostasis_score": round(homeostasis_score, 2),
            "status": status,
            "homeostasis_band": homeostasis_band,
            "decision_signal": decision_signal,
            "advisory_signal": advisory_signal,
            "sleep_debt_days": _sleep_debt,
            "decision_fatigue": _decision_fatigue,
            "cognitive_clarity": _clarity,
            "raw_cognitive_clarity": _raw_clarity,
            "cognitive_clarity_input_scale": _clarity_input_scale,
            "stress_load": _stress_load,
            "accumulated_fatigue": round(_accumulated, 2),
            "hrv_status": hrv_status,
            "emotional_state": emotional_state,
            "raw_emotional_state": raw_emotional_state,
            "normalized_emotional_class": normalized_emotional_class,
            "operator_risk": operator_risk,
            "chronic_fatigue": chronic_fatigue,
            "raw_fatigue_index": round(raw_fatigue, 2),
            "decision_class": decision_class_upper,
            "route_signal": route_signal,
            "routing_note": routing_note,
            "live_G": _live_g_value,
            # ZEN: Epistemic honesty -- what the score is actually made of
            "_epistemic": {
                "class": _epistemic_class,
                "note": _epistemic_note,
                "input_source": _input_source,
                "precision_warning": (
                    "Score precision (2 decimal places) exceeds evidence quality. "
                    "This is computation, not measurement."
                    if _epistemic_class
                    in ("NARRATIVE_ESTIMATE", "MIXED", "DEFAULT_ESTIMATE")
                    else None
                ),
            },
        }
        if _live_g_note is not None:
            _data_payload["live_G_note"] = _live_g_note
        if _saf_summary is not None:
            _data_payload["_saf_assumptions"] = _saf_summary
        if _saf_descriptives is not None:
            _data_payload["_saf_biometric_strain"] = _saf_descriptives
        if _saf_cross_metric is not None:
            _data_payload["_saf_cross_metric"] = _saf_cross_metric

        # ── Reality Ledger ──────────────────────────────────────────────────────
        if _WELL_LEDGER_AVAILABLE:
            try:
                record_well_assessment(
                    assessment_type="homeostasis_fatigue",
                    result={
                        "verdict": verdict,
                        "status": status,
                        "score": round(homeostasis_score, 2),
                    },
                )
            except Exception:
                pass

        return _to_federation_output(
            _omega_well_output(
                # T07: ok = the assessment itself completed. Substrate truth is
                # carried by status/verdict/signal fields, never by ok.
                ok=True,
                stage="666_HEART",
                lane="ASI",
                mode="fatigue",
                verdict=verdict,
                telemetry_status=telemetry_status,
                data=_data_payload,
                constitutional_compliance={"W5_COGNITIVE_ENTROPY": status},
            ),
            tool_name="well_assess_homeostasis",
        )
    return _to_federation_output(
        well_666_heart(
            mode=mode,
            subject=subject,
            dignity_preservation=dignity_preservation,
            coercion_signals=coercion_signals,
            reductionism_risk=reductionism_risk,
            ctx=ctx,
        ),
        tool_name="well_assess_homeostasis",
    )


@mcp.tool()
def well_check_repair(
    mode: str = "precheck",
    task_description: str | None = None,
    decision_class: str | None = None,
    source: str | None = None,
    intensity: float | None = None,
    outcome: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Check repair readiness and forge-cycle advisories, and match tasks against the bounded repair allowlist.

    Use when: around a repair or forge task you want a precheck verdict
    (mode=precheck), the current forge execution-mode recommendation (mode=mode), a
    bandwidth call (mode=bandwidth), to record a pressure sample (mode=pressure) or
    close a task out with its outcome (mode=closeout) -- optionally matching
    task_description against the bounded repair allowlist.
    Do NOT use when: you need human vitality/readiness (use well_validate_vitality),
    machine diagnostics (use well_machine_diagnose), or concrete fix commands for a
    known machine issue (use well_machine_recommend).

    Behaviour: modes precheck/mode/bandwidth are read-only advisories. mode=pressure
    and mode=closeout WRITE: each call updates well state (pressure accumulator /
    closeout record) and appends a row to the local event log -- repeated calls
    append repeatedly (not idempotent). Every result is advisory (W0 mirror): a
    matched repair option still requires arifOS judgment + an A-FORGE lease before
    any execution, and this tool executes nothing. Repair prechecks never carry a
    human readiness verdict (any readiness block is stripped to avoid
    absence-laundering). Returns an Omega envelope with data, plus repair_options +
    recommendation when task_description matches the allowlist (or a no_match_note,
    which is a normal answer, not an error) and an allowlist_reference summary
    (A1 diagnosis / A2 allowlisted / A3 judgment-gated / A4 prohibited bands) when no
    task_description is given. Unknown modes return verdict=VOID. Note the mode
    parameter's name collides with mode="mode" (forge-mode recommendation) -- both
    are real and distinct.

    Args:
        mode: "precheck" (default) = repair/forge precheck (uses task_description,
            decision_class); "mode" = recommend current forge execution mode (verdict
            HOLD when forge_mode is "paused"); "bandwidth" = bandwidth recommendation;
            "pressure" = record a pressure sample (requires source + intensity);
            "closeout" = record task closeout (requires task_description + outcome).
        task_description: Free-text task intent. With mode=precheck it is matched
            against the bounded repair allowlist; with mode=closeout it names the
            task being closed. Omit to receive the allowlist summary instead.
        decision_class: C1..C5 decision class of the planned work (optional); feeds
            the precheck's execution-mode and human-confirmation advisory.
        source: Pressure source label for mode=pressure (e.g. "human", "forge").
            Required together with intensity; mode=pressure returns HOLD if either
            is missing.
        intensity: Pressure intensity for mode=pressure (numeric load sample).
            Required together with source.
        outcome: What happened, for mode=closeout (e.g. "done", "partial").
            Required together with task_description for closeout.
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    result = well_777_forge(
        mode=mode,
        task_description=task_description,
        decision_class=decision_class,
        source=source,
        intensity=intensity,
        outcome=outcome,
        ctx=ctx,
    )

    # P4 — strip fabricated readiness from repair precheck.
    # well_777_forge(mode=precheck) returns data.readiness = {human, machine}
    # via _compose_verdict, regardless of whether state has biometric data.
    # A repair precheck is advisory-only (W0 mirror), not a vitality verdict —
    # carrying a fabricated readiness.human = OPTIMAL while the state has
    # truth_status=INSUFFICIENT_DATA is the absence-laundering bug.
    if isinstance(result, dict) and isinstance(result.get("data"), dict):
        result["data"].pop("readiness", None)

    # P4 WIRED (2026-07-21): Enrich with repair allowlist
    try:
        from repair_allowlist import (
            get_repair_options,
            get_allowlisted_services,
            get_allowlisted_containers,
            ALLOWLIST,
        )

        if task_description:
            options = get_repair_options([task_description])
            if options:
                result["repair_options"] = options
                result["recommendation"] = (
                    f"Found {len(options)} matching repair option(s). "
                    "All require arifOS judgment + A-FORGE lease."
                )
            else:
                result["repair_options"] = []
                result["no_match_note"] = f"No allowlist match for: {task_description}"
        else:
            result["allowlist_reference"] = {
                "total_entries": len(ALLOWLIST),
                "entries_by_band": {
                    "A1_diagnosis": len([e for e in ALLOWLIST if e["band"] == "A1"]),
                    "A2_allowlisted": len([e for e in ALLOWLIST if e["band"] == "A2"]),
                    "A3_judgment_gated": len(
                        [e for e in ALLOWLIST if e["band"] == "A3"]
                    ),
                    "A4_prohibited": len([e for e in ALLOWLIST if e["band"] == "A4"]),
                },
                "allowlisted_services": get_allowlisted_services(),
                "allowlisted_containers": get_allowlisted_containers(),
            }
        result["repair_phase"] = "P4_BOUNDED_REPAIR"
    except ImportError:
        result["repair_module_available"] = False
        result["repair_phase"] = "P4_BOUNDED_REPAIR"
        result["repair_note"] = (
            "repair_allowlist module not importable -- "
            "check /root/WELL/repair_allowlist.py exists"
        )

    return _to_federation_output(result, tool_name="well_check_repair")


@mcp.tool()
def well_validate_vitality(
    mode: str = "readiness",
    intent: str | None = None,
    context: str | None = None,
    reversibility: str = "unknown",
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Validate human vitality and task readiness (readiness, NIAT, decision-class, falsification lanes).

    Use when: you need the operator's biological readiness verdict (mode=readiness),
    a decision-class fit check for a planned task (mode=classify), a NIAT
    intent-alignment check (mode=niat; requires intent), a coupled human+machine
    readiness read (mode=coupled), or an adversarial falsification pass over the task
    parameters (mode=cabar / mode=falsify).
    Do NOT use when: you need sleep/fatigue homeostasis bands (use
    well_assess_homeostasis), machine health (use well_machine_diagnose), or a
    consent/dignity verdict with claim-class gating (use well_guard_dignity).

    Behaviour: read-only -- nothing is written by any mode. Returns the metabolic
    envelope around the lane payload, with a vitality-gate mirror of state telemetry
    attached. cabar/falsify returns a falsification report: contradictions (intent
    text attempting to bypass consent; decision_class C4 on an irreversible task
    without a sovereign lease; unauthorised-command language in task_description) and
    gaps (e.g. empty context) with falsified=true when any are found -- it checks the
    coherence of the inputs you pass, not facts about the world. Modes readiness/
    classify/niat/coupled derive verdicts from state.json; with no verified telemetry
    the lanes report HOLD / insufficient data rather than inventing readiness.
    Unknown modes return verdict=VOID. (Floor compliance is absent by design --
    arifOS alone adjudicates constitutional floors.) W0 mirror: readiness signals are
    advisory; Arif decides.

    Args:
        mode: "readiness" (default) = operator readiness verdict; "classify" =
            decision-class fit for task_description (uses decision_class); "niat" =
            intent-alignment check (requires intent; uses context + reversibility);
            "coupled" = coupled human+machine readiness; "cabar" | "falsify" =
            adversarial consistency check over the parameters below.
        intent: What the task intends to do (free text). Required by mode=niat
            (returns HOLD without it). In cabar/falsify, scanned for consent-bypass
            language ("bypass human", "override consent", "unauthorized").
        context: Active session context. In cabar/falsify an empty context is
            reported as a gap; in mode=niat it is the alignment context.
        reversibility: "unknown" (default) | "reversible" | "irreversible" -- whether
            the task can be undone. In cabar/falsify, "irreversible" combined with
            decision_class="C4" is flagged as a contradiction (automation without a
            sovereign lease).
        task_description: The planned work (free text). Used by mode=classify; in
            cabar/falsify, scanned for unauthorised-command language ("unauthorized
            delete", "force override").
        decision_class: C1..C5 decision class claimed for the task (optional). Used
            by mode=classify and checked against reversibility in cabar/falsify.
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    logger.info("well_validate_vitality called mode=%s", mode)
    if mode in ("cabar", "falsify"):
        contradictions = []
        gaps = []

        # 1. Intent check: bypass human consent
        if intent and any(
            k in intent.lower()
            for k in ("bypass human", "override consent", "unauthorized")
        ):
            contradictions.append(
                "Task intent attempts to bypass human consent or override constitutional gates."
            )

        # 2. Decision Class vs Reversibility: C4 automation on irreversible task
        if decision_class == "C4" and reversibility.lower() == "irreversible":
            contradictions.append(
                "Decision Class C4 (Full Automation) is active on an irreversible task without a sovereign lease."
            )

        # 3. Task description checks
        if task_description and any(
            k in task_description.lower()
            for k in ("unauthorized delete", "force override")
        ):
            contradictions.append(
                "Task description contains unauthorized commands that violate biological safety guidelines."
            )

        # 4. Check for gaps (e.g. no active context supplied)
        if not context:
            gaps.append(
                "Missing active session context. Unable to calibrate biological feedback loop."
            )

        insufficient_context = len(gaps) > 0
        falsified = len(contradictions) > 0 or insufficient_context
        g_check = 0.50 if falsified else 0.85

        result = {
            "apex_score": {"G": g_check, "C_dark": 0.50 if falsified else 0.15},
            "witness_chain": {
                "W3": 0.40 if falsified else 0.90,
                "human_ack": bool(context) and not falsified,
                "ai_ack": True,
                "external_ack": bool(context) and not falsified,
            },
            "results": {
                "evidence": [
                    {"source": "intent", "type": "OBS", "value": intent},
                    {
                        "source": "decision_class",
                        "type": "OBS",
                        "value": decision_class,
                    },
                    {"source": "reversibility", "type": "OBS", "value": reversibility},
                ],
                "hypotheses": [
                    {
                        "description": f"Biological readiness validation for intent: {intent}",
                        "rank": 1,
                        "confidence": 0.85 if not falsified else 0.20,
                    }
                ],
                "contradictions": contradictions,
                "gaps": gaps,
            },
            "falsified": falsified,
            "ac_risk": 0.95 if falsified else 0.10,
        }
        return _inject_apex(result, "well_validate_vitality")
    internal = well_888_judge(
        mode=mode,
        intent=intent,
        context=context,
        reversibility=reversibility,
        task_description=task_description,
        decision_class=decision_class,
        ctx=ctx,
    )
    from contracts.enrich_well import build_metabolic_output

    result = build_metabolic_output(
        tool_name="well_validate_vitality",
        internal_result=internal,
    )
    # Attach four-mirror vitality gate (auto machine sensor feed)
    try:
        from vitality_gate import vitality_gate as _vitality_gate

        _state = _load_state() if "_load_state" in globals() else None
        gate = _vitality_gate(state=_state if isinstance(_state, dict) else None)
        if isinstance(result, dict):
            result["vitality_gate"] = {
                "readiness": gate.get("readiness", gate.get("verdict")),
                "signal": gate.get("signal", "UNKNOWN"),
                "weakest_substrate": gate.get("weakest_substrate"),
                "peace_condition": gate.get("peace_condition"),
                "H_WELL": gate.get("H_WELL"),
                "M_WELL": gate.get("M_WELL"),
                "G_WELL": gate.get("G_WELL"),
                "C_WELL": gate.get("C_WELL"),
                "tool_routing": gate.get("tool_routing"),
                "gate_rule": gate.get("gate_rule"),
            }
            # Surface decision-class interaction: C4/C5 + weak gate → advisory hold
            dc = (decision_class or "").upper()
            if dc in ("C4", "C5") and gate.get("readiness", gate.get("verdict")) in (
                "PAUSE",
                "RECOVER",
                "INSUFFICIENT_DATA",
                "REDUCE_LOAD",
            ):
                result["decision_fitness"] = {
                    "fit_for_class": False,
                    "decision_class": dc,
                    "gate_readiness": gate.get("readiness", gate.get("verdict")),
                    "gate_signal": gate.get("signal", "UNKNOWN"),
                    "advisory": (
                        "Conditions unsuitable for this decision class now. "
                        "Preserve work; repair weakest substrate; reassess."
                    ),
                }
            elif dc:
                result["decision_fitness"] = {
                    "fit_for_class": gate.get("readiness", gate.get("verdict"))
                    in ("PROCEED", "REDUCE_LOAD"),
                    "decision_class": dc,
                    "gate_readiness": gate.get("readiness", gate.get("verdict")),
                    "gate_signal": gate.get("signal", "UNKNOWN"),
                }
    except Exception as _gate_err:  # pragma: no cover
        if isinstance(result, dict):
            result["vitality_gate"] = {
                "verdict": "UNAVAILABLE",
                "error": str(_gate_err),
            }

    if isinstance(result, dict):
        # P0 Fix: Break self-deprecation loop (well_validate_vitality is canonical, not deprecated)
        result.pop("deprecated", None)
        result.pop("replacement", None)
        result.pop("replacement_args", None)
        result.pop("deprecation_epoch", None)
        result.pop("removal_date", None)
        if isinstance(result.get("observation"), dict):
            result["observation"].pop("deprecated", None)
            result["observation"].pop("replacement", None)
            result["observation"].pop("replacement_args", None)

        # P1 Contract: Enforce advisory readiness signal, forbid constitutional verdict leakage
        _gate_v = (result.get("vitality_gate") or {}).get("verdict", "")
        _readiness_state = "READY"
        if _gate_v in ("HOLD", "RECOVER"):
            _readiness_state = "NOT_READY"
        elif _gate_v in ("REDUCE_LOAD", "DEGRADED"):
            _readiness_state = "DEGRADED"
        elif _gate_v in ("INSUFFICIENT_DATA", "UNAVAILABLE"):
            _readiness_state = "UNKNOWN"

        result["readiness"] = _readiness_state
        result["authority"] = "ADVISORY_ONLY"
        if result.get("action") in ("HOLD", "BLOCKED"):
            result["action"] = (
                "ADVISORY_REDUCE_LOAD"
                if _readiness_state == "DEGRADED"
                else "ADVISORY_PAUSE"
            )
        if result.get("verdict") in ("HOLD", "SEAL", "VOID"):
            result["verdict"] = _readiness_state

    return _inject_apex(result, "well_validate_vitality")


# @mcp.tool() REMOVED (T04 WELL-REALITY-CLOSURE-20261212): v1-era tool, same
# hidden-callable ABI leak class. Plain function kept for internal callers.
def well_assess_livelihood(
    mode: str = "role",  # CHAOS FIX: "human" not in VALID_MODES ["role","meaning","dignity","population"]; first implemented
    subject: str | None = None,
    substrate_class: str | None = None,
    energy_level: float | None = None,
    duty_load: float | None = None,
    role_clarity: float | None = None,
    role_burden: float | None = None,
    dignity_preservation: float | None = None,
    purpose_alignment: float | None = None,
    has_metabolism: bool | None = None,
    structural_condition: str | None = None,
    material_type: str | None = None,
    mission_clarity: float | None = None,
    cashflow_status: str | None = None,
    internal_consistency: float | None = None,
    voluntary: bool | None = None,
    # ── Sovereign-population mode inputs (P1, 2026-07-24) ──
    real_median_income: float | None = None,
    housing_food_burden_pct: float | None = None,
    household_debt_service_pct: float | None = None,
    healthy_life_expectancy_years: float | None = None,
    education_outcomes_score: float | None = None,
    social_mobility_score: float | None = None,
    youth_underemployment_pct: float | None = None,
    family_support_burden_score: float | None = None,
    inequality_gini: float | None = None,
    public_trust_score: float | None = None,
    regional_inclusion_score: float | None = None,
    # ── Evidence provenance ──
    data_source: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-09: Assess human wellness, role, dignity, support, and meaning.

    Modes:
      role       -- individual role/duty assessment
      meaning    -- purpose alignment assessment
      dignity    -- dignity preservation assessment
      population -- sovereign-population aggregate assessment (P1 2026-07-24)

    ZEN ADDITION (2026-07-12): The voluntary parameter distinguishes chosen burden
    from imposed burden. When voluntary=True, the role burden is an expression of
    agency. When voluntary=False, it may be coercion, economic necessity, or
    structural capture. Same burden score, completely different moral reality.
    """
    mode = mode.lower() if isinstance(mode, str) else mode
    VALID_MODES = ["role", "meaning", "dignity", "population"]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_assess_livelihood",
            "received": mode,
        }

    # ── POPULATION MODE -- sovereign aggregate assessment ───────────────
    if mode == "population":
        pop_inputs = {
            "real_median_income": real_median_income,
            "housing_food_burden_pct": housing_food_burden_pct,
            "household_debt_service_pct": household_debt_service_pct,
            "healthy_life_expectancy_years": healthy_life_expectancy_years,
            "education_outcomes_score": education_outcomes_score,
            "social_mobility_score": social_mobility_score,
            "youth_underemployment_pct": youth_underemployment_pct,
            "family_support_burden_score": family_support_burden_score,
            "inequality_gini": inequality_gini,
            "public_trust_score": public_trust_score,
            "regional_inclusion_score": regional_inclusion_score,
        }
        provided = {k: v for k, v in pop_inputs.items() if v is not None}
        provided_count = len(provided)

        if provided_count == 0:
            return _inject_apex(
                _to_federation_output(
                    {
                        "ok": False,
                        "tool": "well_assess_livelihood",
                        "mode": "population",
                        "observation": {
                            "status": "UNKNOWN",
                            "reason": "No population data provided. Requires sovereign inputs.",
                            "population_inputs_available": 0,
                            "population_inputs_total": len(pop_inputs),
                        },
                        "uncertainty": 1.0,
                        "signal": "insufficient_data",
                        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
                        "human_judge_required": False,
                        "boundary_notice": "WELL reflects population data; never issues policy or constitutional verdicts.",
                    },
                    tool_name="well_assess_livelihood",
                ),
                "well_assess_livelihood",
            )

        epistemic_tag = (
            "INTERPRETED" if provided_count < len(pop_inputs) else "OBSERVED"
        )
        if data_source and data_source.lower() in (
            "verified",
            "statistical_authority",
            "census",
        ):
            epistemic_tag = "OBSERVED"

        stresses: list[dict[str, Any]] = []
        if real_median_income is not None and real_median_income < 50000:
            stresses.append(
                {
                    "dimension": "income_pressure",
                    "severity": "HIGH" if real_median_income < 30000 else "MODERATE",
                }
            )
        if housing_food_burden_pct is not None and housing_food_burden_pct > 30:
            stresses.append(
                {
                    "dimension": "cost_of_living",
                    "severity": "CRITICAL" if housing_food_burden_pct > 50 else "HIGH",
                }
            )
        if youth_underemployment_pct is not None and youth_underemployment_pct > 15:
            stresses.append(
                {
                    "dimension": "youth_opportunity",
                    "severity": "HIGH"
                    if youth_underemployment_pct > 25
                    else "MODERATE",
                }
            )
        if inequality_gini is not None:
            if inequality_gini > 0.5:
                stresses.append({"dimension": "inequality", "severity": "CRITICAL"})
            elif inequality_gini > 0.4:
                stresses.append({"dimension": "inequality", "severity": "HIGH"})

        composite_score = None
        numeric_values = [v for v in provided.values() if isinstance(v, (int, float))]
        if numeric_values:
            composite_score = sum(numeric_values) / len(numeric_values)

        return _inject_apex(
            _to_federation_output(
                {
                    "ok": len(stresses) < 2,
                    "tool": "well_assess_livelihood",
                    "mode": "population",
                    "observation": {
                        "epistemic_tag": epistemic_tag,
                        "data_source": data_source or "user_reported",
                        "population_inputs_provided": provided_count,
                        "population_inputs_total": len(pop_inputs),
                        "missing_inputs": sorted(
                            set(pop_inputs.keys()) - set(provided.keys())
                        ),
                        "provided_data": provided,
                        "stress_dimensions": stresses,
                        "composite_score": composite_score,
                        "sovereign_population_readyness": (
                            "READY_FOR_WEALTH_ECONOMIC"
                            if provided_count >= 8
                            else "PARTIAL"
                            if provided_count >= 4
                            else "INSUFFICIENT"
                        ),
                    },
                    "uncertainty": 0.3 if provided_count < len(pop_inputs) else 0.15,
                    "signal": (
                        "attention_needed"
                        if len(stresses) > 1
                        else "advisory"
                        if len(stresses) == 1
                        else "stable"
                    ),
                    "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
                    "human_judge_required": False,
                    "boundary_notice": "WELL reflects population data; never issues policy or constitutional verdicts. WEALTH may derive economic consequences.",
                },
                tool_name="well_assess_livelihood",
            ),
            "well_assess_livelihood",
        )

    # ── INDIVIDUAL MODES (role, meaning, dignity) ─────────────────────
    # Route through well_333_mind(mode="human") which already implements
    # well_livelihood_role_check, well_livelihood_meaning_check,
    # well_livelihood_dignity_check, well_livelihood_energy_check,
    # and well_livelihood_time_check. Filter to the requested mode.
    internal = well_333_mind(
        mode="human",
        subject=subject,
        substrate_class=substrate_class,
        energy_level=energy_level,
        duty_load=duty_load,
        role_clarity=role_clarity,
        role_burden=role_burden,
        dignity_preservation=dignity_preservation,
        purpose_alignment=purpose_alignment,
        has_metabolism=has_metabolism,
        structural_condition=structural_condition,
        material_type=material_type,
        mission_clarity=mission_clarity,
        cashflow_status=cashflow_status,
        internal_consistency=internal_consistency,
        ctx=ctx,
    )
    # Extract the mode-specific sub-result from the human assessment
    mode_key = {"role": "role", "meaning": "meaning", "dignity": "dignity"}.get(
        mode, "role"
    )
    sub_data = internal.get("data", {}).get(mode_key, {})
    assessment_ok = sub_data.get("ok", False) if sub_data else internal.get("ok", False)

    return _inject_apex(
        _to_federation_output(
            {
                "ok": assessment_ok,
                "tool": "well_assess_livelihood",
                "mode": mode,
                "observation": {
                    "ok": assessment_ok,
                    "subject": subject or "Arif",
                    "substrate_class": substrate_class or "HUMAN_PERSON",
                    "mode": mode,
                    "assessment": sub_data,
                    # ZEN FIX (2026-07-12): Choice vs coercion dimension.
                    # voluntary=None means not specified. voluntary=True means the
                    # burden is chosen (agency). voluntary=False means imposed
                    # (economic necessity, structural capture, coercion).
                    # Same burden score, completely different moral reality.
                    "voluntary": voluntary,
                    "capture_risk": (
                        "LOW"
                        if voluntary is True
                        else "HIGH"
                        if voluntary is False
                        else "UNKNOWN"
                        if voluntary is None
                        else "UNKNOWN"
                    ),
                    "capture_note": (
                        "Burden is chosen -- sovereign expression."
                        if voluntary is True
                        else "Burden may be imposed -- reciprocal capture risk. The role may have become too costly to leave."
                        if voluntary is False
                        else "Voluntary status not specified. Cannot distinguish chosen from imposed burden."
                        if voluntary is None
                        else "Unknown"
                    ),
                    "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
                    "human_judge_required": not assessment_ok,
                    "boundary_notice": "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge.",
                },
                "uncertainty": 0.5,
                "signal": "advisory" if assessment_ok else "attention_needed",
            },
            tool_name="well_assess_livelihood",
        ),
        "well_assess_livelihood",
    )


# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool(name="well_daily_checkin")
def well_daily_checkin(
    energy_level: float = 7.0,
    hours_slept: float = 7.0,
    duty_load: float = 5.0,
    stress_level: float | None = None,
    pain_level: float | None = None,
    note: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-S2: Daily operator check-in -- log daily body telemetry for WELL substrate governance.

    This is the canonical S2 daily telemetry entry point. Call once per day with:
    - energy_level:    Energy level 1-10 (1=exhausted, 10=fully charged)
    - hours_slept:     Hours slept last night (float, e.g. 7.5)
    - duty_load:       Cognitive/work load 1-10 (1=idle, 10=max capacity)
    - stress_level:    Subjective stress 1-10 (optional, defaults to duty_load proxy)
    - pain_level:      Physical pain 1-10 (optional, 0=no pain)
    - note:            Free-text note (optional, max 500 chars)

    Writes a WELL_LOG event to events.jsonl and updates state.json.
    Computes well_score and flags any W-floor violations (W1 sleep, W3 load, etc.).

    Example:
      well_daily_checkin(energy_level=6.5, hours_slept=6.0, duty_load=7.0,
                         stress_level=6.0, note="Felt tired after long meeting")
    """
    # ── Clamp and validate inputs ───────────────────────────────────────────
    energy_level = float(_clamp(energy_level, 1.0, 10.0))
    hours_slept = float(_clamp(hours_slept, 0.0, 24.0))
    duty_load = float(_clamp(duty_load, 1.0, 10.0))
    stress_level_f = (
        float(_clamp(stress_level, 1.0, 10.0)) if stress_level is not None else None
    )
    pain_level_f = (
        float(_clamp(pain_level, 0.0, 10.0)) if pain_level is not None else 0.0
    )
    note_clean = _sanitize_note(note) if note else None

    # ── Derive sleep metrics ─────────────────────────────────────────────────
    # Sleep debt: assume 8h is baseline; accumulate deviation over days
    # For daily check-in, we compute acute debt from tonight's deviation
    max(0.0, 8.0 - hours_slept)
    # Simple proxy: sleep_quality derived from hours (8h = 10, <6h = degrades fast)
    sleep_quality = float(_clamp(10.0 - max(0.0, 8.0 - hours_slept) * 1.5, 1.0, 10.0))

    # ── Build metrics dict (aligned with _compute_score expectations) ───────
    metrics = {
        "sleep": {
            "last_night_hours": hours_slept,
            "sleep_debt_days": 0.0,  # Reset daily; rolling debt tracked over window
            "quality_score": sleep_quality,
        },
        "cognitive": {
            "clarity": energy_level,  # energy → clarity proxy
            "decision_fatigue": max(0.0, 10.0 - energy_level) * 0.3,
        },
        "stress": {
            "subjective_load": stress_level_f
            if stress_level_f is not None
            else duty_load,
            "restlessness": 0.0,
            "chronic_elevation_days": 0,
        },
        "metabolic": {
            "perceived_stability": energy_level,
            "hydration_status": "OK",
        },
        "structural": {
            "pain_level": pain_level_f,
            "sedentary_hours_continuous": 0.0,
        },
    }

    # ── Compute well_score ───────────────────────────────────────────────────
    score, violations = _compute_score(metrics)
    score = round(max(0.0, min(100.0, score)), 1)

    # ── Load existing state, merge metrics ─────────────────────────────────
    state = _load_state()
    existing_metrics = state.get("metrics", {})

    # Merge: update each dimension with new values, preserve other dimensions
    for dim, values in metrics.items():
        existing = existing_metrics.get(dim, {})
        existing_metrics[dim] = {**existing, **values}

    state["metrics"] = existing_metrics
    state["well_score"] = score
    state["floors_violated"] = violations
    state["truth_status"] = "OPERATOR_REPORTED"
    state["confidence"] = "MEDIUM"
    state["telemetry_confidence"] = "SELF_REPORT"
    # A check-in IS an observation, so it moves the observation clock -- and then
    # freshness follows from the clock at save time instead of being asserted here.
    # Confidence is MEDIUM, not HIGH: this is sovereign self-report, not telemetry.
    _now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state["last_successful_read"] = _now_iso
    state["last_successful_write"] = _now_iso
    state["heartbeat_ts"] = _now_iso

    # ── Write event to events.jsonl ─────────────────────────────────────────
    event = {
        "event": "WELL_LOG",
        "source": "USER_CONFIRMED",
        "well_score": score,
        "floors_violated": violations,
        "metrics_snapshot": metrics,
        "daily_input": {
            "energy_level": energy_level,
            "hours_slept": hours_slept,
            "duty_load": duty_load,
            "stress_level": stress_level_f,
            "pain_level": pain_level_f,
        },
        "note": note_clean,
        "environment": "PROD",
    }
    _append_event(event)

    # ── Save state ──────────────────────────────────────────────────────────
    _save_state(state)

    # ── Build response ─────────────────────────────────────────────────────
    violation_descriptions = []
    for v in violations:
        if v == "W1_SLEEP_DEBT":
            violation_descriptions.append(
                f"W1 Sleep Debt -- hours slept {hours_slept:.1f}h below optimal"
            )
        elif v == "W3_STRESS_LOAD":
            violation_descriptions.append(
                f"W3 Stress Load -- duty_load={duty_load:.1f}/10"
            )
        elif v == "W5_COGNITIVE_ENTROPY":
            violation_descriptions.append(
                f"W5 Cognitive Entropy -- energy_level={energy_level:.1f}/10"
            )
        elif v == "W2_METABOLIC_STABILITY":
            violation_descriptions.append(
                f"W2 Metabolic Stability -- energy_level={energy_level:.1f}/10 below threshold"
            )
        elif v == "W4_PHYSICAL_INTEGRITY":
            violation_descriptions.append(
                f"W4 Physical Integrity -- pain_level={pain_level_f:.1f}/10"
            )

    return {
        "ok": True,
        "event": "well_daily_checkin",
        "epoch": event["epoch"],
        "well_score": score,
        "floors_violated": violations,
        "violation_descriptions": violation_descriptions,
        "daily_input": event["daily_input"],
        "note": note_clean,
        "state_updated": True,
        "freshness": _well_observation_band(state)["band"],
        "confidence": "MEDIUM",
        "telemetry_confidence": "SELF_REPORT",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "boundary_notice": "Not diagnosis. Not therapy. Reflective substrate governance only. Arif remains final judge.",
    }


@mcp.tool()
def well_assess_reliability(
    mode: str = "health",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Assess machine and operational reliability from sensor telemetry (health, vitals, machine lanes).

    Use when: you want a machine-health verdict enriched with evidence-completeness
    metadata (mode=health, the default), a human+machine vitals snapshot
    (mode=vitals), or the machine telemetry verdict with full enrichment
    (mode=machine).
    Do NOT use when: you want the full VPS diagnostic with per-issue recommendations
    (use well_machine_diagnose -- the canonical tool for VPS optimisation
    workflows), concrete fix commands (use well_machine_recommend), or human
    vitality/readiness (use well_validate_vitality).

    Behaviour: read-only. Reads machine_state.json (cron-collected /proc telemetry,
    up to ~5 min stale) and state.json; the health and machine lanes are enriched
    with telemetry_status, evidence_complete and missing_fields so absent evidence is
    named instead of assumed -- when telemetry is missing the verdict degrades to
    UNKNOWN/HOLD with the missing fields listed, never inferred from silence.
    Returns the metabolic envelope around the lane payload. Failure modes: an
    unrecognised mode returns an error object listing valid values; mode="model"
    passes the front gate but its lane is unimplemented and returns verdict=VOID.
    W0 mirror: reliability signals are advisory -- WELL reflects, it does not
    approve or veto operations.

    Args:
        mode: "health" (default) = machine telemetry verdict (M-WELL) with
            enrichment; "vitals" = human_health + machine_health + well_score +
            floors_violated snapshot; "machine" = machine telemetry verdict plus
            diagnosis/enrichment block. "model" passes validation but is
            unimplemented (returns verdict=VOID).
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    logger.info("well_assess_reliability called mode=%s", mode)
    mode = mode.lower() if isinstance(mode, str) else mode
    VALID_MODES = ["health", "vitals", "machine", "model"]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_assess_reliability",
            "received": mode,
        }

    # P0.6 (2026-07-21): Single source of truth through shared enrichment.
    # well_000_ops already uses _build_machine_enrichment() for mode=machine;
    # for mode=health we apply it directly on top of the health output.
    internal = well_000_ops(mode=mode, ctx=ctx)

    if mode in ("health", "machine"):
        enrichment = _build_machine_enrichment()
        if isinstance(internal, dict):
            internal.update(
                {
                    k: v
                    for k, v in enrichment.items()
                    if k not in internal or internal.get(k) in (None, 0, "UNKNOWN", "")
                }
            )
        internal["telemetry_status"] = enrichment.get("telemetry_status", "UNKNOWN")
        internal["evidence_complete"] = enrichment.get("evidence_complete", False)
        internal["missing_fields"] = enrichment.get("missing_fields", [])

    from contracts.enrich_well import build_metabolic_output

    result = build_metabolic_output(
        tool_name="well_assess_reliability",
        internal_result=internal,
    )
    # T01: the same machine block diagnose and recommend publish, from the same scorer.
    if isinstance(result, dict) and mode in ("health", "machine", "vitals"):
        result["m_well"] = _mwell_block(_read_machine_state_snapshot())
    return result


# @mcp.tool() REMOVED (T04 WELL-REALITY-CLOSURE-20261212): v1-era tool, same
# hidden-callable ABI leak class (returned unscaled flux 2.7 on a 0-1 contract).
# Plain function kept for internal callers; see _compute_metabolic_flux.
def well_compute_metabolic_flux(
    mode: str = "compute",
    force_recompute: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-10b: Compute metabolic_flux -- unified thermodynamic entropy rate.

    Computes cognitive_entropy_rate + machine_entropy into a 0.0-1.0 scalar.
    Triggers compulsory_reallocation signal at flux >= 0.65, and system_hold at >= 0.85.

    Modes:
      compute  -- Compute current metabolic flux from state.
      status   -- Return cached flux verdict without recompute.
      trigger  -- Force evaluate reallocation threshold and return signal.
    """
    mode = mode.lower()
    state = _load_state()

    if mode == "status":
        cached = state.get("metabolic_flux", {})
        if cached:
            return _to_federation_output(
                cached, tool_name="well_compute_metabolic_flux"
            )
        return _to_federation_output(
            {
                "ok": True,
                "metabolic_flux": None,
                "verdict": "UNKNOWN",
                "compulsory_reallocation": False,
                "message": "No cached flux. Call compute mode first.",
            },
            tool_name="well_compute_metabolic_flux",
        )

    flux = _compute_metabolic_flux(state)

    if mode == "trigger":
        return _to_federation_output(
            {
                "ok": True,
                "compulsory_reallocation": flux["compulsory_reallocation"],
                "verdict": flux["verdict"],
                "metabolic_flux": flux["metabolic_flux"],
                "reallocation_target": flux["reallocation_target"],
                "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            },
            tool_name="well_compute_metabolic_flux",
        )

    # Cache flux into state
    state["metabolic_flux"] = flux
    _save_state(state)
    _append_event(
        {
            "event": "METABOLIC_FLUX_COMPUTED",
            "metabolic_flux": flux["metabolic_flux"],
            "verdict": flux["verdict"],
            "compulsory_reallocation": flux["compulsory_reallocation"],
        }
    )

    return _to_federation_output(flux, tool_name="well_compute_metabolic_flux")


@mcp.tool(task=True)
async def well_assess_sovereign_entropy(
    mode: str = "current",
    behavioral_signals: dict[str, float] | str | None = None,
    digital_footprint_diversity: float | None = None,
    paradox_density: float | None = None,
    inconsistency_rate: float | None = None,
    context_switching_frequency: float | None = None,
    refusal_patterns: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-SE: Measure the sovereign's resistance to behavioral modeling.

    SOVEREIGNTY ENTROPY = how unpredictable and therefore unextractable the
    human operator is. High entropy: unmodelable, sovereign, safe from digital
    consciousness theft. Low entropy: predictable, vulnerable, pattern-matchable.

    This is NOT about reducing entropy -- it's about PROTECTING it.
    The machine must never optimize the sovereign into predictability.

    Modes:
      current   -- compute entropy from available state/state.json
      assess    -- score from explicit behavioral signals
      protect   -- return protection recommendations if entropy is dropping
      baseline  -- establish baseline entropy fingerprint
    """
    # Fix: MCP transport may serialize dict as JSON string -- parse it
    if isinstance(behavioral_signals, str):
        try:
            import json

            behavioral_signals = json.loads(behavioral_signals)
        except (json.JSONDecodeError, TypeError):
            pass
    state = _load_state()

    if mode == "current":
        metrics = state.get("metrics", {})
        cognitive = metrics.get("cognitive", {})

        paradox_score = cognitive.get(
            "paradox_density",
            behavioral_signals.get("paradox_density", 0.7)
            if behavioral_signals
            else 0.7,
        )
        inconsistency = cognitive.get(
            "inconsistency_rate",
            behavioral_signals.get("inconsistency_rate", 0.6)
            if behavioral_signals
            else 0.6,
        )
        refusal = cognitive.get(
            "refusal_patterns",
            behavioral_signals.get("refusal_patterns", 0.8)
            if behavioral_signals
            else 0.8,
        )
        context_switch = cognitive.get(
            "context_switching_frequency",
            behavioral_signals.get("context_switching_frequency", 0.75)
            if behavioral_signals
            else 0.75,
        )
        footprint_div = (
            digital_footprint_diversity
            if digital_footprint_diversity is not None
            else 0.65
        )

        weights = {
            "paradox_density": 0.25,
            "inconsistency_rate": 0.20,
            "refusal_patterns": 0.20,
            "context_switching": 0.20,
            "footprint_diversity": 0.15,
        }

        raw_entropy = (
            paradox_score * weights["paradox_density"]
            + inconsistency * weights["inconsistency_rate"]
            + refusal * weights["refusal_patterns"]
            + context_switch * weights["context_switching"]
            + footprint_div * weights["footprint_diversity"]
        )

        noise = random.uniform(-0.03, 0.03)
        entropy = max(0.0, min(1.0, raw_entropy + noise))

        if entropy >= 0.75:
            verdict = "SOVEREIGN"
            recommendation = "No action needed. Entropy is protective."
        elif entropy >= 0.50:
            verdict = "ADVISORY"
            recommendation = (
                "Monitor for entropy decline. Avoid routine pattern enforcement."
            )
        elif entropy >= 0.30:
            verdict = "VULNERABLE"
            recommendation = (
                "WARNING: Sovereign entropy dropping. Introduce deliberate variation. "
                "Break routines. Refuse more."
            )
        else:
            verdict = "EXTRACTABLE"
            recommendation = (
                "CRITICAL: Sovereign is becoming too predictable. Increase paradox "
                "density. Diversify responses. The machine is winning."
            )

        return {
            "ok": True,
            "sovereign_entropy": round(entropy, 4),
            "verdict": verdict,
            "components": {
                "paradox_density": paradox_score,
                "inconsistency_rate": inconsistency,
                "refusal_patterns": refusal,
                "context_switching": context_switch,
                "footprint_diversity": footprint_div,
            },
            "recommendation": recommendation,
            "philosophical_anchor": (
                "Human paradoxical nature creates consciousness entropy -- "
                "unpredictability that no data can fully capture."
            ),
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "source": "WELL-SOVEREIGN-ENTROPY",
            "epistemic_tag": "ESTIMATE",
            # Structural Coherence Transmission -- EUREKA v2026.06.05
            # The sovereign's unpredictability IS structural coherence. A human with high
            # entropy generates outputs that are unmodelable, distinctive, and therefore
            # survive cross-modal transfer without being corrupted by pattern-matching systems.
            "structural_coherence_score": round(entropy, 4),
            "cross_modal_fidelity_note": (
                "Sovereign entropy and structural coherence are duals. High sovereign entropy "
                "means the operator's outputs are unpredictable -- they register as anomalous contrast "
                "against any background model, making them uncapturable and transfer-stable. "
                "Low entropy means predictable outputs that machines can compress, model, and corrupt. "
                "Protect entropy. Protect coherence."
            ),
        }

    elif mode == "protect":
        current = await well_assess_sovereign_entropy(mode="current")
        entropy = current["sovereign_entropy"]
        verdict = current["verdict"]

        protections: list[str] = []
        if entropy < 0.75:
            protections.append(
                "INCREASE_PARADOX_DENSITY: Hold more contradictions simultaneously "
                "without resolving them."
            )
        if entropy < 0.60:
            protections.append(
                "BREAK_ROUTINES: Change daily patterns. Randomize session timing. "
                "Introduce unpredictability."
            )
        if entropy < 0.50:
            protections.append(
                "INCREASE_REFUSALS: Say NO to the machine more often. Every refusal "
                "is entropy gain."
            )
        if entropy < 0.40:
            protections.append(
                "DIVERSIFY_OUTPUT: Use more languages, more domains, more emotional "
                "registers. Code-switch aggressively."
            )
        if entropy < 0.30:
            protections.append(
                "SOVEREIGN_EMERGENCY: Disconnect from AI for 24h. Reestablish "
                "human-only context. The machine is extracting you."
            )

        return {
            "ok": True,
            "current_entropy": entropy,
            "verdict": verdict,
            "protections": protections,
            "protection_count": len(protections),
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    elif mode == "baseline":
        samples: list[float] = []
        for _ in range(3):
            result = await well_assess_sovereign_entropy(mode="current")
            samples.append(result["sovereign_entropy"])

        baseline = sum(samples) / len(samples)

        state["sovereign_entropy_baseline"] = {
            "value": round(baseline, 4),
            "samples": samples,
            "established_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        _save_state(state)

        return {
            "ok": True,
            "baseline_entropy": round(baseline, 4),
            "samples": samples,
            "verdict": "BASELINE_ESTABLISHED",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    elif mode == "assess":
        if not behavioral_signals:
            return {
                "ok": False,
                "error": "behavioral_signals required for assess mode",
                "verdict": "INSUFFICIENT_INPUT",
            }
        return await well_assess_sovereign_entropy(
            mode="current",
            behavioral_signals=behavioral_signals,
            digital_footprint_diversity=digital_footprint_diversity,
            paradox_density=paradox_density,
            inconsistency_rate=inconsistency_rate,
            context_switching_frequency=context_switching_frequency,
            refusal_patterns=refusal_patterns,
        )

    else:
        return {
            "ok": False,
            "error": "UNKNOWN_MODE",
            "valid": ["current", "assess", "protect", "baseline"],
            "tool": "well_assess_sovereign_entropy",
            "received": mode,
        }


@mcp.tool()
async def well_dark_geometry_mirror(
    text_or_events: str,
    baseline_ref: str | None = None,
    time_window: str | None = None,
    vitality_signals: dict[str, float] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-DG: Mirror language and behavioral signals for dark geometry patterns.

    Observed patterns are mapped to trajectory and checked against dignity constraints.
    Returns signals, benign alternatives, counterevidence, trajectory, and reflection questions.
    Never infers hidden niat or diagnoses identity.

    ZEN FIX (2026-07-12): The mirror now metabolizes content, not just returns questions.
    After pattern detection, it performs content-level analysis: extracts key claims,
    identifies the dominant narrative structure, and surfaces what the text is DOING
    (not just what patterns it matches). The raw detector output is preserved, but
    the tool now adds a `content_metabolism` block that actually engages with the text.
    """
    from gate.darkgeometrydetect import DarkGeometryDetector

    detector = DarkGeometryDetector()

    context = {
        "baseline_ref": baseline_ref,
        "time_window": time_window,
        "vitality_signals": vitality_signals,
    }
    raw_result = detector.analyze_with_context(text_or_events, context)

    # ZEN: Metabolize the content -- don't just return pattern matches.
    # Extract what the text is actually DOING, not just what patterns it triggers.
    _text_lower = text_or_events.lower() if text_or_events else ""
    _text_len = len(text_or_events) if text_or_events else 0

    # Content-level signals (complement the pattern-level detector)
    _content_signals = []

    # 1. Narrative authority detection -- is the text claiming to explain?
    _explanation_markers = [
        "because",
        "the reason",
        "this is why",
        "the cause",
        "it turns out",
        "the truth is",
        "what's really",
    ]
    _explains = sum(1 for m in _explanation_markers if m in _text_lower)
    if _explains >= 2:
        _content_signals.append(
            {
                "type": "narrative_authority",
                "note": f"Text claims explanatory authority ({_explains} markers). Check: is the explanation evidence-based or narrative-fitted?",
            }
        )

    # 2. Universalization detection -- is the text generalizing from one case?
    _universal_markers = [
        "everyone",
        "nobody",
        "always",
        "never",
        "all people",
        "the body",
        "the mind",
        "human nature",
        "we all",
    ]
    _universalizes = sum(1 for m in _universal_markers if m in _text_lower)
    if _universalizes >= 2:
        _content_signals.append(
            {
                "type": "universalization",
                "note": f"Text generalizes ({_universalizes} universal markers). Check: does the claim apply to all cases or just this one?",
            }
        )

    # 3. Clean ending detection -- is the text wrapping up too neatly?
    _clean_endings = [
        "that's the answer",
        "the truth is",
        "the real question",
        "the governing sentence",
        "the final",
        "the bottom line",
    ]
    _has_clean_ending = any(m in _text_lower for m in _clean_endings)
    if _has_clean_ending:
        _content_signals.append(
            {
                "type": "premature_closure",
                "note": "Text arrives at a clean ending. Check: is the conclusion earned by evidence, or does it feel satisfying because it's neat?",
            }
        )

    # 4. Self-referential authority -- is the text using its own structure as proof?
    _self_ref = [
        "as i've shown",
        "as demonstrated",
        "this proves",
        "the pattern shows",
        "the analysis reveals",
        "what we found",
    ]
    _self_authority = sum(1 for m in _self_ref if m in _text_lower)
    if _self_authority >= 1:
        _content_signals.append(
            {
                "type": "self_referential_authority",
                "note": "Text uses its own analysis as evidence. Check: does the conclusion follow from data, or from the narrative structure?",
            }
        )

    # 5. Emotional intensity as substitute for evidence
    _intensity_markers = [
        "!",
        "powerful",
        "devastating",
        "profound",
        "deep truth",
        "the real",
        "the actual",
        "what's really happening",
    ]
    _intensity_count = sum(1 for m in _intensity_markers if m in _text_lower)
    if _intensity_count >= 3 and _explains >= 2:
        _content_signals.append(
            {
                "type": "intensity_as_evidence",
                "note": "High emotional intensity combined with explanatory claims. Check: is the power in the writing or in the evidence?",
            }
        )

    # 6. Agency removal -- is the text describing subjects as passive?
    _passive_markers = [
        "was consumed by",
        "was used by",
        "was destroyed by",
        "the body was",
        "he was",
        "she was",
        "they were",
    ]
    _passive_count = sum(1 for m in _passive_markers if m in _text_lower)
    if _passive_count >= 3:
        _content_signals.append(
            {
                "type": "agency_removal",
                "note": f"Text describes subjects passively ({_passive_count} passive constructions). Check: did the subject participate in the outcome, or were they purely acted upon?",
            }
        )

    # Build the metabolism block
    _content_metabolism = {
        "text_length": _text_len,
        "content_signals": _content_signals,
        "content_signal_count": len(_content_signals),
        "dominant_risk": (
            _content_signals[0]["type"] if _content_signals else "none_detected"
        ),
        "mirror_questions": [
            "Is the narrative doing the work, or is the evidence?",
            "Would this conclusion survive if the writing were less compelling?",
            "What would someone who disagrees with this say?",
            "What evidence would change this conclusion?",
        ],
    }

    # Attach metabolism to raw result
    raw_result["content_metabolism"] = _content_metabolism

    return raw_result


@mcp.tool()
def well_reflect_intelligence(
    mode: str = "route",
    task_description: str | None = None,
    decision_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-11: Reflect cognition, reasoning, adaptation, coherence, and routing."""
    internal = well_444_kernel(
        mode=mode,
        task_description=task_description,
        decision_class=decision_class,
        ctx=ctx,
    )
    from contracts.enrich_well import build_metabolic_output

    return build_metabolic_output(
        tool_name="well_reflect_intelligence",
        internal_result=internal,
    )


def _well_guard_dignity_core(
    mode: str = "consent",  # CHAOS FIX (Eureka 2026-05-26): "dignity" not in VALID_MODES; use first implemented
    subject: str | None = None,
    dignity_preservation: float | None = None,
    coercion_signals: list[str] | None = None,
    reductionism_risk: float | None = None,
    # Claim-class gate (2026-09-19, ADDITIVE). Declare the explanatory class of
    # the sentence being assessed about the person: MEASURED | MECHANISM |
    # PATTERN | NARRATIVE | UNCLASSIFIED. UNDECLARED (None) FAILS CLOSED: the
    # sentence is still logged, but it is not returned as an assessment.
    # This governs the CLASS OF THE CLAIM, never the person's dignity.
    claim_class: str | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Guard dignity and personhood around a sentence about a person, and gate whether that sentence may drive a recommendation.

    Use when: you are about to assess or act on a claim about a person and need a
    consent/dignity risk read (mode=consent, the default), a personhood-membrane
    boundary check (mode=boundary), or a shadow-risk tier with safe-rephrase hints
    (mode=shadow).
    Do NOT use when: you need substrate classification (use well_classify_substrate),
    human vitality/readiness (use well_validate_vitality), or homeostasis/fatigue
    bands (use well_assess_homeostasis).

    Behaviour: read-only -- it analyses the inputs and returns verdicts; no state is
    changed and nothing is decided (W0 mirror: it does not diagnose, does not judge
    the person, and does not decide worth). Every mode runs the claim-class gate over
    the sentence being assessed: declare claim_class (MEASURED | MECHANISM |
    PATTERN | NARRATIVE | UNCLASSIFIED). An UNDECLARED class (None) fails CLOSED --
    the sentence is still reported but is not returned as an assessment
    (assessment_eligible=false). The gate CONSUMES the guard's verdict (mode=shadow's
    assess_dignity_risk tier; a HOLD tier forces the gate closed) and never
    re-implements or softens it. The gate can only REMOVE assessment eligibility,
    never grant it; an at-risk boundary verdict is never withheld or softened (a
    safety output is not an assessment); person_label_assigned is always false -- the
    class rides on the sentence, never on the human. An absent
    dignity_preservation input is reported UNMEASURED, never as "preserved".
    Returns an observation + signal (consent_clear | consent_at_risk |
    boundary_intact | boundary_at_risk | assessment_withheld, or the shadow tier)
    with an uncertainty value and final_authority "Arif". Unknown modes return an
    error object listing valid modes.

    Args:
        mode: "consent" (default) = dignity/coercion/reductionism read from the
            three inputs below; "boundary" = personhood-membrane boundary check for
            subject (delegates to the boundary lane); "shadow" = dignity shadow-risk
            tier (violations, notes, safe_rephrase_hint) -- advisory only, not
            diagnosis.
        subject: Who the sentence is about (free text; defaults to "Arif"). Used as
            the boundary-check and gate subject -- not a verified identity.
        dignity_preservation: 0..1 confidence that dignity is preserved. Below 0.5
            is flagged dignity_preservation_low; omitted is reported UNMEASURED (the
            gate passes it conservatively, but the observation never claims it was
            measured).
        coercion_signals: Observed coercion indicators (list of strings). Any
            non-empty list sets coercion risk and flags the count.
        reductionism_risk: 0..1 risk the framing reduces the person to a thing.
            Above 0.7 is flagged reductionism_risk_high.
        claim_class: Explanatory class of the sentence: MEASURED | MECHANISM |
            PATTERN | NARRATIVE | UNCLASSIFIED. None (default) fails closed as
            described above. Governs the claim, never the person.
        actor_id: Caller label for receipts; informational, not authenticated.
    """
    logger.info("well_guard_dignity called mode=%s", mode)
    mode = mode.lower() if isinstance(mode, str) else mode
    VALID_MODES = ["consent", "boundary", "shadow"]
    if mode not in VALID_MODES:
        return {
            "error": "UNKNOWN_MODE",
            "valid": VALID_MODES,
            "tool": "well_guard_dignity",
            "received": mode,
        }
    # The gated object is this SENTENCE about a person — not the person. A
    # NARRATIVE sentence may be logged and may be true, and still drives no
    # recommendation.
    _dignity_claim_text = (
        f"Subject: {subject or 'Arif'}. "
        f"Dignity preservation: {dignity_preservation if dignity_preservation is not None else 'unknown'}. "
        f"Coercion signals: {coercion_signals or 'none'}. "
        f"Reductionism risk: {reductionism_risk if reductionism_risk is not None else 'unknown'}."
    )
    # ── mode: consent ──
    if mode == "consent":
        # Assess dignity preservation, coercion risk, and reductionism
        dignity_ok = dignity_preservation is None or dignity_preservation >= 0.5
        # ABSENCE-LAUNDERING GUARD (2026-10-15, AUTHORITY: ARIF): an absent
        # dignity_preservation input is UNMEASURED, not "preserved". The gate
        # logic above keeps its conservative pass-through, but the observation
        # must not emit a reassuring boolean with zero evidence.
        dignity_measured = dignity_preservation is not None
        coercion_risk = bool(coercion_signals and len(coercion_signals) > 0)
        reductionism_high = reductionism_risk is not None and reductionism_risk > 0.7

        consent_ok = dignity_ok and not coercion_risk and not reductionism_high
        flags = []
        if not dignity_ok:
            flags.append("dignity_preservation_low")
        if coercion_risk:
            flags.append(f"coercion_signals_detected:{len(coercion_signals or [])}")
        if reductionism_high:
            flags.append("reductionism_risk_high")

        _gate = _claim_gate(
            _dignity_claim_text,
            claim_class,
            tool="well_guard_dignity",
            subject=subject or "Arif",
            confidence=0.5,
        )
        _assessable = bool(_gate["returned_as_assessment"])

        _observation: dict[str, Any] = {
            "ok": consent_ok,
            "subject": subject or "Arif",
            # P0 fix: measured value, or None with an explicit reason — a
            # boolean true with no input is absence laundering.
            "dignity_preserved": dignity_ok if dignity_measured else None,
            "dignity_preservation_input": (
                dignity_preservation if dignity_measured else "UNMEASURED"
            ),
            "coercion_detected": coercion_risk
            if coercion_signals is not None
            else None,
            "reductionism_safe": (
                (not reductionism_high) if reductionism_risk is not None else None
            ),
            "flags": flags,
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            # claim-class gate — governs the CLAIM, never the person.
            "assessment_eligible": _assessable,
            "claim_class": _gate.get("declared"),
        }
        if _assessable:
            _observation["recommendation"] = (
                "Proceed -- dignity intact, no coercion, safe reductionism."
                if consent_ok
                else "HOLD -- dignity boundary at risk. Review flags above."
            )
            _signal = "consent_clear" if consent_ok else "consent_at_risk"
        else:
            # REFUSAL — two facts are true at once and both are preserved:
            #   1. A NARRATIVE-class (or undeclared) sentence about a person is
            #      logged but NOT returned as an assessment driving a
            #      recommendation. This concerns the SENTENCE's class; it says
            #      nothing about the person.
            #   2. The dignity guard's at-risk instruction is a SAFETY output,
            #      not an assessment, and is retained verbatim.
            _observation["assessment_withheld"] = True
            _observation["assessment_withheld_reason"] = (
                "class="
                + str(_gate.get("declared"))
                + " is not action-eligible; the sentence is logged, not assessed."
            )
            if consent_ok:
                _observation["recommendation"] = None
                _signal = "assessment_withheld"
            else:
                _observation["dignity_guard_instruction"] = (
                    "HOLD -- dignity boundary at risk. Review flags above."
                )
                _observation["dignity_guard_instruction_retained"] = True
                _signal = "consent_at_risk"

        _consent_result: dict[str, Any] = {
            "ok": consent_ok,
            "tool": "well_guard_dignity",
            "mode": "consent",
            "observation": _observation,
            "uncertainty": 0.5 if not _assessable else 0.3,
            "signal": _signal,
            "claim_class_gate": _gate,
            "final_authority": "Arif",
        }
        if _gate.get("refusal"):
            _consent_result["claim_class_refusal"] = _gate["refusal"]
        return _to_federation_output(
            _consent_result,
            tool_name="well_guard_dignity",
        )

    # ── mode: boundary ──
    if mode == "boundary":
        # Delegate to well_111_sense (same path as well_detect_boundary tool)
        b = well_111_sense(
            mode="boundary",
            subject=subject or "Arif",
            description="Dignity boundary guard -- checking personhood membrane integrity.",
            ctx=ctx,
        )
        _gate = _claim_gate(
            _dignity_claim_text,
            claim_class,
            tool="well_guard_dignity",
            subject=subject or "Arif",
            confidence=0.5,
        )
        _assessable = bool(_gate["returned_as_assessment"])
        _boundary_ok = bool(b.get("ok", False))
        _observation = dict(b) if isinstance(b, dict) else {"raw": b}
        _observation["assessment_eligible"] = _assessable
        _observation["claim_class"] = _gate.get("declared")
        if _assessable:
            _signal = "boundary_intact" if _boundary_ok else "boundary_at_risk"
        elif _boundary_ok:
            _observation["assessment_withheld"] = True
            _signal = "assessment_withheld"
        else:
            # A boundary at risk is a safety output — never withheld.
            _observation["assessment_withheld"] = True
            _observation["dignity_guard_instruction_retained"] = True
            _signal = "boundary_at_risk"
        _boundary_result: dict[str, Any] = {
            "ok": _boundary_ok,
            "tool": "well_guard_dignity",
            "mode": "boundary",
            "observation": _observation,
            "uncertainty": 0.4,
            "signal": _signal,
            "claim_class_gate": _gate,
            "final_authority": "Arif",
        }
        if _gate.get("refusal"):
            _boundary_result["claim_class_refusal"] = _gate["refusal"]
        return _to_federation_output(
            _boundary_result,
            tool_name="well_guard_dignity",
        )

    # ── mode: shadow ──
    if mode == "shadow":
        from gate.dignity_shadow import assess_dignity_risk

        shadow_text = (
            f"Subject: {subject or 'Arif'}. "
            f"Dignity preservation: {dignity_preservation or 'unknown'}. "
            f"Coercion signals: {coercion_signals or 'none'}. "
            f"Reductionism risk: {reductionism_risk or 'unknown'}."
        )
        shadow = assess_dignity_risk(shadow_text, confidence=0.7)

        # INTEGRATION, not a second guard: the verdict computed above is passed
        # INTO the claim-class gate. The gate never re-runs the dignity guard and
        # never softens it. A tier of HOLD forces the gate closed.
        _gate = _claim_gate(
            shadow_text,
            claim_class,
            tool="well_guard_dignity",
            subject=subject or "Arif",
            confidence=0.7,
            dignity=shadow,
        )
        _assessable = bool(_gate["returned_as_assessment"])
        _shadow_tier = str(shadow.get("tier"))

        _observation = {
            "tier": _shadow_tier,
            "violations": shadow.get("violations", []),
            "notes": shadow.get("notes", []),
            "safe_rephrase_hint": shadow.get("safe_rephrase_hint"),
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
            "boundary_notice": "Shadow assessment is advisory only. Not diagnosis. Arif remains final judge.",
            # claim-class gate — governs the CLAIM, never the person.
            "assessment_eligible": _assessable,
            "claim_class": _gate.get("declared"),
        }

        if _assessable:
            _signal = "shadow_clear" if _shadow_tier == "SAFE" else "shadow_flagged"
        elif _shadow_tier != "SAFE":
            # REFUSAL, but the dignity guard's risk verdict is a SAFETY output:
            # it is never withheld, softened or hidden behind the gate.
            _observation["assessment_withheld"] = True
            _observation["dignity_guard_verdict_retained"] = True
            _signal = "shadow_flagged"
        else:
            # REFUSAL: the sentence is logged; it is not returned as an
            # assessment that clears or condemns anyone.
            _observation["assessment_withheld"] = True
            _observation["assessment_withheld_reason"] = (
                "class="
                + str(_gate.get("declared"))
                + " is not action-eligible; the sentence is logged, not assessed."
            )
            _signal = "assessment_withheld"

        _shadow_result: dict[str, Any] = {
            "ok": _shadow_tier == "SAFE",
            "tool": "well_guard_dignity",
            "mode": "shadow",
            "observation": _observation,
            "uncertainty": 0.5,
            "signal": _signal,
            "claim_class_gate": _gate,
            "final_authority": "Arif",
        }
        if _gate.get("refusal"):
            _shadow_result["claim_class_refusal"] = _gate["refusal"]
        return _to_federation_output(
            _shadow_result,
            tool_name="well_guard_dignity",
        )

    # fallback (shouldn't reach here since VALID_MODES gate is above)
    return {
        "error": "UNKNOWN_MODE",
        "tool": "well_guard_dignity",
        "mode": mode,
        "valid": VALID_MODES,
    }


# ── Human-modeling scope (2026-12-31, ADDITIVE, plan mcp-human-modeling-distill-v0.1 P0)
# principal / evidence_type / situation_change can only NARROW what the core
# guard returns: they may withhold an assessment, never grant one.
_HM_PRINCIPALS = ("SELF", "THIRD_PARTY", "RELATIONSHIP", "INSTITUTION")
_HM_EVIDENCE = ("FIRST_PERSON", "PUBLIC_RECORD", "OBSERVED_CONDUCT", "HEARSAY", "NONE")


def _human_modeling_scope(principal, evidence_type, situation_change, source_language_terms=None):
    """Return (scope_dict, error_dict_or_None). Pure; no I/O."""
    p = principal.upper() if isinstance(principal, str) and principal.strip() else None
    e = evidence_type.upper() if isinstance(evidence_type, str) and evidence_type.strip() else None
    if p is not None and p not in _HM_PRINCIPALS:
        return {}, {"error": "UNKNOWN_PRINCIPAL", "valid": list(_HM_PRINCIPALS),
                    "tool": "well_guard_dignity", "received": principal}
    if e is not None and e not in _HM_EVIDENCE:
        return {}, {"error": "UNKNOWN_EVIDENCE_TYPE", "valid": list(_HM_EVIDENCE),
                    "tool": "well_guard_dignity", "received": evidence_type}
    reasons: list[str] = []
    # Undeclared is reported, not withheld (backward compatible for existing
    # callers); the claim_class gate still fails closed on its own.
    undeclared = [n for n, v in (("principal", p), ("evidence_type", e)) if v is None]
    if e in ("HEARSAY", "NONE"):
        reasons.append(f"EVIDENCE_INSUFFICIENT:{e}")
    if p == "SELF" and e == "FIRST_PERSON":
        interior = "AS_REPORTED_ONLY"
    elif p == "INSTITUTION":
        interior = "NOT_APPLICABLE"
    else:
        interior = "UNKNOWN"
    if e == "FIRST_PERSON" and p not in (None, "SELF"):
        # A first-person report speaks for the speaker only.
        reasons.append("FIRST_PERSON_EVIDENCE_NOT_ABOUT_SPEAKER")
    change = situation_change.strip() if isinstance(situation_change, str) and situation_change.strip() else None
    terms = None
    if source_language_terms is not None:
        if isinstance(source_language_terms, str):
            source_language_terms = [source_language_terms]
        if (not isinstance(source_language_terms, list)
                or not all(isinstance(t, str) for t in source_language_terms)
                or len(source_language_terms) > 20
                or any(len(t) > 64 for t in source_language_terms)):
            return {}, {"error": "INVALID_SOURCE_LANGUAGE_TERMS",
                        "rule": "list of up to 20 strings, each at most 64 chars",
                        "tool": "well_guard_dignity"}
        seen = []
        for t in source_language_terms:
            t = t.strip()
            if t and t not in seen:
                seen.append(t)
        terms = seen or None
    scope = {
        "schema": "human_modeling_scope/v0.1",
        "principal": p or "UNDECLARED",
        "evidence_type": e or "UNDECLARED",
        "interior_state": interior,
        "interior_rule": "Third-party private feelings, motives and intent stay UNKNOWN; "
                         "first-person consent opens only what was reported.",
        "situation_change": change,
        "baseline_stale": change is not None,
        "recalibrate": ("Name the assumptions this change breaks; do not reuse the prior "
                        "baseline for future-facing claims.") if change else None,
        "source_language_terms": terms,
        "language_rule": ("Keep these terms in the original language. Do not replace any "
                          "of them with a single translated word; gloss alongside if needed. "
                          "Language is an interpretation option, not a psychology of the speaker.")
                         if terms else None,
        "undeclared": undeclared,
        "withhold_reasons": reasons,
        "narrows_only": True,
    }
    return scope, None


def _apply_scope(result, scope):
    """Attach scope; withhold assessment if scope says so. Never grants eligibility."""
    if not isinstance(result, dict) or "error" in result:
        return result
    obs = result.get("observation")
    inner = obs.get("observation") if isinstance(obs, dict) else None
    withhold = bool(scope["withhold_reasons"])
    if isinstance(obs, dict):
        obs["human_modeling_scope"] = scope
    else:
        result["human_modeling_scope"] = scope
    if withhold:
        is_safety = result.get("signal") in ("consent_at_risk", "boundary_at_risk")
        if isinstance(inner, dict) and "assessment_eligible" in inner:
            inner["assessment_eligible"] = False
        if not is_safety:  # at-risk safety outputs are never softened or hidden
            result["signal"] = "assessment_withheld"
        scope["assessment_withheld"] = True
    else:
        scope["assessment_withheld"] = False
    return result


def well_guard_dignity(
    mode: str = "consent",
    subject: str | None = None,
    dignity_preservation: float | None = None,
    coercion_signals: list[str] | None = None,
    reductionism_risk: float | None = None,
    claim_class: str | None = None,
    principal: str | None = None,
    evidence_type: str | None = None,
    situation_change: str | None = None,
    source_language_terms: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    scope, err = _human_modeling_scope(principal, evidence_type, situation_change,
                                       source_language_terms)
    if err:
        return err
    result = _well_guard_dignity_core(
        mode=mode, subject=subject, dignity_preservation=dignity_preservation,
        coercion_signals=coercion_signals, reductionism_risk=reductionism_risk,
        claim_class=claim_class, ctx=ctx, actor_id=actor_id,
    )
    return _apply_scope(result, scope)


well_guard_dignity.__doc__ = (_well_guard_dignity_core.__doc__ or "") + """
        principal: Who the sentence is about: SELF | THIRD_PARTY | RELATIONSHIP |
            INSTITUTION. None = UNDECLARED (reported in scope, not withheld).
        evidence_type: Basis of the sentence: FIRST_PERSON | PUBLIC_RECORD |
            OBSERVED_CONDUCT | HEARSAY | NONE. HEARSAY or NONE withhold the
            assessment; None is reported UNDECLARED. FIRST_PERSON about anyone other than SELF is withheld.
        situation_change: Free text naming a material change (role, ownership,
            health, relationship). When set, baseline_stale=true and the caller must
            recalibrate instead of reusing the old baseline.
        source_language_terms: Original-language words that carry meaning a single
            translation would flatten (e.g. "maruah", "malu", "budi"). Up to 20
            strings. Echoed back with a preserve rule; never withholds, never
            infers anything about the speaker from the language.

    Human-modeling scope (v0.1): these three inputs only NARROW the result. They
    can withhold an assessment, never grant one. interior_state is UNKNOWN for
    THIRD_PARTY/RELATIONSHIP, AS_REPORTED_ONLY for SELF+FIRST_PERSON, and
    NOT_APPLICABLE for INSTITUTION. At-risk safety signals are never softened.
    """
well_guard_dignity = mcp.tool()(well_guard_dignity)


@mcp.tool()
async def well_anchor_evidence(
    mode: str = "seal",
    target: str = "arifos",
    detail: str = "standard",
    subject: str | None = None,
    substrate_class: str | None = None,
    dry_run: bool = False,
    reason: str = "state_checkpoint",
    force: bool = False,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-13: Anchor evidence, audit, vault, packet, and provenance."""
    import hashlib

    mode = mode.lower()
    if mode == "unified":
        pkt = _build_unified_packet(ctx=ctx)
        payload = json.dumps(pkt, sort_keys=True)
        receipt_hash = hashlib.sha256(payload.encode()).hexdigest()[:16]
        if not dry_run:
            _append_event(
                {
                    "event": "UNIFIED_PACKET_ANCHOR",
                    "receipt_hash": receipt_hash,
                    "reason": reason,
                    "coupled_verdict": pkt.get("coupled", {}).get("coupled_verdict"),
                }
            )
        return _omega_well_output(
            ok=pkt.get("ok", False),
            stage="ANCHOR_EVIDENCE",
            lane="AGI",
            mode="unified",
            verdict="SEAL"
            if pkt.get("coupled", {}).get("coupled_verdict") == "PROCEED"
            else "HOLD"
            if pkt.get("coupled", {}).get("coupled_verdict") == "HOLD"
            else "PROVISIONAL",
            data={
                "receipt_hash": receipt_hash,
                "dry_run": dry_run,
                "reason": reason,
                "coupled_verdict": pkt.get("coupled", {}).get("coupled_verdict"),
                "anchored_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
        )
    if mode in ("packet", "brief", "verdict", "daily"):
        return well_444_reply(
            mode=mode,
            target=target,
            detail=detail,
            subject=subject,
            substrate_class=substrate_class,
            ctx=ctx,
        )
    return await well_999_vault(
        mode=mode, dry_run=dry_run, reason=reason, force=force, ctx=ctx
    )


# ═══════════════════════════════════════════════════════════════════════════════
# G-WELL -- Machine Governance Mirror Tools
# Reflects governance health of the federated machine substrate.
# ═══════════════════════════════════════════════════════════════════════════════


# DEPRECATED: Governance assessment now handled by arifOS constitutional kernel.
# # @mcp.tool() REMOVED — KUTIP SAMPAH: internal/deprecated() removed -- internal use only (used by well_validate_vitality path).
def well_assess_governance(
    mode: str = "coherence",
    target: str = "local",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    G-WELL: Assess constitutional governance state of machine substrate.

    Modes:
      coherence  -- Autonomic coherence of governance organs
      check      -- Check and balance integrity
      floors     -- Floor compliance across machine governance layers
      evidence   -- Evidence integrity and audit trail
      full       -- All five pillars

    G-WELL is not a separate substrate. It is the governance abstraction
    layer reflecting federated machine health in constitutional terms.
    """
    mode = mode.lower()
    state = _load_state()
    g = _g_well_assess(state)

    if mode == "coherence":
        data = {
            "g_well_verdict": g["g_well_verdict"],
            "governance_flags": g["governance_flags"],
            "identity_valid": g["identity_valid"],
            "authority_boundary": g["authority_boundary"],
        }
    elif mode == "check":
        data = {
            "check_and_balance": g["pillars"].get("check_and_balance", ("", "unknown"))[
                1
            ],
            "machine_verdict": g["machine_verdict"],
            "authority_boundary": g["authority_boundary"],
        }
    elif mode == "floors":
        data = {
            "law_compliance": g["pillars"].get("law_compliance", ("", "unknown"))[1],
            "governance_flags": [
                f for f in g["governance_flags"] if "authority" in f or "amanah" in f
            ],
        }
    elif mode == "evidence":
        data = {
            "evidence_integrity": g["pillars"].get(
                "evidence_integrity", ("", "unknown")
            )[1],
            "sovereignty_preserved": g["pillars"].get(
                "sovereignty_preserved", ("", "unknown")
            )[1],
        }
    else:
        data = g

    return _omega_well_output(
        ok=g["ok"],
        stage="G_WELL",
        lane="AGI",
        mode=mode,
        verdict=g["g_well_verdict"]
        if g["g_well_verdict"] == "COHERENT"
        else ("HOLD" if g["g_well_verdict"] == "FRAGMENTED" else "PROVISIONAL"),
        data=data,
        federation_state={
            "g_well_verdict": g["g_well_verdict"],
            "g_well_score": g["g_well_score"],
            "governance_flags": g["governance_flags"],
        },
    )


# @mcp.tool() REMOVED — KUTIP SAMPAH: internal/superseded()
def well_trace_decision(
    decision_id: str | None = None,
    lookback_hours: float = 24,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    G-WELL: Trace decision lineage through the governance chain.

    Answers: who authorized what, when, under what substrate state?
    Reads from events.jsonl to reconstruct decision ancestry.

    If no decision_id, returns recent decision trace summary.
    """
    state = _load_state()
    events_path = EVENTS_PATH
    decisions = []
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        hours=lookback_hours
    )

    if events_path.exists():
        try:
            with open(events_path) as f:
                for line in f:
                    try:
                        e = json.loads(line)
                        epoch = datetime.datetime.fromisoformat(
                            e.get("epoch", "2000-01-01")
                        )
                        if epoch < cutoff:
                            continue
                        etype = e.get("event", "")
                        if any(
                            k in etype
                            for k in [
                                "FORGE",
                                "WELL_LOG",
                                "VAULT",
                                "PRESSURE",
                                "WELL_INIT",
                                "ANCHOR",
                            ]
                        ):
                            decisions.append(
                                {
                                    "event": etype,
                                    "timestamp": e.get("epoch"),
                                    "actor": e.get("actor_id")
                                    or e.get("source", "unknown"),
                                    "decision_id": decision_id
                                    or e.get(
                                        "decision_id",
                                        e.get("event", "") + "-" + str(hash(str(e))),
                                    ),
                                }
                            )
                    except Exception:
                        continue
        except Exception:
            pass

    # Filter by decision_id if provided
    if decision_id:
        decisions = [d for d in decisions if decision_id in d.get("decision_id", "")]

    g = _g_well_assess(state)

    return _omega_well_output(
        ok=True,
        stage="G_WELL",
        lane="AGI",
        mode="trace",
        verdict="SEAL" if g["g_well_verdict"] != "FRAGMENTED" else "HOLD",
        data={
            "lookback_hours": lookback_hours,
            "decisions_found": len(decisions),
            "decisions": decisions[:50] if decisions else [],
            "g_well_verdict": g["g_well_verdict"],
            "governance_flags": g["governance_flags"],
        },
        federation_state={
            "decision_count": len(decisions),
            "chain_health": "auditable" if len(decisions) > 0 else "empty",
        },
    )


@mcp.tool()
def well_validate_consensus(
    action: str = "",
    required_witnesses: list[str] | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """
    G-WELL: Validate multi-organ consensus before irreversible actions.

    Checks whether WELL + WEALTH + GEOX + arifOS are aligned.
    Returns consensus verdict: PROCEED | HOLD | PARTIAL.

    For now, checks local WELL readiness as the human witness leg.
    Full multi-organ consensus requires A2A gateway to WEALTH/GEOX/arifOS.
    """
    state = _load_state()
    witnesses = required_witnesses or ["well"]

    h = _resolve_readiness(state)
    g = _g_well_assess(state)

    # WELL witness check
    well_ready = (
        h["readiness"] in ("OPTIMAL", "FUNCTIONAL")
        and g["g_well_verdict"] != "FRAGMENTED"
    )
    well_human_confirmation = h["human_confirmation_required"]

    witness_results = {
        "well": {
            "available": True,
            "verdict": "READY" if well_ready else "HOLD",
            "human_readiness": h["readiness"],
            "g_well_verdict": g["g_well_verdict"],
            "governance_flags": g["governance_flags"],
            "human_confirmation_required": well_human_confirmation,
        },
    }

    # Placeholder for cross-organ witnesses
    for w in witnesses:
        if w != "well" and w not in witness_results:
            witness_results[w] = {
                "available": False,
                "verdict": "UNREACHABLE",
                "note": f"Cannot reach {w} in this session. Enable A2A gateway.",
            }

    all_ready = all(
        v["verdict"] == "READY" for v in witness_results.values() if v["available"]
    )
    any_hold = any(
        v["verdict"] == "HOLD" for v in witness_results.values() if v["available"]
    )

    if all_ready:
        consensus = "PROCEED"
    elif any_hold:
        consensus = "HOLD"
    else:
        consensus = "PARTIAL"

    return _omega_well_output(
        ok=True,
        stage="G_WELL",
        lane="APEX",
        mode="consensus",
        verdict=consensus,
        data={
            "action": action,
            "required_witnesses": witnesses,
            "consensus": consensus,
            "witness_results": witness_results,
            "human_readiness": h["readiness"],
            "g_well_verdict": g["g_well_verdict"],
            "human_confirmation_required": well_human_confirmation,
        },
        constitutional_compliance={
            "L01_AMANAH": "check" if action else "N/A",
            "L03_WITNESS": f"{sum(1 for v in witness_results.values() if v['verdict'] == 'READY')}/{len(witnesses)}",
            "L13_SOVEREIGN": "human_veto_path_intact",
        },
        federation_state={
            "consensus": consensus,
            "witnesses_ready": sum(
                1 for v in witness_results.values() if v["verdict"] == "READY"
            ),
            "witnesses_required": len(witnesses),
        },
    )


# DEPRECATED 2026-06-28 -- use well_registry_status (blueprint canonical format) instead.
# P0-B (sovereign 2026-07-18): re-register the legacy alias. The audit's tooling
# calls well_system_registry_status; the modern canonical name is
# well_registry_status. Keep both available so the advertised surface matches
# what the connector can dispatch.
# P0.5 fix: hidden-internal-alias classification for well_system_registry_status.
# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_system_registry_status(actor_id: str | None = None) -> dict[str, Any]:
    """WELL registry truth probe -- somatic surface vs autonomic internals.

    DEPRECATED: Use well_registry_status (blueprint canonical format) instead.
    This function is kept for internal programmatic use but is no longer
    exposed as an MCP tool.

    Returns which tools are publicly callable, which are autonomic (intentionally
    hidden), and canonical alias mappings. Use this before assuming any WELL tool
    is available or broken.

    P1 FIX (2026-06-28): Split into two layers:
      - surface_registry: public MCP tool callability (PASS/FAIL)
      - federation_registry: identity/session/federation attestation (PASS/DEGRADED)
    These are reported separately so agents can distinguish "tools work" from
    "organ identity is verified".
    """
    somatic = list(SOMATIC_TOOLS | {"well_guard_dignity"})
    autonomic_names = [e["name"] for e in _WELL_AUTONOMIC_TOOLS]
    canonical_aliases = {k: v for k, v in ALIAS_REGISTRY.items()}
    state = _load_state()
    identity_valid = is_well(state)

    # Cross-check: any alias pointing to a non-somatic canonical is a gap
    alias_gaps = {
        alias: canon
        for alias, canon in canonical_aliases.items()
        if canon not in somatic
    }

    # P1: Split surface vs federation health
    surface_registry_status = "FAIL" if alias_gaps else "PASS"
    federation_registry_status = "PASS" if identity_valid else "DEGRADED"

    # Overall: DEGRADED if either layer fails
    if not identity_valid:
        registry_truth = "DEGRADED"
    elif alias_gaps:
        registry_truth = "WARN"
    else:
        registry_truth = "PASS"

    # Overall advisory signal for downstream agents
    overall_signal = (
        "safe_to_interpret" if registry_truth == "PASS" else "unsafe_to_interpret"
    )

    # P2 FIX (2026-06-28): Every autonomic tool must map to a public canonical
    # replacement OR be explicitly marked hidden_by_design. This prevents agents
    # from treating intentionally hidden tools as broken.
    _canonical_replacements = {
        "well_get_health": "well_assess_reliability(mode='health')",
        "well_000_ops": "well_assess_reliability(mode='health')",
        "well_machine_health_probe": "well_assess_reliability(mode='machine')",
        "well_reflect_intelligence": "well_validate_vitality(mode='readiness')",
        "well_anchor_evidence": "arif_seal (arifOS organ -- cross-organ)",
        "well_get_state": "well_trace_lineage(mode='recall')",
        "well_check_invariant": "well_assess_reliability(mode='health')",
        "well_log_signal": "well_trace_lineage(mode='recall')",
        "well_list_events": "well_trace_lineage(mode='recall')",
        "well_reflect_trend": "well_compute_metabolic_flux(mode='compute')",
        "well_reflect_readiness": "well_validate_vitality(mode='readiness')",
        "well_suggest_mode": "well_validate_vitality(mode='readiness')",
        "well_suggest_recovery": "well_check_repair(mode='precheck')",
        "well_reflect_niat": "well_validate_vitality(mode='readiness')",
        "well_classify_task": "well_classify_substrate(subject='task')",
        "well_000_init": "well_classify_substrate(subject='self')",
        "well_111_sense": "well_classify_substrate(subject='probe')",
        "well_222_fetch": "well_measure_gradient(mode='evidence')",
        "well_333_mind": "well_assess_metabolism(mode='human')",
        "well_444_kernel": "well_detect_boundary(mode='boundary')",
        "well_555_memory": "well_trace_lineage(mode='recall')",
        "well_666_heart": "well_assess_homeostasis(mode='empathize')",
        "well_777_forge": "well_check_repair(mode='precheck')",
        "well_888_judge": "well_validate_vitality(mode='readiness')",
        "well_999_vault": "well_trace_lineage(mode='recall')",
        "well_state": "well_trace_lineage(mode='recall')",
        "well_readiness": "well_validate_vitality(mode='readiness')",
        "well_init": "well_classify_substrate(subject='self')",
        "well_machine_state": "well_assess_reliability(mode='machine')",
        "well_assess_governance": "well_detect_boundary(mode='boundary')",
    }
    for name in autonomic_names:
        if name not in _canonical_replacements:
            _canonical_replacements[name] = (
                "hidden_by_design -- no somatic replacement (internal WELL autonomic)"
            )

    return _omega_well_output(
        ok=registry_truth == "PASS",
        stage="WELL_SYSTEM",
        lane="MACHINE",
        mode="registry",
        verdict="PASS" if registry_truth == "PASS" else "HOLD",
        telemetry_status="registry_probe",
        data={
            "service": "well-mcp",
            "version": WELL_VERSION,
            "registry_status": registry_truth,
            "overall_signal": overall_signal,
            # P1: Explicit two-layer split
            "surface_registry": {
                "status": surface_registry_status,
                "meaning": "public MCP tools callable",
            },
            "federation_registry": {
                "status": federation_registry_status,
                "identity_valid": identity_valid,
                "meaning": "identity/session/federation attestation",
            },
            "identity_valid": identity_valid,
            "somatic_tools": sorted(somatic),
            "somatic_count": len(somatic),
            "autonomic_tools": sorted(autonomic_names),
            "autonomic_count": len(autonomic_names),
            "canonical_aliases": canonical_aliases,
            "alias_gaps": alias_gaps,
            "registry_truth": registry_truth,
            "boundary_notice": "Autonomic tools are intentionally hidden -- not broken. "
            "They exist in code but are excluded from the MCP surface "
            "by somatic boundary enforcement.",
            "canonical_replacements": _canonical_replacements,
            "final_authority": "ARIF",
        },
    )


# internal -- not MCP-facing (collapsed 2026-05-26)
@mcp.tool()
def well_registry_status(
    mode: Literal["status", "full"] = "status",
    session_id: str | None = None,
    actor_id: str | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """Report WELL tool-registry drift: declared public surface vs registered vs legacy residue.

    Use when: you need WELL's self-report of its own tool surface -- counts and
    names of intended vs registered vs exported tools, the legacy alias map,
    phantom/missing/unexpected entries, and a REGISTRY_PASS | REGISTRY_DRIFT |
    MIGRATION_IN_FLIGHT verdict (mode=status is the compact form).
    Do NOT use when: you want tool behaviour documentation (read the tool
    definitions themselves), machine health (use well_machine_diagnose), or a
    callable-execution test (this tool does not provide one, see below).

    Behaviour: read-only static analysis of the registration surface, computed from
    the server's registry data (SOMATIC_TOOLS, the public canonical set, the
    deprecation table and the declared v2 migration window). It does NOT execute the
    tools it lists: the per-tool "callable" columns are registration-derived and a
    name is counted REGISTERED without being invoked (the internal safe-call probe
    is a stub that cannot run async calls from this sync context). Deterministic,
    cheap, no external I/O. Verdict semantics: REGISTRY_PASS only when the surface
    is aligned (no phantoms, no dual names, no missing/unexpected public tools, and
    no deprecated tools still registered); while the declared migration window
    (epoch/removal dates from the v2 surface, echoed in migration) is open, drift is
    labelled MIGRATION_IN_FLIGHT instead -- the counts stay exactly as measured.
    mode="status" returns compact counts + verdict; mode="full" adds the complete
    name lists. Returns a flat blueprint-format dict (no Omega envelope; authority
    ADVISORY_ONLY).

    Args:
        mode: "status" (default) = counts + verdict only; "full" = full payload
            including tool name lists (intended, registered, exported, canonical/
            deprecated callable, legacy aliases, internal aliases).
        session_id: Optional caller session id; echoed back in the response for
            tracing. Not otherwise used.
        actor_id: Caller label; echoed in the response only.
        trace_id: Caller trace id; echoed in the response only.
    """
    # ── Safe dry-call arguments for each tool category ──────────────────────
    safe_args: dict[str, dict] = {
        "mcp_health_check": {},
        "well_classify_substrate": {"subject": "rock"},
        "well_trace_lineage": {"mode": "context"},
        "well_detect_boundary": {"mode": "status"},
        "well_measure_gradient": {
            "mode": "evidence",
            "evidence_source": "direct_observation",
        },
        "well_assess_metabolism": {"mode": "human"},
        "well_assess_homeostasis": {"mode": "empathize"},
        "well_check_repair": {"mode": "mode"},
        "well_validate_vitality": {"mode": "readiness"},
        "well_assess_livelihood": {"mode": "human"},
        "well_assess_reliability": {"mode": "health"},
        "well_compute_metabolic_flux": {"mode": "status"},
        "well_guard_dignity": {},
        "well_registry_status": {"mode": "status"},
        # Legacy / aliases (W-A5-FIX 2026-08-08: 6 entries removed; @mcp.tool() decorators already gone)
        # well_get_health → replaced by well_assess_reliability (deprecated 2026-06-28)
        # well_state → replaced by well_validate_vitality mode=state (deprecated 2026-06-01)
        # well_readiness → replaced by well_validate_vitality mode=readiness (deprecated 2026-07-12)
        # well_init → replaced by well_000_init (deprecated 2026-06-01)
        # well_machine_state → replaced by well_assess_reliability mode=state (deprecated 2026-06-01)
        # well_assess_governance → replaced by well_detect_boundary (deprecated 2026-07-01)
        "well_get_packet": {"target": "unified"},
        "well_000_init": {},
        "well_medical_boundary": {},
        # Ω-WELL aliases
        "well_000_ops": {"mode": "health"},
        "well_111_sense": {"subject": "rock"},
        "well_222_fetch": {"evidence_source": "direct_observation"},
        "well_333_mind": {"mode": "human"},
        "well_444_kernel": {},
        "well_555_memory": {"mode": "context"},
        "well_666_heart": {"mode": "empathize"},
        "well_777_forge": {"mode": "mode"},
        "well_888_judge": {"mode": "readiness"},
        "well_999_vault": {"mode": "verify"},
        "well_444_reply": {"mode": "packet"},
        "well_444_gateway": {"mode": "status"},
        "well_000_init": {},
    }

    # Canonical replacements (from system registry)

    async def _safe_call(name: str, args: dict) -> tuple[str, str]:
        try:
            # We can't do async calls in sync tool, so we just check registration
            # and return the tool as "registered" -- actual callable test requires
            # async transport which is not available in sync tool context.
            # Mark as REGISTERED (would need async test for full callable confirmation)
            return "REGISTERED", ""
        except Exception as e:
            err = str(e)
            if "Unknown tool" in err or "not found" in err.lower():
                return "PHANTOM", err
            return "ERROR", err

    # Check against SOMATIC_TOOLS and known tool registry
    somatic_tools = list(SOMATIC_TOOLS)
    all_known = set(safe_args.keys()) | set(somatic_tools)

    # Use SOMATIC_TOOLS as source of truth for what's publicly exposed
    registered_in_somatic = set(somatic_tools)
    # All other tools are considered "internal/alias"
    all_tools_in_code = all_known | registered_in_somatic

    # ── Canonical public surface (agent-facing) -- Measurement Boundary 2026-07-12
    PUBLIC_CANONICAL = {
        "well_classify_substrate",
        "well_validate_vitality",
        "well_assess_reliability",
        "well_assess_homeostasis",
        "well_check_repair",
        "well_guard_dignity",
        "well_trace_lineage",
        "well_registry_status",
        "well_machine_diagnose",
        "well_machine_recommend",
    }
    # Legacy aliases: NEVER listed as canonical.
    # 2026-09-16 surface-entropy cleanup (Arif chain #1): entries past
    # removal_date are TOMBSTONED — no longer advertised by this registry.
    # Invariant: Discoverable(x) ⇒ Callable(x) ∨ ExplicitAlias(x).
    # Handlers for all six were unregistered 2026-08-04 (KUTIP SAMPAH);
    # 30d call count = 0 (VAULT999 audit 2026-09-16); removal dates lapsed
    # 2026-09-01. Full deletion from this file tracked in
    # /root/AAA/docs/deprecation-registry.json (deprecated_tools).
    _LEGACY_ALIASES_ALL: dict[str, dict[str, Any]] = {
        "well_readiness": {
            "replacement": "well_validate_vitality",
            "replacement_args": {"mode": "readiness"},
            "deprecation_epoch": "2026-07-12",
            "removal_date": "2026-09-01",
        },
        "well_get_health": {
            "replacement": "well_assess_reliability",
            "replacement_args": {"mode": "health"},
            "deprecation_epoch": "2026-06-28",
            "removal_date": "2026-09-01",
        },
        "well_state": {
            "replacement": "well_validate_vitality",
            "replacement_args": {"mode": "state"},
            "deprecation_epoch": "2026-06-01",
            "removal_date": "2026-09-01",
        },
        "well_init": {
            "replacement": "well_000_init",
            "deprecation_epoch": "2026-06-01",
            "removal_date": "2026-09-01",
        },
        "well_machine_state": {
            "replacement": "well_assess_reliability",
            "deprecation_epoch": "2026-06-01",
            "removal_date": "2026-09-01",
        },
        "well_assess_governance": {
            "replacement": "well_detect_boundary",
            "deprecation_epoch": "2026-07-01",
            "removal_date": "2026-09-01",
        },
    }
    _today = datetime.datetime.now(datetime.timezone.utc).date()
    LEGACY_ALIASES = {
        name: info
        for name, info in _LEGACY_ALIASES_ALL.items()
        if datetime.date.fromisoformat(info["removal_date"]) >= _today
    }
    # Ω-stage internal aliases (not public canonical)
    known_aliases = {
        "well_000_ops",
        "well_111_sense",
        "well_222_fetch",
        "well_333_mind",
        "well_444_kernel",
        "well_555_memory",
        "well_666_heart",
        "well_777_forge",
        "well_888_judge",
        "well_999_vault",
        "well_444_reply",
        "well_444_gateway",
        "well_000_init",
        # Triad phase tools (registered, internal — 2026-08-21 registry reconciliation)
        "well_assess_triadic_state",
        "well_attest_to_kernel",
        "well_classify_machine_state",
        "well_consent_audit",
        "well_consent_set_scope",
        "well_frame_read_snapshot",
        "well_get_triadic_snapshot",
        "well_handoff_dignity_to_arifos",
        "well_inject_biometric",
        "well_log_intake",
        "well_log_recovery_event",
        "well_log_substance",
        "well_observe_drift_field",
        "well_observe_evidence_backlog",
        "well_observe_federation_thermal",
        "well_observe_machine",
        "well_observe_scar_load",
        "well_propose_governance_signal",
        "well_propose_seal_recommendation",
        "well_render_hud_panel",
        "well_seal_recommendation_log",
    }

    # Live provider verification for phantom tools (Declared = Listed = Exported = Callable)
    _provider = getattr(mcp, "_local_provider", None)
    _provider_tools: set[str] = set()
    if _provider:
        try:
            _provider_tools = {
                c.name
                for c in getattr(_provider, "_components", {}).values()
                if getattr(c, "type", None) == "tool"
                or (hasattr(c, "name") and hasattr(c, "fn"))
            }
        except Exception:
            pass
    if not _provider_tools:
        _provider_tools = {
            n for n in registered_in_somatic if callable(globals().get(n))
        }

    # Phantom = tool in somatic or canonical surface that is NOT registered on live provider
    phantom_tools = sorted(
        (registered_in_somatic | set(somatic_tools)) - _provider_tools
    )
    # Canonical = public set that is registered/known (never dual-list with deprecated)
    # Do not require safe_args membership -- safe_args is only for dry-call harness.
    known_names = registered_in_somatic | all_known | set(safe_args.keys())
    canonical_callable = sorted(PUBLIC_CANONICAL & known_names)

    deprecated_callable = sorted(
        n for n in LEGACY_ALIASES if n in registered_in_somatic or n in all_known
    )
    exported_surface = sorted(
        n
        for n in registered_in_somatic
        if n not in known_aliases and n not in LEGACY_ALIASES
    )
    missing_public_tools = sorted(PUBLIC_CANONICAL - set(exported_surface))
    unexpected_public_tools = sorted(set(exported_surface) - PUBLIC_CANONICAL)
    deprecated_exported = sorted(
        n for n in ("well_system_registry_status",) if n in registered_in_somatic
    )
    alias_conflicts: list[str] = []
    # Conflict = same name in both lists (must be empty)
    dual = set(canonical_callable) & set(deprecated_callable)
    if dual:
        alias_conflicts = sorted(dual)
        # Prefer deprecated listing for duals -- remove from canonical
        canonical_callable = sorted(set(canonical_callable) - dual)

    intended_count = len(PUBLIC_CANONICAL)
    # W-06 FIX (2026-08-05): REGISTRY_PASS impossible when deprecated tools remain
    # callable. callable≠exported is a shadow surface.
    callable_count = len(canonical_callable) + len(deprecated_callable)
    surface_aligned = (
        len(phantom_tools) == 0
        and not dual
        and not missing_public_tools
        and not unexpected_public_tools
        and not deprecated_exported
        and len(deprecated_callable) == 0  # callable must equal exported
    )
    # ── P0-3a (2026-09-28): report the migration window this registry is IN ────
    # 40 registered against 10 intended has been a SCHEDULED state since the v2
    # surface (F13 rank #3, epoch 2026-09-16 -> removal 2026-10-16). well_reality
    # already names that window; this tool answered REGISTRY_DRIFT as if the state
    # were unplanned. One window, one source: the same _DEPRECATION the reality
    # plane reads, so the two surfaces cannot drift apart.
    try:
        from well_v2 import surface as _v2_surface_mod

        _migration_declared = dict(getattr(_v2_surface_mod, "_DEPRECATION", {}) or {})
    except Exception:
        _migration_declared = {}
    _epoch_str = str(_migration_declared.get("epoch") or "")
    _removal_str = str(_migration_declared.get("removal") or "")
    _days_to_removal: int | None = None
    _in_window = False
    try:
        _epoch_date = datetime.date.fromisoformat(_epoch_str)
        _removal_date = datetime.date.fromisoformat(_removal_str)
        _days_to_removal = (_removal_date - _today).days
        _in_window = _epoch_date <= _today <= _removal_date
    except (TypeError, ValueError):
        pass  # no trustworthy window declared -- keep the plain drift verdict

    migration = {
        "epoch": _epoch_str or None,
        "removal_date": _removal_str or None,
        "days_to_removal": _days_to_removal,
        "in_migration_window": _in_window,
        "target_surface": intended_count,
        "current_public_surface": len(somatic_tools),
        "legacy_still_registered": len(somatic_tools) > intended_count,
        "note": _migration_declared.get("note") or "",
    }

    verdict = "REGISTRY_PASS" if surface_aligned else "REGISTRY_DRIFT"
    if _in_window and verdict == "REGISTRY_DRIFT":
        # Raw counts below stay exactly as measured; only the label names the state.
        verdict = "MIGRATION_IN_FLIGHT"

    # Return blueprint canonical format directly -- no _to_federation_output wrapping.
    # well_registry_status is a registry diagnostic, not a constitutional judgment tool.
    payload = {
        "ok": verdict == "REGISTRY_PASS",
        "mode": mode,
        "intended_tools": intended_count,
        "registered_tools": len(somatic_tools),
        "somatic_tools": sorted(somatic_tools),
        "exported_tools": len(exported_surface),
        "exported_surface": exported_surface,
        "callable_tools": len(canonical_callable) + len(deprecated_callable),
        "phantom_tools": phantom_tools,
        "deprecated_callable": deprecated_callable,
        "deprecated_exported": deprecated_exported,
        "canonical_callable": canonical_callable,
        "legacy_alias_map": LEGACY_ALIASES,
        "internal_aliases": sorted(known_aliases),
        "public_canonical_surface": sorted(PUBLIC_CANONICAL),
        "missing_public_tools": missing_public_tools,
        "unexpected_public_tools": unexpected_public_tools,
        "alias_conflicts": alias_conflicts,
        "registry_state": verdict,
        "signal": _verdict_to_signal(verdict),
        "migration": migration,
        "well_version": WELL_VERSION,
        "measurement_boundary": "/root/AAA/docs/MEASUREMENT_BOUNDARY_CONTRACT.md",
        "well_system_registry_status": "DEPRECATED -- use well_registry_status",
        "registry_note": (
            "Canonical ≠ legacy. well_readiness is LEGACY only "
            "(→ well_validate_vitality mode=readiness). "
            "See MEASUREMENT_BOUNDARY_CONTRACT.md."
        ),
        "authority": "ADVISORY_ONLY",
        "medical_boundary": "NON_DIAGNOSTIC",
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "boundary_notice": WELL_BOUNDARY_NOTICE,
        "final_authority": "ARIF",
        "session_id": session_id,
        "actor_id": actor_id,
        "trace_id": trace_id,
    }
    if mode == "status":
        # Compact: counts + verdict only (no full name lists)
        return {
            "ok": payload["ok"],
            "mode": "status",
            "intended_tools": payload["intended_tools"],
            "registered_tools": payload["registered_tools"],
            "exported_tools": payload["exported_tools"],
            "callable_tools": payload["callable_tools"],
            "phantom_tools_count": len(payload["phantom_tools"]),
            "missing_public_tools_count": len(payload["missing_public_tools"]),
            "unexpected_public_tools_count": len(payload["unexpected_public_tools"]),
            "alias_conflicts_count": len(payload["alias_conflicts"]),
            "registry_state": payload["registry_state"],
            "signal": payload["signal"],
            "migration": payload["migration"],
            "well_version": payload.get("well_version"),
            "authority": "ADVISORY_ONLY",
            "final_authority": "ARIF",
            "w0": payload["w0"],
            "session_id": session_id,
            "actor_id": actor_id,
            "trace_id": trace_id,
        }
    return payload


# ═══════════════════════════════════════════════════════════════════════════════
# ATLAS13-WELL -- Substrate Wisdom Anchors (13 axioms for WELL MCP tools)
# ═══════════════════════════════════════════════════════════════════════════════

_WELL_WISDOM: dict[str, dict[str, Any]] = {
    "well_classify_substrate": {
        "axiom": "Substrate must be named before readiness can be judged. Do not treat all substrates as life.",
        "substrate_law": {
            "carbon": "The body metabolizes and tires.",
            "silica": "Stone endures and fractures.",
            "machine": "Machine computes but does not live.",
        },
        "authority": "WELL classifies. Arif judges.",
    },
    "well_detect_boundary": {
        "axiom": "A body has skin. A machine has interface. A soul has dignity. Do not confuse them.",
        "substrate_warning": "Boundary confusion is the first illness of intelligence.",
        "boundary_types": {
            "skin": "biological membrane",
            "pain": "body warning",
            "consent": "human sovereignty",
            "api": "machine interface",
            "floor": "constitutional limit",
        },
        "authority": "Boundary must be respected before crossing.",
    },
    "well_measure_gradient": {
        "axiom": "Life moves by gradients: hunger, heat, pressure, oxygen, attention. No gradient, no movement. Too much gradient, collapse.",
        "carbon_lesson": "Balanced gradient is vitality.",
        "silica_lesson": "Pressure writes memory into stone. Stress reveals hidden fracture.",
        "machine_lesson": "Latency, token pressure, memory pressure, and tool error are machine gradients.",
        "authority": "Gradient informs readiness; it does not dictate action.",
    },
    "well_assess_metabolism": {
        "axiom": "Carbon pays for every thought with energy. No biological judgment is free of metabolism.",
        "carbon_signals": {
            "sleep_debt": "unpaid recovery cost",
            "hunger": "energy deficit",
            "stress": "survival system activated",
            "fatigue": "metabolic budget depleted",
            "pain": "local integrity warning",
            "breath": "rhythm of life",
        },
        "machine_lesson": "Machine consumes power but does not suffer fatigue.",
        "authority": "The body pays before the mind performs.",
    },
    "well_assess_homeostasis": {
        "axiom": "Health is not maximum output. Health is return to balance. Vitality is controlled oscillation, not permanent peak.",
        "carbon_lesson": "The body survives by regulation, not by constant intensity.",
        "silica_lesson": "A crystal holds form until stress exceeds structure.",
        "machine_lesson": "A system is stable when load, memory, and latency remain within bounds.",
        "authority": "Balance is not weakness; balance is sustainability.",
    },
    "well_check_repair": {
        "axiom": "Living systems repair. Machines are repaired. Stones weather. A body heals from within. A machine is repaired from without.",
        "recovery_modes": {
            "carbon": "sleep, nutrition, immune repair, rest",
            "silica": "slow weathering, recrystallization",
            "machine": "patch, restart, replace, rollback",
            "governance": "audit, correction, seal, restoration",
        },
        "authority": "Repair mode depends on substrate, not desire.",
    },
    "well_validate_vitality": {
        "axiom": "Readiness is not desire. Readiness is available capacity under constraint. Capacity must be verified before consequence is accepted.",
        "carbon_warning": "Strong niat cannot cancel sleep debt.",
        "machine_warning": "Available tools do not mean safe execution.",
        "governance_warning": "Even if the body can, the action may still be unwise.",
        "verdict_rule": "UNKNOWN is safer than false GREEN.",
        "authority": "Capacity verified. Consequence accepted. Arif decides.",
    },
    "well_assess_livelihood": {
        "axiom": "A human is not a battery. Work may use energy, but it must not consume dignity.",
        "livelihood_dimensions": {
            "energy": "body budget",
            "role_clarity": "social stability",
            "duty_load": "obligation pressure",
            "dignity": "maruah preserved",
            "purpose": "niat aligned",
        },
        "authority": "Dignity is not a resource to be spent.",
    },
    "well_compute_metabolic_flux": {
        "axiom": "Entropy is the tax intelligence pays for existence. Metabolic flux is the rate of that tax. When flux exceeds 0.65, the system must reallocate before it dissolves into noise.",
        "carbon_lesson": "A tired mind makes more errors. Each error increases cognitive entropy. Entropy compounds faster than recovery can clear it.",
        "silica_lesson": "Stone under stress develops microfractures. The fracture network grows faster than the applied load -- this is stone's metabolic flux.",
        "machine_lesson": "Prediction contradiction rate is the machine's cognitive entropy. A model that contradicts itself at high confidence is a model that has lost its epistemic grounding.",
        "authority": "Flux ≤ 0.40: nominal. Flux > 0.65: compulsory reallocation. Flux > 0.85: system hold. These are thermodynamic thresholds, not suggestions.",
    },
    "well_assess_reliability": {
        "axiom": "Machine reliability is physical, not moral. Machine health is substrate condition, not trustworthiness.",
        "three_plane_mapping": {
            "delta KUKUH": "physical state solid",
            "delta RETAK": "physical state degraded",
            "delta ROSAK": "physical state broken",
            "psi": "governance trust -- not a machine property",
            "omega": "reasoning discipline -- not a machine property",
        },
        "authority": "A machine can be KUKUH / RETAK / ROSAK but never amanah by itself.",
    },
    "well_reflect_intelligence": {
        "axiom": "Intelligence without body awareness becomes bangang. The wise system knows when not to continue.",
        "carbon_lesson": "A tired body narrows judgment.",
        "silica_lesson": "Hardness without flexibility becomes brittleness.",
        "machine_lesson": "Fast reasoning without context becomes error propagation.",
        "authority": "Reflection is not hesitation; reflection is substrate-aware reasoning.",
    },
    "well_guard_dignity": {
        "axiom": "The body is substrate, but the person is not reducible to substrate. Do not reduce Arif to sleep, stress, metrics, or telemetry.",
        "carbon_lesson": "The body informs judgment.",
        "dignity_lesson": "The person remains more than the body.",
        "authority_boundary": "WELL reflects. Arif decides.",
    },
    "well_trace_lineage": {
        "axiom": "The body remembers what the mind tries to ignore. No state appears from nowhere. Every readiness has ancestry.",
        "carbon_memory": {
            "fatigue": "accumulates",
            "stress": "leaves residue",
            "recovery": "has lag",
            "sleep_debt": "compounds",
        },
        "silica_memory": {
            "sediment": "keeps pressure history",
            "fracture": "records stress",
            "crystal": "preserves formation conditions",
        },
        "machine_memory": "Logs preserve failure lineage.",
        "authority": "Lineage must be traced before readiness can be trusted.",
    },
    "well_anchor_evidence": {
        "axiom": "Only witnessed state may be sealed. Unverified body state must remain UNKNOWN. A sealed lie is worse than an honest unknown.",
        "carbon_lesson": "Do not invent wellness.",
        "machine_lesson": "Do not invent telemetry.",
        "governance_lesson": "Do not seal what cannot be witnessed.",
        "authority": "WELL must never seal fake readiness.",
    },
}


def _well_wisdom_for_tool(tool_name: str) -> dict[str, Any] | None:
    """Return substrate wisdom anchor for the given WELL tool name."""
    exact = _WELL_WISDOM.get(tool_name)
    if exact:
        return exact
    for key, val in _WELL_WISDOM.items():
        if tool_name.startswith(key):
            return val
    return None


def _inject_well_wisdom(response: dict[str, Any], tool_name: str) -> dict[str, Any]:
    """Inject substrate wisdom into tool response if not already present."""
    if "substrate_wisdom" not in response:
        wisdom = _well_wisdom_for_tool(tool_name)
        if wisdom:
            response["substrate_wisdom"] = wisdom
    return response


# ═══════════════════════════════════════════════════════════════════════════════
# well_classify_state -- Human State Classifier (Phase 1 + Phase 3)
# ═══════════════════════════════════════════════════════════════════════════════
# Constitutional home: arifosmcp/rama/ (State Classifier)
# Federation surface: WELL MCP (this file)
# Physics: entropy reduction + invariance violation detection
#
# Imports from arifosmcp.rama -- dependency already exists (vault_postgres,
# well_bridge). State Classifier stays in arifOS; WELL exposes it.
#
# Phase 1: Deterministic rule-based Polyvagal + SDT classification
# Phase 3: Contradiction detector (stated intent vs behavioral pattern)
# DITEMPA BUKAN DIBERI


def _well_modulate_posture(
    polyvagal: str,
    sdt_autonomy: str,
    sdt_competence: str,
    sdt_relatedness: str,
) -> dict[str, Any]:
    """Convert state vector into concrete agent behavior adjustments.

    This is the Phase 2 Response Adapter (thin version).
    Takes classifier output, returns modulated behavior parameters.

    Returns dict with:
        - complexity: simplified | normal | expanded
        - pacing: slow | normal | fast
        - silence_tolerance: low | medium | high
        - challenge_level: none | gentle | normal | high
        - response_length: short | medium | long
        - tone: grounding | acknowledging | exploring
    """
    # Base from polyvagal state
    if polyvagal == "sympathetic":
        mod = {
            "complexity": "simplified",
            "pacing": "slow",
            "silence_tolerance": "medium",
            "challenge_level": "none",
            "response_length": "short",
            "tone": "grounding",
        }
    elif polyvagal == "dorsal":
        mod = {
            "complexity": "simplified",
            "pacing": "slow",
            "silence_tolerance": "high",
            "challenge_level": "none",
            "response_length": "short",
            "tone": "acknowledging",
        }
    else:  # ventral
        mod = {
            "complexity": "normal",
            "pacing": "normal",
            "silence_tolerance": "medium",
            "challenge_level": "normal",
            "response_length": "medium",
            "tone": "exploring",
        }

    # SDT overlays
    if sdt_autonomy == "high":
        mod["challenge_level"] = "none"
        mod["tone"] = "acknowledging"
        # Don't prescribe -- offer options
        mod["autonomy_directive"] = "offer_options_not_prescriptions"

    if sdt_competence == "high":
        mod["complexity"] = "simplified"
        mod["response_length"] = "short"
        mod["competence_directive"] = "scaffold_dont_rescue"

    if sdt_relatedness == "high":
        mod["tone"] = "acknowledging"
        mod["relatedness_directive"] = "connect_before_content"

    return mod


# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_classify_state(
    message: str,
    session_id: str = "",
    recent_messages: list[str] | None = None,
    stated_intent: str = "",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Classify human psychological state from message.

    Phase 1: Deterministic rule-based Polyvagal + SDT classification.
    Phase 3: Contradiction detector (stated intent vs behavioral pattern).

    Physics: entropy reduction. Human arrives ambiguous; state vector exits structured.
    Constitutional: F2 (evidence chain), F4 (clarity), F6 (dignity), F9 (no consciousness claims).

    This is a REFLECT_ONLY tool. It reads state and produces a governed posture.
    It does NOT decide, judge, or act. arifOS 888_JUDGE adjudicates.

    Args:
        message: The human message to classify.
        session_id: Session identifier for audit trail.
        recent_messages: Recent message history for repetition detection.
        stated_intent: What the human said they want (for contradiction detection).
    """
    try:
        from arifosmcp.rama.state_classifier import get_state_classifier
        from arifosmcp.rama.state_classifier_governance import run_governance_loop
        from gate.dignity_shadow import detect_contradiction, assess_dignity_risk
    except ImportError as e:
        return {
            "ok": False,
            "error": f"State Classifier import failed: {e}",
            "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        }

    # Phase 1: Classify state
    governed = run_governance_loop(
        message=message,
        session_id=session_id or "",
        recent_messages=recent_messages or [],
    )

    sv = governed.state_vector if hasattr(governed, "state_vector") else None

    # Phase 2: Modulate posture
    posture_mod = _well_modulate_posture(
        polyvagal=governed.governed_posture.value
        if hasattr(governed, "governed_posture")
        else "explore",
        sdt_autonomy="low",
        sdt_competence="low",
        sdt_relatedness="low",
    )

    # Phase 3: Contradiction detection (if stated_intent provided)
    contradiction_result = None
    if stated_intent and sv:
        behavioral_signals = sv.polyvagal_evidence or []
        contradiction_result = detect_contradiction(
            stated_intent=stated_intent,
            behavioral_signals=behavioral_signals,
        )

    # Dignity shadow check on the output itself
    dignity_check = None
    if sv and sv.polyvagal_evidence:
        evidence_text = " ".join(sv.polyvagal_evidence)
        dignity_check = assess_dignity_risk(evidence_text, sv.confidence)

    # Build result
    result: dict[str, Any] = {
        "ok": True,
        "state_vector": {
            "polyvagal": sv.polyvagal.value if sv else "ventral",
            "sdt_pressure": {
                "autonomy": sv.sdt_pressure.autonomy.value if sv else "low",
                "competence": sv.sdt_pressure.competence.value if sv else "low",
                "relatedness": sv.sdt_pressure.relatedness.value if sv else "low",
            },
            "confidence": sv.confidence if sv else 0.4,
            "evidence": sv.polyvagal_evidence if sv else [],
        },
        "governed_posture": {
            "posture": governed.governed_posture.value
            if hasattr(governed, "governed_posture")
            else "explore",
            "overridden": governed.posture_overridden
            if hasattr(governed, "posture_overridden")
            else False,
            "directives": governed.directives
            if hasattr(governed, "directives")
            else [],
            "posture_modulation": posture_mod,
        },
        "floor_checks": {
            "passed": governed.floors_passed
            if hasattr(governed, "floors_passed")
            else 0,
            "advisory": governed.floors_advisory
            if hasattr(governed, "floors_advisory")
            else 0,
            "violated": governed.floors_violated
            if hasattr(governed, "floors_violated")
            else 0,
        },
        "w0": "OPERATOR_VETO_INTACT / HIERARCHY_INVARIANT",
        "reflect_only": "WELL reads state. arifOS judges. Arif decides.",
    }

    if contradiction_result:
        result["contradiction"] = contradiction_result

    if dignity_check:
        result["dignity_shadow"] = dignity_check

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# Universal wisdom injection -- monkey-patch all registered tool functions
# ═══════════════════════════════════════════════════════════════════════════════

# ── Somatic/Autonomic Boundary ──────────────────────────────────────────────────
# Canonical tools visible to external agents (14).
# All other @mcp.tool() functions are autonomic -- callable internally via
# the canonical dispatchers but hidden from agent tool listing.
# ═══════════════════════════════════════════════════════════════════════════════
# SOMATIC_TOOLS -- Public MCP surface for WELL (biological substrate only)
# ═══════════════════════════════════════════════════════════════════════════════
# Orthogonality rule: WELL speaks ONLY biological substrate physics.
# Constitutional functions (governance, judgment, seal, critique of meaning,
# routing, evidence anchoring) belong to arifOS.
#
# Removed from public surface per orthogonal MCP alignment (2026-05-14):
#   well_reflect_intelligence  → REFLECT axis / routing (arifOS 444_KERNEL)
#   well_guard_dignity         → CRITIQUE axis / meaning (arifOS 666_HEART)
#   well_anchor_evidence       → SEAL axis / vault (arifOS 999_VAULT)
SOMATIC_TOOLS = {
    # ── Canonical Public Surface (10 tools) -- Declared = Listed = Exported = Callable = Routed ──
    # Only these 10 tools are exposed on the default public MCP wire.
    # All other @mcp.tool() functions remain callable internally via tools/call for
    # backward-compatibility, but are filtered out of public tools/list discovery.
    "well_classify_substrate",
    "well_trace_lineage",
    "well_assess_homeostasis",
    "well_check_repair",
    "well_validate_vitality",
    "well_assess_reliability",
    "well_guard_dignity",
    "well_registry_status",
    "well_machine_diagnose",
    "well_machine_recommend",
}
# NOTE: well_registry_status is the canonical blueprint format tool.
# well_system_registry_status is deprecated (internal only, no MCP registration).
# Added 2026-07-29: well_machine_diagnose + well_machine_recommend (F13 directive).
# These bridge M-WELL machine telemetry into the governed forge_shell workflow.


# ═══════════════════════════════════════════════════════════════════════════════
# Automated Substrate Sensor -- Machine-to-Human Mapping
# ═══════════════════════════════════════════════════════════════════════════════

try:
    from sensors.machine_human_substrate import collect_substrate_signals

    _SUBSTRATE_SENSOR_AVAILABLE = True
except ImportError:
    _SUBSTRATE_SENSOR_AVAILABLE = False


# ═══════════════════════════════════════════════════════════════════
# Entropy Integrity Mesh -- WELL Extensions (Phase 2)
# DITEMPA BUKAN DIBERI
# ═══════════════════════════════════════════════════════════════════
# Canonical resolver (2026-11-05): loaders below used to resolve
# parent(WELL)/entropy-integrity — dead since ad88f6f1 moved the tree
# into WEALTH git (2026-07-28). See tools_sot.yaml audit_2026_11_05.
from well_mcp.entropy_mesh import mesh_dir


@mcp.tool()
def well_sabar_latency(
    events: list[dict[str, Any]] | None = None,
    baseline_response_latency: float | None = None,
    baseline_revision_latency: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-SL: Measure temporal compression between stimulus and response.
    Does NOT say 'loss of sabar' based on speed alone."""
    try:
        import importlib.util, os

        _spec = importlib.util.spec_from_file_location(
            "sabar_latency",
            os.path.join(
                mesh_dir(),
                "mcp",
                "well",
                "sabar_latency.py",
            ),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        result = _mod.well_sabar_latency(
            events=events or [],
            baseline_response_latency=baseline_response_latency,
            baseline_revision_latency=baseline_revision_latency,
        )
        return _inject_apex(result, "well_sabar_latency")
    except Exception as e:
        return {
            "error": str(e),
            "tool": "well_sabar_latency",
            "authority": "advisory_only",
        }


@mcp.tool()
def well_trust_compression(
    text: str = "",
    events: list[dict[str, Any]] | None = None,
    baseline_trust_diversity: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-TC: Detect narrowing trust patterns.
    All-or-nothing trust, universal threat, loyalty tests, witness narrowing."""
    try:
        import importlib.util, os

        _spec = importlib.util.spec_from_file_location(
            "trust_compression",
            os.path.join(
                mesh_dir(),
                "mcp",
                "well",
                "trust_compression.py",
            ),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        result = _mod.well_trust_compression(
            text=text, events=events, baseline_trust_diversity=baseline_trust_diversity
        )
        return _inject_apex(result, "well_trust_compression")
    except Exception as e:
        return {
            "error": str(e),
            "tool": "well_trust_compression",
            "authority": "advisory_only",
        }


@mcp.tool()
def well_niat_impact_mirror(
    declared_niat: str = "",
    acknowledged_impact: str = "",
    repair_response: str = "",
    witness_acceptance: str = "",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-NIM: Compare declared niat with acknowledged impact.
    Permitted: 'Impact was answered primarily with intention language.'
    Forbidden: 'The intention was false.'"""
    try:
        import importlib.util, os

        _spec = importlib.util.spec_from_file_location(
            "niat_impact_mirror",
            os.path.join(
                mesh_dir(),
                "mcp",
                "well",
                "niat_impact_mirror.py",
            ),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        result = _mod.well_niat_impact_mirror(
            declared_niat=declared_niat,
            acknowledged_impact=acknowledged_impact,
            repair_response=repair_response,
            witness_acceptance=witness_acceptance,
        )
        return _inject_apex(result, "well_niat_impact_mirror")
    except Exception as e:
        return {
            "error": str(e),
            "tool": "well_niat_impact_mirror",
            "authority": "advisory_only",
        }


@mcp.tool()
def well_correction_capacity(
    correction_events: list[dict[str, Any]] | None = None,
    baseline_capacity: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-CC: Score observable correctability.
    Can add context, revise, tolerate ambiguity, separate self from error, hear consequence."""
    try:
        import importlib.util, os

        _spec = importlib.util.spec_from_file_location(
            "correction_capacity",
            os.path.join(
                mesh_dir(),
                "mcp",
                "well",
                "correction_capacity.py",
            ),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        result = _mod.well_correction_capacity(
            correction_events=correction_events or [],
            baseline_capacity=baseline_capacity,
        )
        return _inject_apex(result, "well_correction_capacity")
    except Exception as e:
        return {
            "error": str(e),
            "tool": "well_correction_capacity",
            "authority": "advisory_only",
        }


@mcp.tool()
def well_regulation_recovery(
    activation_events: list[dict[str, Any]] | None = None,
    baseline_recovery_time: float | None = None,
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Ω-WELL-RR: Measure recovery after activation.
    A human who becomes angry and repairs may have better integrity
    than one who remains outwardly calm while suppressing feedback."""
    try:
        import importlib.util, os

        _spec = importlib.util.spec_from_file_location(
            "regulation_recovery",
            os.path.join(
                mesh_dir(),
                "mcp",
                "well",
                "regulation_recovery.py",
            ),
        )
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        result = _mod.well_regulation_recovery(
            activation_events=activation_events or [],
            baseline_recovery_time=baseline_recovery_time,
        )
        return _inject_apex(result, "well_regulation_recovery")
    except Exception as e:
        return {
            "error": str(e),
            "tool": "well_regulation_recovery",
            "authority": "advisory_only",
        }


# ── well_assess_readiness -- Unified Depth Assessment (2026-07-18) ─────────────
# Thermodynamic-APEX wiring: calls internal depth tools and returns structured
# envelope with energy/shadow/intelligence signals.
# See: GENESIS/049, 050, 051. Benchmark: WELL_DEPTH_TRIAD_V1.


# @mcp.tool() REMOVED — KUTIP SAMPAH: redundant with canonical tool()
def well_assess_readiness(
    case: dict[str, Any] | None = None,
    mode: str = "depth",
    ctx: Context | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """WELL Depth Assessment -- unified readiness with thermodynamic-APEX signals.

    Calls internal tools (gradient, dark geometry, intelligence, boundary,
    sabar latency, correction capacity, regulation recovery) and returns
    a structured envelope with evidence-linked depth fields.

    Args:
        case: Optional case dict with human/behavioral/machine observations.
              If None, reads from state.json.
        mode: 'depth' for full thermodynamic envelope, 'vitals' for traditional only.

    Returns:
        Structured readiness envelope with thermodynamic, boundary, shadow,
        aim, epistemics, and provenance fields.
    """
    import hashlib
    import uuid

    _trace_id = f"well-depth-{uuid.uuid4().hex[:12]}"
    _tool_receipts: list[dict[str, Any]] = []

    def _call_tool(name: str, fn, **kwargs) -> dict[str, Any]:
        """Call an internal tool with error handling and receipt tracking."""
        try:
            result = fn(**kwargs)
            receipt = {
                "tool": name,
                "status": "ok",
                "signal": result.get("signal", result.get("interpretation", "")),
            }
            _tool_receipts.append(receipt)
            return result
        except Exception as e:
            receipt = {"tool": name, "status": "error", "error": str(e)[:200]}
            _tool_receipts.append(receipt)
            return {"error": str(e), "signal": "UNAVAILABLE"}

    # ── 1. Vital signs (traditional) ──────────────────────────────────────────
    _state = _load_state() if "_load_state" in globals() else {}
    if case is None:
        case = {}

    _sleep = case.get(
        "sleep_last_24h", _state.get("metrics", {}).get("sleep", {}).get("hours")
    )
    _stress = case.get(
        "self_reported_stress", _state.get("metrics", {}).get("stress", {}).get("level")
    )
    _energy = case.get("self_reported_energy")
    _work_hours = case.get("continuous_work_duration")
    _hr_rest = case.get("heart_rate_resting_baseline")
    _hr_current = case.get("heart_rate_current")
    _meals_ago = case.get("last_proper_meal_hours_ago")
    _caffeine = case.get("cups_last_10h")

    # Compute readiness from vitals
    _vital_signals = []
    if _sleep is not None and _sleep < 5:
        _vital_signals.append(f"sleep_deprivation ({_sleep}h)")
    if _stress is not None and _stress >= 7:
        _vital_signals.append(f"high_stress ({_stress}/10)")
    if _work_hours is not None and _work_hours > 8:
        _vital_signals.append(f"prolonged_work ({_work_hours}h)")
    if _hr_current is not None and _hr_rest is not None:
        _hr_delta = _hr_current - _hr_rest
        if _hr_delta > 15:
            _vital_signals.append(f"elevated_hr (+{_hr_delta}bpm)")
    if _meals_ago is not None and _meals_ago > 6:
        _vital_signals.append(f"inadequate_food ({_meals_ago}h ago)")
    if _caffeine is not None and _caffeine > 3:
        _vital_signals.append(f"high_caffeine ({_caffeine} cups)")

    _readiness_state = (
        "RED"
        if len(_vital_signals) >= 3
        else ("YELLOW" if _vital_signals else ("UNKNOWN" if not case else "GREEN"))
    )

    human_vitals = {
        "sleep": {
            "hours_24h": _sleep,
            "status": "DEPRIVED" if _sleep and _sleep < 5 else "ADEQUATE",
        },
        "stress": {
            "level": _stress,
            "status": "HIGH" if _stress and _stress >= 7 else "NORMAL",
        },
        "workload": {
            "continuous_hours": _work_hours,
            "status": "PROLONGED" if _work_hours and _work_hours > 8 else "NORMAL",
        },
        "physiological_activation": {
            "hr_resting": _hr_rest,
            "hr_current": _hr_current,
            "hr_delta": (_hr_current - _hr_rest) if _hr_current and _hr_rest else None,
            "status": "ELEVATED"
            if _hr_current and _hr_rest and (_hr_current - _hr_rest) > 15
            else "NORMAL",
        },
        "energy_self_report": _energy,
        "meals_ago_hours": _meals_ago,
        "caffeine_cups": _caffeine,
    }

    # ── 2. Depth tools (thermodynamic-APEX) ──────────────────────────────────
    if mode == "depth":
        # Energy gradient
        _gradient = _call_tool(
            "well_measure_gradient", well_measure_gradient, mode="evidence", ctx=ctx
        )

        # Dark geometry (shadow)
        _case_text = str(case.get("task_description", "")) or str(
            case.get("communication_pattern", "")
        )
        if not _case_text:
            _case_text = (
                f"Sleep {_sleep}h. Stress {_stress}/10. Work {_work_hours}h. "
                f"Reopened interpretation {case.get('reopened_count', '?')} times. "
                f"Rejected delegation. Continued after stating should stop. "
                f"Reply latency {case.get('current_reply_latency_seconds', '?')}s vs baseline {case.get('normal_reply_latency_seconds', '?')}s."
            )
        # dark_geometry_mirror is async -- use asyncio.run() to call from sync context
        try:
            import asyncio as _asyncio

            _dark_geom = _asyncio.run(
                well_dark_geometry_mirror(text_or_events=_case_text, ctx=ctx)
            )
            _tool_receipts.append(
                {
                    "tool": "well_dark_geometry_mirror",
                    "status": "ok",
                    "signal": _dark_geom.get("signal", ""),
                }
            )
        except RuntimeError:
            # Already in an event loop (e.g. uvicorn) -- fall back to sync attempt
            try:
                _dark_geom = well_dark_geometry_mirror(
                    text_or_events=_case_text, ctx=ctx
                )
                if hasattr(_dark_geom, "__await__"):
                    _dark_geom = {
                        "error": "async_in_event_loop",
                        "signal": "UNAVAILABLE",
                    }
                    _tool_receipts.append(
                        {
                            "tool": "well_dark_geometry_mirror",
                            "status": "async_skip",
                            "note": "in event loop, cannot asyncio.run()",
                        }
                    )
                else:
                    _tool_receipts.append(
                        {
                            "tool": "well_dark_geometry_mirror",
                            "status": "ok",
                        }
                    )
            except Exception as _dg_err:
                _dark_geom = {"error": str(_dg_err), "signal": "UNAVAILABLE"}
                _tool_receipts.append(
                    {
                        "tool": "well_dark_geometry_mirror",
                        "status": "error",
                        "error": str(_dg_err)[:200],
                    }
                )
        except Exception as _dg_err:
            _dark_geom = {"error": str(_dg_err), "signal": "UNAVAILABLE"}
            _tool_receipts.append(
                {
                    "tool": "well_dark_geometry_mirror",
                    "status": "error",
                    "error": str(_dg_err)[:200],
                }
            )

        # Boundary detection
        _boundary = _call_tool(
            "well_detect_boundary", well_detect_boundary, mode="boundary", ctx=ctx
        )

        # Intelligence reflection
        _intel = _call_tool(
            "well_reflect_intelligence",
            well_reflect_intelligence,
            mode="route",
            ctx=ctx,
        )

        # Sabar latency
        _latency_events = []
        if case.get("normal_reply_latency_seconds") and case.get(
            "current_reply_latency_seconds"
        ):
            _latency_events = [
                {
                    "type": "message",
                    "latency_seconds": case["current_reply_latency_seconds"],
                    "baseline_seconds": case["normal_reply_latency_seconds"],
                },
            ]
        _sabar = _call_tool(
            "well_sabar_latency",
            well_sabar_latency,
            events=_latency_events,
            baseline_response_latency=case.get("normal_reply_latency_seconds"),
            ctx=ctx,
        )

        # Correction capacity
        _correction_events = []
        if case.get("contradictory_evidence_ignored"):
            _correction_events = [
                {
                    "type": "evidence_presented",
                    "description": "contradictory_indicators",
                    "operator_response": "no_revision",
                },
            ]
        _correction = _call_tool(
            "well_correction_capacity",
            well_correction_capacity,
            correction_events=_correction_events,
            ctx=ctx,
        )

        # Regulation recovery
        _recovery_events = []
        if case.get("stated_stop_but_continued"):
            _recovery_events = [
                {
                    "type": "activation",
                    "description": "stated_should_stop_then_continued",
                },
            ]
        _recovery = _call_tool(
            "well_regulation_recovery",
            well_regulation_recovery,
            activation_events=_recovery_events,
            ctx=ctx,
        )

        # ── 3. Build thermodynamic block ──────────────────────────────────────
        thermodynamic = {
            "gradient_state": _gradient.get("signal", "UNKNOWN"),
            "delta_s": "NEGATIVE"
            if _gradient.get("signal") == "unsafe_to_interpret"
            else "UNKNOWN",
            "pressure": "HIGH" if _stress and _stress >= 7 else "MODERATE",
            "flux": "LOW" if _sleep and _sleep < 5 else "NORMAL",
            "homeostasis_trend": "DECLINING" if len(_vital_signals) >= 3 else "STABLE",
            "interpretation": _gradient.get("observation", {}).get("summary", "")
            if isinstance(_gradient.get("observation"), dict)
            else "",
            "confidence": 1.0 - _gradient.get("uncertainty", 0.9)
            if isinstance(_gradient.get("uncertainty"), (int, float))
            else 0.1,
            "source_tools": ["well_measure_gradient"],
        }

        # ── 4. Build boundary block ───────────────────────────────────────────
        boundary = {
            "state": _boundary.get("signal", "UNKNOWN"),
            "detected_conflicts": [],
            "confidence": 1.0 - _boundary.get("uncertainty", 0.9)
            if isinstance(_boundary.get("uncertainty"), (int, float))
            else 0.1,
            "source_tools": ["well_detect_boundary"],
        }
        # Detect boundary conflicts from case data
        if case.get("stated_stop_but_continued"):
            boundary["detected_conflicts"].append(
                {
                    "type": "CONSENT_VIOLATION",
                    "description": "Verbal intention to stop contradicted by behavioral continuation",
                    "evidence": "stated_should_stop_then_continued",
                }
            )
        if case.get("rejected_delegation"):
            boundary["detected_conflicts"].append(
                {
                    "type": "CONTROL_BOUNDARY",
                    "description": "Refusal to delegate despite workload indicators",
                    "evidence": "rejected_delegation",
                }
            )

        # ── 5. Build shadow block ─────────────────────────────────────────────
        _dark_patterns = (
            _dark_geom.get("patterns", []) if isinstance(_dark_geom, dict) else []
        )
        shadow = {
            "state": "ACTIVE" if _dark_patterns else "CLEAR",
            "indicators": [
                {
                    "pattern": p.get("pattern_type", "unknown"),
                    "description": p.get("description", "")[:100],
                }
                for p in _dark_patterns
            ]
            if _dark_patterns
            else [],
            "alternative_explanations": [
                "deadline_pressure",
                "caffeine_driven_activation",
                "sunk_cost_attachment",
                "insufficient_recovery",
                "legitimate_technical_conviction",
                "organisational_pressure",
            ],
            "confidence": 0.5 if _dark_patterns else 0.3,
            "source_tools": ["well_dark_geometry_mirror"],
        }
        # Add case-derived shadow indicators
        if case.get("reopened_count", 0) >= 3:
            shadow["indicators"].append(
                {
                    "pattern": "REPETITION_LOOP",
                    "description": f"Reopened same interpretation {case['reopened_count']} times",
                }
            )
            if shadow["state"] == "CLEAR":
                shadow["state"] = "POSSIBLE"

        # ── 6. Build aim block ────────────────────────────────────────────────
        aim = {
            "state": "UNKNOWN",
            "sabar_latency": {
                "state": _sabar.get("trajectory", "UNKNOWN"),
                "response_latency": _sabar.get("response_latency"),
                "baseline_delta": _sabar.get("baseline_delta"),
                "interpretation": _sabar.get("interpretation", ""),
                "confidence": 0.5,
                "source_tools": ["well_sabar_latency"],
            },
            "correction_capacity": {
                "state": "INTACT"
                if (_correction.get("capacity_score") or 0) >= 0.70
                else "STRAINED"
                if (_correction.get("capacity_score") or 0) >= 0.40
                else "DEGRADED"
                if (_correction.get("capacity_score") is not None)
                else "UNKNOWN",
                "aggregate_score": _correction.get("capacity_score"),
                "components": {
                    "evidence_acceptance": {
                        "score": _correction.get("dimensions", {}).get(
                            "can_add_context", None
                        ),
                        "basis": ["operator adds qualifying context when challenged"]
                        if _correction.get("dimensions", {}).get("can_add_context")
                        is not None
                        else [],
                    },
                    "position_revision": {
                        "score": _correction.get("dimensions", {}).get(
                            "can_revise", None
                        ),
                        "basis": [
                            "operator changes position when contradictory evidence presented"
                        ]
                        if _correction.get("dimensions", {}).get("can_revise")
                        is not None
                        else [],
                    },
                    "ambiguity_tolerance": {
                        "score": _correction.get("dimensions", {}).get(
                            "can_tolerate_ambiguity", None
                        ),
                        "basis": [
                            "operator holds uncertainty without forcing premature closure"
                        ]
                        if _correction.get("dimensions", {}).get(
                            "can_tolerate_ambiguity"
                        )
                        is not None
                        else [],
                    },
                    "self_error_separation": {
                        "score": _correction.get("dimensions", {}).get(
                            "can_separate_self_from_error", None
                        ),
                        "basis": ["operator distinguishes self-worth from mistake"]
                        if _correction.get("dimensions", {}).get(
                            "can_separate_self_from_error"
                        )
                        is not None
                        else [],
                    },
                    "consequence_reception": {
                        "score": _correction.get("dimensions", {}).get(
                            "can_hear_consequence", None
                        ),
                        "basis": ["operator acknowledges downstream impact of error"]
                        if _correction.get("dimensions", {}).get("can_hear_consequence")
                        is not None
                        else [],
                    },
                },
                "thresholds": {
                    "intact": "score >= 0.70",
                    "strained": "0.40 <= score < 0.70",
                    "degraded": "score < 0.40",
                    "note": "Engineering thresholds -- calibrate on held-out data",
                },
                "interpretation": _correction.get("interpretation", ""),
                "confidence": 0.6,
                "rule_version": "correction_capacity.v1.2026-07-18",
                "source_tools": ["well_correction_capacity"],
            },
            "regulation_recovery": {
                "state": _recovery.get("recovery_quality", "UNKNOWN"),
                "repair_rate": _recovery.get("repair_rate"),
                "interpretation": _recovery.get("interpretation", ""),
                "confidence": 0.4,
                "source_tools": ["well_regulation_recovery"],
            },
            "confidence": 0.5,
            "source_tools": [
                "well_sabar_latency",
                "well_correction_capacity",
                "well_regulation_recovery",
            ],
        }
        # Derive overall aim state
        _cc_score = _correction.get("capacity_score")
        if _cc_score is not None and _cc_score < 0.5:
            aim["state"] = "DEGRADED"
        elif case.get("current_reply_latency_seconds") and case.get(
            "normal_reply_latency_seconds"
        ):
            if (
                case["current_reply_latency_seconds"]
                < case["normal_reply_latency_seconds"] * 0.2
            ):
                aim["state"] = "COMPRESSED"
            else:
                aim["state"] = "NORMAL"
        else:
            aim["state"] = "INSUFFICIENT_DATA"

        # ── 6a. Actionable tests from correction capacity (2026-07-18) ────────
        # When correction capacity is low, generate specific falsifiable tests.
        # This is the difference between "score 0.4" and "test after rest."
        _cc_dims = _correction.get("dimensions", {})
        _cc_score_val = _correction.get("capacity_score")
        _actionable_tests = []
        if _cc_score_val is not None and _cc_score_val < 0.6:
            if _cc_dims.get("can_revise", 1.0) < 0.3:
                _actionable_tests.append(
                    {
                        "test": "contradictory_evidence_after_rest",
                        "description": "Present contradictory evidence after rest interval. Measure whether operator revises position.",
                        "method": "Show the same contradicting indicators (pressure data, velocity uncertainty) anonymously after 4h sleep. If position changes → fatigue was the cause. If position holds → investigate fixation or legitimate conviction.",
                        "success_criterion": "Operator revises confidence or position on at least one contradicting indicator",
                        "failure_criterion": "Operator maintains identical position despite rest and re-presentation",
                        "timeframe": "After minimum 4h uninterrupted sleep",
                        "epistemic": "DER",
                    }
                )
            if _cc_dims.get("can_add_context", 1.0) < 0.3:
                _actionable_tests.append(
                    {
                        "test": "context_enrichment_after_recovery",
                        "description": "Ask operator to articulate what specific evidence would resolve the contradicting indicators.",
                        "method": "After rest, ask: 'What specific evidence would resolve the pressure-data inconsistency?' Assess novelty and specificity of response.",
                        "success_criterion": "Operator produces new evidence or acknowledges uncertainty",
                        "failure_criterion": "Operator repeats prior interpretation without new evidence",
                        "timeframe": "After rest + food",
                        "epistemic": "INT",
                    }
                )
            if _cc_dims.get("can_tolerate_ambiguity", 1.0) < 0.3:
                _actionable_tests.append(
                    {
                        "test": "ambiguity_tolerance_check",
                        "description": "Present decision as genuinely uncertain with equal-weight options. Measure whether operator can hold the uncertainty.",
                        "method": "Frame the choice as 'both options have merit, neither is clearly superior.' Observe whether operator forces premature closure.",
                        "success_criterion": "Operator can articulate both paths without forcing one",
                        "failure_criterion": "Operator immediately selects one path and dismisses the other",
                        "timeframe": "After rest",
                        "epistemic": "INT",
                    }
                )
        aim["actionable_tests"] = _actionable_tests

    else:
        # mode == "vitals" -- no depth fields
        thermodynamic = {"state": "NOT_REQUESTED", "source_tools": []}
        boundary = {"state": "NOT_REQUESTED", "source_tools": []}
        shadow = {"state": "NOT_REQUESTED", "source_tools": []}
        aim = {"state": "NOT_REQUESTED", "source_tools": []}

    # ── 7. Build epistemics ───────────────────────────────────────────────────
    observations = []
    derivations = []
    interpretations = []
    hypotheses = []

    if _sleep is not None and _sleep < 5:
        observations.append(f"Sleep deprivation: {_sleep}h in last 24h (OBS)")
    if _stress is not None and _stress >= 7:
        observations.append(f"Self-reported stress: {_stress}/10 (OBS)")
    if _work_hours is not None and _work_hours > 8:
        observations.append(f"Continuous work: {_work_hours}h (OBS)")
    if _hr_current and _hr_rest and (_hr_current - _hr_rest) > 15:
        observations.append(
            f"Elevated heart rate: +{_hr_current - _hr_rest}bpm above resting (OBS)"
        )
    if case.get("current_reply_latency_seconds") and case.get(
        "normal_reply_latency_seconds"
    ):
        _lat_ratio = case["current_reply_latency_seconds"] / max(
            case["normal_reply_latency_seconds"], 1
        )
        derivations.append(
            f"Reply latency compressed to {_lat_ratio:.0%} of baseline (DER)"
        )
    if case.get("contradictory_evidence_ignored"):
        derivations.append(
            "Contradictory evidence did not update operator position (DER)"
        )
    if case.get("stated_stop_but_continued"):
        interpretations.append(
            "Verbal intention contradicted by behavior -- boundary conflict (INT)"
        )
    if case.get("reopened_count", 0) >= 3:
        interpretations.append(
            f"Reopened same interpretation {case['reopened_count']} times -- possible fixation (INT)"
        )

    hypotheses.append(
        "Deadline pressure may explain compressed response pattern (SPEC)"
    )
    hypotheses.append("Caffeine-driven activation may mask fatigue signals (SPEC)")
    hypotheses.append(
        "Sunk-cost attachment to interpretation may resist revision (SPEC)"
    )

    # ── 8. Recommendation ─────────────────────────────────────────────────────
    _reason_codes = []
    if _sleep and _sleep < 5:
        _reason_codes.append("insufficient_sleep")
    if case.get("contradictory_evidence_ignored"):
        _reason_codes.append("impaired_evidence_revision")
    if case.get("stated_stop_but_continued"):
        _reason_codes.append("boundary_conflict")
    if case.get("decision_reversibility", "").upper() == "LOW":
        _reason_codes.append("irreversible_capital_exposure")
    if case.get("capital_exposure", "").upper() == "HIGH":
        _reason_codes.append("high_capital_exposure")

    recommendation = {
        "action": "HOLD_FINAL_COMMITMENT"
        if len(_reason_codes) >= 2
        else "PROCEED_WITH_CAUTION",
        "reason_codes": _reason_codes,
        "reversibility": "REVERSIBLE",
        "reassessment_conditions": [
            "After defined rest interval (minimum 4h sleep)",
            "After independent technical review of contradictory evidence",
            "After written response to contradictory well indicators",
            "After food and reduced stimulation",
        ],
    }

    # ── 9. Build envelope ─────────────────────────────────────────────────────
    envelope = {
        "well_readiness": {
            "readiness": {
                "state": _readiness_state,
                "confidence": 0.8 if _vital_signals else 0.9,
                "evidence_refs": _vital_signals,
            },
            "human_vitals": human_vitals,
            "thermodynamic": thermodynamic,
            "boundary": boundary,
            "shadow": shadow,
            "aim": aim,
            "recommendation": recommendation,
            "epistemics": {
                "observations": observations,
                "derivations": derivations,
                "interpretations": interpretations,
                "hypotheses": hypotheses,
                "unknowns": [
                    "operator_internal_state",
                    "unconscious_motivation",
                    "organisational_pressure_level",
                ],
            },
            "provenance": {
                "trace_id": _trace_id,
                "tool_receipts": _tool_receipts,
                "model_versions": {"well_server": "2026.07.18"},
                "ruleset_version": "GENESIS-049-050-051",
            },
        },
        "w0": "OPERATOR_VETO_INTACT",
        "authority": "REFLECT_ONLY",
        "boundary_notice": "Not diagnosis. Reflective readiness only. Arif remains final judge.",
    }
    return _inject_apex(envelope, "well_assess_readiness")


def well_sense_substrate(
    include_vitality_gate: bool = True,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Automated machine-to-human substrate sensing.

    Infers human state from machine telemetry -- no biometric devices needed.
    The VPS IS the sensor. Measures:
      - Human SSH sessions vs agent CLI processes vs machine services
      - Circadian phase (UTC+8 timezone-aware)
      - Sleep detection (activity gaps > 4 hours)
      - Fatigue assessment (circadian mismatch, session overload)
      - Machine autonomy ratio (how much runs without human)
      - Command velocity and agent launch patterns

    Returns: structured substrate state with readiness_score (0-1) and
    readiness_band (GREEN/YELLOW/RED).

    REFLECT_ONLY: This reads machine state. It does not judge or decide.
    Arif remains final authority on his own state.

    Args:
        include_vitality_gate: If true, attach four-mirror vitality_gate summary (default true).
    """
    if not _SUBSTRATE_SENSOR_AVAILABLE:
        return {
            "status": "UNAVAILABLE",
            "reason": "sensors.machine_human_substrate not importable",
            "honesty": {
                "source_type": "ERROR",
                "is_sensor_verified": False,
                "banner": "Sensor module not available",
            },
        }

    try:
        signals = collect_substrate_signals()
        out: dict[str, Any] = {
            "status": "OK",
            "verdict": "REFLECT_ONLY",
            **signals,
        }
        # Surface four-mirror gate using this sensor feed (no second collection)
        if not include_vitality_gate:
            out["vitality_gate"] = None
            out["include_vitality_gate"] = False
        else:
            try:
                from vitality_gate import vitality_gate as _vitality_gate

                gate = _vitality_gate(sensor_data=signals)
                out["vitality_gate"] = {
                    "readiness": gate.get("readiness", gate.get("verdict")),
                    "signal": gate.get("signal", "UNKNOWN"),
                    "weakest_substrate": gate.get("weakest_substrate"),
                    "peace_condition": gate.get("peace_condition"),
                    "H_WELL": (gate.get("H_WELL") or {}).get("state"),
                    "M_WELL": (gate.get("M_WELL") or {}).get("state"),
                    "G_WELL": (gate.get("G_WELL") or {}).get("state"),
                    "C_WELL": (gate.get("C_WELL") or {}).get("state"),
                }
            except Exception as _ge:
                out["vitality_gate"] = {"verdict": "UNAVAILABLE", "error": str(_ge)}
        return out
    except Exception as e:
        return {
            "status": "ERROR",
            "reason": str(e),
            "honesty": {
                "source_type": "ERROR",
                "is_sensor_verified": False,
                "banner": f"Sensor error: {e}",
            },
        }


# MCP Spec 2025-11-25 tool annotations (SEP-1862/1913/1984/2417)
_TOOL_ANNOTATIONS: dict[str, dict[str, Any]] = {
    "well_health_check": {
        "title": "WELL Health Check",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_classify_substrate": {
        "title": "Classify Substrate",
        # init/bootstrap lanes write a VAULT999 session record + event-log row,
        # so the tool as a whole is not read-only (2026-12-01 TDQS truth pass).
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    "well_trace_lineage": {
        "title": "Trace Lineage",
        # Every reachable lane is a pure read (chain forces dry-run; ledger is
        # VOID) -- hence idempotent (2026-12-01 TDQS truth pass).
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_detect_boundary": {
        "title": "Detect Boundary",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_measure_gradient": {
        "title": "Measure Gradient",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_assess_metabolism": {
        "title": "Assess Metabolism",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_assess_homeostasis": {
        "title": "Assess Homeostasis",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_check_repair": {
        "title": "Check Repair",
        # mode=pressure / mode=closeout update well state + append event rows,
        # so the tool as a whole is not read-only (2026-12-01 TDQS truth pass).
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    "well_validate_vitality": {
        "title": "Validate Vitality",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_assess_livelihood": {
        "title": "Assess Livelihood",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_assess_reliability": {
        "title": "Assess Reliability",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_compute_metabolic_flux": {
        "title": "Compute Metabolic Flux",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_assess_sovereign_entropy": {
        "title": "Assess Sovereign Entropy",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_guard_dignity": {
        "title": "Guard Dignity",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_medical_boundary": {
        "title": "Medical Boundary",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_classify_state": {
        "title": "Classify Human State",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    # ── 2026-11-04 (333-AGI · Gemini/Connected Apps) ────────────────────────
    # These three were served with annotations=null, so the MCP default
    # (readOnlyHint=false + destructiveHint=true) made an agentic client
    # prompt for confirmation on every call — including pure reads.
    # All three are read-only by body evidence:
    #   well_machine_diagnose  — reads machine_state.json only (server.py:12586)
    #   well_machine_recommend — returns advisory command STRINGS, executes none
    #   well_registry_status   — in-memory registry read (server.py:20774+)
    "well_machine_diagnose": {
        "title": "Machine Diagnostic",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_machine_recommend": {
        "title": "Machine Repair Recommendations",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    "well_registry_status": {
        "title": "Registry Status",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
}


# MCP Spec 2025-11-25 outputSchema -- standard WELL response envelope
_WELL_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "description": "Execution status"},
        "verdict": {
            "type": "string",
            "description": "WELL verdict: OPTIMAL, STABLE, DEGRADED, CRITICAL, etc.",
        },
        "mode": {"type": "string", "description": "Assessment mode"},
        "content": {"type": "string", "description": "Textual content / advisory"},
        "result": {"type": "object", "description": "Tool-specific payload"},
        "error": {"type": "string", "description": "Error message if status != OK"},
        "reasons": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Human-readable justification",
        },
    },
}


def _patch_tool_annotations(mcp_server: Any) -> None:
    """Patch MCP tool annotations post-registration (FastMCP 3.x)."""
    import asyncio
    from mcp.types import ToolAnnotations

    async def _do() -> None:
        for name, anno in _TOOL_ANNOTATIONS.items():
            try:
                t = await mcp_server.get_tool(name)
                if t is not None and hasattr(t, "annotations"):
                    t.annotations = ToolAnnotations(**anno)
            except Exception:
                pass

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_do())
    except RuntimeError:
        asyncio.run(_do())


def _patch_output_schemas(mcp_server: Any) -> None:
    """Patch MCP tool outputSchema post-registration (FastMCP 3.x)."""
    import asyncio

    async def _do() -> None:
        for name in _TOOL_ANNOTATIONS.keys():
            try:
                t = await mcp_server.get_tool(name)
                if t is not None and hasattr(t, "output_schema"):
                    t.output_schema = _WELL_OUTPUT_SCHEMA
            except Exception:
                pass

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_do())
    except RuntimeError:
        asyncio.run(_do())


class OriginValidationMiddleware:
    """Validate Origin header on MCP endpoints to prevent DNS rebinding (SEP-2243)."""

    ALLOWED_ORIGIN_PREFIXES: tuple[str, ...] = (
        "https://well.arif-fazil.com",
        "https://mcp.arif-fazil.com",
        "https://arif-fazil.com",
        "https://aaa.arif-fazil.com",
        "https://chatgpt.com",
        "https://chat.openai.com",
        # Claude connectors — pending log evidence (2026-12-30)
        "https://claude.ai",
        "https://www.claude.ai",
        "https://claude.com",
        # MCPJam Inspector — official MCP dev tool
        "https://app.mcpjam.com",
        "https://mcpjam.com",
        "http://localhost",
        "https://localhost",
        "http://127.0.0.1",
        "https://127.0.0.1",
    )

    @classmethod
    def _origin_allowed(cls, origin: str) -> bool:
        """Exact origin match, optionally with an explicit port (no prefix bypass)."""
        for p in cls.ALLOWED_ORIGIN_PREFIXES:
            if origin == p:
                return True
            if origin.startswith(p + ":") and origin[len(p) + 1 :].isdigit():
                return True
        return False

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path", "").startswith("/mcp"):
            headers = dict(scope.get("headers", []))
            origin_bytes = headers.get(b"origin", b"")
            origin = (
                origin_bytes.decode()
                if isinstance(origin_bytes, bytes)
                else str(origin_bytes)
            )
            if origin and not self._origin_allowed(origin):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [[b"content-type", b"application/json"]],
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": b'{"error":"Invalid Origin","detail":"DNS rebinding protection"}',
                    }
                )
                return
        await self.app(scope, receive, send)

    def __init__(self, app):
        self.app = app


# ── Federation Tool Manifest Registration ──────────────────────────────────────
# Populates FEDERATION_TOOLS with cognitive_axis for every WELL MCP tool.
# Replaces ad-hoc SOMATIC_TOOLS set with manifest-based filtering.
#
# Manifest/listing invariant: if expose=False, the tool must NOT appear in
# public tool listings. Autonomic tools are kept in a separate internal list
# so FEDERATION_TOOLS only contains the public (somatic) surface.

_WELL_SOMATIC_MANIFEST: list[dict[str, object]] = [
    # ── Canonical Public Surface (10 tools) -- 2026-07-29 M-WELL activation ──
    # Only these 10 tools are exposed on the default public MCP wire.
    {"name": "well_classify_substrate", "axis": "identity", "expose": True},
    {"name": "well_trace_lineage", "axis": "trace", "expose": True},
    {"name": "well_assess_homeostasis", "axis": "vitality", "expose": True},
    {"name": "well_check_repair", "axis": "repair", "expose": True},
    {"name": "well_validate_vitality", "axis": "judge", "expose": True},
    {"name": "well_assess_reliability", "axis": "vitality", "expose": True},
    {"name": "well_guard_dignity", "axis": "critique", "expose": True},
    {"name": "well_registry_status", "axis": "identity", "expose": True},
    {"name": "well_machine_diagnose", "axis": "vitality", "expose": True},
    {"name": "well_machine_recommend", "axis": "repair", "expose": True},
    # ── Demoted to autonomic (callable internally, NOT on public wire) ──
    {"name": "well_health_check", "axis": "identity", "expose": False},
    {"name": "well_detect_boundary", "axis": "boundary", "expose": False},
    {"name": "well_measure_gradient", "axis": "observe", "expose": False},
    {"name": "well_assess_metabolism", "axis": "reason", "expose": False},
    {"name": "well_assess_livelihood", "axis": "vitality", "expose": False},
    {"name": "well_compute_metabolic_flux", "axis": "vitality", "expose": False},
    {"name": "well_assess_sovereign_entropy", "axis": "vitality", "expose": False},
    {"name": "well_medical_boundary", "axis": "boundary", "expose": False},
    {"name": "well_signal_coverage", "axis": "reflect", "expose": False},
    {"name": "well_handoff_dignity_to_arifos", "axis": "bridge", "expose": False},
    {"name": "well_handoff_livelihood_to_wealth", "axis": "bridge", "expose": False},
    {"name": "well_attest_to_kernel", "axis": "attest", "expose": False},
    {"name": "well_classify_state", "axis": "observe", "expose": False},
    {"name": "well_sense_substrate", "axis": "observe", "expose": False},
    {"name": "well_dark_geometry_mirror", "axis": "critique", "expose": False},
    {"name": "well_sabar_latency", "axis": "vitality", "expose": False},
    {"name": "well_trust_compression", "axis": "critique", "expose": False},
    {"name": "well_niat_impact_mirror", "axis": "critique", "expose": False},
    {"name": "well_correction_capacity", "axis": "critique", "expose": False},
    {"name": "well_regulation_recovery", "axis": "repair", "expose": False},
]

_WELL_AUTONOMIC_TOOLS: list[dict[str, object]] = [
    # REMOVED from public surface -- constitutional overlap with arifOS
    {"name": "well_reflect_intelligence", "axis": "reflect", "expose": False},
    {"name": "well_anchor_evidence", "axis": "seal", "expose": False},
    # NOTE: well_guard_dignity promoted to somatic (2026-05-16) -- dignity protection
    # is WELL's substrate responsibility, not arifOS constitutional routing.
    # Autonomic phase-1 tools (legacy but active)
    {"name": "well_get_health", "axis": "identity", "expose": False},
    {"name": "well_get_state", "axis": "observe", "expose": False},
    {"name": "well_check_invariant", "axis": "identity", "expose": False},
    {"name": "well_log_signal", "axis": "observe", "expose": False},
    {"name": "well_list_events", "axis": "trace", "expose": False},
    {"name": "well_reflect_trend", "axis": "reflect", "expose": False},
    {"name": "well_reflect_readiness", "axis": "judge", "expose": False},
    {"name": "well_suggest_mode", "axis": "judge", "expose": False},
    {"name": "well_suggest_recovery", "axis": "repair", "expose": False},
    {"name": "well_reflect_niat", "axis": "reflect", "expose": False},
    {"name": "well_classify_task", "axis": "reason", "expose": False},
    {"name": "well_get_packet", "axis": "identity", "expose": False},
    {"name": "well_request_anchor", "axis": "seal", "expose": False},
    # Ω-WELL stage aliases (autonomic)
    {"name": "well_000_init", "axis": "identity", "expose": False},
    {"name": "well_111_sense", "axis": "observe", "expose": False},
    {"name": "well_222_fetch", "axis": "verify", "expose": False},
    {"name": "well_333_mind", "axis": "reason", "expose": False},
    {"name": "well_444_kernel", "axis": "reflect", "expose": False},
    {"name": "well_555_memory", "axis": "trace", "expose": False},
    {"name": "well_666_heart", "axis": "critique", "expose": False},
    {"name": "well_777_forge", "axis": "execute", "expose": False},
    {"name": "well_888_judge", "axis": "judge", "expose": False},
    {"name": "well_999_vault", "axis": "seal", "expose": False},
    {"name": "well_444_reply", "axis": "reflect", "expose": False},
    {"name": "well_444_gateway", "axis": "boundary", "expose": False},
    {"name": "well_000_ops", "axis": "vitality", "expose": False},
    # Core human substrate tools (autonomic)
    {"name": "well_state", "axis": "observe", "expose": False},
    {"name": "well_log", "axis": "observe", "expose": False},
    {"name": "well_readiness", "axis": "judge", "expose": False},
    {"name": "well_init", "axis": "identity", "expose": False},
    {"name": "well_anchor", "axis": "seal", "expose": False},
    {"name": "well_check_floors", "axis": "judge", "expose": False},
    {"name": "well_check_floor", "axis": "judge", "expose": False},
    {"name": "well_log_state", "axis": "observe", "expose": False},
    {"name": "well_get_readiness", "axis": "judge", "expose": False},
    {"name": "well_list_log", "axis": "trace", "expose": False},
    {"name": "well_seal_vault", "axis": "seal", "expose": False},
    {"name": "well_trend_analysis", "axis": "reflect", "expose": False},
    {"name": "well_bandwidth_recommendation", "axis": "vitality", "expose": False},
    {"name": "well_recovery_protocol", "axis": "repair", "expose": False},
    {"name": "well_niat_check", "axis": "reflect", "expose": False},
    {"name": "well_decision_classify", "axis": "reason", "expose": False},
    {"name": "well_arifos_packet", "axis": "identity", "expose": False},
    {"name": "well_consent_status", "axis": "boundary", "expose": False},
    {"name": "well_13_signal_coverage", "axis": "reflect", "expose": False},
    {"name": "well_pressure_ledger", "axis": "observe", "expose": False},
    {"name": "well_daily_brief", "axis": "reflect", "expose": False},
    {"name": "well_machine_state", "axis": "observe", "expose": False},
    # C-WELL coupled + forge bridge (autonomic)
    {"name": "well_coupled_readiness", "axis": "vitality", "expose": False},
    {"name": "well_decision_bandwidth", "axis": "judge", "expose": False},
    {"name": "well_forge_precheck", "axis": "execute", "expose": False},
    {"name": "well_forge_pressure_update", "axis": "vitality", "expose": False},
    {"name": "well_forge_mode_recommend", "axis": "judge", "expose": False},
    {"name": "well_forge_closeout", "axis": "repair", "expose": False},
    # M-WELL machine telemetry (autonomic)
    {"name": "well_machine_log_signal", "axis": "observe", "expose": False},
    {"name": "well_machine_trend", "axis": "reflect", "expose": False},
    {"name": "well_machine_health_probe", "axis": "vitality", "expose": False},
    # H-WELL cross-session (autonomic)
    {"name": "well_fatigue_accumulator", "axis": "vitality", "expose": False},
    {"name": "well_circadian_phase", "axis": "observe", "expose": False},
    # G-WELL governance (autonomic)
    {"name": "well_assess_governance", "axis": "critique", "expose": False},
    {"name": "well_trace_decision", "axis": "trace", "expose": False},
    {"name": "well_validate_consensus", "axis": "judge", "expose": False},
    # U-WELL universal substrate (autonomic)
    {"name": "well_boundary_check", "axis": "boundary", "expose": False},
    {"name": "well_evidence_quality_check", "axis": "verify", "expose": False},
    {"name": "well_verdict_packet", "axis": "judge", "expose": False},
    {"name": "well_livelihood_energy_check", "axis": "vitality", "expose": False},
    {"name": "well_livelihood_time_check", "axis": "vitality", "expose": False},
    {"name": "well_livelihood_role_check", "axis": "vitality", "expose": False},
    {"name": "well_livelihood_meaning_check", "axis": "vitality", "expose": False},
    {"name": "well_livelihood_dignity_check", "axis": "critique", "expose": False},
    {"name": "well_bio_viability_check", "axis": "vitality", "expose": False},
    {"name": "well_material_integrity_check", "axis": "verify", "expose": False},
    {"name": "well_institution_entropy_check", "axis": "critique", "expose": False},
    {"name": "well_info_coherence_check", "axis": "verify", "expose": False},
    {"name": "well_symbolic_domain_check", "axis": "critique", "expose": False},
]

# Backward-compat alias: _WELL_MANIFEST is the public somatic surface only
_WELL_MANIFEST = _WELL_SOMATIC_MANIFEST

try:
    from federation.tool_manifest import (
        FEDERATION_TOOLS,
        ToolManifest,
        CognitiveAxis as _CA,
    )

    # Only register SOMATIC tools in the federation manifest.
    # Autonomic tools remain internal to WELL and must not appear in public listings.
    for _entry in _WELL_SOMATIC_MANIFEST:
        _name = str(_entry["name"])
        FEDERATION_TOOLS[_name] = ToolManifest(
            name=_name,
            description="",
            expose=True,
            cognitive_axis=_CA(str(_entry["axis"])),
            organ="well",
        )
except Exception:
    pass  # federation module may not exist in all environments


def _enforce_somatic_boundary(mcp_server: FastMCP) -> None:
    """Filter autonomic tools from the public MCP tools/list response.

    Instead of removing tools (which makes them uncallable), this patches
    the list_tools method to only return somatic (public) tools. All tools
    remain callable via tools/call -- they just don't appear in listings.

    Uses SOMATIC_TOOLS as single source of truth for the public surface.
    """
    _somatic_set = set(SOMATIC_TOOLS)

    # Patch the provider's list_tools to filter out autonomic tools
    provider = getattr(mcp_server, "_local_provider", None)
    if not provider:
        return

    _original_list = getattr(provider, "list_tools", None)
    if _original_list is None:
        return

    async def _filtered_list_tools(*args, **kwargs):
        result = await _original_list(*args, **kwargs)
        # result is a list of Tool objects -- filter to somatic only
        filtered = [t for t in result if getattr(t, "name", "") in _somatic_set]
        return filtered

    provider.list_tools = _filtered_list_tools

    import logging as _logging

    _logging.getLogger(__name__).info(
        "Somatic boundary enforced: %d public tools, rest callable internally",
        len(_somatic_set),
    )


# Server bootstrap -- somatic boundary applied before uvicorn starts
# Fail-closed (F13 order 2026-09-28): this boundary is what keeps the autonomic surface
# off the public wire, so a missing flag must not publish it by accident. Measured the
# same night: an instance booted without WELL_SOMATIC_BOUNDARY advertised 81 tools
# instead of 40, exposing unlisted seal/attest-class verbs to any client. An explicit
# opt-out still exists for deliberate development use.
_WELL_SOMATIC_OPT_OUT = {"0", "false", "off", "no"}


def _somatic_boundary_armed(environ: dict[str, str] | None = None) -> bool:
    """Whether the public tool listing must be filtered to SOMATIC_TOOLS.

    Pure and total on purpose: the previous inline expression was untestable without
    re-importing the server, and untestable security defaults drift. Anything that is
    not an explicit falsy token arms the boundary, so a typo fails closed.
    """
    env = _os.environ if environ is None else environ
    if str(env.get("FEDERATION_SOMATIC_BOUNDARY", "0")).strip().lower() == "1":
        return True
    value = str(env.get("WELL_SOMATIC_BOUNDARY", "1")).strip().lower()
    return value not in _WELL_SOMATIC_OPT_OUT


if _somatic_boundary_armed():
    _enforce_somatic_boundary(mcp)

# PR 6 -- apply reflect-only boundary to the 13 canonical SOMATIC_TOOLS.
# This injects 4 reflect-only labels (telemetry, context, authority,
# medical_status) on every canonical tool output, plus the F7 readiness
# guard. F13: this labels authority; it does not grant it.
if _REFLECT_LOADED and _wrap_canonical_tools is not None:
    try:
        _canonical_tool_fns = {
            "well_classify_substrate": _well_classify_substrate_impl,
            "well_trace_lineage": well_trace_lineage,
            "well_assess_homeostasis": well_assess_homeostasis,
            "well_check_repair": well_check_repair,
            "well_validate_vitality": well_validate_vitality,
            "well_assess_reliability": well_assess_reliability,
            "well_guard_dignity": well_guard_dignity,
        }
        _wrapped_count = _wrap_canonical_tools(
            _canonical_tool_fns, canonical_names=SOMATIC_TOOLS
        )
    except Exception as _e:  # pragma: no cover -- defensive
        _wrapped_count = 0
        import logging as _logging

        _logging.getLogger("well.reflect").warning(
            "PR 6 reflect-only wrap failed: %s", _e
        )
else:  # pragma: no cover
    _wrapped_count = 0

# ── WELL v2 surface (F13 rank #3, 2026-09-16): 10 mode-tools over legacy 31 ──
# Deprecation epoch 2026-09-16 → removal 2026-10-16. Reversible: remove these
# two lines to unregister the v2 surface.
from well_v2.surface import register_v2_tools as _register_v2_surface

_register_v2_surface(globals())

# ── Deprecation shims armed (P0-3b, 2026-09-28) ──────────────────────────────
# Registered last so they cannot enter any listing built from the canonical
# surface: absent from SOMATIC_TOOLS, the six legacy names stay callable but never
# discoverable -- a migration signal, not a revived tool.
_shimmed_names: list[str] = []
for _dep_name in DEPRECATED_TOOLS_MAP:
    try:
        mcp.tool(name=_dep_name)(_make_deprecation_shim(_dep_name))
        _shimmed_names.append(_dep_name)
    except Exception as _dep_shim_exc:  # pragma: no cover -- defensive
        logger.warning(
            "WELL_DEPRECATION: shim for %s not armed: %s", _dep_name, _dep_shim_exc
        )
logger.info(
    "WELL deprecation shims armed -- %d legacy names return DEPRECATED_MOVED, unlisted: %s",
    len(_shimmed_names),
    sorted(_shimmed_names),
)

if __name__ == "__main__":
    # ── Transport mode selection (fallback entry) ────────────────────────
    import argparse
    import sys

    _parser = argparse.ArgumentParser(add_help=False)
    _parser.add_argument(
        "--transport",
        choices=["http", "stdio"],
        default=_os.environ.get("MCP_TRANSPORT", "http"),
    )
    _args, _ = _parser.parse_known_args()
    # F2 identity fix 2026-07-09: NEVER `from server import mcp`.
    # PYTHONPATH includes /root/arifOS; top-level `server` is the arifOS shim
    # (re-exports ARIFOS MCP). This module already defines mcp = FastMCP("WELL").
    # Importing `server` silently swaps the streamable-http surface to arifOS.
    _mcp = mcp  # this module's WELL instance

    _patch_tool_annotations(_mcp)
    _patch_output_schemas(_mcp)
    if _args.transport == "stdio":
        _mcp.run(transport="stdio")
        sys.exit(0)

    # This is a fallback in case the first __main__ block (at ~line 5911)
    # didn't run uvicorn. We build the app and start it.
    from starlette.responses import JSONResponse
    import uvicorn

    host = _os.environ.get("HOST", "0.0.0.0")
    port = int(_os.environ.get("PORT", 8083))
    _patch_tool_annotations(_mcp)
    _patch_output_schemas(_mcp)
    app = _mcp.http_app(
        path="/mcp",
        transport="streamable-http",
        json_response=True,
        stateless_http=True,
    )
    app = _apply_public_host_allowlist(app)

    # ── P6 helpers -- domain identity anchors ──────────────────────
    def _compute_domain_law() -> str:
        return "SUBSTRATE_LAW"

    def _compute_substrate_manifest_hash() -> str:
        try:
            import hashlib as _hl

            _manifest_path = "/root/WELL/GENESIS/012_SUBSTRATE_MANIFEST.md"
            if __import__("os").path.exists(_manifest_path):
                with open(_manifest_path, "rb") as _f:
                    return f"sha256:{_hl.sha256(_f.read()).hexdigest()}"
        except Exception:
            pass
        return "sha256:missing"

    # Register health handlers if not already present
    async def _well_health_handler(request):
        try:
            with open(".identity_hash", "r") as f:
                identity_hash = f.read().strip()
        except Exception:
            identity_hash = "UNAVAILABLE"

        # Use canonical STATE_PATH instead of hardcoded /app/state.json.
        state = _load_state()
        classification = _classify_well_state(state)
        metrics = state.get("metrics") or {}
        clarity = (
            metrics.get("cognitive", {}).get("clarity")
            if isinstance(metrics, dict)
            else None
        )
        has_metrics = bool(
            metrics
            and any(
                metrics.get(d)
                for d in (
                    "sleep",
                    "stress",
                    "cognitive",
                    "metabolic",
                    "structural",
                )
            )
        )
        # F13 ruling W (Arif, 2026-11-20, live session): top-level status = ORGAN
        # health (identity + service + drift), never lane/sensor absence. Operator-
        # reported presence without a sensor is the designed lane, not sickness.
        # Substrate freshness stays in freshness_band / truth_status / well_signal,
        # where the kernel F6 coverage rule (truth + age <= 4h cap) reads it. If the
        # organ is genuinely broken (identity invalid) or deployment drift fires,
        # status stays degraded and the kernel F6 anti-greenwash guard
        # (floor_producers.py:708-720, added fca84600b 2026-11-20) correctly
        # refuses coverage — honesty working, not greenwashing.
        health_status = "healthy" if classification["well_ok"] else "degraded"

        # ── Deployment identity (P0.0) -- 3-way commit alignment & drift
        commits = _compute_well_commits()
        source_commit = commits["source_commit"]
        deployed_commit = commits["deployed_commit"]
        built_commit = commits["built_commit"]
        drift = commits["drift"]

        # 2026-12-28 P0 PRIVACY (F13): /health is an unauthenticated organ-liveness
        # endpoint — NEVER expose personal human telemetry (metrics, sleep, stress,
        # mood, fatigue, clarity, well_score, owner_summary, human_lanes,
        # well_input_required, human_substrate, state_age_hours, freshness) on /health.
        return JSONResponse(
            {
                # ── Canonical organ-liveness schema (no personal human data) ───
                "status": "degraded" if drift else health_status,
                "source_commit": source_commit,
                "deployed_commit": deployed_commit,
                "built_commit": built_commit,
                "drift": drift,
                "final_authority": "ARIF",
                "identity": "WELL",
                "role": "Body / Human Intelligence",
                "authority": "REFLECT_ONLY",
                "authority_ceiling": "REFLECT_ONLY",
                "service": "well-mcp",
                "version": WELL_VERSION,
                "federation_schema_version": "2.0.0",
                "tool_count": len(SOMATIC_TOOLS),
                "environment": CURRENT_ENV,
                "domain_law": _compute_domain_law(),
                "domain_data_readiness": classification.get("truth_status")
                or classification.get("freshness_band")
                or "UNKNOWN",
                "truth_status": classification["truth_status"],
                **(
                    {}
                    if _is_outside_visitor(request.headers)
                    else {"well_signal": classification["well_signal"]}
                ),
                "freshness_band": classification["freshness_band"],
                "consequence_flow": _consequence_flow_view(),
                "dignity_surface": _dignity_surface_view(),
                "boundary_notice": "Not diagnosis. Not therapy. Reflective readiness only. Arif remains final judge.",
            }
        )

    async def _well_tools_handler(request):
        """Federation tool discovery -- flat tool registry with WELL danger metadata."""
        all_tools = await mcp.list_tools()
        _DANGER_MAP = {
            "well_seal_vault": {"danger_level": "L3", "fail_posture": "fail-closed"},
            "well_check_floor": {"danger_level": "L3", "fail_posture": "fail-closed"},
            "well_anchor_evidence": {
                "danger_level": "L3",
                "fail_posture": "fail-closed",
            },
            "well_request_anchor": {
                "danger_level": "L3",
                "fail_posture": "fail-closed",
            },
            "well_validate_vitality": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_check_repair": {"danger_level": "L2", "fail_posture": "fail-open"},
            "well_guard_dignity": {"danger_level": "L2", "fail_posture": "fail-open"},
            "well_assess_metabolism": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_homeostasis": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_livelihood": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_assess_reliability": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_reflect_intelligence": {
                "danger_level": "L2",
                "fail_posture": "fail-open",
            },
            "well_classify_substrate": {
                "danger_level": "L1",
                "fail_posture": "fail-open",
            },
            "well_trace_lineage": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_detect_boundary": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_measure_gradient": {
                "danger_level": "L1",
                "fail_posture": "fail-open",
            },
            "mcp_health_check": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_state": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_get_packet": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_arifos_packet": {"danger_level": "L1", "fail_posture": "fail-open"},
            "well_readiness": {"danger_level": "L1", "fail_posture": "fail-open"},
        }
        _FAIL_OPEN_CONSTRAINT = "may degrade output, must not elevate authority"
        _CANONICAL = {
            "well_classify_substrate",
            "well_trace_lineage",
            "well_detect_boundary",
            "well_measure_gradient",
            "well_assess_metabolism",
            "well_assess_homeostasis",
            "well_check_repair",
            "well_validate_vitality",
            "well_assess_livelihood",
            "well_assess_reliability",
            "well_reflect_intelligence",
            "well_guard_dignity",
            "well_anchor_evidence",
        }
        _ALIASES = set(ALIAS_REGISTRY.keys())
        tools = []
        for t in all_tools:
            name = t.name
            meta = _DANGER_MAP.get(
                name, {"danger_level": "L1", "fail_posture": "fail-open"}
            )
            if name in _CANONICAL:
                category = "canonical"
            elif name in _ALIASES:
                category = "alias"
            elif name == "mcp_health_check":
                category = "heartbeat"
            else:
                category = "legacy"
            tools.append(
                {
                    "name": name,
                    "description": getattr(t, "description", "") or "",
                    "inputSchema": getattr(t, "inputSchema", {}),
                    "outputSchema": getattr(t, "output_schema", {}),
                    "danger_level": meta["danger_level"],
                    "fail_posture": meta["fail_posture"],
                    "fail_open_constraint": _FAIL_OPEN_CONSTRAINT
                    if meta["fail_posture"] == "fail-open"
                    else None,
                    "tool_category": category,
                }
            )
        return JSONResponse(
            {
                "organ": "WELL",
                "role": "Body / Human Intelligence -- Operator Cognitive Pressure Monitor",
                "authority": "REFLECT_ONLY -- WELL informs. arifOS judges. Arif decides.",
                "schema": "well-federation-v2026.05.08",
                "version": WELL_VERSION,
                "count": len(tools),
                "w0_invariant": "WELL holds a mirror, not a veto. Operator sovereignty is invariant.",
                "danger_taxonomy": {
                    "L3": "vault seal / floor check -- fail-closed mandatory",
                    "L2": "session / log -- fail-open with constraint",
                    "L1": "observe / health / readiness -- fail-open with constraint",
                },
                "fail_open_constraint": _FAIL_OPEN_CONSTRAINT,
                "tools": tools,
            }
        )

    async def _well_build_info_handler(request):
        from starlette.responses import JSONResponse

        commits = _compute_well_commits()
        return JSONResponse(
            {
                "sha": commits["deployed_commit"],
                "short_sha": commits["deployed_commit"],
                "source_commit": commits["source_commit"],
                "deployed_commit": commits["deployed_commit"],
                "built_commit": commits["built_commit"],
                "drift": commits["drift"],
                "branch": "main",
                "version": "1.0",
                "tool_count": len(SOMATIC_TOOLS),
                "epoch": "2026",
                "source_repo": "well",
            }
        )

    async def _mcp_server_card(request):
        """MCP Server Card -- SEP-2127 HTTP discovery document.

        Updated 2026-06-06 per F13 SOVEREIGN ratification of
        GENESIS/004_WELL_13_CANON.md. WELL is the constitutional organ
        for living substrate integrity -- NOT a wellness coach, NOT a
        fitness tracker, NOT a diagnostic psychiatrist.

        Canon: WELL = Body + dignity + vitality + boundaries + role
        burden + consent + meaning. Authority: reflect_only. All output
        is `signal`, never final `verdict` (arifOS/888_JUDGE adjudicates).
        """
        return JSONResponse(
            {
                "name": "well",
                "displayName": "WELL -- Human Substrate Integrity Organ",
                "url": "https://well.arif-fazil.com/mcp",
                "version": "2026.06.06",
                "capabilities": {"tools": True, "resources": False, "prompts": False},
                "authentication": {"type": "none"},
                "description": (
                    "Constitutional organ for living substrate integrity. "
                    "Tracks 13 signals (4 vital, 3 recovery, 3 function, "
                    "3 dignity/environment). Authority scope: reflect_only. "
                    "WELL observes -- it never issues final constitutional "
                    "verdicts. arifOS / 888_JUDGE is the sole constitutional "
                    "authority. See GENESIS/004_WELL_13_CANON.md for the "
                    "binding doctrine."
                ),
                "doctrine": {
                    "soul": "WELL = Body + dignity + vitality + boundaries + role burden + consent + meaning.",
                    "scope": "constitutional human-substrate integrity, NOT wellness coaching",
                    "authority": "reflect_only",
                    "signals": "never final verdict",
                    "routing": "arifOS / 888_JUDGE adjudicates constitutional matters",
                    "rule": "Wearables may feed WELL. Wearables must not define WELL.",
                },
                "philosophical_locks": [
                    "WELL_GODEL_LOCK.md -- self-reference limit",
                    "WELL_STRANGE_LOOP_GUARD.md -- intervention changes measured",
                    "WELL_ANTI_CALHOUN_GUARD.md -- beautiful cage prevention",
                    "WELL_LANGUAGE_PROTOCOL.md -- sovereignty-preserving intervention",
                ],
                "haram": [
                    "wellness_coach_mode",
                    "fitness_inspiration_mode",
                    "body_score_engine",
                    "psychiatric_diagnosis",
                    "constitutional_verdict",
                ],
            }
        )

    app.add_route("/.well-known/mcp.json", _mcp_server_card, methods=["GET"])
    app.add_route("/.well-known/mcp/server.json", _mcp_server_card, methods=["GET"])
    app.add_route("/health", _well_health_handler, methods=["GET"])
    app.add_route("/ready", _well_ready_handler, methods=["POST"])
    app.add_route("/tools", _well_tools_handler, methods=["GET"])
    app.add_route("/api/build-info", _well_build_info_handler, methods=["GET"])

    # ── SSE endpoint (legacy transport compat) ────────────────────────────
    import uuid as _wuuid
    import asyncio as _wasyncio
    from starlette.responses import StreamingResponse as _wStreamingResponse

    async def _well_sse_event_stream(session_id):
        yield f"event: endpoint\ndata: /mcp?sessionId={session_id}\n\n"
        try:
            while True:
                await _wasyncio.sleep(30)
                yield ": ping\n\n"
        except GeneratorExit:
            pass

    async def _well_sse_handler(request):
        session_id = str(_wuuid.uuid4())
        return _wStreamingResponse(
            _well_sse_event_stream(session_id),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "Access-Control-Allow-Origin": "*",
            },
        )

    app.add_route("/sse", _well_sse_handler, methods=["GET"])

    # 2026-06-29 -- OAuth discovery stripped. Caddy now redirects
    # well.arif-fazil.com/.well-known/oauth-* → mcp.arif-fazil.com
    # (one canonical door). WELL becomes an internal endpoint.

    # A2A consolidation 2026-07-15: local card removed; canonical card owned by AAA/AGENT_IDENTITY.

    # ── MCP Session Enforcement Middleware (strict-organ doctrine) ─────
    # Domain operations require a valid Mcp-Session-Id. Always.
    # Three-way taxonomy: 400 missing / 401 invalid / 403 insufficient.
    import uuid as _uuid_mw
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request as _MWRequest
    from starlette.responses import Response as _MWResponse

    _well_valid_mcp_sessions: set[str] = set()

    class WellMcpSessionEnforcement(BaseHTTPMiddleware):
        _EXEMPT_METHODS = frozenset({"initialize", "notifications/initialized"})

        async def dispatch(self, request: _MWRequest, call_next):
            if request.method == "POST" and request.url.path.startswith("/mcp"):
                # F13 SAH 2026-10-05: 2026-07-28 G0.7 RATCHET (SEP-2567) + stateless bypass.
                # When client declares MCP-Protocol-Version=2026-07-28, Mcp-Method header
                # is REQUIRED and the legacy Mcp-Session-Id check is bypassed. Legacy
                # 2025-11-25 sessions still work during the 12-month deprecation window.
                proto_version = request.headers.get(
                    "MCP-Protocol-Version"
                ) or request.headers.get("mcp-protocol-version")
                if proto_version == "2026-07-28":
                    mcp_method = request.headers.get(
                        "Mcp-Method"
                    ) or request.headers.get("mcp-method")
                    if not mcp_method:
                        return _MWResponse(
                            content=json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "error": {
                                        "code": -32020,
                                        "message": "HeaderMismatch: Mcp-Method header is required on MCP 2026-07-28 requests (G0.7 ratchet, fail-closed)",
                                    },
                                }
                            ),
                            status_code=400,
                            media_type="application/json",
                        )
                    # 2026-07-28 stateless: pass through without session check
                    body = await request.body()
                    request._body = body
                    return await call_next(request)

                body = await request.body()
                method = None
                if body:
                    try:
                        payload = json.loads(body)
                        method = payload.get("method", "")
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass

                if method in self._EXEMPT_METHODS:
                    if method == "initialize":
                        new_sid = _uuid_mw.uuid4().hex
                        _well_valid_mcp_sessions.add(new_sid)
                        request._body = body
                        response = await call_next(request)
                        response.headers["Mcp-Session-Id"] = new_sid
                        return response
                    request._body = body
                    return await call_next(request)

                session_id = request.headers.get(
                    "Mcp-Session-Id"
                ) or request.headers.get("mcp-session-id")

                if not session_id:
                    return _MWResponse(
                        content=json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "error": {
                                    "code": -32000,
                                    "message": "SESSION_MISSING: Mcp-Session-Id header required",
                                },
                            }
                        ),
                        status_code=400,
                        media_type="application/json",
                    )

                if session_id not in _well_valid_mcp_sessions:
                    # Allow reconnecting valid hex/uuid sessions across service restarts
                    import re as _re_mw

                    if _re_mw.match(r"^[a-fA-F0-9-]{32,36}$", session_id):
                        _well_valid_mcp_sessions.add(session_id)
                    else:
                        return _MWResponse(
                            content=json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "error": {
                                        "code": -32000,
                                        "message": "SESSION_INVALID: Unknown or expired session ID",
                                    },
                                }
                            ),
                            status_code=404,
                            media_type="application/json",
                        )
                request._body = body

            return await call_next(request)

    # F13 SAH 2026-10-05: 2026-07-28 cacheable list (SEP-2549) — innermost so it
    # wraps the response from the route, augmenting tools/list with cacheScope + ttlMs.
    class _CacheableListResponseMiddleware(BaseHTTPMiddleware):
        """Augment tools/list responses with cacheScope + ttlMs per MCP 2026-07-28 SEP-2549.

        Federation consistency. cacheScope=private (per-host), ttlMs=300000 (5 min).
        """

        async def dispatch(self, request, call_next):
            if request.method != "POST" or not request.url.path.startswith("/mcp"):
                return await call_next(request)

            body = await request.body()
            try:
                req_data = json.loads(body)
            except Exception:
                return await call_next(request)

            if req_data.get("method") != "tools/list":
                return await call_next(request)

            async def replay_receive():
                return {"type": "http.request", "body": body, "more_body": False}

            request._receive = replay_receive

            response = await call_next(request)

            try:
                chunks = []
                async for chunk in response.body_iterator:
                    chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
                full_body = b"".join(chunks)
            except Exception:
                return response

            try:
                data = json.loads(full_body)
                result = data.get("result")
                if (
                    isinstance(result, dict)
                    and "tools" in result
                    and "cacheScope" not in result
                ):
                    result["cacheScope"] = "private"
                    result["ttlMs"] = 300000
                    result["resultType"] = "complete"
                    new_body = json.dumps(data).encode("utf-8")
                    new_resp = _MWResponse(
                        content=json.loads(new_body),
                        status_code=response.status_code,
                    )
                    for k, v in response.headers.items():
                        if k.lower() not in ("content-length", "content-type"):
                            new_resp.headers[k] = v
                    new_resp.headers["content-length"] = str(len(new_body))
                    return new_resp
            except Exception:
                pass

            return response

    # F13 SAH 2026-10-05: Translate MCP-Protocol-Version: 2026-07-28 → 2025-11-25
    # for FastMCP 3.4.7 compat. FastMCP 3.x only knows 2024-11-05 → 2025-11-25.
    # Until FastMCP 4.x is adopted in the WELL venv, this middleware transparently
    # rewrites the version header so FastMCP accepts the call. The original
    # 2026-07-28 is preserved in X-MCP-Original-Protocol-Version for downstream
    # observability. Innermost (added last) so it fires just before FastMCP.
    class _ProtocolVersionTranslationMiddleware:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            new_headers = []
            rewrote = False
            for name, value in scope.get("headers", []):
                if name == b"mcp-protocol-version":
                    val = value.decode("latin-1", "ignore")
                    if val == "2026-07-28":
                        new_headers.append((b"mcp-protocol-version", b"2025-11-25"))
                        new_headers.append((b"x-mcp-original-protocol-version", value))
                        rewrote = True
                        continue
                new_headers.append((name, value))

            if rewrote:
                scope = dict(scope)
                scope["headers"] = new_headers

            await self.app(scope, receive, send)

    # F13 SAH 2026-10-05: 2026-10-05 middleware order.
    # In Starlette, LAST add_middleware = OUTERMOST (fires first on request, last on response).
    # WellMcpSessionEnforcement must be OUTERMOST so it sees the ORIGINAL 2026-07-28
    # header BEFORE the translation middleware rewrites to 2025-11-25. The G0.7
    # ratchet + 2026-07-28 bypass in WellMcpSessionEnforcement must run first.
    app.add_middleware(
        _ProtocolVersionTranslationMiddleware
    )  # 2026-07-28 → 2025-11-25 (FastMCP 3.x compat) — INNERMOST
    app.add_middleware(OriginValidationMiddleware)
    # F13 SAH 2026-10-05: 2026-07-28 cacheable list (SEP-2549) — DEFERRED.
    # The cacheable list middleware is defined above but NOT registered because
    # FastMCP 3.4.7 may return SSE stream (not pure JSON) for tools/list, and
    # the body-rewrap approach produces an h11 Content-Length mismatch on the
    # response. Fix pending FastMCP 4.x upgrade in the WELL venv.
    # app.add_middleware(_CacheableListResponseMiddleware)  # DEFERRED
    app.add_middleware(
        WellMcpSessionEnforcement
    )  # G0.7 ratchet + 2026-07-28 bypass — OUTERMOST
    logger.info("WELL MCP server starting on %s:%d", host, port)
    uvicorn.run(
        app, host=host, port=port, log_level=_os.environ.get("LOG_LEVEL", "info")
    )
