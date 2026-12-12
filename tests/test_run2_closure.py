"""RUN2 closure tests — FED-REPAIR-RUN2-20261212 Step D (tracker T01, T02, T12, T06, T03).

Behavioural on purpose: these call the tools in-process against one deterministic machine
snapshot and inspect WHOLE outputs. The narrowed "decision fields only" check passed on
2026-12-12 while the live surface still said HOLD (79 banned tokens over 9 of 10 tools).

The live boundary is the call-time conformance middleware, which applies
surface_contract.to_surface(); in-process tool calls do not pass through it, so tests that
assert the public view apply to_surface() themselves — exactly as the middleware does.
"""

import asyncio
import datetime as _dt
import json

import pytest

import server
import surface_contract as sc
import vitality_gate as vg


def _ms(ts_age_s=60.0, **over):
    ms = {
        "timestamp": (
            _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=ts_age_s)
        )
        .isoformat()
        .replace("+00:00", "Z"),
        "cpu": {"cores": 8, "load_1m": 1.0, "iowait_pct": 0, "idle_pct": 90},
        "memory": {
            "total_kb": 32 * 1024**2,
            "available_kb": 16 * 1024**2,
            "swap_used_kb": 0,
            "swap_total_kb": 4 * 1024**2,
        },
        "disk": {"root_used_pct": 60, "root_free_gb": 150},
        "pressure": {
            "cpu_some_avg10": 5.0,
            "memory_some_avg10": 1.0,
            "memory_full_avg10": 0.0,
            "io_some_avg10": 0.0,
        },
        "services": {"caddy": {"active": True, "restart_count": 0}},
        "docker": [{"name": "web", "health_status": "healthy"}],
        "zombies": {"count": 0},
    }
    ms.update(over)
    return ms


def _press(**over):
    p = _ms()["pressure"]
    p.update(over)
    return p


@pytest.fixture
def snap(tmp_path, monkeypatch):
    """Point every machine-telemetry reader at one deterministic snapshot file."""

    def _write(ts_age_s=60.0, **over):
        ms = _ms(ts_age_s, **over)
        p = tmp_path / "machine_state.json"
        p.write_text(json.dumps(ms))
        monkeypatch.setenv("WELL_MACHINE_STATE_PATH", str(p))
        monkeypatch.setattr(vg, "MACHINE_STATE_PATH", p, raising=False)
        return ms

    return _write


def _public(tool_out):
    view, _changes = sc.to_surface(tool_out)
    return view


# ── T12 · organ_type ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "tool, expected",
    [
        ("well_machine_diagnose", "M_WELL"),
        ("well_machine_recommend", "M_WELL"),
        ("well_assess_reliability", "M_WELL"),
        ("well_check_repair", "M_WELL"),
        ("well_classify_substrate", "G_WELL"),
        ("well_registry_status", "FEDERATION"),
        ("well_assess_homeostasis", "H_WELL"),
    ],
)
def test_t12_organ_type_by_tool_name(tool, expected):
    assert server._organ_type_for_tool(tool) == expected


# ── T02 · conformance block never defaults to a verdict word ───────────────────


def test_t02_conformance_block_never_defaults_to_hold():
    block = server._conformance_block({}, "well_assess_homeostasis")
    assert block["claim_state"] == "UNKNOWN"
    assert block["organ_type"] == "H_WELL"


def test_t02_conformance_block_grades_evidence_not_verdicts():
    observed = server._conformance_block(
        {"truth_class": "LIVE"}, "well_machine_diagnose"
    )
    hypo = server._conformance_block({"ok": True}, "well_machine_diagnose")
    assert observed["claim_state"] == "OBSERVED"
    assert hypo["claim_state"] == "HYPOTHESIS"
    assert hypo["organ_type"] == "M_WELL"


def test_t02_envelope_notice_and_signal_use_no_verdict_words():
    # telemetry_status is declared: the false-calm guard rightly refuses GREEN without it
    out = server._omega_well_output(
        ok=True,
        stage="X",
        lane="AGI",
        mode="m",
        verdict="PASS",
        telemetry_status="observed",
    )
    assert out["signal"] == "GREEN"
    assert sc.scan_banned(out) == [], sc.scan_banned(out)


def test_t02_verdict_to_signal_returns_the_tracker_enum():
    for word, want in (
        ("HOLD", "AMBER"),
        ("SEAL", "GREEN"),
        ("RECOVER", "AMBER"),
        ("nope", "UNKNOWN"),
    ):
        assert server._verdict_to_signal(word) == want


# ── T01 · one scorer, one answer ───────────────────────────────────────────────


def _block(out):
    return out["m_well"]


def test_t01_three_tools_agree_on_one_snapshot(snap):
    snap(zombies={"count": 33})
    outs = {
        "diagnose": server.well_machine_diagnose(),
        "reliability": server.well_assess_reliability(),
        "recommend": server.well_machine_recommend(issue_type="zombie"),
    }
    canon = server._mwell_assess_snapshot(server._read_machine_state_snapshot())
    for name, out in outs.items():
        b = _block(out)
        assert b["signal"] == canon["signal"], name
        assert b["issues"] == canon["issues"], name
        assert b["state_digest"] == canon["state_digest"], name
    assert len({json.dumps(_block(o), sort_keys=True) for o in outs.values()}) == 1


def test_t01_reliability_carries_no_second_machine_answer(snap):
    # Disk 91% is AMBER in the canonical scorer; the legacy scorer used to answer CRITICAL.
    snap(zombies={"count": 33}, disk={"root_used_pct": 91, "root_free_gb": 20})
    out = server.well_assess_reliability()
    text = json.dumps(_public(out))
    assert "m_well_verdict" not in text
    assert "CRITICAL" not in text
    assert _block(out)["signal"] == "AMBER"


def test_t01_diagnose_signal_is_the_enum_not_a_state_word(snap):
    snap()
    d = server.well_machine_diagnose()
    assert sc.is_signal(d["data"]["signal"]) and d["data"]["signal"] == "GREEN"
    assert d["data"]["target"]["state_digest"] == _block(d)["state_digest"]


def test_t01_vitality_gate_machine_mirror_uses_the_same_scorer(snap):
    snap(zombies={"count": 33}, pressure=_press(io_full_avg60=30.0))
    m = vg.assess_m_well()
    canon = server._mwell_assess_snapshot(server._read_machine_state_snapshot())
    assert m["signal"] == canon["signal"] == "RED"
    assert m["evidence"] == "; ".join(canon["issues"])


def test_t01_canonical_digest_is_the_full_sha256(snap):
    ms = snap()
    import hashlib

    r = server._mwell_assess_snapshot(ms)
    assert (
        r["state_digest"]
        == "sha256:"
        + hashlib.sha256(
            json.dumps(ms, sort_keys=True, default=str).encode()
        ).hexdigest()
    )


# ── T01 · detections the legacy scorer had must survive inside the one scorer ──


@pytest.mark.parametrize(
    "over, want",
    [
        ({"pressure": _press(io_full_avg60=6.0)}, "AMBER"),
        ({"pressure": _press(io_full_avg60=30.0)}, "RED"),
        ({"pressure": _press(memory_full_avg60=8.0)}, "AMBER"),
        ({"pressure": _press(memory_full_avg60=30.0)}, "RED"),
        ({"entropy_avail": 64}, "RED"),
        (
            {
                "memory": {
                    "total_kb": 32 * 1024**2,
                    "available_kb": 16 * 1024**2,
                    "swap_used_kb": int(3.2 * 1024**2),
                    "zram_used_kb": 0,
                    "swap_total_kb": 4 * 1024**2,
                }
            },
            "AMBER",
        ),
        (
            {
                "history": [{"cpu_idle_pct": 3.0}] * 3,
                "cpu": {"cores": 8, "load_1m": 1.0, "idle_pct": 3.0},
            },
            "RED",
        ),
        ({"pressure": _press(cpu_some_avg60=55.0)}, "RED"),
    ],
)
def test_t01_ported_legacy_detections(snap, over, want):
    snap(**over)
    assert (
        server._mwell_assess_snapshot(server._read_machine_state_snapshot())["signal"]
        == want
    )


def test_t01_single_low_idle_sample_is_not_sustained(snap):
    # hysteresis ported verbatim: one sample below 5% idle without history is not "sustained"
    snap(cpu={"cores": 8, "load_1m": 1.0, "idle_pct": 3.0})
    assert (
        server._mwell_assess_snapshot(server._read_machine_state_snapshot())["signal"]
        == "GREEN"
    )


# ── T02 · the public view of every tool is clean ───────────────────────────────


def _call_all():
    out = {
        "well_machine_diagnose": server.well_machine_diagnose(),
        "well_machine_recommend": server.well_machine_recommend(issue_type="zombie"),
        "well_assess_reliability": server.well_assess_reliability(),
        "well_assess_reliability:vitals": server.well_assess_reliability(mode="vitals"),
        "well_assess_homeostasis": server.well_assess_homeostasis(),
        "well_check_repair": server.well_check_repair(),
        "well_validate_vitality": server.well_validate_vitality(),
        "well_validate_vitality:C4": server.well_validate_vitality(decision_class="C4"),
        "well_guard_dignity": server.well_guard_dignity(),
        "well_trace_lineage": server.well_trace_lineage(limit=3),
        "well_classify_substrate": asyncio.run(
            server.well_classify_substrate(subject="the server")
        ),
    }
    return out


def test_t02_public_view_of_every_tool_is_clean(snap):
    snap(zombies={"count": 33}, pressure=_press(io_full_avg60=6.0))
    offenders = {}
    for name, out in _call_all().items():
        hits = sc.scan_banned(_public(out))
        if hits:
            offenders[name] = hits[:6]
    assert offenders == {}, json.dumps(offenders, indent=1)[:1800]


def test_t02_vitality_gate_retires_its_verdict_key(snap):
    snap()
    g = vg.vitality_gate(state={}, sensor_data={})
    assert "verdict" not in g
    assert sc.is_signal(g["signal"])
    assert g["readiness"] in (
        "PROCEED",
        "REDUCE_LOAD",
        "RECOVER",
        "PAUSE",
        "INSUFFICIENT_DATA",
    )


def test_t02_registry_status_has_no_verdict_key():
    out = server.well_registry_status()
    assert "verdict" not in json.dumps(_public(out))
    assert sc.is_signal(out["signal"])


# ── T06 · out-of-range input is refused, naming the field ──────────────────────


@pytest.mark.parametrize("bad", [-5, 30])
def test_t06_sleep_hours_out_of_range_is_refused(bad):
    out = server.well_assess_homeostasis(mode="fatigue", sleep_hours=bad)
    assert out["ok"] is False
    assert out["error"] == "INVALID_INPUT"
    assert out["field"] == "sleep_hours"
    assert out["received"] == bad


def test_t06_sleep_debt_negative_is_refused():
    out = server.well_assess_homeostasis(mode="sleep", sleep_debt_days=-1)
    assert out["error"] == "INVALID_INPUT" and out["field"] == "sleep_debt_days"


def test_t06_in_range_sleep_hours_is_accepted():
    out = server.well_assess_homeostasis(mode="fatigue", sleep_hours=7.5)
    assert out.get("error") != "INVALID_INPUT"


# ── T03 · freshness: age rises, ttl falls, each substrate expires on its own ───

NOW = _dt.datetime(2026, 12, 12, 12, 0, tzinfo=_dt.timezone.utc)


def _iso(hours_ago, base=None):
    return ((base or NOW) - _dt.timedelta(hours=hours_ago)).isoformat()


@pytest.mark.parametrize(
    "age, band, ttl",
    [
        (10, "FRESH", 38.0),
        (18, "WARN", 30.0),
        (30, "STALE", 18.0),
        (49, "EXPIRED", 0.0),
    ],
)
def test_t03_bands_by_time_left(age, band, ttl):
    f = server.substrate_freshness(_iso(age), expiry_hours=48, now=NOW)
    assert (f["band"], f["ttl_hours"], f["age_hours"]) == (band, ttl, float(age))


def test_t03_ttl_falls_between_calls():
    ts = _iso(10)
    assert (
        server.substrate_freshness(ts, expiry_hours=48, now=NOW)["ttl_hours"]
        > (
            server.substrate_freshness(
                ts, expiry_hours=48, now=NOW + _dt.timedelta(hours=1)
            )["ttl_hours"]
        )
    )


def test_t03_no_observation_is_unknown_with_zero_ttl():
    f = server.substrate_freshness(None, expiry_hours=48, now=NOW)
    assert (f["band"], f["ttl_hours"], f["age_hours"]) == ("UNKNOWN", 0.0, None)


def _state(**over):
    base = {
        "last_successful_read": _iso(2),
        "truth_status": "OPERATOR_REPORTED",
        "well_score": 80.0,
        "signals_meta": {},
        "biometric": {},
        "signals": {},
        "floors_violated": [],
        "has_metrics": True,
    }
    base.update(over)
    return base


def test_t03_substrates_expire_independently(snap, monkeypatch, tmp_path):
    # human: observed 2h ago (fresh against a 48h cap) · machine telemetry: 2h old (expired
    # against the 30-min cap) · governance evidence: written 30h ago (expired against 24h).
    snap(ts_age_s=7200)
    real = _dt.datetime.now(_dt.timezone.utc)
    monkeypatch.setattr(server, "_utcnow", lambda: real)
    monkeypatch.setattr(
        server, "_load_state", lambda: _state(last_successful_read=_iso(2, real))
    )
    cf = tmp_path / "carry_forward.json"
    cf.write_text("{}")
    old = (real - _dt.timedelta(hours=30)).timestamp()
    import os

    os.utime(cf, (old, old))
    monkeypatch.setattr(server, "GOVERNANCE_EVIDENCE_PATH", cf, raising=False)
    out = server.well_readiness()
    fr = out["freshness"]
    assert (fr["human"]["band"], fr["machine"]["band"], fr["governance"]["band"]) == (
        "FRESH",
        "EXPIRED",
        "EXPIRED",
    )
    assert out["age_hours"] == pytest.approx(2.0, abs=0.2)
    assert out["ttl_hours"] == pytest.approx(46.0, abs=0.2)


def test_t03_fresh_machine_never_refreshes_an_expired_human(snap, monkeypatch):
    snap(ts_age_s=60)
    real = _dt.datetime.now(_dt.timezone.utc)
    monkeypatch.setattr(server, "_utcnow", lambda: real)
    monkeypatch.setattr(
        server, "_load_state", lambda: _state(last_successful_read=_iso(60, real))
    )
    out = server.well_readiness()
    assert out["freshness"]["machine"]["band"] == "FRESH"
    assert out["freshness"]["human"]["band"] == "EXPIRED"
    assert out["color"] == "STALE" and out["ttl_hours"] == 0.0
    env = out[
        "readiness_envelope"
    ]  # the detail output exposes the readiness block itself
    assert env["ttl_hours"] == 0.0 and env["age_hours"] == pytest.approx(60.0, abs=0.2)
