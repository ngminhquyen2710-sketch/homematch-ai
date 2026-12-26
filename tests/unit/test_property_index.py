from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks

from src.api.routes import staff
from src.models.staff import PropertyWrite
from src.services import property_index


def test_refresh_is_queued_only_after_successful_commit(monkeypatch):
    events = []

    @contextmanager
    def database(**kwargs):
        yield object()
        events.append("commit")

    monkeypatch.setattr(staff, "db", database)
    monkeypatch.setattr(staff, "require_role", lambda *args: None)
    monkeypatch.setattr(staff.inventory_service, "save", lambda *args: {"id": "P"})
    tasks = BackgroundTasks()
    body = PropertyWrite(id="P", price=1000000000, area=45, description="Nhà yên tĩnh.")
    assert staff.create_unit(body, object(), tasks, {"id": "admin"}) == {"id": "P"}
    assert events == ["commit"] and len(tasks.tasks) == 1
    assert tasks.tasks[0].args == ("P",)


def test_failed_commit_does_not_schedule_index(monkeypatch):
    @contextmanager
    def failed_database(**kwargs):
        yield object()
        raise RuntimeError("Commit failed")

    monkeypatch.setattr(staff, "db", failed_database)
    monkeypatch.setattr(staff, "require_role", lambda *args: None)
    monkeypatch.setattr(staff.inventory_service, "save", lambda *args: {"id": "P"})
    tasks = BackgroundTasks()
    body = PropertyWrite(id="P", price=1000000000, area=45)
    with pytest.raises(RuntimeError, match="Commit failed"):
        staff.create_unit(body, object(), tasks, {"id": "admin"})
    assert not tasks.tasks


def test_index_failure_does_not_undo_saved_property_or_log_provider_details(monkeypatch, caplog):
    monkeypatch.setattr(property_index, "settings", SimpleNamespace(sale_ai_token="test-service-token", sale_ai_url="http://worker.invalid", tenant_enforcement=False))

    def unavailable(*args, **kwargs):
        raise RuntimeError("private provider details")

    monkeypatch.setattr(property_index, "urlopen", unavailable)
    property_index.refresh_property_index("P")
    assert "property_index_refresh_failed" in caplog.text
    assert "private provider details" not in caplog.text


def test_main_matcher_uses_shared_description_index_and_scopes_returned_ids(monkeypatch):
    from src.agent import tools

    calls = []
    monkeypatch.setattr(property_index, "call_index_worker", lambda operation, body: calls.append((operation, body)) or {"scores": {"P": 0.8, "UNREQUESTED": 1.0}})
    assert tools.semantic_scores([{"id": "P", "version": 2}], ["yên tĩnh"]) == ({"P": 0.8}, "SEMANTIC")
    assert calls == [("semantic_scores", {"properties": [{"id": "P", "version": 2}], "query": "yên tĩnh"})]
