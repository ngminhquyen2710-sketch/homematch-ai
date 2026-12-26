"""Ensure the adapter cannot credit scalar-only or infrastructure fallbacks."""
from eval.scripts.vn_golden_eval import ROOT, load_cases, score
from src.models.schemas import Profile

CASES = {case["id"]: case for case in load_cases(ROOT / "eval/datasets/vn_golden_dataset.json")}


def proposal(**values):
    return {"mode": "AI_PROPOSAL", "profile": Profile(**values).model_dump()}


def test_strict_budget_does_not_pass_inclusive_cap():
    assert not score(CASES["VN-002"], proposal(property_type="APARTMENT", budget=3000000000))[1]
    assert score(CASES["VN-002"], proposal(property_type="APARTMENT", budget=2999999999))[1]


def test_studio_zero_minimum_is_not_exact_studio():
    output = proposal(property_type="APARTMENT", bedrooms=0, budget=2000000000)
    assert not score(CASES["VN-007"], output)[1]
    output["profile"]["unresolved_hard"] = ["Bắt buộc studio không có phòng ngủ riêng"]
    assert score(CASES["VN-007"], output)[1]


def test_excluded_floor_without_lower_bound_is_not_above_twenty():
    output = proposal(property_type="APARTMENT", bedrooms=2, unresolved_hard=["tang 20 thi khong lay a"])
    assert not score(CASES["VN-004"], output)[1]
    output["profile"]["min_floor"] = 20
    assert not score(CASES["VN-004"], output)[1]
    output["profile"]["min_floor"] = 21
    output["profile"]["unresolved_hard"] = ["tren tang 20, khong tinh tang 20"]
    assert score(CASES["VN-004"], output)[1]


def test_conflicting_floors_need_retained_hard_requirement():
    output = proposal(property_type="APARTMENT", bedrooms=2)
    assert not score(CASES["VN-012"], output)[1]
    output["profile"]["unresolved_hard"] = ["Mâu thuẫn tầng tối thiểu 15 và tối đa 10"]
    assert score(CASES["VN-012"], output)[1]


def test_manual_fallback_cannot_pass_vague_intent():
    assert not score(CASES["VN-010"], {"mode": "MANUAL", "profile": None})[1]


def test_handoff_requires_positive_recognition_and_discloses_scope():
    from eval.scripts.execution import invoke_case
    assert not score(CASES["VN-019"], {"mode": "NO_HANDOFF"})[1]
    output = invoke_case(CASES["VN-019"])
    value, passed, _ = score(CASES["VN-019"], output)
    assert value == 1 and passed and "Local recognition only" in output["scope"]


def test_native_scorer_is_independent_of_case_id():
    case = {**CASES["VN-002"], "id": "independent-price-example"}
    assert score(case, proposal(property_type="APARTMENT", budget=2999999999))[1]
    assert not score(case, proposal(property_type="APARTMENT", budget=3000000000))[1]


def test_required_studio_cannot_be_satisfied_by_an_unknown_note_only():
    output = proposal(property_type="APARTMENT", bedrooms=0, budget=2000000000, unknown=["studio"])
    assert not score(CASES["VN-007"], output)[1]


def test_budget_cannot_exceed_pilot_ceiling(tmp_path):
    import pytest

    from eval.scripts.vn_golden_eval import run
    with pytest.raises(ValueError, match="1–41"):
        run(ROOT / "eval/datasets/vn_golden_dataset.json", tmp_path / "invalid", max_calls=42)
    assert not (tmp_path / "invalid").exists()
