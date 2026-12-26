"""Replay observed rule failures without providers or application/database setup."""
import argparse
import copy
import json
import subprocess
from pathlib import Path

from eval.scripts.harness import ROOT, sha
from src.agent.rules import apply_rules


def replay(cases: list[dict], apply=apply_rules) -> dict:
    rows = []
    for case in cases:
        result = apply(copy.deepcopy(case["input_profile"]), case["input"], case["catalog"])
        actual = {field: result.get(field) for field in case["expected"]}
        rows.append({"id": case["id"], "passed": actual == case["expected"], "actual": actual,
                     "expected": case["expected"]})
    return {"scope": "deterministic post-extraction regressions, not model accuracy",
            "planned": len(rows), "passed": sum(row["passed"] for row in rows), "cases": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "eval/datasets/rules_regression.json")
    parser.add_argument("--baseline", help="Trusted local Git revision for before/after reproduction")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.dataset.read_text(encoding="utf-8"))
    report = {"dataset_sha256": sha(args.dataset), "current": replay(cases)}
    if args.baseline:
        source = subprocess.run(["git", "show", f"{args.baseline}:src/agent/rules.py"], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8", check=True).stdout
        namespace = {}
        exec(compile(source, "baseline-rules.py", "exec"), namespace)
        report["baseline_revision"] = args.baseline
        report["baseline"] = replay(cases, namespace["apply_rules"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Rule regressions: {report['current']['passed']}/{len(cases)}; evidence: {args.output}")
    return 0 if report["current"]["passed"] == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
