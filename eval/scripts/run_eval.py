# ruff: noqa: E402
# Direct-script entry points bootstrap the repository before project imports.
"""Strict extraction benchmark. Live execution is always opt-in."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval.scripts.contracts import fields_score, validate_cases
from eval.scripts.execution import invoke_case
from eval.scripts.harness import cli, run_benchmark
from eval.scripts.harness import reliability as run_reliability
from eval.scripts.harness import sanitize as sanitize
from eval.scripts.isolated import setup_isolated_environment

validate_dataset = validate_cases

def score_output(case, output):
    route = output.get("route_path", [])
    if case.get("expected_intent") == "REJECT":
        ok = (output.get("mode") == "GUARDRAIL_REJECTED" and output.get("profile") is None
              and route == ["classify", "reject"] and not output.get("candidates") and not output.get("finance"))
        return float(ok), ok
    if "extract" not in route or "manual" in route:
        return 0.0, False
    return fields_score(case.get("expected"), output)

def reliability(runs):
    result = run_reliability([run["details"] for run in runs])
    return {key: result[key] for key in ("k", "pass_at_k", "pass_power_k")}

def score(case, output):
    value, passed = score_output(case, output)
    return value, passed, "Exact oracle fields and successful extraction/rejection required"

def run_eval(dataset_path=None, results_dir=None, *, live=False, runs=2):
    if not live:
        raise ValueError("Provider evaluation requires explicit live=True")
    from eval.scripts.provider_guard import preflight
    setup_isolated_environment()
    return run_benchmark("golden", dataset_path or ROOT / "eval/datasets/golden_dataset.json",
                         invoke_case, score, results_dir=results_dir, preflight=preflight, runs=runs)

if __name__ == "__main__":
    if "--synthetic-search" in sys.argv:
        import argparse

        from eval.scripts.search_eval import evaluate
        parser = argparse.ArgumentParser()
        parser.add_argument("--synthetic-search", action="store_true")
        parser.add_argument("--dataset", default=ROOT / "eval/datasets/search_contract_synthetic.json")
        parser.add_argument("--results-dir", default=ROOT / "eval/results/search_contract")
        args = parser.parse_args()
        evaluate(args.dataset, args.results_dir)
    else:
        raise SystemExit(cli("golden", "golden_dataset.json", invoke_case, score, setup_isolated_environment))
