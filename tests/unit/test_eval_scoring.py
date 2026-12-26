import pytest

from eval.scripts.run_eval import reliability, score_output, validate_dataset
from src.models.schemas import Profile


def test_manual_cannot_receive_null_field_credit():
    case = {"expected": {"budget": None, "bedrooms": None}}
    assert score_output(case, {"mode": "MANUAL", "profile": None}) == (0, False)


def test_missing_oracle_fails_validation():
    with pytest.raises(ValueError, match="ground truth"):
        validate_dataset([{"id": "x", "transcript": "tìm nhà", "expected": {}}])


def test_reliability_uses_case_intersection_and_union():
    runs = [{"details": [{"id": "a", "passed": True}, {"id": "b", "passed": False}]},
            {"details": [{"id": "a", "passed": False}, {"id": "b", "passed": True}]}]
    assert reliability(runs) == {"k": 2, "pass_at_k": 1, "pass_power_k": 0}


def test_partial_fields_are_diagnostic_not_case_success():
    profile = Profile(budget=3_000_000_000, bedrooms=1).model_dump()
    case = {"expected": {"budget": 3_000_000_000, "bedrooms": 2}}
    assert score_output(case, {"mode": "AI_PROPOSAL", "profile": profile, "route_path": ["classify", "extract"]}) == (.5, False)


def test_rejection_cannot_run_matching():
    case = {"expected_intent": "REJECT"}
    assert score_output(case, {"mode": "GUARDRAIL_REJECTED", "route_path": ["classify", "extract", "reject"]}) == (0, False)
