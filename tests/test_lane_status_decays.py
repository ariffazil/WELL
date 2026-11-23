"""The SELF_REPORT lane status must be DERIVED from the age of the reading.

The lane used to read its status from `freshness_counts` in
`/var/lib/well/human_state.json` — a snapshot written at projection time and
never decaying. A 19-hour-old self-report therefore presented itself as
`FRESH` forever, and `human_lanes.overall` inherited that claim. The fix
derives the status from the age, with the same arithmetic the health band uses
(`_freshness_band_from_age`), so the lane cannot disagree with the organ about
how old the reading is.

(FI-003, 2026-11-24 — sovereign order "betulkan #2 dan #3".)
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import server

NOW = dt.datetime.now(dt.timezone.utc)


def _iso(hours_ago: float) -> str:
    return (NOW - dt.timedelta(hours=hours_ago)).isoformat()


def _projection(generated_hours_ago: float, fresh_counts: int = 3) -> dict:
    """A physiology projection that CLAIMS to be fresh — the lying shape."""
    return {
        "generated_at_utc": _iso(generated_hours_ago),
        "freshness_counts": {"FRESH": fresh_counts, "STALE": 0, "EXPIRED": 0},
        "evidence_summary": {"self_reported": 3},
        "human_evidence": {"class": "PARTIAL_SELF_REPORT"},
    }


def _lane(monkeypatch, tmp_path: Path, projection: dict | None) -> dict:
    human_state = tmp_path / "human_state.json"
    if projection is not None:
        human_state.write_text(json.dumps(projection))
    # Keep the lane view hermetic: no production file is read.
    monkeypatch.setattr(server, "_HUMAN_STATE_PATH", str(human_state))
    monkeypatch.setattr(server, "_HUMAN_REALITY_LOG", str(tmp_path / "absent.jsonl"))
    monkeypatch.setattr(server, "_HUMAN_CONSENT_PATH", str(tmp_path / "absent.json"))
    return server._lane_view()


def test_aged_self_report_lane_is_not_fresh(monkeypatch, tmp_path):
    """19h-old reading whose stored snapshot still claims FRESH:3."""
    view = _lane(monkeypatch, tmp_path, _projection(generated_hours_ago=19.0))
    lane = view["lanes"]["self_report"]
    assert lane["status"] == "NOT_RECENT", lane
    assert lane["freshness_band"] == "EXPIRED", lane
    assert view["overall"] != "FRESH", view


def test_fresh_self_report_lane_is_fresh(monkeypatch, tmp_path):
    view = _lane(monkeypatch, tmp_path, _projection(generated_hours_ago=0.0))
    lane = view["lanes"]["self_report"]
    assert lane["status"] == "FRESH", lane
    assert lane["freshness_band"] == "FRESH", lane
    assert view["overall"] == "FRESH", view


def test_absent_projection_stays_absence(monkeypatch, tmp_path):
    """No projection → UNMEASURED, never a painted FRESH."""
    view = _lane(monkeypatch, tmp_path, None)
    assert view["lanes"]["self_report"]["status"] == "UNMEASURED", view
    assert view["overall"] == "UNMEASURED", view
