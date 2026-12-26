"""Shared chat interpretation must not dispatch twice for copilot + find."""
import importlib.util
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location(
    "consultation_cache", Path(__file__).resolve().parents[2] / "sale_ai/ai/consultation_cache.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_concurrent_poll_and_find_share_one_pending_analysis():
    cache = module.ConsultationCache(workers=1)
    started = threading.Event()
    release = threading.Event()
    calls = []

    def analyze(snapshot):
        calls.append(snapshot)
        started.set()
        assert release.wait(timeout=5)
        return {"criteria": {"budget_max": 3_000_000_000}}

    snapshot = [{"seq": 1, "role": "customer", "text": "3 tỷ"}]
    try:
        future, reused = cache.get("owned-conversation", snapshot, analyze)
        assert not reused and started.wait(timeout=5)
        with ThreadPoolExecutor(max_workers=8) as clients:
            others = list(clients.map(lambda _: cache.get("owned-conversation", snapshot, analyze), range(20)))
        assert all(other is future and reused for other, reused in others)
        release.set()
        assert future.result(timeout=5)["criteria"]["budget_max"] == 3_000_000_000
        assert len(calls) == 1
        assert cache.get("owned-conversation", snapshot, analyze) == (future, True)
    finally:
        release.set()
        cache.close()


def test_changed_message_and_different_conversation_do_not_reuse_old_criteria():
    cache = module.ConsultationCache()
    calls = []

    def analyze(snapshot):
        calls.append(snapshot)
        return snapshot[-1]["text"]

    try:
        before = [{"seq": 1, "text": "3 tỷ"}]
        after = [*before, {"seq": 2, "text": "5 tỷ"}]
        assert cache.get("one", before, analyze)[0].result(timeout=5) == "3 tỷ"
        assert cache.get("one", after, analyze)[0].result(timeout=5) == "5 tỷ"
        assert cache.get("two", after, analyze)[0].result(timeout=5) == "5 tỷ"
        assert len(calls) == 3
    finally:
        cache.close()


def test_capacity_refuses_new_analysis_but_keeps_existing_request_reusable():
    cache = module.ConsultationCache(workers=1)
    release = threading.Event()
    try:
        future, _ = cache.get("one", [{"text": "waiting"}], lambda _: release.wait(timeout=5))
        assert cache.get("one", [{"text": "waiting"}], lambda _: False) == (future, True)
        with pytest.raises(module.AnalysisBusyError):
            cache.get("two", [{"text": "different"}], lambda _: True)
    finally:
        release.set()
        cache.close()


def test_failed_snapshot_is_not_automatically_dispatched_again():
    cache = module.ConsultationCache()
    calls = []

    def broken(snapshot):
        calls.append(snapshot)
        raise RuntimeError("provider failure")

    try:
        future, _ = cache.get("one", [{"text": "same"}], broken)
        with pytest.raises(RuntimeError):
            future.result(timeout=5)
        assert cache.get("one", [{"text": "same"}], broken) == (future, True)
        assert len(calls) == 1
    finally:
        cache.close()


def test_copilot_combines_extraction_and_advice_in_one_structured_call(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
    from ai import copilot

    calls = []
    analysis = copilot.ConsultationAnalysis(
        criteria=copilot.CriteriaSnapshot(budget_max=3_000_000_000, bedrooms_min=2),
        advice=copilot.AdviceResult(ready_to_search=True, note="Đã có nhu cầu cơ bản"),
    )

    def invoke(schema, system, user):
        calls.append((schema, user))
        return analysis

    monkeypatch.setattr(copilot, "_invoke_structured", invoke)
    monkeypatch.setattr(copilot, "catalog_districts", lambda: [])
    monkeypatch.setattr(copilot, "extract_criteria", lambda _: SimpleNamespace(
        budget_max=3_000_000_000, bedrooms_min=2, bedrooms_hard=True))
    monkeypatch.setattr(copilot, "feasibility_check", lambda _: {"matches": 3, "summary": {}, "relax_options": []})
    result = copilot._analyze_llm(
        [{"role": "customer", "text": "Cần 2 phòng ngủ, tối đa 3 tỷ"}], {"keep": []})
    assert result["mode"] == "llm" and result["criteria"]["budget_max"] == 3_000_000_000
    assert len(calls) == 1 and calls[0][0] is copilot.ConsultationAnalysis


def test_actual_structured_wrapper_accepts_schema_class_without_serializing_it(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
    from ai import copilot

    from ai_ops import runtime

    spans = []
    calls = []

    @contextmanager
    def span(operation, attributes=None, **kwargs):
        spans.append((operation, attributes))
        yield {}

    expected = copilot.ConsultationAnalysis(
        criteria=copilot.CriteriaSnapshot(budget_max=3_000_000_000, bedrooms_min=2),
        advice=copilot.AdviceResult(ready_to_search=True),
    )

    class Model:
        def with_structured_output(self, schema, **kwargs):
            assert schema is copilot.ConsultationAnalysis
            return self

        def invoke(self, messages):
            calls.append(messages)
            return expected

    monkeypatch.setattr(runtime, "span", span)
    monkeypatch.setattr(copilot, "get_llm", lambda: Model())
    result = copilot._invoke_structured(copilot.ConsultationAnalysis, "system", "customer")
    assert result is expected
    assert len(calls) == 1
    assert spans == [("copilot.structured", {"input": []})]


def test_find_reuses_copilot_analysis_but_refreshes_real_inventory(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
    from backend import bridge

    calls = []
    retrievals = []
    cache = bridge.ConsultationCache(workers=1)

    @contextmanager
    def span(*args, **kwargs):
        yield {}

    monkeypatch.setattr(bridge, "_analysis_cache", cache)
    monkeypatch.setattr(bridge.runtime, "span", span)
    monkeypatch.setattr(bridge.runtime, "current_trace", lambda: "analysis-trace")
    monkeypatch.setattr(bridge, "analyze_conversation", lambda messages: calls.append(messages) or {
        "mode": "llm", "criteria": {"budget_max": 3_000_000_000, "bedrooms_min": 2}, "status": "done"})
    monkeypatch.setattr(bridge, "retrieve", lambda criteria, query: retrievals.append(criteria) or {
        "no_match": False, "recommendations": [{"apartment": {"id": "174047887"}}]})
    monkeypatch.setattr(bridge, "resolve_unit_refs", lambda _: {"units": [], "missing": []})
    messages = [{"seq": 1, "role": "customer", "text": "Cần 2 phòng ngủ, 3 tỷ"}]
    try:
        bridge.copilot(bridge.CopilotRequest(conversation_id="one", messages=messages))
        first = bridge._find(bridge.FindRequest(conversation_id="one", messages=messages))
        second = bridge._find(bridge.FindRequest(conversation_id="one", messages=messages))
        assert first["chat_analysis_reused"] and second["chat_analysis_reused"]
        assert first["analysis_trace_id"] == "analysis-trace"
        assert len(calls) == 1 and len(retrievals) == 2
        changed = [*messages, {"seq": 2, "role": "customer", "text": "Đổi thành 5 tỷ"}]
        bridge._find(bridge.FindRequest(conversation_id="one", messages=changed))
        assert len(calls) == 2
    finally:
        cache.close()


def test_repeated_embedding_query_reuses_vector_and_model_change_invalidates(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
    from ai import embeddings

    cache = module.ConsultationCache()
    settings = SimpleNamespace(embedding_model="model-one", embedding_dim=2)
    calls = []
    monkeypatch.setattr(embeddings, "_query_cache", cache)
    monkeypatch.setattr(embeddings, "get_settings", lambda: settings)
    monkeypatch.setattr(embeddings, "_embed", lambda texts, task: calls.append((texts, task)) or [[1.0, 0.0]])
    try:
        first = embeddings.embed_query("gần công viên")
        first[0] = 99  # Caller mutation must not change the cached vector.
        assert embeddings.embed_query("gần công viên") == [1.0, 0.0]
        assert len(calls) == 1
        settings.embedding_model = "model-two"
        embeddings.embed_query("gần công viên")
        assert len(calls) == 2
    finally:
        cache.close()
