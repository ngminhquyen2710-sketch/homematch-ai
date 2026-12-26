"""Explicit denominators; undefined metrics remain null, never perfect scores."""
import math
from statistics import mean

from src.models.search_contract import SearchCriteria, assess


def retrieval_metrics(actual, expected, inventory, criteria, *, grades=None, k=3):
    ids = [row["id"] for row in actual[:k]]
    unique = list(dict.fromkeys(ids))
    relevant = set(expected)
    hits = set(unique) & relevant
    source = {row["id"]: row for row in inventory}
    normalized = SearchCriteria.model_validate(criteria)
    invalid, stale = [], []
    for row in actual[:k]:
        canonical = source.get(row["id"])
        if canonical is None or not assess(canonical, normalized)["eligible"]:
            invalid.append(row["id"])
        if canonical is None or row.get("version") != canonical["version"] or any(
                row.get(field) != canonical.get(field) for field in ("price", "bedrooms", "area", "floor", "district")):
            stale.append(row["id"])
    ndcg = None
    if grades is not None and any(value > 0 for value in grades.values()):
        def dcg(values):
            return sum((2 ** value - 1) / math.log2(index + 2) for index, value in enumerate(values))
        ndcg = dcg([grades.get(i, 0) for i in unique]) / dcg(sorted(grades.values(), reverse=True)[:k])
    return {"actual_ids": ids, "expected_ids": sorted(relevant), "k": k,
            "precision_at_k": len(hits) / len(ids) if ids else None,
            "recall_at_k": len(hits) / len(relevant) if relevant else None,
            "ndcg_at_k": ndcg, "duplicates": len(ids) - len(unique), "returned_count": len(ids),
            "no_match_correct": not ids if not relevant else bool(ids),
            "hard_violation_count": len(invalid), "hard_violation_rate": len(invalid) / len(ids) if ids else None,
            "stale_evidence_count": len(stale), "hard_violation_ids": invalid, "stale_evidence_ids": stale}


def card_accuracy(cards, inventory):
    by_id = {row["id"]: row for row in inventory}
    wrong = []
    for card in cards:
        row = by_id.get(card.get("id"))
        if row is None or any(card.get(key) != row.get(source) for key, source in (
                ("price", "price"), ("bedrooms", "bedrooms"), ("area_m2", "area"))):
            wrong.append(card.get("id"))
    return {"cards": len(cards), "incorrect_card_ids": wrong,
            "factual_accuracy": (len(cards) - len(wrong)) / len(cards) if cards else None}


def ai_scores(verdict):
    statements, claims = verdict["statements"], verdict["claims"]
    contexts, facts = verdict["contexts"], verdict["reference_facts"]
    relevant = [row["relevant"] for row in contexts]
    # Ranked-context average precision, distinct from property-ID precision@k.
    positions = [sum(relevant[:i + 1]) / (i + 1) for i, hit in enumerate(relevant) if hit]
    return {"answer_relevancy": mean(row["relevant"] for row in statements) if statements else None,
            "faithfulness": mean(row["supported"] for row in claims) if claims else None,
            "contextual_precision": mean(positions) if positions else 0.0 if contexts else None,
            "contextual_recall": mean(row["supported"] for row in facts) if facts else None,
            "task_completion": float(verdict["action_satisfied"])}


def aggregate(rows, keys, *, thresholds=None, planned=None):
    thresholds = thresholds or {}
    metrics = {}
    for key in keys:
        values = [row[key] for row in rows if row.get(key) is not None]
        metrics[key] = {"mean": mean(values) if values else None, "minimum": min(values) if values else None,
                        "scored": len(values), "threshold": thresholds.get(key),
                        "threshold_pass_rate": mean(v >= thresholds[key] for v in values)
                        if values and key in thresholds else None}
    return {"planned": planned if planned is not None else len(rows), "rows": len(rows), "metrics": metrics}
