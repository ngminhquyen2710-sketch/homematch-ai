"""Prevent score inflation and data leakage without calling a model."""
import json
from pathlib import Path

import pytest

from eval.scripts.generalization import FILTER_FIELDS, check_seal, score, seal_holdout
from src.models.schemas import Profile


def reviewed_case(**changes):
    expected = {key: Profile().model_dump()[key] for key in FILTER_FIELDS}
    expected["bedrooms"] = 2
    return {"id": "heldout-one", "family_id": "new-independent-family", "input": "cần tối thiểu 2 phòng ngủ",
            "expected": expected, "expected_intent": "EXTRACT", "phenomena": ["bedrooms"], "category": "bedrooms",
            "review_status": "approved", "reviewer": "fixture reviewer", "reviewed_at": "2026-10-13", **changes}


def output(case, **changes):
    return {"mode": "AI_PROPOSAL", "route_path": ["classify", "extract"],
            "profile": Profile(**{**case["expected"], **changes}).model_dump()}


def test_additional_project_constraint_fails_even_when_expected_bedrooms_match():
    case = reviewed_case()
    assert score(case, output(case))[1]
    value, passed, reason = score(case, output(case, project_ids=["P2"]))
    assert not passed and 0 < value < 1 and "project_ids" in reason


def test_missing_default_field_does_not_get_full_diagnostic_credit():
    case = reviewed_case()
    actual = output(case)
    del actual["profile"]["min_floor"]
    value, passed, reason = score(case, actual)
    assert not passed and value < 1 and "min_floor" in reason


def test_exclusion_requires_retained_requirement_not_only_empty_positive_filter():
    case = reviewed_case(unsupported_expectations=[{"any_of": ["P2"], "polarity": "exclude"}])
    assert not score(case, output(case))[1]
    assert not score(case, output(case, unknown=["P2"]))[1]
    assert score(case, output(case, unknown=["không muốn dự án P2"]))[1]


@pytest.mark.parametrize("mode", ["MANUAL", "DEGRADED", "GUARDRAIL_REJECTED"])
def test_fallback_does_not_earn_task_credit(mode):
    case = reviewed_case()
    actual = output(case)
    actual["mode"] = mode
    assert score(case, actual)[:2] == (0, False)


def write(path: Path, cases: list[dict]) -> Path:
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    return path


def test_freeze_rejects_missing_review_incomplete_oracle_and_family_leakage(tmp_path):
    dev = write(tmp_path / "dev.json", [{"id": "development", "family_id": "seen-family", "input": "different input"}])
    for changes in ({"review_status": "pending"}, {"expected": {"bedrooms": 2}}, {"family_id": "seen-family"}):
        candidate = write(tmp_path / "candidate.json", [reviewed_case(**changes)])
        with pytest.raises(ValueError):
            seal_holdout(candidate, [dev], tmp_path / "seal.json")


def test_freeze_rejects_normalized_input_overlap(tmp_path):
    case = reviewed_case()
    dev = write(tmp_path / "dev.json", [{"id": "other", "input": " CẦN   TỐI THIỂU 2 PHÒNG NGỦ "}])
    candidate = write(tmp_path / "candidate.json", [case])
    with pytest.raises(ValueError, match="leakage"):
        seal_holdout(candidate, [dev], tmp_path / "seal.json")


def test_freeze_rejects_turn_format_duplicates_and_seed_ancestry(tmp_path):
    dev = write(tmp_path / "dev.json", [{"id": "old-seed", "input": "old request"}])
    for changes in ({"conversation": [{"role": "user", "text": "old request"}]},
                    {"source_family_ids": ["old-seed"]}):
        candidate = write(tmp_path / "candidate.json", [reviewed_case(**changes)])
        with pytest.raises(ValueError, match="leakage"):
            seal_holdout(candidate, [dev], tmp_path / "seal.json")


def test_frozen_dataset_cannot_be_changed_or_silently_resealed(tmp_path):
    dev = write(tmp_path / "dev.json", [{"id": "old", "input": "old request"}])
    candidate = write(tmp_path / "candidate.json", [reviewed_case()])
    seal = tmp_path / "seal.json"
    seal_holdout(candidate, [dev], seal)
    check_seal(candidate, seal)
    with pytest.raises(FileExistsError):
        seal_holdout(candidate, [dev], seal)
    write(candidate, [reviewed_case(input="changed request")])
    with pytest.raises(ValueError, match="changed"):
        check_seal(candidate, seal)
