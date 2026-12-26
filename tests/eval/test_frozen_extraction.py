"""Repeat the frozen extraction gate with bounded calls and immutable evidence."""
import json
import os
from pathlib import Path

import pytest

from eval.scripts.execution import invoke_case
from eval.scripts.harness import ROOT, run_benchmark
from eval.scripts.isolated import DISPATCH, setup_isolated_environment
from eval.scripts.run_eval import score


@pytest.mark.live
@pytest.mark.slow
def test_frozen_extraction_gate(monkeypatch):
    from eval.scripts.provider_guard import preflight
    from src.agent import nodes

    # The synthetic adapter temporarily replaces graph dependencies. Restore
    # them even when a failed gate is followed by another test in this process.
    for name in ("db", "reserve", "client", "eligible", "recommendation_candidates", "blockers", "ranked"):
        monkeypatch.setattr(nodes, name, getattr(nodes, name))
    import ai_ops.runtime as runtime

    monkeypatch.setattr(runtime, "emit", runtime.emit)
    max_calls = int(os.getenv("HM_FROZEN_EVAL_MAX_CALLS", "160"))
    if not 1 <= max_calls <= 160:
        raise ValueError("Frozen evaluation allows 1–160 provider requests")
    setup_isolated_environment(max_calls=max_calls, request_interval=6.1)

    def bounded_preflight():
        if not nodes.reserve(1):
            return "No provider allowance"
        return preflight()

    code, directory, _ = run_benchmark(
        "golden",
        Path(os.getenv("HM_FROZEN_EVAL_DATASET") or ROOT / "eval/datasets/golden_dataset.json"),
        invoke_case,
        score,
        results_dir=Path(os.getenv("HM_FROZEN_EVAL_RESULTS") or ROOT / "eval/results/frozen-validation"),
        preflight=bounded_preflight,
        runs=int(os.getenv("HM_FROZEN_EVAL_RUNS", "2")),
        extra_sources=[Path(__file__)],
    )
    (directory / "dispatch.json").write_text(json.dumps(DISPATCH, indent=2) + "\n", encoding="utf-8")
    print(f"Frozen extraction evidence: {directory}; exit {code}")
    assert code == 0, f"Frozen extraction gate failed (exit {code}); inspect {directory}"
