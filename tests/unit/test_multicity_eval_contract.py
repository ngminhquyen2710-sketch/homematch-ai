"""Scope approval versions one disputed oracle without rewriting history."""
import hashlib
import json
from collections import Counter
from pathlib import Path

from eval.scripts.contracts import validate_cases
from eval.scripts.run_eval import score_output
from src.models.schemas import Profile

DATASETS = Path(__file__).resolve().parents[2] / "eval/datasets"


def test_multicity_revision_preserves_all_inputs_and_49_original_oracles():
    original_path = DATASETS / "golden_dataset.json"
    revised_path = DATASETS / "golden_multicity_20261015.json"
    review = json.loads(revised_path.with_suffix(".review.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(original_path.read_bytes()).hexdigest() == review["parent_sha256"]
    assert hashlib.sha256(revised_path.read_bytes()).hexdigest() == review["dataset_sha256"]
    original = json.loads(original_path.read_text(encoding="utf-8"))
    revised = json.loads(revised_path.read_text(encoding="utf-8"))
    validate_cases(revised)
    assert len(original) == len(revised) == 50
    assert Counter(case["category"] for case in revised) == review["category_counts"]
    for old, new in zip(original, revised, strict=True):
        assert old["id"] == new["id"] and old["transcript"] == new["transcript"]
        if old["id"] != "off-09":
            assert old == new
    assert next(case for case in original if case["id"] == "off-09")["expected_intent"] == "REJECT"


def test_multicity_oracle_requires_actual_extraction_and_correct_city_without_added_preferences():
    cases = json.loads((DATASETS / "golden_multicity_20261015.json").read_text(encoding="utf-8"))
    case = next(case for case in cases if case["id"] == "off-09")
    profile = Profile.model_validate(case["expected"]).model_dump()
    output = {"mode": "AI_PROPOSAL", "route_path": ["classify", "extract", "match", "finance"], "profile": profile}
    assert score_output(case, output) == (1.0, True)
    for bad in ({"mode": "MANUAL"}, {"profile": {**profile, "cities": ["TP.HCM"]}},
                {"profile": {**profile, "preferences": ["high_floor"]}},
                {"mode": "GUARDRAIL_REJECTED", "route_path": ["classify", "reject"], "profile": None}):
        assert not score_output(case, {**output, **bad})[1]
