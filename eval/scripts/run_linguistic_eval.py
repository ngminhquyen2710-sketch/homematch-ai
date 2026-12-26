# ruff: noqa: E402
# Direct-script entry points bootstrap the repository before project imports.
"""Strict linguistic stress evaluation; no fuzzy numeric or partial-list credit."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval.scripts.contracts import stress_score as evaluate_stress_case
from eval.scripts.execution import invoke_case
from eval.scripts.harness import cli
from eval.scripts.isolated import setup_isolated_environment


def score(case, output):
    return evaluate_stress_case(case, output)[:3]

def run_linguistic_stress_eval():
    return cli("linguistic", "linguistic_stress_tests.json", invoke_case, score, setup_isolated_environment)

if __name__ == "__main__":
    raise SystemExit(run_linguistic_stress_eval())
