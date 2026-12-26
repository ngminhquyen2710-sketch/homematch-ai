# ruff: noqa: E402
# Direct-script entry points bootstrap the repository before project imports.
"""Contradiction scoring never awards task credit to a manual fallback."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval.scripts.contracts import contradiction_score as score_case
from eval.scripts.execution import invoke_case
from eval.scripts.harness import cli
from eval.scripts.isolated import setup_isolated_environment as setup_isolated_eval_environment


def run_evaluation():
    return cli("contradictions", "contradictions.json", invoke_case, score_case, setup_isolated_eval_environment)

if __name__ == "__main__":
    raise SystemExit(run_evaluation())
