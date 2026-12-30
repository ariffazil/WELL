"""Human-modeling scope on well_guard_dignity: narrows only, never grants."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

BASE = dict(mode="consent", subject="a person", dignity_preservation=0.8, claim_class="PATTERN")


def _scope(r):
    return r["observation"]["human_modeling_scope"]


def _eligible(r):
    return r["observation"]["observation"]["assessment_eligible"]


def test_undeclared_backward_compatible():
    r = server.well_guard_dignity(**BASE)
    assert _eligible(r) is True and r["signal"] == "consent_clear"
    assert _scope(r)["undeclared"] == ["principal", "evidence_type"]


def test_third_party_interior_unknown():
    r = server.well_guard_dignity(**BASE, principal="third_party", evidence_type="PUBLIC_RECORD")
    assert _scope(r)["interior_state"] == "UNKNOWN" and _eligible(r) is True


def test_self_first_person_as_reported_only():
    r = server.well_guard_dignity(**BASE, principal="SELF", evidence_type="FIRST_PERSON")
    assert _scope(r)["interior_state"] == "AS_REPORTED_ONLY"


def test_hearsay_withholds():
    r = server.well_guard_dignity(**BASE, principal="THIRD_PARTY", evidence_type="HEARSAY")
    assert _eligible(r) is False and r["signal"] == "assessment_withheld"


def test_first_person_about_other_withholds():
    r = server.well_guard_dignity(**BASE, principal="THIRD_PARTY", evidence_type="FIRST_PERSON")
    assert "FIRST_PERSON_EVIDENCE_NOT_ABOUT_SPEAKER" in _scope(r)["withhold_reasons"]
    assert _eligible(r) is False


def test_never_grants_when_core_withholds():
    r = server.well_guard_dignity(mode="consent", subject="a person", dignity_preservation=0.8,
                                  principal="SELF", evidence_type="FIRST_PERSON")  # no claim_class
    assert _eligible(r) is False


def test_safety_signal_not_softened():
    r = server.well_guard_dignity(mode="consent", subject="a person", dignity_preservation=0.2,
                                  claim_class="PATTERN", principal="THIRD_PARTY", evidence_type="NONE")
    assert r["signal"] == "consent_at_risk"


def test_situation_change_marks_baseline_stale():
    r = server.well_guard_dignity(**BASE, principal="INSTITUTION", evidence_type="PUBLIC_RECORD",
                                  situation_change="full ownership from 2026-09-02")
    s = _scope(r)
    assert s["baseline_stale"] is True and s["recalibrate"] and s["interior_state"] == "NOT_APPLICABLE"


def test_invalid_enum_errors():
    assert server.well_guard_dignity(**BASE, principal="ALIEN")["error"] == "UNKNOWN_PRINCIPAL"
    assert server.well_guard_dignity(**BASE, evidence_type="vibes")["error"] == "UNKNOWN_EVIDENCE_TYPE"


def test_source_language_terms_preserved():
    r = server.well_guard_dignity(**BASE, source_language_terms=["maruah", "malu", "maruah", " "])
    s = _scope(r)
    assert s["source_language_terms"] == ["maruah", "malu"] and s["language_rule"]
    assert _eligible(r) is True and r["signal"] == "consent_clear"


def test_source_language_terms_absent_is_none():
    s = _scope(server.well_guard_dignity(**BASE))
    assert s["source_language_terms"] is None and s["language_rule"] is None


def test_source_language_terms_invalid():
    assert server.well_guard_dignity(**BASE, source_language_terms=["x" * 65])["error"] == "INVALID_SOURCE_LANGUAGE_TERMS"
    assert server.well_guard_dignity(**BASE, source_language_terms=["a"] * 21)["error"] == "INVALID_SOURCE_LANGUAGE_TERMS"
