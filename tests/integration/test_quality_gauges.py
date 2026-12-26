"""Real SQL retrieval capture; no provider is permitted in this fixture."""
import json

from eval.quality.judge import validate_verdict
from eval.quality.runner import run
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401, F811


def test_offline_gauge_executes_production_sql_and_exposes_actual_misses(pilot_database, tmp_path):  # noqa: F811
    directory, summary = run(pilot_database.migration_url.replace("postgresql://", "postgresql+psycopg://"),
                             mode="offline", case_limit=14, results_dir=tmp_path / "reports")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["budget"]["requests_used"] == 0
    assert summary["captured_cases"] == 14 and summary["judged_cases"] == 0
    assert not summary["complete"]
    assert not summary["errors"]
    assert [row["id"] for row in summary["reference_mapping_errors"]] == ["missing-project"]
    assert summary["rag_reference"]["rows"] == 13
    assert summary["hard_violations_reference"] == summary["stale_evidence_reference"] == 0
    assert summary["hard_violations_actual"] > 0
    assert summary["extraction_exact_rate"] < 1
    assert summary["semantic_executions"] == 0
    assert summary["ai"]["metrics"]["faithfulness"]["mean"] is None
    html = (directory / "report.html").read_text(encoding="utf-8")
    assert "Incomplete measurement" in html and "Not measured" in html
    captures = [json.loads(line) for line in (directory / "captures.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all(c["exact_generation_context"] == "\n".join(c["retrieval_context"]) for c in captures)
    assert len(summary["reference_rank_checks"]) == 1
    assert summary["reference_rank_checks"][0]["actual_first"] == "HOUSE-B"


def test_recorded_scoring_reports_nonperfect_judgments_and_batch_disagreement(pilot_database, tmp_path, monkeypatch):  # noqa: F811
    directory, _ = run(pilot_database.migration_url.replace("postgresql://", "postgresql+psycopg://"),
                       mode="offline", case_limit=10, results_dir=tmp_path / "captures")
    def fake_judge(cases, key):
        verdicts = []
        for case in cases:
            count = len(case["retrieval_context"])
            verdicts.append({"id": case["id"],
                             "statements": [{"text": "Fixture statement", "relevant": True, "reason": "fixture"}],
                             "claims": [{"text": "Supported fixture fact", "supported": bool(count), "sources": [0] if count else [], "reason": "fixture"},
                                        {"text": "Unsupported fixture claim", "supported": len(cases) == 1 and bool(count),
                                         "sources": [0] if len(cases) == 1 and count else [], "reason": "fixture"}],
                             "contexts": [{"index": i, "relevant": i == 0, "reason": "fixture"} for i in range(count)],
                             "reference_facts": [{"index": i, "supported": False, "sources": [], "reason": "fixture"}
                                                 for i in range(len(case["reference_facts"]))],
                             "action_satisfied": False, "action_reason": "fixture"})
        return validate_verdict(json.dumps({"results": verdicts}), cases)
    monkeypatch.setenv("GEMINI_API_KEY", "offline-fixture-not-a-key")
    monkeypatch.setattr("eval.quality.runner.judge_batch", fake_judge)
    scored_dir, summary = run(mode="recorded", captures_file=directory / "captures.jsonl", results_dir=tmp_path / "scored")
    assert summary["complete"] and summary["judged_cases"] == 10
    assert summary["ai"]["metrics"]["faithfulness"]["mean"] == .5
    assert summary["ai"]["metrics"]["task_completion"]["mean"] == 0
    assert summary["batching_review_required"]
    assert (scored_dir / "calibration.json").is_file()
