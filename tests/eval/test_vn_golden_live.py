"""Opt-in execution of the 20-case Vietnamese pilot through the existing lane."""
import os
from pathlib import Path
from uuid import uuid4

import pytest


@pytest.mark.live
@pytest.mark.slow
def test_vn_golden_live(monkeypatch):
    import ai_ops.runtime as runtime
    from eval.scripts.vn_golden_eval import ROOT, run
    from src.agent import nodes

    for name in ("db", "reserve", "client", "eligible", "recommendation_candidates", "blockers", "ranked"):
        monkeypatch.setattr(nodes, name, getattr(nodes, name))
    monkeypatch.setattr(runtime, "emit", runtime.emit)
    code, directory, _ = run(
        ROOT / "eval/datasets/vn_golden_dataset.json",
        Path(os.getenv("HM_VN_EVAL_RESULTS") or ROOT / ("eval/results/vn-pilot-" + uuid4().hex[:8])),
        max_calls=int(os.getenv("HM_VN_EVAL_MAX_CALLS", "41")),
        case_ids=[value.strip() for value in os.getenv("HM_VN_EVAL_CASE_IDS", "").split(",") if value.strip()],
    )
    assert code == 0, f"Vietnamese pilot gate exit {code}; inspect {directory}"
