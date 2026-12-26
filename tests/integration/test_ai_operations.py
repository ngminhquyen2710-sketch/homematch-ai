from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from ai_ops import runtime
from src.core import database
from src.manage import manage_dev
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_staff_dashboard import create_conversation, project, unit
from tests.integration.test_staff_dashboard import env as staff_env

env = staff_env


@pytest.fixture(autouse=True)
def isolated_legacy_ai_operations(pilot_database,monkeypatch):  # noqa: F811
    from dataclasses import replace
    selected=replace(database.settings,database_url=pilot_database.migration_url,migration_database_url='',tenant_enforcement=False)
    monkeypatch.setattr(database,'settings',selected)


@pytest.fixture
def ai_env(env, monkeypatch):
    assert runtime.flush()
    monkeypatch.setattr(runtime, "_db_factory", database.db)
    monkeypatch.setattr(runtime, "_service", "main-api")
    monkeypatch.setenv("HM_DAILY_AI_CALLS", "100")
    manage_dev("external_dev", password="synthetic-dev-password")
    from fastapi.testclient import TestClient

    from src.api.main import app

    dev = TestClient(app, base_url="http://localhost:3000")
    dev.headers.update({"Origin": "http://localhost:3000", "X-HomeMatch": "1"})
    assert (
        dev.post(
            "/api/hm/auth/login", json={"username": "external_dev", "password": "synthetic-dev-password"}
        ).status_code
        == 200
    )
    env["dev"] = dev
    yield env
    assert runtime.flush()


def test_dev_is_command_only_and_restricted(ai_env):
    dev, admin = ai_env["dev"], ai_env["admin"]
    assert dev.get("/api/hm/auth/me").json()["role"] == "DEV"
    assert dev.get("/api/hm/dev/ai/overview").status_code == 200
    for path in (
        "/staff/overview",
        "/staff/accounts",
        "/staff/properties",
        "/staff/ai/settings",
        "/tickets",
        "/sale/conversations",
    ):
        assert dev.get("/api/hm" + path).status_code == 403, path
        assert (
            dev.get("/api/v1" + path, headers={"Cookie": "hm_sale=" + dev.cookies.get("hm_sale")}).status_code == 403
        ), path
    assert dev.post("/api/hm/customer/session", json={}).status_code == 403
    assert dev.post("/api/hm/sale-ai/find", json={"conversation_id": "unknown"}).status_code == 403
    assert admin.get("/api/hm/dev/ai/traces").status_code == 403
    assert ai_env["sale_a"].get("/api/hm/dev/ai/overview").status_code == 403
    assert (
        admin.post(
            "/api/hm/staff/accounts",
            json={"username": "fake_dev", "password": "synthetic-test-password", "role": "DEV"},
        ).status_code
        == 422
    )
    assert "external_dev" not in admin.get("/api/hm/staff/accounts").text
    with database.db() as c:
        identifier = c.execute("SELECT id FROM sales WHERE username='external_dev'").fetchone()["id"]
    assert (
        admin.patch(
            "/api/hm/staff/accounts/" + identifier, json={"version": 1, "active": True, "role": "ADMIN"}
        ).status_code
        == 403
    )
    assert (
        admin.post(
            "/api/hm/staff/accounts/" + identifier + "/password",
            json={"version": 1, "password": "synthetic-new-password"},
        ).status_code
        == 403
    )
    with pytest.raises(ValueError):
        manage_dev("external_dev", password="another-test-password")
    with pytest.raises(ValueError):
        manage_dev("admin", action="disable")
    token = dev.cookies.get("hm_sale")
    assert dev.post("/api/hm/auth/logout", json={}).status_code == 200
    assert dev.get("/api/hm/auth/me").status_code == 401
    assert dev.get("/api/hm/dev/ai/overview", headers={"Cookie": "hm_sale=" + token}).status_code == 401


def test_dev_operator_lifecycle_revokes_sessions(ai_env):
    manage_dev("external_dev", action="disable")
    assert ai_env["dev"].get("/api/hm/auth/me").status_code == 401
    manage_dev("external_dev", action="enable")
    dev = ai_env["dev"]
    assert (
        dev.post(
            "/api/hm/auth/login", json={"username": "external_dev", "password": "synthetic-dev-password"}
        ).status_code
        == 200
    )
    manage_dev("external_dev", action="reset-password", password="synthetic-changed-password")
    assert dev.get("/api/hm/dev/ai/traces").status_code == 401


def test_owner_policy_concurrency_shared_quota_and_pause(ai_env):
    admin = ai_env["admin"]
    initial = admin.get("/api/hm/staff/ai/settings").json()["settings"]
    r = admin.patch(
        "/api/hm/staff/ai/settings",
        json={"version": initial["version"], "assistance_enabled": True, "daily_call_limit": 3},
    )
    assert r.status_code == 200, r.text
    assert (
        admin.patch(
            "/api/hm/staff/ai/settings",
            json={"version": initial["version"], "assistance_enabled": False, "daily_call_limit": 0},
        ).status_code
        == 409
    )

    def attempt(i):
        try:
            runtime.reserve_attempt("synthetic-model", service="main-api" if i % 2 else "sale-ai")
            return True
        except runtime.PolicyBlockedError as exc:
            assert exc.reason == "QUOTA_EXHAUSTED"
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(12))) == 3
    summary = admin.get("/api/hm/staff/ai/summary").json()
    assert summary["usage"]["remaining"] == 0
    latest = r.json()["settings"]["version"]
    assert (
        admin.patch(
            "/api/hm/staff/ai/settings", json={"version": latest, "assistance_enabled": False, "daily_call_limit": 50}
        ).status_code
        == 200
    )
    with pytest.raises(runtime.PolicyBlockedError, match="PAUSED"):
        runtime.reserve_attempt("synthetic-model", "sale-ai")
    assert len(admin.get("/api/hm/staff/ai/settings/history").json()["items"]) == 2
    assert (
        admin.patch(
            "/api/hm/staff/ai/settings",
            json={"version": latest + 1, "assistance_enabled": True, "daily_call_limit": 10001},
        ).status_code
        == 422
    )


def test_trace_sanitization_feedback_and_export(ai_env, monkeypatch):
    monkeypatch.setenv("HM_TEST_SECRET_KEY", "synthetic-secret-key-123456")
    identifier = create_conversation(ai_env)
    sale = ai_env["sale_a"]
    sale.headers["X-HomeMatch-Role"] = "SALE"
    meta = sale.get("/api/hm/conversations/" + identifier).json()
    assert (
        sale.post(
            "/api/hm/conversations/" + identifier + "/claim",
            json={"version": meta["version"], "idempotency_key": "trace-claim"},
        ).status_code
        == 200
    )
    with runtime.span("synthetic.find", conversation_id=identifier, actor_role="SALE") as detail:
        trace_id = runtime.current_trace()
        response = Mock(text="synthetic-secret-key-123456 0901234567 test@example.com")
        response.usage_metadata = {"prompt_token_count": 10, "candidates_token_count": 2}
        runtime.provider_call(
            lambda: response, provider="synthetic", model="synthetic-model", inputs={"text": "test@example.com"}
        )
        detail["output"] = {
            "budget": 3000000000,
            "phone": "0901234567",
            "password": "synthetic-secret-key-123456",
            "route_path": ["classify", "extract", "match"],
        }
    assert runtime.flush()
    dev = ai_env["dev"]
    result = dev.get("/api/hm/dev/ai/traces/" + trace_id)
    assert result.status_code == 200, result.text
    assert (
        "test@example.com" not in result.text
        and "0901234567" not in result.text
        and "synthetic-secret-key-123456" not in result.text
    )
    assert "3000000000" not in result.text
    assert result.json()["attempts"][0]["input_tokens"] == 10
    assert len(result.json()["spans"]) == 2
    vote = {
        "conversation_id": identifier,
        "target_type": "TRACE",
        "target_id": trace_id,
        "helpful": False,
        "reason": "incorrect_criteria",
    }
    assert sale.post("/api/hm/ai/output-feedback", json=vote).status_code == 200
    assert ai_env["sale_b"].post("/api/hm/ai/output-feedback", json=vote).status_code == 403
    assert ai_env["customer"].post("/api/hm/ai/output-feedback", json=vote).status_code == 403
    vote["helpful"] = True
    assert sale.post("/api/hm/ai/output-feedback", json=vote).json()["version"] == 2
    assert len(dev.get("/api/hm/dev/ai/feedback").json()["items"]) == 1
    assert dev.get("/api/hm/dev/ai/overview").json()["metrics"]["helpfulness"]["value"] == 1
    exported = dev.post("/api/hm/dev/ai/export", json={"dataset": "traces", "format": "jsonl"})
    assert exported.status_code == 200 and trace_id in exported.text
    assert "0901234567" not in exported.text
    with database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM ai_diagnostic_access WHERE action='EXPORT'").fetchone()["n"] == 1


def test_provider_gate_and_telemetry_failure_are_separate(ai_env, monkeypatch):
    with database.db() as c:
        runtime.policy(c)
        c.execute("UPDATE ai_runtime_settings SET assistance_enabled=false")
    sent = []
    with pytest.raises(runtime.PolicyBlockedError):
        runtime.provider_call(lambda: sent.append(True), provider="test", model="test")
    assert sent == []
    with database.db() as c:
        c.execute("UPDATE ai_runtime_settings SET assistance_enabled=true")
    monkeypatch.setattr(runtime, "emit", lambda *args: None)
    assert runtime.provider_call(lambda: "ok", provider="test", model="test") == "ok"


def test_worker_spans_do_not_replace_originating_root(ai_env):
    # Simulate the worker arriving before the main process's queued root insertion.
    parent = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    with runtime.span("worker.operation", service="sale-ai", parent=parent):
        pass
    assert runtime.flush()
    with database.db() as c:
        assert c.execute("SELECT outcome FROM ai_traces WHERE id=%s", ("a" * 32,)).fetchone()["outcome"] == "RUNNING"
    # The origin can still establish its authoritative identity/terminal state.
    from unittest.mock import patch

    fake = Mock()
    fake.hex = "a" * 32
    with patch.object(runtime, "uuid4", return_value=fake):
        with runtime.span("origin.request", service="main-api"):
            pass
    assert runtime.flush()
    with database.db() as c:
        row = c.execute("SELECT * FROM ai_traces WHERE id=%s", ("a" * 32,)).fetchone()
        assert row["service"] == "main-api" and row["operation"] == "origin.request"
        assert row["outcome"] == "COMPLETED"
    with runtime.span("later.worker", service="sale-ai", parent=parent) as detail:
        detail["outcome"] = "MANUAL"
    assert runtime.flush()
    with database.db() as c:
        assert c.execute("SELECT outcome FROM ai_traces WHERE id=%s", ("a" * 32,)).fetchone()["outcome"] == "COMPLETED"


def test_events_are_owned_and_deduplicated(ai_env):
    admin = ai_env["admin"]
    assert admin.post("/api/hm/staff/projects", json=project()).status_code == 201
    assert admin.post("/api/hm/staff/properties", json=unit()).status_code == 201
    identifier = create_conversation(ai_env)
    sale = ai_env["sale_a"]
    sale.headers["X-HomeMatch-Role"] = "SALE"
    meta = sale.get("/api/hm/conversations/" + identifier).json()
    assert (
        sale.post(
            "/api/hm/conversations/" + identifier + "/claim",
            json={"version": meta["version"], "idempotency_key": "event-claim"},
        ).status_code
        == 200
    )
    meta = sale.get('/api/hm/conversations/' + identifier).json()
    proposed = sale.post('/api/hm/conversations/' + identifier + '/criteria/proposals', json={
        'ticket_version': meta['ticket_version'], 'profile': {'budget': 4000000000},
        'source_message_seq': 0, 'idempotency_key': 'event-needs',
    })
    assert proposed.status_code == 201, proposed.text
    proposal = proposed.json()
    confirmed = ai_env['customer'].post('/api/hm/conversations/' + identifier + '/criteria/confirm', json={
        'proposal_id': proposal['proposal_id'], 'proposal_version': proposal['version'],
        'client_message_id': 'event-confirm',
    })
    assert confirmed.status_code == 200, confirmed.text
    pub = sale.post(
        "/api/hm/conversations/" + identifier + "/send-properties",
        json={"unit_ids": ["PX-01"], "introduction": "Synthetic release", "idempotency_key": "event-release"},
    )
    assert pub.status_code == 201, pub.text
    publication = pub.json()["publication_id"]
    event = {
        "id": "event1",
        "name": "recommendation_impression",
        "conversation_id": identifier,
        "publication_id": publication,
        "unit_id": "PX-01",
        "page_view_id": "view1",
    }
    customer = ai_env["customer"]
    customer.headers["X-HomeMatch-Role"] = "CUSTOMER"
    assert customer.post("/api/hm/analytics/events", json={"events": [event]}).status_code == 200
    event["id"] = "event2"
    assert customer.post("/api/hm/analytics/events", json={"events": [event]}).status_code == 200
    event["name"] = "recommendation_clicked"
    event["id"] = "event3"
    assert customer.post("/api/hm/analytics/events", json={"events": [event]}).status_code == 200
    assert ai_env["dev"].get("/api/hm/dev/ai/overview").json()["metrics"]["recommendation_ctr"]["value"] == 1
    event["unit_id"] = "OTHER"
    assert customer.post("/api/hm/analytics/events", json={"events": [event]}).status_code == 422
    assert ai_env["sale_b"].post("/api/hm/analytics/events", json={"events": [event]}).status_code == 403
    with database.db() as c:
        assert (
            c.execute(
                "SELECT count(*) AS n FROM ai_release_lineage WHERE publication_id=%s", (publication,)
            ).fetchone()["n"]
            == 1
        )
