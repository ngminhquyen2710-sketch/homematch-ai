import json

import pytest

from eval.scripts.harness import run_benchmark, sanitize, summarize


@pytest.fixture
def dataset(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([{"id": "one", "input": "tìm nhà", "expected": {"budget": 1}}]), encoding="utf-8")
    return path


def run(dataset, tmp_path, **kwargs):
    return run_benchmark("contract-test", dataset, kwargs.pop("invoke", lambda case: {"mode": "AI_PROPOSAL"}),
                         kwargs.pop("score", lambda case, output: (1, True, "fixture")),
                         results_dir=tmp_path / "reports", **kwargs)


def test_unique_artifacts_and_invalid_attempt_preserves_latest_valid(dataset, tmp_path):
    code, first, report = run(dataset, tmp_path)
    assert code == 0 and report["reliability"]["pass_power_k"] == 1
    code, second, report = run(dataset, tmp_path, preflight=lambda: "unavailable")
    assert code == 2 and not report["run_valid"] and second != first
    index = json.loads((first.parent / "index.json").read_text())
    assert index == {"latest_valid": first.name, "latest_attempted": second.name}
    assert json.loads((first / "manifest.json").read_text())["dataset_sha256"]
    manifest = json.loads((first / "manifest.json").read_text())
    for path in ("src/agent/rules.py", "src/agent/money.py", "src/agent/consistency.py"):
        assert path in manifest["source_snapshot_sha256"]
        assert (first / "source_snapshot" / path).is_file()


@pytest.mark.parametrize("output", [{"provider_error": "503"}, {"mode": "DEGRADED"}])
def test_provider_or_application_failure_invalidates_run(dataset, tmp_path, output):
    code, directory, report = run(dataset, tmp_path, invoke=lambda case: output)
    assert code == 2 and not report["run_valid"]
    assert all(row["passed"] == 0 and row["completed"] == 0 for row in report["runs"])


def test_complete_low_quality_run_is_valid_but_nonzero(dataset, tmp_path):
    code, directory, report = run(dataset, tmp_path, score=lambda case, output: (.8, False, "partial"))
    assert code == 1 and report["run_valid"]
    assert report["runs"][0]["task_pass_rate"] == 0
    assert report["runs"][0]["completed_case_accuracy"] == .8


def test_redaction_preserves_diagnostic_shape():
    result = sanitize({"api_key": "never expose", "turns": ["gọi 0901234567"], "model": "test-model"})
    assert result == {"api_key": "[REDACTED]", "turns": ["gọi [SĐT]"], "model": "test-model"}


def test_redaction_does_not_corrupt_validated_fingerprints():
    digest = "a" * 20 + "012345678901" + "b" * 32
    data = {"dataset_sha256": digest, "source_snapshot_sha256": {"nodes.py": digest},
            "revision": "a" * 14 + "012345678901" + "b" * 14,
            "api_key": digest, "unvalidated_sha256": "gọi 0901234567"}
    masked = sanitize(data)
    assert masked["dataset_sha256"] == digest
    assert masked["source_snapshot_sha256"]["nodes.py"] == digest
    assert masked["revision"] == data["revision"]
    assert masked["api_key"] == "[REDACTED]"
    assert masked["unvalidated_sha256"] == "gọi [SĐT]"


def test_overrun_is_not_a_task_success(dataset, tmp_path):
    code, directory, report = run(dataset, tmp_path, max_case_seconds=1e-9)
    assert code == 2 and report["runs"][0]["task_pass_rate"] == 0


def test_incomplete_run_preserves_category_denominators():
    report = summarize([], 3, planned_categories={"on-topic": 2, "off-topic": 1})
    assert report["by_category"]["on-topic"]["not_executed"] == 2
    assert report["by_category"]["off-topic"]["completion_rate"] == 0
