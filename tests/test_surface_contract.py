"""Output-contract scanner tests — tracker T02 negative test (WELL-FIX-PLAN-COMPILED-20261212).

T02's acceptance is: grep all 10 tool outputs — no HOLD/SEAL/VOID/SABAR/verdict outside
the constraints text. A narrowed test ("decision fields only") passed on 2026-12-12 while
the live surface still said HOLD, so the scanner here is tested on whole outputs.

Unit only: no network, no service.
"""

import pytest

import surface_contract as sc


def _paths(out, **kw):
    return [h["path"] for h in sc.scan_banned(out, **kw)]


def test_hold_outside_constraints_is_a_hit():
    out = {"status": "ok", "machine": {"claim_state": "HOLD"}}
    hits = sc.scan_banned(out)
    assert [(h["path"], h["token"], h["severity"]) for h in hits] == [
        ("$.machine.claim_state", "HOLD", "hard")
    ]


def test_verdict_as_key_and_as_word_in_value_are_hits():
    out = {
        "result": {
            "verdict": "RED",
            "m_well_verdict": "CRITICAL",
            "note": "the kernel verdict applies",
        }
    }
    hits = sc.scan_banned(out)
    assert [h["path"] for h in hits] == [
        "$.result.verdict",
        "$.result.m_well_verdict",
        "$.result.note",
    ]
    assert [h["where"] for h in hits] == ["key", "key", "value"]


def test_compound_verdict_tokens_are_hits():
    # "_" and "-" are separators for verdict tokens: WELL_HOLD and 888-HOLD are verdicts.
    assert sc.scan_banned({"a": "WELL_HOLD"})[0]["token"] == "HOLD"
    assert sc.scan_banned({"a": "888-HOLD"})[0]["token"] == "HOLD"
    assert sc.scan_banned(
        {"gate_verdict": "RECOVER", "hold_required": True}
    ) and _paths({"gate_verdict": "RECOVER", "hold_required": True}) == [
        "$.gate_verdict",
        "$.hold_required",
    ]


def test_words_inside_constraints_text_are_allowed():
    out = {
        "constraints": "WELL never issues SEAL, VOID, SABAR or HOLD verdicts",
        "signal": "AMBER",
    }
    assert sc.scan_banned(out) == []


def test_lowercase_prose_is_soft_not_hard():
    # ordinary English ("hold the line") is reported soft so it stays visible,
    # but it is not a constitutional verdict token.
    assert sc.scan_banned({"msg": "hold the line"}) == []
    soft = sc.scan_banned({"msg": "hold the line"}, include_soft=True)
    assert [(h["path"], h["token"], h["severity"]) for h in soft] == [
        ("$.msg", "hold", "soft")
    ]


def test_substring_words_are_not_hits_even_as_soft():
    out = {"msg": "threshold reached; sample withheld", "sealant": "ok", "household": 1}
    assert sc.scan_banned(out, include_soft=True) == []


def test_list_items_are_walked():
    out = {"issues": ["Service DOWN: caddy", "HOLD"]}
    assert _paths(out) == ["$.issues[1]"]


def test_signal_enum_is_the_tracker_enum():
    assert sc.SIGNAL_ENUM == ("GREEN", "AMBER", "RED", "UNKNOWN")


def test_is_signal():
    assert all(sc.is_signal(s) for s in sc.SIGNAL_ENUM)
    assert not sc.is_signal("recovery_needed") and not sc.is_signal("red")


# ── to_surface: the public boundary (applied by the conformance middleware) ─────


def test_to_surface_renames_verdict_key_and_maps_word():
    out, changes = sc.to_surface(
        {"vitality_gate": {"verdict": "RECOVER"}, "verdict": "HOLD"}
    )
    assert out == {"vitality_gate": {"signal": "AMBER"}, "signal": "AMBER"}
    assert len(changes) == 2


def test_to_surface_keeps_an_unmappable_state_under_a_state_key():
    out, _ = sc.to_surface(
        {"claim_class_gate": {"verdict": "CLAIM_CLASS_NOT_DECLARED"}}
    )
    assert out["claim_class_gate"] == {"state": "CLAIM_CLASS_NOT_DECLARED"}


def test_to_surface_maps_a_bare_verdict_value_and_a_state_key():
    out, _ = sc.to_surface({"status": "HOLD", "domain_verdict": "UNKNOWN_TELEMETRY"})
    assert out == {"status": "AMBER", "domain_state": "UNKNOWN_TELEMETRY"}


def test_to_surface_renames_verdict_word_keys_and_leaves_identifiers():
    out, _ = sc.to_surface({"refusal": {"dignity_hold": False}, "route_to": "888_HOLD"})
    assert out["refusal"] == {"dignity_paused": False}
    # a compound identifier is NOT rewritten: that is a source fix, never a translation
    assert out["route_to"] == "888_HOLD"


def test_to_surface_is_pure_and_walks_lists():
    src = {
        "entries": [{"verdict": "SYSTEM_HOLD", "id": 1}],
        "constraints": ["WELL cannot emit SEAL/HOLD/VOID/SABAR verdicts"],
    }
    out, changes = sc.to_surface(src)
    assert src["entries"][0]["verdict"] == "SYSTEM_HOLD"
    assert out["entries"][0] == {"signal": "RED", "id": 1}
    assert out["constraints"] == src["constraints"]
    assert len(changes) == 1


def test_to_surface_never_overwrites_a_real_signal_field():
    out, _ = sc.to_surface({"signal": "RED", "verdict": "PROCEED"})
    assert out == {"signal": "RED", "signal_legacy": "GREEN"}


def test_legacy_to_signal_does_not_touch_prose_and_boundary_keeps_data_values():
    assert sc.legacy_to_signal("hold the line") is None
    assert sc.legacy_to_signal("SYSTEM_HOLD") == "RED"
    assert sc.legacy_to_signal("888-HOLD") == "AMBER"
    # "healthy" IS a legacy verdict word under a verdict-named key, but a container's
    # health_status is data: the boundary rewrites only bare banned words under plain keys.
    assert sc.to_surface({"health_status": "healthy"})[0] == {
        "health_status": "healthy"
    }
    assert sc.to_surface({"verdict": "HEALTHY"})[0] == {"signal": "GREEN"}


def test_legacy_map_values_are_the_enum_and_banned_words_are_covered():
    assert set(sc.LEGACY_SIGNAL_MAP.values()) <= set(sc.SIGNAL_ENUM)
    for w in sc.BANNED_WORDS:
        assert sc.legacy_to_signal(w) in sc.SIGNAL_ENUM
