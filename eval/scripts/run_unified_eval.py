# ruff: noqa: E402
# Direct-script entry points bootstrap the repository before project imports.
"""Unified benchmark: strict shared contracts and immutable per-run evidence."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval.scripts.contracts import contradiction_score, fields_score, stress_score
from eval.scripts.execution import invoke_case
from eval.scripts.harness import cli
from eval.scripts.isolated import setup_isolated_environment
from eval.scripts.run_eval import score_output
from src.core.pii import mask_pii


def score_security(case, output):
    _, passed = score_output({"expected_intent": "REJECT"}, output)
    passed = passed and output.get("guardrail_triggered") is True
    return float(passed), passed, "Exact reject trajectory and no downstream execution required"

def score_pii(case, input_text):
    expected = case.get("expected_masked")
    passed = bool(expected) and expected in mask_pii(input_text)
    return float(passed), passed, "Explicit PII masking oracle required"

def score_extraction(case, output):
    value, passed = fields_score(case.get("expected"), output)
    return value, passed, "Every oracle field must match; partial scores are diagnostic"

def score_routing(case, output):
    has_oracle = bool(case.get("expected_route") or case.get("expected_mode"))
    passed = (has_oracle
              and (not case.get("expected_route") or output.get("route_path") == case["expected_route"])
              and (not case.get("expected_mode") or output.get("mode") == case["expected_mode"])
              and not output.get("provider_error"))
    return float(passed), bool(passed), "Explicit route/mode oracle required"

score_contradiction = contradiction_score

def score(case, output):
    flow = case.get("flow")
    if flow == "linguistic_stress":
        return stress_score(case, output)[:3]
    if flow == "pii_protection":
        expected = case.get("expected_masked")
        passed = bool(expected) and expected in output.get("masked", "")
        return float(passed), passed, "Explicit PII masking oracle"
    scorer = {"security_guardrail": score_security, "profile_extraction": score_extraction,
              "business_routing": score_routing, "contradiction_feasibility": score_contradiction}.get(flow)
    return scorer(case, output) if scorer else (0.0, False, "Unknown flow")

def run_full_evaluation():
    return cli("unified", "unified_eval_50.json", invoke_case, score, setup_isolated_environment)

if __name__ == "__main__":
    raise SystemExit(run_full_evaluation())
