from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from src.core import config, security


@pytest.fixture(autouse=True)
def reset_limits(monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, app_env="test", trusted_proxies=""))
    security.buckets.clear()
    yield
    security.buckets.clear()


def request(peer, forwarded=""):
    return Request({"type": "http", "path": "/api/hm/customer/session", "client": (peer, 1234),
                    "headers": [(b"x-forwarded-for", forwarded.encode())]})


def test_untrusted_forwarded_addresses_are_ignored():
    assert security.client_ip(request("203.0.113.5", "1.1.1.1")) == "203.0.113.5"


def test_trusted_chain_stops_at_first_untrusted_hop(monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, trusted_proxies="127.0.0.1/32,10.0.0.0/24"))
    assert security.client_ip(request("127.0.0.1", "1.1.1.1,203.0.113.5,10.0.0.2")) == "203.0.113.5"
    assert security.client_ip(request("127.0.0.1", "malformed")) == "127.0.0.1"
    assert security.client_ip(request("::1", "1.1.1.1")) == "::1"


def test_windows_expire_independently_and_return_retry_after(monkeypatch):
    monkeypatch.setattr(security.time, "time", lambda: 3590)
    security.limit("same", 1)
    security.limit("same", 1, 3600)
    with pytest.raises(HTTPException) as exc:
        security.limit("same", 1, 3600)
    assert exc.value.headers == {"Retry-After": "10"}
    monkeypatch.setattr(security.time, "time", lambda: 3600)
    security.limit("same", 1)
    security.limit("same", 1, 3600)


def test_concurrent_requests_cannot_exceed_allowance():
    def attempt(_):
        try:
            security.limit("burst", 5)
            return True
        except HTTPException:
            return False
    with ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(attempt, range(40))) == 5


def test_validated_sessions_have_separate_message_allowances():
    for _ in range(20):
        security.limit_customer_messages("guest-a")
    with pytest.raises(HTTPException):
        security.limit_customer_messages("guest-a")
    security.limit_customer_messages("guest-b")


def test_rotating_credentials_and_api_aliases_does_not_bypass_ip_limit(monkeypatch):
    from src.api import main

    def invalid_session(connection, request):
        raise HTTPException(401, "Synthetic session is invalid")

    # Session validation has a DB dependency; this unit test exercises IP limits.
    monkeypatch.setattr(main, "db", lambda: nullcontext(None))
    monkeypatch.setattr(main, "session_actor", invalid_session)
    monkeypatch.setattr(security.time, "time", lambda: 1000)
    client = TestClient(main.app)
    for number in range(60):
        result = client.post("/api/hm/not-found", headers={"Origin": "http://localhost:3000", "X-HomeMatch": "1",
                             "Authorization": f"Bearer fake-{number}", "Cookie": f"hm_sale=fake-{number}"})
        assert result.status_code == 404
    result = client.post("/api/v1/not-found", headers={"Authorization": "Bearer fresh"})
    assert result.status_code == 429
    assert result.headers["retry-after"] == "20"
    assert isinstance(result.json()["detail"], str)


def test_exhausted_ip_limit_prevents_credential_database_work(monkeypatch):
    from src.api import main

    monkeypatch.setattr(security.time, "time", lambda: 1000)
    for _ in range(60):
        security.limit("ip-write:testclient", 60)

    def forbidden_db():
        pytest.fail("An exhausted IP must be rejected before DB-backed credential lookup")

    monkeypatch.setattr(main, "db", forbidden_db)
    client = TestClient(main.app)
    result = client.post("/api/hm/not-found", headers={"Cookie": "hm_sale=invalid"})
    assert result.status_code == 429
    assert result.headers["retry-after"] == "20"


def test_message_endpoints_share_customer_write_budget(monkeypatch):
    from src.api.routes import conversations
    actor = {"role": "CUSTOMER", "session_id": "guest", "conversation_id": "conversation"}
    monkeypatch.setattr(conversations, "conversation_actor", lambda *args: actor)
    # Exhaust the shared budget before any business writes can occur.
    for _ in range(20):
        security.limit_customer_messages("guest")
    cases = [
        (conversations.post_message, {"text": "Hello", "client_message_id": "message"}, True),
        (conversations.record_interest, {"publication_id": "publication", "unit_id": "unit", "client_message_id": "interest"}, False),
        (conversations.record_callback, {"phone": "0901234567", "consent": True, "client_message_id": "callback"}, False),
        (conversations.confirm_criteria, {"proposal_id": "proposal", "proposal_version": 1, "client_message_id": "criteria"}, False),
    ]
    from types import SimpleNamespace
    for endpoint, body, uses_request in cases:
        with pytest.raises(HTTPException) as exc:
            endpoint("conversation", SimpleNamespace(**body), request("203.0.113.5") if uses_request else actor)
        assert exc.value.status_code == 429


def test_guest_creation_limits_allow_session_reuse_and_other_ips(monkeypatch):
    from contextlib import contextmanager

    from fastapi import Response

    from src.api.routes import customer
    writes = []
    existing = [None]

    class Connection:
        def execute(self, query, values):
            writes.append(query)
            return self

        def fetchone(self):
            return existing[0]

    @contextmanager
    def fake_db(write=False):
        yield Connection()

    monkeypatch.setattr(customer, "db", fake_db)
    monkeypatch.setattr(security.time, "time", lambda: 1000)
    body = customer.CreateSessionRequest()
    for _ in range(5):
        customer.create_customer_session(body, request("203.0.113.5"), Response())
    before = len(writes)
    with pytest.raises(HTTPException) as exc:
        customer.create_customer_session(body, request("203.0.113.5"), Response())
    assert exc.value.status_code == 429
    assert len(writes) == before
    customer.create_customer_session(body, request("203.0.113.6"), Response())
    existing[0] = {"session_id": "guest", "conversation_id": "conversation"}
    with_cookie = request("203.0.113.5")
    with_cookie.scope["headers"].append((b"cookie", b"hm_cust=valid-token"))
    assert customer.create_customer_session(body, with_cookie, Response()) == existing[0]
