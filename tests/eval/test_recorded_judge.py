"""Run with deepeval test run and --live; requires captured app outputs, never invented answers."""
import json
import os
from uuid import uuid4

import pytest

from eval.judge.recorded import load_captures
from eval.scripts.harness import ROOT, sanitize, sha


@pytest.mark.live
@pytest.mark.slow
def test_recorded_application_outputs():
    capture_path = os.environ.get("HM_EVAL_CAPTURE_FILE")
    if not capture_path:
        pytest.fail("Set HM_EVAL_CAPTURE_FILE to reviewed recorded application outputs")
    rows = load_captures(capture_path)
    from deepeval import assert_test
    from deepeval.test_case import ConversationalTestCase, LLMTestCase, Turn
    from dotenv import dotenv_values

    from eval.judge.metrics import answer_metrics, conversation_metrics
    from eval.judge.model import JUDGE_MODEL, FreeGeminiJudge

    key = os.environ.get("GEMINI_API_KEY") or dotenv_values(ROOT / ".env").get("GEMINI_API_KEY")
    model = FreeGeminiJudge(key, max_calls=int(os.environ.get("HM_EVAL_JUDGE_MAX_CALLS", "40")))
    directory = ROOT / "eval/results/judge" / uuid4().hex
    directory.mkdir(parents=True)
    results, error = [], None
    try:
        for row in rows:
            if row.get("turns"):
                case = ConversationalTestCase(turns=[Turn(**turn) for turn in row["turns"]],
                                             expected_outcome=row["expected_outcome"])
                metrics = conversation_metrics(model)
            else:
                case = LLMTestCase(input=row["input"], actual_output=row["actual_output"],
                                   expected_output=row["expected_output"], retrieval_context=row["retrieval_context"])
                metrics = answer_metrics(model)
            try:
                assert_test(case, metrics, run_async=False)
            except AssertionError:
                # A complete below-threshold judgment is quality failure, not
                # invalid provider execution. Preserve all measured metrics.
                if any(metric.score is None or metric.error for metric in metrics):
                    raise
            for metric in metrics:
                results.append({"id": row["id"], "metric": metric.__class__.__name__,
                                "score": metric.score, "passed": metric.is_successful(), "reason": metric.reason})
    except Exception as exc:
        error = type(exc).__name__
    finally:
        report = {"judge_model": JUDGE_MODEL, "judge_calls": model.calls, "planned_cases": len(rows),
                  "run_valid": error is None, "error": error, "results": results,
                  "capture_sha256": sha(capture_path), "generator_models": sorted({row["generator_model"] for row in rows}),
                  "case_scopes": sorted({row.get("scope", "recorded application output") for row in rows}),
                  "scope": "Recorded outputs only; not calibrated against human ratings yet"}
        (directory / "report.json").write_text(json.dumps(sanitize(report), ensure_ascii=False, indent=2), encoding="utf-8")
    assert error is None, f"Invalid judge run; see {directory}"
    assert results and all(result["passed"] for result in results), f"Judge quality threshold failed; see {directory}"
