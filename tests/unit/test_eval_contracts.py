"""Regressions for the audited false-pass paths, using synthetic outputs."""
import pytest

from eval.scripts.contracts import constraint_matches, fields_score, stress_score, validate_cases
from eval.scripts.run_unified_eval import score_contradiction, score_extraction, score_routing
from src.models.schemas import Profile


def proposal(**fields):
    return {"mode": "AI_PROPOSAL", "profile": Profile(**fields).model_dump()}


@pytest.mark.parametrize("output", [{"mode": "MANUAL"}, {"mode": "DEGRADED"}, proposal()])
def test_fallback_and_empty_profile_do_not_complete_clarification(output):
    case = {"expected_action": "ASK_CLARIFICATION", "must_not_infer": ["budget", "bedrooms"]}
    assert stress_score(case, output)[1] is False


def test_missing_oracles_are_not_success():
    assert score_extraction({}, proposal())[1] is False
    assert score_routing({}, proposal())[1] is False
    with pytest.raises(ValueError, match="ground truth"):
        validate_cases([{"id": "missing", "input": "tìm nhà"}])


def test_partial_fields_and_lists_cannot_pass():
    assert fields_score({"budget": 3_000_000_000, "bedrooms": 2}, proposal(budget=3_000_000_000))[1] is False
    assert fields_score({"preferences": ["pool", "park"]}, proposal(preferences=["pool"])) == (0, False)


@pytest.mark.parametrize("slot,spec,fields", [
    ("budget", {"value": 3_000_000_000, "operator": ">="}, {"budget": 3_000_000_000}),
    ("budget", {"value": 3_000_000_000, "operator": "<="}, {"budget": 2_900_000_000}),
    ("area", {"value": 70, "operator": ">="}, {"min_area": 65}),
    ("bedrooms", {"value": 2, "operator": "=="}, {"bedrooms": 2}),
])
def test_wrong_operator_and_numeric_tolerance_fail(slot, spec, fields):
    assert constraint_matches(slot, spec, Profile(**fields).model_dump()) is False


@pytest.mark.parametrize("notes", [["không tầng 1"], ["tầng 1 và tầng 4"], []])
def test_exclusion_requires_all_floors_and_negative_polarity(notes):
    case = {"expected_action": "EXTRACT", "unsupported_expectations": [
        {"all_of": [["tầng 1"], ["tầng 4"]], "polarity": "exclude"}]}
    assert stress_score(case, proposal(unresolved_hard=notes))[1] is False


def test_complete_floor_exclusion_is_retained():
    case = {"expected_action": "EXTRACT", "unsupported_expectations": [
        {"all_of": [["tầng 1"], ["tầng 4"]], "polarity": "exclude"}]}
    assert stress_score(case, proposal(unresolved_hard=["không tầng 1 hoặc tầng 4"]))[1] is True


def test_absent_candidates_do_not_establish_inventory_blocker():
    case = {"expected_final": {"budget": 1_000_000_000}, "expected_blockers": True}
    assert score_contradiction(case, proposal(budget=1_000_000_000))[1] is False


def test_provider_failure_never_gets_profile_credit():
    output = {**proposal(budget=3_000_000_000), "provider_error": "503"}
    assert fields_score({"budget": 3_000_000_000}, output) == (0, False)


def test_conflict_requires_positive_conflict_evidence():
    case = {"expected_behavior": "flag_unresolved"}
    assert score_contradiction(case, proposal(unknown=["không rõ hướng"]))[1] is False
    assert score_contradiction(case, proposal(unresolved_hard=["mâu thuẫn số phòng ngủ"]))[1] is True
