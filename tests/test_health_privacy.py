"""Failing-first privacy test for WELL /health (Defect #1)."""
from __future__ import annotations

import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

FORBIDDEN_HUMAN_KEYS = {
    "metrics",
    "sleep",
    "stress",
    "mood",
    "energy",
    "fatigue",
    "pain_level",
    "clarity",
    "well_score",
    "owner_summary",
    "human_lanes",
    "well_input_required",
    "human_substrate",
    "honesty",
    "honesty_banner",
    "state_age_hours",
    "freshness",
    "floors_violated",
}


def _collect_keys(obj, found=None):
    if found is None:
        found = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(k)
            _collect_keys(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _collect_keys(item, found)
    return found


def _fetch_live_health(headers: dict[str, str] | None = None) -> dict:
    req = urllib.request.Request("http://127.0.0.1:18083/health", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, ConnectionRefusedError, OSError) as exc:
        pytest.skip(f"Live WELL daemon not listening on :18083 in this environment ({exc})")


def test_well_health_handler_source_strips_human_fields():
    src = (REPO / "server.py").read_text(encoding="utf-8")
    handler_start = src.index("def _well_health_handler")
    handler_block = src[handler_start : handler_start + 3500]
    for forbidden in ("\"well_score\":", "\"owner_summary\":", "\"human_lanes\":", "\"metrics\":"):
        assert forbidden not in handler_block, f"Forbidden key still returned by _well_health_handler: {forbidden}"


def test_well_health_strips_personal_human_data():
    data = _fetch_live_health()
    leaked = sorted(FORBIDDEN_HUMAN_KEYS & _collect_keys(data))
    assert not leaked, f"Personal human fields leaked on /health: {leaked}"
    for required in ("status", "identity", "service", "version", "tool_count"):
        assert required in data, f"Missing required liveness field: {required}"


def test_well_health_public_proxied_strips_personal_human_data():
    data = _fetch_live_health({"X-Forwarded-For": "203.0.113.10"})
    leaked = sorted(FORBIDDEN_HUMAN_KEYS & _collect_keys(data))
    assert not leaked, f"Personal human fields leaked on proxied /health: {leaked}"
