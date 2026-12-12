"""LIVE negative test — tracker T02 (WELL-FIX-PLAN-COMPILED-20261212), run against :18083.

    WELL_LIVE_NEGATIVE=1 .venv/bin/python -m pytest tests/test_live_surface_negative.py

Opt-in because it needs the running service. It is the tracker's test, not a narrower one:
every advertised tool is called through MCP and the WHOLE decoded output is scanned — no
HOLD / SEAL / VOID / SABAR / verdict outside the constraints text.

It also checks, on the live build:
- T01: diagnose / reliability / recommend publish one identical m_well block.
- T06: sleep_hours=-5 is refused with INVALID_INPUT naming the field.
- T03: ttl_hours is time left (never rises between two calls); age_hours is present.
"""

import importlib.util
import json
import os
import pathlib
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _probe():
    spec = importlib.util.spec_from_file_location(
        "well_live_probe", ROOT / "scripts" / "well_live_probe.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pytestmark = pytest.mark.skipif(
    os.environ.get("WELL_LIVE_NEGATIVE") != "1",
    reason="live test: set WELL_LIVE_NEGATIVE=1 with well.service running",
)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    mod = _probe()
    out = tmp_path_factory.mktemp("well-live-probe")
    summary = mod.probe(out, quiet=True)
    recs = {}
    for f in out.glob("*__*.json"):
        recs[f.name.split("__")[0] + "|" + f.name.split("__")[1][:-5]] = json.loads(
            f.read_text()
        )
    return summary, recs


def test_all_ten_tools_listed_and_called(run):
    summary, recs = run
    assert summary["tools_listed"] == 10, summary["tool_names"]
    assert summary["calls"] >= 10
    assert summary["http_errors"] == []
    assert summary["error_calls"] == [], summary["error_calls"]


def test_t02_no_verdict_words_outside_constraints_text(run):
    summary, recs = run
    offenders = {}
    for key, rec in recs.items():
        hits = rec["hard_hits"] + rec.get("hard_hits_structured", [])
        if hits:
            offenders[key] = hits[:6]
    assert offenders == {}, json.dumps(offenders, indent=1)[:2000]
    assert summary["tools_with_hard_hits"] == []
    # structuredContent is a second serialisation of the same return value; it must be
    # as clean as the text channel.
    assert summary.get("hard_hit_count_structured", -1) == 0, summary.get(
        "tools_with_hard_hits_structured"
    )


def test_t01_live_three_tools_publish_one_machine_answer():
    # T01 is per state_digest: compare the three tools only while they read the SAME
    # snapshot — the collector rotates machine_state.json every few minutes, so a run
    # that straddles a rotation sees two different (each internally consistent) answers.
    mod = _probe()
    url, token = mod._creds()
    client = mod.Client(url, token)
    client.open()
    blocks = {}
    try:
        for _attempt in range(4):
            blocks = {}
            for tool in (
                "well_machine_diagnose",
                "well_machine_recommend",
                "well_assess_reliability",
            ):
                _code, payload = client.call("tools/call", {"name": tool, "arguments": {}})
                dec = mod._decoded(payload)
                assert "m_well" in dec, f"{tool} publishes no m_well block: {list(dec)[:12]}"
                blocks[tool] = dec["m_well"]
            if len({b["state_digest"] for b in blocks.values()}) == 1:
                break
    finally:
        client.close()
    digests = {t: b["state_digest"] for t, b in blocks.items()}
    assert len(set(digests.values())) == 1, f"snapshot rotated on every attempt: {digests}"
    assert len({json.dumps(b, sort_keys=True) for b in blocks.values()}) == 1, json.dumps(
        blocks, indent=1
    )[:1500]
    assert next(iter(blocks.values()))["signal"] in ("GREEN", "AMBER", "RED", "UNKNOWN")


def test_t06_live_negative_sleep_hours_is_refused(run):
    _, recs = run
    dec = recs["well_assess_homeostasis|mode.fatigue_sleep_hours.-5"]["decoded"]
    assert dec.get("error") == "INVALID_INPUT"
    assert dec.get("field") == "sleep_hours"


def test_t03_live_ttl_is_time_left_and_never_rises(run):
    _, recs = run
    dec = recs["well_validate_vitality|default"]["decoded"]
    obs = dec.get("observation") or {}
    assert "age_hours" in obs, list(obs)[:20]
    assert 0.0 <= obs["ttl_hours"] <= 48.0
    # second reading a little later: age may only rise, ttl may only fall
    time.sleep(2)
    mod = _probe()
    url, token = mod._creds()
    client = mod.Client(url, token)
    client.open()
    try:
        _code, payload = client.call(
            "tools/call", {"name": "well_validate_vitality", "arguments": {}}
        )
    finally:
        client.close()
    obs2 = mod._decoded(payload).get("observation") or {}
    assert obs2["age_hours"] >= obs["age_hours"]
    assert obs2["ttl_hours"] <= obs["ttl_hours"]
