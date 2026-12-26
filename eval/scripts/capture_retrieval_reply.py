"""Replay an existing synthetic retrieval oracle through the actual rule reply stage.

This is a judge smoke fixture, not a live commercial-assistant benchmark. Analysis
is supplied from the existing structured search fixture; extraction is not scored.
"""
import json
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sale_ai"))

from ai import assistant  # noqa: E402

from ai_ops import runtime  # noqa: E402
from eval.scripts.harness import sanitize, sha  # noqa: E402
from src.models.search_contract import SearchCriteria, assess  # noqa: E402


def main():
    dataset = ROOT / "eval/datasets/search_contract_synthetic.json"
    data = json.loads(dataset.read_text(encoding="utf-8"))
    case = next(row for row in data["cases"] if row["id"] == "budget")
    criteria = SearchCriteria.model_validate(case["criteria"])
    # Score actual eligible facts, never select rows from expected_ids.
    eligible = [row for row in data["inventory"] if assess(row, criteria)["eligible"]]
    units = [{**row, "area_m2": row.get("area"), "status": row.get("availability")} for row in eligible]
    analysis = {"criteria": {"budget_max": case["criteria"]["hard"][0]["value"]}, "mode": "rule",
                "suggested_questions": [], "missing_info": [], "warnings": []}
    with patch.object(runtime, "emit", lambda *args: None), \
            patch.object(assistant, "analyze_conversation", lambda messages: analysis), \
            patch.object(assistant, "retrieve", lambda *args, **kwargs: {
                "no_match": not units, "recommendations": [{"apartment": unit} for unit in units]}), \
            patch.object(assistant, "highlights_for", lambda rows: {}), \
            patch.object(assistant, "llm_available", lambda: False), \
            runtime.span("eval.synthetic-rule-replay", service="offline-eval"):
        output = assistant.answer_customer([{"role": "customer", "text": case["input_variant"]}])
        trace_id = runtime.current_trace()
    oracle = [row for row in data["inventory"] if row["id"] in case["expected_ids"]]
    row = {"id": case["id"], "generator_model": "deterministic-rule-template", "trace_id": trace_id,
           "provenance_status": "synthetic", "input": case["input_variant"], "actual_output": output["reply"],
           "expected_output": json.dumps({"eligible_properties": oracle}, ensure_ascii=False),
           "retrieval_context": [json.dumps(unit, ensure_ascii=False) for unit in units],
           "scope": "Synthetic retrieval and actual rule reply stage only; analysis supplied from structured oracle",
           "source_dataset_sha256": sha(dataset), "application_output": output}
    directory = ROOT / "eval/results/captures" / uuid4().hex
    directory.mkdir(parents=True)
    path = directory / "rule-replay.jsonl"
    path.write_text(json.dumps(sanitize(row), ensure_ascii=False) + "\n", encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
