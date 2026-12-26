"""Validate captured application evidence before spending any judge quota."""
import json
from pathlib import Path

from eval.judge.config import JUDGE_MODEL
from eval.scripts.harness import sanitize


def load_captures(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not rows:
        raise ValueError("Recorded evidence must not be empty")
    ids = set()
    for row in rows:
        if not row.get("id") or row["id"] in ids:
            raise ValueError("Recorded cases require unique IDs")
        ids.add(row["id"])
        if not row.get("generator_model") or row["generator_model"] == JUDGE_MODEL:
            raise ValueError("Judge must differ from an identified generator")
        if not row.get("trace_id") or not row.get("provenance_status"):
            raise ValueError("Recorded cases need trace identity and explicit provenance status")
        if row.get("turns"):
            if not row.get("expected_outcome") or not any(turn.get("role") == "assistant" for turn in row["turns"]):
                raise ValueError("Conversation needs assistant output and a reviewed expected outcome")
        elif not all(row.get(key) for key in ("input", "actual_output", "expected_output", "retrieval_context")):
            raise ValueError("RAG evidence requires input, actual/expected answers and retrieved context")
    return sanitize(rows)
