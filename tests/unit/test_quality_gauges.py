"""Measurement regressions: broken evidence and missing coverage must stay visible."""
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx
import pytest

from eval.quality.budget import BudgetStopped, RequestBudget, budget_lock, transport_budget
from eval.quality.judge import batches, response_contract, validate_verdict
from eval.quality.metrics import aggregate, retrieval_metrics


def test_budget_counts_failed_attempt_and_stops_further_requests():
    budget = RequestBudget(50)
    event = budget.reserve("api.mistral.ai")
    budget.finish(event, 429)
    with pytest.raises(BudgetStopped):
        budget.reserve("generativelanguage.googleapis.com")
    assert budget.summary()["requests_used"] == 1
    assert budget.summary()["events"][0]["status"] == "ERROR"


def test_resumed_budget_retains_failed_attempt_and_remaining_cap():
    previous = RequestBudget(2, clock=lambda: 0, sleep=lambda _: None)
    event = previous.reserve("api.mistral.ai")
    previous.finish(event, 429)
    resumed = RequestBudget(2, clock=lambda: 61, sleep=lambda _: None, prior_events=previous.events)
    second = resumed.reserve("generativelanguage.googleapis.com")
    assert second["attempt"] == 2
    assert resumed.events[0]["status"] == "ERROR"
    with pytest.raises(BudgetStopped):
        resumed.reserve("api.mistral.ai")


def test_provider_retry_delay_and_daily_limit_do_not_create_hidden_retries():
    budget = RequestBudget(50, clock=lambda: 0)
    event = budget.reserve("generativelanguage.googleapis.com")
    response = httpx.Response(429, json={"error": {"details": [
        {"retryDelay": "50000s"}, {"violations": [{"quotaId": "RequestsPerDay", "quotaValue": "500", "private": "omit"}]}]}})
    budget.finish(event, 429, response=response)
    resumed = RequestBudget(50, clock=lambda: 60, prior_events=budget.events)
    with pytest.raises(BudgetStopped, match="retry delay"):
        resumed.reserve("generativelanguage.googleapis.com")
    assert len(resumed.events) == 1
    assert resumed.events[0]["quota_limits"] == [{"quotaId": "RequestsPerDay", "quotaValue": "500"}]


def test_parallel_resume_cannot_own_the_same_request_ledger(tmp_path):
    path = tmp_path / "lock"
    with budget_lock(path):
        with pytest.raises(BudgetStopped):
            with budget_lock(path):
                pass
    with budget_lock(path):
        pass


def test_concurrent_reservations_obey_rolling_ten_rpm_and_global_cap():
    now = [0.0]
    budget = RequestBudget(12, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    with ThreadPoolExecutor(max_workers=4) as pool:
        events = list(pool.map(lambda _: budget.reserve("test"), range(12)))
    starts = sorted(e["started_monotonic"] for e in events)
    assert all(sum(start <= other < start + 60 for other in starts) <= 10 for start in starts)
    with pytest.raises(BudgetStopped):
        budget.reserve("test")
    assert len(budget.events) == 12


def test_transport_attempts_charge_each_sdk_retry_and_deny_unknown_hosts():
    budget = RequestBudget(2, clock=lambda: 0, sleep=lambda _: None)
    def send(self, request):
        return httpx.Response(200, json={"ok": True}, request=request)
    with patch.object(httpx.HTTPTransport, "handle_request", send), transport_budget(budget), httpx.Client() as client:
        client.get("https://api.groq.com/openai/v1/models")
        client.get("https://api.groq.com/openai/v1/models")
        with pytest.raises(BudgetStopped):
            client.get("https://api.groq.com/openai/v1/models")
        with pytest.raises(BudgetStopped):
            client.get("https://unapproved.example")
    assert len(budget.events) == 2


@pytest.mark.parametrize("limit,rpm", [(101, 10), (50, 15), (0, 10)])
def test_unsafe_budget_configuration_is_rejected(limit, rpm):
    with pytest.raises(ValueError):
        RequestBudget(limit, rpm)


def fixture_case():
    return {"id": "case", "input": "2 bedrooms", "actual_output": "A has two bedrooms.", "cards": [],
            "retrieval_context": ["A has two bedrooms", "Unrelated unit"],
            "reference_facts": ["A has two bedrooms"], "reference_action": "Recommend A"}


def verdict():
    return {"id": "case", "statements": [{"text": "A has two bedrooms.", "relevant": True, "reason": "addresses input"}],
            "claims": [{"text": "A has two bedrooms", "supported": True, "sources": [0], "reason": "source 0"}],
            "contexts": [{"index": 1, "relevant": False, "reason": "noise"}, {"index": 0, "relevant": True, "reason": "A"}],
            "reference_facts": [{"index": 0, "supported": True, "sources": [0], "reason": "A"}],
            "action_satisfied": True, "action_reason": "A recommended"}


def test_judge_order_is_normalized_and_unsupported_claim_reduces_faithfulness():
    row = verdict()
    row["claims"].append({"text": "Guaranteed discount", "supported": False, "sources": [], "reason": "not in context"})
    scored = validate_verdict(json.dumps({"results": [row]}), [fixture_case()])[0]["scores"]
    assert scored["faithfulness"] == .5
    assert scored["contextual_precision"] == 1
    assert scored["contextual_recall"] == 1


@pytest.mark.parametrize("field", ["contexts", "reference_facts"])
def test_provider_contract_rejects_incomplete_evidence_before_scoring(field):
    payload = {"results": [verdict()]}
    contract = response_contract([fixture_case()])
    contract.model_validate(payload)
    payload["results"][0][field].pop()
    with pytest.raises(ValueError):
        contract.model_validate(payload)


def test_provider_contract_allows_no_reference_facts_without_inventing_evidence():
    case = {**fixture_case(), "reference_facts": []}
    row = {**verdict(), "reference_facts": []}
    response_contract([case]).model_validate({"results": [row]})
    assert len(list(batches([case, case]))) == 2


def test_empty_retrieval_contract_cannot_claim_source_support():
    case = {**fixture_case(), "retrieval_context": []}
    row = verdict()
    row["contexts"] = []
    for item in [*row["claims"], *row["reference_facts"]]:
        item.update(supported=False, sources=[])
    contract = response_contract([case])
    contract.model_validate({"results": [row]})
    row["claims"][0]["supported"] = True
    with pytest.raises(ValueError):
        contract.model_validate({"results": [row]})


@pytest.mark.parametrize("field", ["claims", "reference_facts"])
def test_provider_contract_requires_citations_for_supported_verdicts(field):
    row = verdict()
    row[field][0]["sources"] = []
    with pytest.raises(ValueError):
        response_contract([fixture_case()]).model_validate({"results": [row]})


@pytest.mark.parametrize("change", ["missing_case", "duplicate", "missing_context", "bad_source", "support_without_source"])
def test_bad_judge_evidence_cannot_receive_credit(change):
    row = verdict()
    rows = [row]
    if change == "missing_case":
        row["id"] = "unknown"
    elif change == "duplicate":
        rows.append(row)
    elif change == "missing_context":
        row["contexts"] = row["contexts"][:1]
    elif change == "bad_source":
        row["claims"][0]["sources"] = [20]
    else:
        row["claims"][0]["sources"] = []
    with pytest.raises(ValueError):
        validate_verdict(json.dumps({"results": rows}), [fixture_case()])


def test_batch_split_preserves_cases_and_refuses_truncation():
    cases = [{"id": str(i), "text": "x" * 40} for i in range(7)]
    result = list(batches(cases, max_cases=5, max_chars=150))
    assert [case for group in result for case in group] == cases
    assert len(result) > 1
    with pytest.raises(ValueError):
        list(batches(cases, max_chars=20))


def test_real_retrieval_oracle_catches_duplicates_stale_facts_and_hard_failure():
    inventory = [{"id": "A", "version": 1, "price": 100, "bedrooms": 2, "area": 50, "floor": 2,
                  "district": "x", "published": True, "archived": False, "availability": "AVAILABLE"},
                 {"id": "B", "version": 1, "price": 200, "bedrooms": 2, "area": 50, "floor": 2,
                  "district": "x", "published": True, "archived": False, "availability": "AVAILABLE"}]
    actual = [inventory[0], {**inventory[0], "version": 2}, inventory[1]]
    result = retrieval_metrics(actual, ["A"], inventory, {"hard": [{"field": "price", "operator": "LTE", "value": 100}]})
    assert result["precision_at_k"] == pytest.approx(1 / 3)
    assert result["recall_at_k"] == 1
    assert result["hard_violation_count"] == result["stale_evidence_count"] == result["duplicates"] == 1


def test_empty_reference_is_not_automatically_perfect_precision_and_missing_judgments_not_green():
    result = retrieval_metrics([], [], [], {})
    assert result["precision_at_k"] is None and result["recall_at_k"] is None
    assert result["no_match_correct"]
    report = aggregate([{"faithfulness": 1}, {"faithfulness": None}], ["faithfulness"], planned=10)
    assert report["metrics"]["faithfulness"]["scored"] == 1
    assert report["planned"] == 10


def test_false_positive_for_no_match_case_is_zero_precision():
    unit = {"id": "A", "version": 1, "price": 1, "bedrooms": 2, "area": 50, "floor": 2,
            "district": "x", "published": True, "archived": False, "availability": "AVAILABLE"}
    result = retrieval_metrics([unit], [], [unit], {})
    assert result["precision_at_k"] == 0
    assert result["recall_at_k"] is None
    assert not result["no_match_correct"]
