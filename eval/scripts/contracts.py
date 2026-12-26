"""Shared strict scoring. Partial scores are diagnostics, never automatic success."""
import re
import unicodedata

from src.models.schemas import Profile

SCORER_VERSION = "2.1"


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", str(text)).casefold().split())


def expected_fields(case):
    turns = case.get("turns") or []
    return (case.get("expected_final") or case.get("expected_profile") or case.get("expected")
            or (turns[-1].get("expected_profile") if turns else None) or {})


def validate_cases(cases):
    if not cases:
        raise ValueError("Dataset must not be empty")
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or not case.get("id") or case["id"] in ids:
            raise ValueError("Cases require unique IDs")
        ids.add(case["id"])
        if not any(case.get(key) for key in ("transcript", "input", "turns", "conversation", "multi_turn", "previous_text")):
            raise ValueError(f"{case['id']}: missing input")
        if not (expected_fields(case) or case.get("gold_constraints") or case.get("expected_behavior")
                or case.get("expected_route") or case.get("expected_mode") or case.get("expected_masked")
                or case.get("expected_intent") == "REJECT"
                or (case.get("expected_action") in ("ASK_CLARIFICATION", "DETECT_CONFLICT")
                    and (case.get("unresolved") or case.get("must_not_infer") or case.get("unsupported_expectations")))):
            raise ValueError(f"{case['id']}: missing ground truth")


def valid_profile(output):
    if (output.get("mode") != "AI_PROPOSAL" or output.get("error") or output.get("provider_error")
            or not isinstance(output.get("profile"), dict)):
        return None
    try:
        Profile.model_validate(output["profile"])
    except ValueError:
        return None
    return output["profile"]


def fields_score(expected, output):
    profile = valid_profile(output)
    if not expected or profile is None:
        return 0.0, False
    correct = 0
    for field, value in expected.items():
        actual = profile.get(field)
        equal = (set(value) == set(actual) if isinstance(value, list) and isinstance(actual, list)
                 else value == actual)
        correct += field in profile and equal
    score = correct / len(expected)
    return score, correct == len(expected)


def conflict_score(output):
    profile = valid_profile(output)
    if profile is None:
        return 0.0, False
    notes = normalized(" ".join(profile.get("unknown", []) + profile.get("unresolved_hard", [])))
    positive = bool(notes) and any(term in notes for term in ("mâu thuẫn", "xung đột", "conflict", "contradict"))
    return float(positive), positive


def contradiction_score(case, output):
    if case.get("expected_behavior") == "consistent_validator_error":
        # This oracle is explicitly a deterministic schema check, not a model test.
        try:
            Profile(min_floor=18, max_floor=12)
        except ValueError:
            return 1.0, True, "Deterministic invalid-floor schema rejection"
        return 0.0, False, "Invalid floor range accepted"
    if (case.get("expected_behavior") in ("flag_unresolved", "conflict_detected")
            or case.get("category") == "intra_turn_contradiction"):
        score, passed = conflict_score(output)
        profile = valid_profile(output) or {}
        for field in case.get("conflicted_fields", []):
            passed = passed and profile.get(field) in (None, [], "")
        score = float(passed)
        return score, passed, "Positive conflict evidence required; safe fallback is separate"
    expected = expected_fields(case)
    score, passed = fields_score(expected, output)
    turns = case.get("turns") or []
    needs_blocker = case.get("expected_blockers") or case.get("expected_blocker") or (turns and turns[-1].get("expected_blocker"))
    if needs_blocker:
        blocker = bool(output.get("blockers")) and not output.get("candidates")
        score = (score * len(expected) + float(blocker)) / (len(expected) + 1)
        passed = passed and blocker
    return score, passed, "Exact oracle fields and explicit blockers required"


# Profile fields encode their comparison semantics. Unsupported operators do not
# become supported merely because the scalar value is close to a requested one.
FIELD_SEMANTICS = {
    "budget": ("budget", "<="), "bedrooms": ("bedrooms", ">="),
    "area": ("min_area", ">="), "area_min": ("min_area", ">="),
    "min_area": ("min_area", ">="), "floor_min": ("min_floor", ">="),
    "floor_max": ("max_floor", "<="), "min_floor": ("min_floor", ">="),
    "max_floor": ("max_floor", "<="), "location": ("districts", "in"),
    "districts": ("districts", "in"), "project_ids": ("project_ids", "in"),
    "must_amenities": ("must_amenities", "contains"), "preferences": ("preferences", "contains"),
    "property_type": ("property_type", "=="), "loan_requested": ("loan_requested", "=="),
}


def constraint_matches(slot, spec, profile):
    if slot not in FIELD_SEMANTICS:
        return False
    field, operator = FIELD_SEMANTICS[slot]
    if spec.get("operator", operator) != operator or field not in profile:
        return False
    actual_hardness = "soft" if field == "preferences" else "hard"
    if spec.get("hardness", actual_hardness) != actual_hardness:
        return False
    expected, actual = spec["value"], profile[field]
    if isinstance(expected, list):
        return isinstance(actual, list) and set(expected) == set(actual)
    if isinstance(actual, list):
        return normalized(expected) in {normalized(value) for value in actual}
    return actual == expected


def retained_requirement(expectation, notes):
    """Alternatives name one requirement; all_of groups name separate requirements."""
    groups = expectation.get("all_of") or [expectation.get("any_of", [])]
    if not groups or any(not group for group in groups):
        return False
    for group in groups:
        matching = [note for note in notes if any(normalized(term) in normalized(note) for term in group)]
        if not matching:
            return False
        if expectation.get("polarity") == "exclude" and not any(
                re.search(r"không|đừng|loại trừ|tránh|exclude|not\b", normalized(note)) for note in matching):
            return False
    return True


def stress_score(case, output):
    profile = valid_profile(output)
    if profile is None:
        return 0.0, False, "No successful AI proposal; fallback does not complete clarification", []
    forbidden = []
    for rule in case.get("must_not_infer", []):
        slot, separator, value = rule.partition(":")
        actual = profile.get(slot.strip())
        if (separator and str(actual) == value.strip()) or (not separator and actual not in (None, [], "")):
            forbidden.append(rule)
    constraints = case.get("gold_constraints", {})
    checks = [constraint_matches(slot, spec, profile) for slot, spec in constraints.items()]
    expected = expected_fields(case)
    if expected:
        checks.append(fields_score(expected, output)[1])
    notes = profile.get("unknown", []) + profile.get("unresolved_hard", [])
    for item in case.get("unsupported_expectations", []):
        note_field = item.get("note_field")
        if note_field not in (None, "unknown", "unresolved_hard"):
            raise ValueError("Unsupported requirement note field")
        evidence = notes if note_field is None else list(profile.get(note_field, []))
        if item.get("fact_field"):
            if item["fact_field"] != "must_amenities":
                raise ValueError("Only mandatory amenity facts can supplement retained notes")
            evidence = [*evidence, *profile.get("must_amenities", [])]
        checks.append(retained_requirement(item, evidence))
    action = case.get("expected_action")
    if action == "DETECT_CONFLICT":
        action_ok = conflict_score(output)[1]
    elif action == "ASK_CLARIFICATION":
        # Positive unresolved evidence is required; an empty profile is insufficient.
        topics = case.get("clarification_topics", [])
        action_ok = bool(notes) and bool(case.get("unresolved") or case.get("must_not_infer"))
        if topics:
            action_ok = action_ok and all(retained_requirement({"any_of": topic}, notes) for topic in topics)
    else:
        action_ok = action in ("EXTRACT", "INFER")
    checks.append(action_ok)
    score = sum(checks) / len(checks)
    passed = all(checks) and not forbidden
    if forbidden:
        score = 0.0
    return score, passed, f"{sum(checks)}/{len(checks)} exact constraint/action checks", forbidden
