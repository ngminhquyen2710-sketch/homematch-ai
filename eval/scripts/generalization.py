"""Separate, closed-world extraction contract; never changes golden scorer 2.0."""
import json
from pathlib import Path

from eval.scripts.contracts import fields_score, retained_requirement, valid_profile, validate_cases
from eval.scripts.harness import sha
from src.models.schemas import Profile

VERSION = "generalization-1.0"
FILTER_FIELDS = (
    "budget", "budget_basis", "budget_limit", "property_price_cap", "bedrooms", "property_type", "min_storeys",
    "districts", "min_area", "project_ids", "min_floor", "max_floor", "balcony",
    "must_amenities", "preferences", "loan_requested", "cash", "annual_rate_pct", "months",
)


def validate_generalization(cases: list[dict]) -> None:
    """Reject incomplete oracles before any provider dispatch."""
    validate_cases(cases)
    for case in cases:
        expected = case.get("expected", {})
        if set(expected) != set(FILTER_FIELDS):
            raise ValueError(f"{case['id']}: expected must cover every supported filter/finance field")
        Profile.model_validate(expected)
        if case.get("expected_intent") != "EXTRACT":
            raise ValueError(f"{case['id']}: this lane evaluates extraction only")
        if not case.get("family_id") or not case.get("phenomena") or not case.get("category"):
            raise ValueError(f"{case['id']}: missing family/category/phenomena")
        if case.get("review_status") != "approved" or not case.get("reviewer") or not case.get("reviewed_at"):
            raise ValueError(f"{case['id']}: human oracle review is required")


def score(case: dict, output: dict) -> tuple[float, bool, str]:
    """Score both missing requirements and added constraints, plus retained notes."""
    profile = valid_profile(output)
    if profile is None or "extract" not in output.get("route_path", []) or "manual" in output.get("route_path", []):
        return 0.0, False, "No successful extraction"
    expected = case["expected"]
    _, exact = fields_score(expected, output)
    wrong = [field for field, value in expected.items()
             if field not in profile or (profile.get(field) != value and not (
                 isinstance(value, list) and isinstance(profile.get(field), list)
                 and set(value) == set(profile[field])))]
    notes = profile.get("unknown", []) + profile.get("unresolved_hard", [])
    note_checks = [retained_requirement(item, notes) for item in case.get("unsupported_expectations", [])]
    count = len(expected) + len(note_checks)
    value = (len(expected) - len(wrong) + sum(note_checks)) / count
    return value, exact and all(note_checks), f"Wrong fields: {', '.join(wrong) or 'none'}; retained requirements: {sum(note_checks)}/{len(note_checks)}"


def case_text(case: dict) -> str:
    """Canonical full input for duplicate checks; preserves accents and polarity."""
    from eval.scripts.contracts import normalized

    turns = case.get("conversation") or case.get("turns") or case.get("multi_turn")
    if turns:
        text = "\n".join(turn if isinstance(turn, str) else
                         turn.get("text") or turn.get("content") or turn.get("input") or "" for turn in turns)
    else:
        text = case.get("transcript") or case.get("input") or ""
    return normalized(text)


def seal_holdout(dataset: Path, development: list[Path], destination: Path) -> dict:
    """Freeze reviewed cases; reject known inputs/families and accidental overwrite."""
    cases = json.loads(dataset.read_text(encoding="utf-8-sig"))
    validate_generalization(cases)
    known_text, known_families, known_ids = set(), set(), set()
    development_hashes = {}
    for path in development:
        development_hashes[str(path)] = sha(path)
        for case in json.loads(path.read_text(encoding="utf-8-sig")):
            known_text.add(case_text(case))
            known_ids.add(case["id"])
            known_families.add(case.get("family_id", case["id"]))
    seen = set()
    for case in cases:
        text = case_text(case)
        ancestry = set(case.get("source_family_ids", [])) | {case["family_id"]}
        if text in seen or text in known_text or ancestry & known_families or case["id"] in known_ids:
            raise ValueError(f"{case['id']}: duplicate or development-family leakage")
        seen.add(text)
    payload = {
        "schema_version": 1, "scorer_version": VERSION, "dataset_sha256": sha(dataset),
        "case_count": len(cases), "development_sha256": development_hashes,
        "reviewers": sorted({case["reviewer"] for case in cases}),
        "scope": "synthetic reviewed holdout; independent authorship and semantic separation require human attestation",
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as target:
        target.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return payload


def check_seal(dataset: Path, seal: Path) -> None:
    manifest = json.loads(seal.read_text(encoding="utf-8"))
    if manifest.get("dataset_sha256") != sha(dataset) or manifest.get("scorer_version") != VERSION:
        raise ValueError("Holdout data or scorer changed after review/freeze")
    cases = json.loads(dataset.read_text(encoding="utf-8-sig"))
    validate_generalization(cases)
    if len(cases) != manifest.get("case_count"):
        raise ValueError("Holdout case count differs from seal")
