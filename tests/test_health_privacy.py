"""Failing-first privacy test for WELL /health (Defect #1)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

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


def test_well_health_strips_personal_human_data():
    import urllib.request

    with urllib.request.urlopen("http://127.0.0.1:18083/health", timeout=5) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    leaked = sorted(FORBIDDEN_HUMAN_KEYS & _collect_keys(data))
    assert not leaked, f"Personal human fields leaked on /health: {leaked}"
    # Essential organ liveness fields must remain
    for required in ("status", "identity", "service", "version", "tool_count"):
        assert required in data, f"Missing required liveness field: {required}"


def test_well_health_public_proxied_strips_personal_human_data():
    import urllib.request

    req = urllib.request.Request(
        "http://127.0.0.1:18083/health",
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    leaked = sorted(FORBIDDEN_HUMAN_KEYS & _collect_keys(data))
    assert not leaked, f"Personal human fields leaked on proxied /health: {leaked}"
