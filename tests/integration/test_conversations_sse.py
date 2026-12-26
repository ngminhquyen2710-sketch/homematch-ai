import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.routes.conversations import _credential_streams
from src.core import database
from src.core.database import db
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture(autouse=True)
def isolated_legacy_database(pilot_database, monkeypatch):  # noqa: F811
    from src.api import main
    from src.api.routes import auth, customer
    from tests.fixtures import catalog
    selected = replace(database.settings, database_url=pilot_database.migration_url,
                       migration_database_url=pilot_database.migration_url, tenant_enforcement=False)
    for module in (database, main, auth, customer, catalog):
        monkeypatch.setattr(module, 'settings', selected)
    database.run_migrations()
    catalog.seed()
    yield


@pytest.fixture
def cust_client():
    client = TestClient(app, base_url="http://localhost:3000")
    res = client.post(
        "/api/hm/customer/session",
        json={},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert res.status_code == 201
    return client, res.json()["conversation_id"]


@pytest.fixture
def auth_sale_client():
    client = TestClient(app, base_url="http://localhost:3000")
    res = client.post(
        "/api/hm/auth/login",
        json={"username": "sale", "password": "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l"},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    if res.status_code == 401:
        from src.manage import create_sale
        create_sale("sale", "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l")
        res = client.post(
            "/api/hm/auth/login",
            json={"username": "sale", "password": "UR5APOdn7ZkUj6cGq4Jk8VilLhF1xD8l"},
            headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
        )
    assert res.status_code == 200
    return client


def test_sse_replay_and_audience_isolation(cust_client, monkeypatch):
    cust, conv_id = cust_client

    c_msg = cust.post(
        f"/api/hm/conversations/{conv_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "text": "Tin nhắn từ khách"},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert c_msg.status_code == 201

    # TestClient buffers the entire ASGI stream before entering its context.
    # Simulate disconnect after the replay batch so this test has a finite stream.
    from starlette.requests import Request

    async def disconnect_after_replay(request):
        checks = request.scope.get("test_disconnect_checks", 0)
        request.scope["test_disconnect_checks"] = checks + 1
        return checks > 0

    monkeypatch.setattr(Request, "is_disconnected", disconnect_after_replay)

    with cust.stream("GET", f"/api/hm/conversations/{conv_id}/events", headers={"Origin": "http://localhost:3000"}) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]

        lines = []
        for line in response.iter_lines():
            if line:
                lines.append(line)
            if line.startswith("data:"):
                break

        raw_text = "\n".join(lines)
        assert "event: message.created" in raw_text or "event: conversation.updated" in raw_text
        assert "Tin nhắn từ khách" in raw_text


def test_sse_per_credential_concurrency_limit(cust_client):
    cust, conv_id = cust_client

    # Check actor key from cookie
    from src.core.security import digest
    token = cust.cookies.get("hm_cust", "")
    with db() as c:
        row = c.execute(
            "SELECT session_id FROM customer_credentials WHERE token_hash = %s",
            (digest(token),),
        ).fetchone()
    session_id = row["session_id"]

    # When credential already has 3 active streams, 4th request must be rejected with 429
    _credential_streams[session_id] = 3
    try:
        r4 = cust.get(f"/api/hm/conversations/{conv_id}/events")
        assert r4.status_code == 429
        assert "Quá số lượng kết nối SSE tối đa" in r4.text
    finally:
        _credential_streams.pop(session_id, None)


def test_sse_unauthorized_sale_monitoring_forbidden(cust_client, auth_sale_client):
    cust, conv_id = cust_client
    sale1 = auth_sale_client

    # Create second sale user
    sale2_user = f"sale_other_{uuid.uuid4().hex[:6]}"
    from src.manage import create_sale
    create_sale(sale2_user, "AnotherPassword123!")
    sale2 = TestClient(app, base_url="http://localhost:3000")
    res = sale2.post(
        "/api/hm/auth/login",
        json={"username": sale2_user, "password": "AnotherPassword123!"},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )
    assert res.status_code == 200

    # Sale 1 claims the conversation
    conv_data = sale1.get(f"/api/hm/conversations/{conv_id}", headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"}).json()
    sale1.post(
        f"/api/hm/conversations/{conv_id}/claim",
        json={"version": conv_data["version"], "idempotency_key": str(uuid.uuid4())},
        headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1"},
    )

    # Sale 2 tries to listen to Sale 1's claimed conversation -> 403 Forbidden
    s2_res = sale2.get(f"/api/hm/conversations/{conv_id}/events")
    assert s2_res.status_code == 403
