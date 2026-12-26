import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from eval.judge.recorded import JUDGE_MODEL, load_captures


@pytest.mark.parametrize("configured_model", [None, "synthetic-independent-judge"])
def test_recorded_tests_import_without_optional_judge_dependencies(configured_model):
    env = dict(os.environ)
    env.pop("HM_JUDGE_MODEL", None)
    if configured_model is not None:
        env["HM_JUDGE_MODEL"] = configured_model
    script = """
import importlib
import sys
sys.modules['deepeval'] = None
from eval.judge.recorded import JUDGE_MODEL
assert JUDGE_MODEL == sys.argv[1]
importlib.import_module('tests.unit.test_recorded_judge_contract')
importlib.import_module('tests.eval.test_recorded_judge')
assert 'eval.judge.model' not in sys.modules
"""
    result = subprocess.run(
        [sys.executable, "-c", script, configured_model or "gemini-3.5-flash-lite"],
        cwd=Path(__file__).resolve().parents[2], env=env,
        capture_output=True, text=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("change", [{"generator_model": JUDGE_MODEL}, {"trace_id": ""},
                                     {"retrieval_context": []}, {"expected_output": ""}])
def test_incomplete_or_self_judged_evidence_is_rejected(tmp_path, change):
    row = {"id": "synthetic-capture", "generator_model": "different-generator", "trace_id": "synthetic-trace",
           "provenance_status": "synthetic", "input": "question", "actual_output": "answer",
           "expected_output": "oracle", "retrieval_context": ["source"]}
    path = tmp_path / "captures.jsonl"
    path.write_text(json.dumps({**row, **change}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_captures(path)
