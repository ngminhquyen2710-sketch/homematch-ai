"""Inventory oracle coverage and unsupported expectations without changing labels."""
import argparse
import json
from pathlib import Path

from eval.scripts.contracts import FIELD_SEMANTICS, expected_fields
from eval.scripts.generalization import FILTER_FIELDS
from eval.scripts.harness import ROOT, sha
from src.models.schemas import Profile


def audit(path: Path) -> dict:
    cases = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = []
    for case in cases:
        warnings = []
        expected = expected_fields(case)
        if case.get("expected_intent") == "EXTRACT":
            absent = sorted(set(FILTER_FIELDS) - set(expected))
            if absent:
                warnings.append({"kind": "unscored_constraints", "fields": absent})
        for slot, spec in case.get("gold_constraints", {}).items():
            if slot not in FIELD_SEMANTICS:
                warnings.append({"kind": "unsupported_slot", "slot": slot})
                continue
            field, operator = FIELD_SEMANTICS[slot]
            hardness = "soft" if field == "preferences" else "hard"
            if spec.get("operator", operator) != operator or spec.get("hardness", hardness) != hardness:
                warnings.append({"kind": "unsupported_semantics", "slot": slot,
                                 "requested_operator": spec.get("operator"), "supported_operator": operator,
                                 "requested_hardness": spec.get("hardness"), "supported_hardness": hardness})
        for rule in case.get("must_not_infer", []):
            field = rule.partition(":")[0].strip()
            if field not in Profile.model_fields:
                warnings.append({"kind": "unknown_forbidden_field", "field": field})
        rows.append({"id": case["id"], "warnings": warnings})
    return {"dataset": str(path), "dataset_sha256": sha(path), "cases": len(cases),
            "cases_needing_review": sum(bool(row["warnings"]) for row in rows), "details": rows,
            "scope": "oracle audit, not model accuracy; warnings do not automatically change expected answers"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = args.dataset or [ROOT / "eval/datasets/golden_dataset.json", ROOT / "eval/datasets/linguistic_stress_tests.json"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = [audit(path) for path in paths]
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for item in report:
        print(f"{Path(item['dataset']).name}: {item['cases_needing_review']}/{item['cases']} need oracle review")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
