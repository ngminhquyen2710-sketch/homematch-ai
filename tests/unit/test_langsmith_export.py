"""Verify redaction, policy, nesting and isolation without external dispatch."""

import json
import queue
from datetime import UTC, datetime

import pytest

from ai_ops import langsmith_export as exporter
from ai_ops import runtime


@pytest.fixture
def export_queue(monkeypatch):
    monkeypatch.setenv("HM_LANGSMITH_ENABLED", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-langsmith-key")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    pending = queue.Queue(maxsize=16)
    monkeypatch.setattr(exporter, "_queue", pending)
    monkeypatch.setattr(exporter, "_start_worker", lambda: None)
    monkeypatch.setattr(runtime, "collection_allowed", lambda: True)
    monkeypatch.setattr(runtime, "emit", lambda *args: None)
    return pending


def test_nested_export_is_sanitized_and_correlates_local_trace(export_queue):
    with runtime.span("job.analysis", {"content": "private transcript", "email": "private@example.com"}):
        local_id = runtime.current_trace()
        with runtime.span("provider.groq", {"model": "test-model"}) as detail:
            detail["output"] = {"content": "private answer", "phone": "0901234567"}
            detail["input_tokens"] = 10
    child, root = export_queue.get_nowait(), export_queue.get_nowait()
    assert child["parent_run_id"] == root["id"]
    assert child["trace_id"] == root["trace_id"] == root["id"]
    assert child["dotted_order"].startswith(root["dotted_order"] + ".")
    assert child["run_type"] == "llm"
    assert root["extra"]["metadata"]["hm_trace_id"] == local_id
    assert child["outputs"]["input_tokens"] == 10
    serialized = json.dumps([root, child], default=str)
    assert "private transcript" not in serialized
    assert "private answer" not in serialized
    assert "private@example.com" not in serialized
    assert "0901234567" not in serialized
    assert "FREE_TEXT_OMITTED" in serialized


def test_disabled_tenant_collection_never_exports(export_queue, monkeypatch):
    monkeypatch.setattr(runtime, "collection_allowed", lambda: False)
    with runtime.span("job.analysis"):
        with runtime.span("tool.retrieve"):
            pass
    assert export_queue.empty()


@pytest.mark.parametrize("variable,value", [
    ("HM_LANGSMITH_ENABLED", "false"), ("LANGSMITH_API_KEY", ""),
    ("LANGSMITH_TRACING", "true"), ("LANGCHAIN_TRACING_V2", "true"),
])
def test_explicit_opt_in_and_no_native_auto_tracing(export_queue, monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)
    with runtime.span("job.analysis"):
        pass
    assert export_queue.empty()


def test_error_export_does_not_expose_exception_message(export_queue):
    with pytest.raises(ValueError, match="sensitive"):
        with runtime.span("tool.retrieve"):
            raise ValueError("sensitive conversation details")
    record = export_queue.get_nowait()
    assert record["error"] == "ValueError"
    assert record["outputs"]["outcome"] == "ERROR"
    assert "sensitive" not in json.dumps(record, default=str)
    assert runtime.current_trace() is None


def test_queue_overflow_does_not_fail_business_operation(export_queue, monkeypatch):
    monkeypatch.setattr(exporter, "_queue", queue.Queue(maxsize=1))
    with runtime.span("job.analysis"):
        with runtime.span("tool.retrieve"):
            pass
    assert runtime.current_trace() is None


def test_sdk_accepts_completed_run_contract(export_queue, monkeypatch):
    from langsmith import Client

    client = Client(api_key="synthetic-key", auto_batch_tracing=False, omit_traced_runtime_info=True)
    sent = []
    monkeypatch.setattr(Client, "_create_run", lambda self, record, **kwargs: sent.append(record))
    now = datetime.now(UTC)
    run = exporter.begin("tool.retrieve", "sale-ai", "local-trace", "local-span", now)
    exporter.complete(run, {"input": {"count": 2}, "output": {"count": 1}}, "COMPLETED", now)
    client.create_run(**export_queue.get_nowait())
    assert sent[0]["parent_run_id"] is None
    assert sent[0]["session_name"] == run["project_name"]
    assert sent[0]["end_time"] == now
    assert sent[0]["extra"]["metadata"]["hm_trace_id"] == "local-trace"


def test_vendor_failure_is_discarded_without_sensitive_logs(export_queue, monkeypatch, caplog):
    from langsmith import Client

    def fail(*args, **kwargs):
        raise RuntimeError("sensitive vendor error")

    monkeypatch.setattr(Client, "create_run", fail)
    with runtime.span("job.analysis"):
        pass
    get = export_queue.get

    def once():
        if export_queue.empty():
            raise StopIteration
        return get()

    monkeypatch.setattr(export_queue, "get", once)
    with pytest.raises(StopIteration):
        exporter._write()
    assert export_queue.unfinished_tasks == 0
    assert "langsmith_export_failed" in caplog.text
    assert "sensitive vendor error" not in caplog.text
