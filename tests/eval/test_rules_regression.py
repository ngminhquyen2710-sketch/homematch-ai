"""Reproductions discovered in review; deliberately separate from LLM goldens."""
import copy
import json
from pathlib import Path

import pytest

from src.agent.rules import apply_rules

CASES = json.loads((Path(__file__).resolve().parents[2] / "eval/datasets/rules_regression.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_reviewed_rule_counterexamples(case):
    result = apply_rules(copy.deepcopy(case["input_profile"]), case["input"], case["catalog"])
    assert {field: result.get(field) for field in case["expected"]} == case["expected"]
