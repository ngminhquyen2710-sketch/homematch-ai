from dataclasses import replace
from unittest.mock import Mock

import pytest

from src.api.routes import sale_ai
from src.core import database
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_staff_dashboard import env  # noqa: F401


def test_worker_output_keeps_property_identifiers_but_masks_contact_text():
    output = sale_ai.redact_output({
        "recommendations": [{"apartment": {"id": "174047887", "title": "Gọi 0901234567"}}],
        "conversation_id": "conversation-123456789",
        "explanation": "Liên hệ 0901234567 hoặc sale@example.com",
        "missing_unit_refs": ["999888777"],
        "transcript": "private raw transcript",
    })
    assert output["recommendations"][0]["apartment"]["id"] == "174047887"
    assert output["conversation_id"] == "conversation-123456789"
    assert "0901234567" not in output["explanation"]
    # chinh sach: chi che SDT va CCCD/CMND, khong che email/ten
    assert "sale@example.com" in output["explanation"]
    assert "0901234567" not in output["recommendations"][0]["apartment"]["title"]
    assert output["missing_unit_refs"] == ["999888777"]
    assert "transcript" not in output


def test_bridge_anonymous_admin_and_cross_owner_denied(env, monkeypatch):  # noqa: F811
    dispatch = Mock()
    monkeypatch.setattr(sale_ai, "dispatch", dispatch)
    created = env["customer"].post("/api/hm/customer/session", json={}).json()
    cid = created["conversation_id"]
    for name, status in (("anonymous", 401), ("admin", 403), ("sale_b", 403)):
        for action in ("copilot", "find", "find_relaxed"):
            payload = {"conversation_id": cid}
            if action == "find_relaxed":
                payload["criteria"] = {}
            assert env[name].post("/api/hm/sale-ai/" + action, json=payload).status_code == status
    dispatch.assert_not_called()


def test_bridge_loads_owned_messages_and_masks_pii(env, monkeypatch):  # noqa: F811
    created = env["customer"].post("/api/hm/customer/session", json={}).json()
    cid = created["conversation_id"]
    env["customer"].post(f"/api/hm/conversations/{cid}/messages", json={"client_message_id": "safe-1", "text": "Cần nhà, liên hệ 0901234567"})
    from src.core.database import db
    with db(write=True) as c:
        c.execute("UPDATE tickets SET assigned_sale='sale_a' WHERE id=(SELECT ticket_id FROM conversations WHERE id=%s)", (cid,))
    dispatch = Mock(return_value={"advice": {}})
    monkeypatch.setattr(sale_ai, "dispatch", dispatch)
    assert env["sale_a"].post("/api/hm/sale-ai/copilot", json={"conversation_id": cid}).status_code == 200
    assert dispatch.call_args.args[1]["messages"][0]["text"] == "Cần nhà, liên hệ [SĐT]"
    assert env["sale_a"].post("/api/hm/sale-ai/find", json={"conversation_id": cid, "messages": []}).status_code == 422
    assert env["sale_b"].post("/api/hm/sale-ai/copilot", json={"conversation_id": cid}).status_code == 403


@pytest.fixture(autouse=True)
def isolated_worker_boundary_database(pilot_database,monkeypatch):  # noqa: F811
    monkeypatch.setattr(database,'settings',replace(database.settings,database_url=pilot_database.migration_url,
                                                  migration_database_url='',tenant_enforcement=False))
