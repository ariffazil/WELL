"""T01/T02/T06/T08 regression tests — WELL-REALITY-CLOSURE-20261212.

One canonical M-WELL scorer; signal enum on outputs; no fabricated human
defaults; public surface parity (v1-era tools deregistered).
"""

import datetime as _dt
import inspect
import pathlib
import time

import pytest

import server  # noqa: E402  (module import; does not start uvicorn)

SRC = pathlib.Path(server.__file__).read_text()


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


class TestCanonicalScorer:
    def test_green_snapshot(self):
        r = server._mwell_assess_snapshot(_ms())
        assert r["signal"] == "GREEN"
        assert r["score"] >= 90
        assert r["state_digest"]

    def test_zombie_visible_and_amber(self):
        r = server._mwell_assess_snapshot(_ms(zombies={"count": 33}))
        assert r["signal"] == "AMBER"
        assert any("Zombie" in i for i in r["issues"]), (
            "zombies must appear in EVERY assessment (T01)"
        )

    def test_same_snapshot_same_digest_and_signal(self):
        ms = _ms(zombies={"count": 5})
        a = server._mwell_assess_snapshot(ms)
        b = server._mwell_assess_snapshot(ms)
        assert a["signal"] == b["signal"] and a["state_digest"] == b["state_digest"]

    def test_stale_telemetry_is_unknown(self):
        r = server._mwell_assess_snapshot(_ms(ts_age_s=7200))
        assert r["signal"] == "UNKNOWN"
        assert r["score"] is None

    def test_disk_red_beats_zombie_amber(self):
        r = server._mwell_assess_snapshot(
            _ms(disk={"root_used_pct": 96, "root_free_gb": 5}, zombies={"count": 10})
        )
        assert r["signal"] == "RED"

    def test_worse_never_downgrades(self):
        assert server._mwell_worse("RED", "AMBER") == "RED"
        assert server._mwell_worse("AMBER", "GREEN") == "AMBER"
        assert server._mwell_worse("UNKNOWN", "GREEN") == "GREEN"


class TestSurfaceParity:
    CANONICAL_10 = {
        "well_classify_substrate",
        "well_trace_lineage",
        "well_assess_homeostasis",
        "well_check_repair",
        "well_validate_vitality",
        "well_machine_diagnose",
        "well_machine_recommend",
        "well_guard_dignity",
        "well_registry_status",
        "well_assess_reliability",
    }

    def test_v1_era_tools_deregistered(self):
        for name in (
            "well_assess_metabolism",
            "well_assess_livelihood",
            "well_compute_metabolic_flux",
        ):
            assert f"@mcp.tool()\ndef {name}" not in SRC, (
                f"{name} must not be an MCP tool (T04)"
            )

    def test_canonical_tools_still_decorated(self):
        for name in self.CANONICAL_10:
            assert f"def {name}(" in SRC, f"canonical tool {name} missing"

    def test_no_hold_default_in_omega_envelope(self):
        assert 'verdict: str = "HOLD"' not in SRC, (
            "omega envelope must default to UNKNOWN (T02)"
        )


class TestEnumConformance:
    def test_signal_map_values_are_enum(self):
        allowed = {"GREEN", "AMBER", "RED", "UNKNOWN"}
        for k, v in server._WELL_ADVISORY_SIGNAL_MAP.items():
            assert v in allowed, f"signal map[{k}]={v} not in enum (T02)"

    def test_claim_map_never_holds(self):
        src = SRC
        assert '"UNKNOWN": "HOLD"' not in src, "claim_state must never be HOLD (T02)"
