import dataclasses
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from src.agent.tools import eligible
from src.api.main import app
from src.core import database
from src.core.security import buckets, hasher
from src.models.schemas import Profile


@pytest.fixture
def env(monkeypatch):
    config = database.settings
    info = conninfo_to_dict(config.database_url)
    if not info.get("dbname", "").endswith("_test"):
        pytest.fail("Run staff tests only against a database whose name ends in _test")
    schema = "staff_" + uuid4().hex
    with psycopg.connect(config.database_url, autocommit=True) as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    scoped = make_conninfo(config.database_url, options="-c search_path=" + schema)
    monkeypatch.setattr(database, "settings", dataclasses.replace(config, database_url=scoped))
    database.run_migrations()
    database.run_migrations()
    password = "test-" + uuid4().hex
    with database.db(write=True) as c:
        for name, role in (("admin", "ADMIN"), ("sale_a", "SALE"), ("sale_b", "SALE")):
            c.execute(
                "INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,%s)",
                (name, name, hasher.hash(password), role),
            )
    buckets.clear()
    clients = {}
    for name in ("admin", "sale_a", "sale_b", "customer", "anonymous"):
        client = TestClient(app, base_url="http://localhost:3000")
        client.headers.update({"Origin": "http://localhost:3000", "X-HomeMatch": "1"})
        if name in ("admin", "sale_a", "sale_b"):
            result = client.post("/api/hm/auth/login", json={"username": name, "password": password})
            assert result.status_code == 200, result.text
        clients[name] = client
    yield clients
    for client in clients.values():
        client.close()
    with psycopg.connect(config.database_url, autocommit=True) as c:
        c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def project(identifier="PX"):
    return {
        "id": identifier,
        "name": "Dự án kiểm thử",
        "district": "Thủ Đức",
        "developer": "Demo",
        "legal_status": "Giả lập",
        "description": "Chỉ dùng kiểm thử",
        "published": True,
    }


def unit():
    return {
        "id": "PX-01",
        "project_id": "PX",
        "price": 3000000000,
        "bedrooms": 2,
        "area": 70,
        "floor": 10,
        "availability": "AVAILABLE",
        "published": True,
        "media": [],
    }


def create_conversation(env):
    r = env["customer"].post("/api/hm/customer/session", json={})
    assert r.status_code == 201, r.text
    return r.json()["conversation_id"]


def test_roles_accounts_and_session_revocation(env):
    admin, sale = env["admin"], env["sale_a"]
    assert sale.get("/api/hm/auth/me").json()["role"] == "SALE"
    assert env["anonymous"].get("/api/hm/staff/overview").status_code == 401
    assert sale.get("/api/hm/staff/accounts").status_code == 403
    assert sale.get("/api/hm/staff/audit").status_code == 403
    assert sale.post("/api/hm/staff/projects", json=project()).status_code == 403
    assert (
        admin.patch("/api/hm/staff/accounts/admin", json={"version": 1, "role": "SALE", "active": True}).status_code
        == 409
    )
    r = admin.post(
        "/api/hm/staff/accounts", json={"username": "new_sale", "password": "only-for-testing-123", "role": "SALE"}
    )
    assert r.status_code == 201, r.text
    assert "password_hash" not in r.json()
    r = admin.post("/api/hm/staff/accounts/sale_a/password", json={"version": 1, "password": "changed-test-password"})
    assert r.status_code == 200, r.text
    assert sale.get("/api/hm/auth/me").status_code == 401
    assert admin.get("/api/hm/staff/audit").json()["items"][0]["action"] == "STAFF_PASSWORD_RESET"
    assert "changed-test-password" not in admin.get("/api/hm/staff/audit").text


def test_inventory_visibility_media_version_and_archiving(env):
    a = env["admin"]
    p = a.post("/api/hm/staff/projects", json=project()).json()
    r = a.post("/api/hm/staff/properties", json=unit())
    assert r.status_code == 201, r.text
    u = r.json()
    public = env["anonymous"]
    assert public.get("/api/hm/catalog/properties/PX-01").json()["media"] == []
    assert env["sale_a"].get("/api/hm/staff/properties").status_code == 200
    assert a.put("/api/hm/staff/properties/PX-01", json={**u, "version": u["version"] + 1}).status_code == 409
    assert a.put("/api/hm/staff/projects/PX", json={**p, "published": False, "archived": True}).status_code == 200
    assert public.get("/api/hm/catalog/properties/PX-01").status_code == 404
    assert public.get("/api/hm/catalog/properties").json()["total"] == 0
    assert public.get("/api/hm/catalog/projects").json()["projects"] == []
    with database.db() as c:
        assert eligible(c, Profile(project_ids=["PX"])) == []
        assert c.execute("SELECT id FROM properties WHERE id='PX-01'").fetchone()
    invalid = unit()
    invalid["media"] = [{"asset": 101, "alt": "x"}]
    assert a.post("/api/hm/staff/properties", json=invalid).status_code == 422


def test_queue_claim_assignment_and_close(env):
    identifier = create_conversation(env)
    root = "/api/hm/conversations/" + identifier
    a, b, admin = env["sale_a"], env["sale_b"], env["admin"]
    a.headers["X-HomeMatch-Role"] = "SALE"
    b.headers["X-HomeMatch-Role"] = "SALE"
    assert a.get(root + "/messages").status_code == 403
    meta = a.get(root).json()
    assert "confirmed_criteria" not in meta
    r = a.post(root + "/claim", json={"version": meta["version"], "idempotency_key": "claim1"})
    assert r.status_code == 200, r.text
    assert a.post(root + "/messages", json={"text": "hello", "client_message_id": "message1"}).status_code == 201
    assert b.get(root).status_code == 403
    assert b.get(root + "/messages").status_code == 403
    assert b.get(root + "/events").status_code == 403
    assert (
        admin.patch("/api/hm/staff/accounts/sale_a", json={"version": 1, "role": "SALE", "active": False}).status_code
        == 409
    )
    detail = admin.get("/api/hm/staff/conversations/" + identifier).json()["conversation"]
    r = admin.post(
        "/api/hm/staff/conversations/" + identifier + "/assignment",
        json={"version": detail["version"], "sale_id": "sale_b"},
    )
    assert r.status_code == 200, r.text
    assert a.get(root + "/messages").status_code == 403
    assert a.post(root + "/messages", json={"text": "forbidden", "client_message_id": "message2"}).status_code == 403
    assert b.get(root + "/messages").status_code == 200
    detail = b.get(root).json()
    r = b.post(root + "/close", json={"version": detail["version"], "idempotency_key": "close1"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CLOSED"
    replay = b.post(root + "/close", json={"version": detail["version"], "idempotency_key": "close1"})
    assert replay.status_code == 200, replay.text
    assert replay.json() == r.json()
    assert b.post(root + "/close", json={"version": detail["version"]+1, "idempotency_key": "close1"}).status_code == 409
    assert a.post(root + "/close", json={"version": detail["version"], "idempotency_key": "close1"}).status_code == 403
    messages = b.get(root + "/messages").json()['messages']
    assert sum(message['text'] == 'Phiên tư vấn đã được đóng.' for message in messages) == 1
    assert b.post(root + "/messages", json={"text": "closed", "client_message_id": "message3"}).status_code == 409


def test_inventory_change_withdraws_both_publication_generations(env):
    admin, sale, customer = env["admin"], env["sale_a"], env["customer"]
    admin.post("/api/hm/staff/projects", json=project())
    saved = admin.post("/api/hm/staff/properties", json=unit()).json()
    identifier = create_conversation(env)
    root = "/api/hm/conversations/" + identifier
    sale.headers["X-HomeMatch-Role"] = "SALE"
    meta = sale.get(root).json()
    sale.post(root + "/claim", json={"version": meta["version"], "idempotency_key": "claim"})
    conv = sale.get(root).json()
    proposal = sale.post(
        root + "/criteria/proposals",
        json={
            "ticket_version": conv["ticket_version"],
            "profile": {"budget": 4000000000, "project_ids": ["PX"]},
            "source_message_seq": conv["last_message_seq"],
            "idempotency_key": "proposal",
        },
    )
    assert proposal.status_code == 201, proposal.text
    p = proposal.json()
    r = customer.post(
        root + "/criteria/confirm",
        json={"proposal_id": p["proposal_id"], "proposal_version": p["version"], "client_message_id": "confirm"},
    )
    assert r.status_code == 200, r.text
    conv = sale.get(root).json()
    run = sale.post(
        root + "/assistant-runs",
        json={
            "ticket_version": conv["ticket_version"],
            "requirement_version": conv["requirement_version"],
            "idempotency_key": "run",
        },
    )
    assert run.status_code == 202, run.text
    draft = run.json()["draft_id"]
    r = sale.post(
        root + "/drafts/" + draft + "/approve-send",
        json={"version": 1, "ticket_version": conv["ticket_version"], "idempotency_key": "approve"},
    )
    assert r.status_code == 201, r.text
    with database.db(write=True) as c:
        c.execute(
            "UPDATE customer_sessions SET public_hash='test-old-link',public_expires=now()+interval '1 day' WHERE id=%s",
            (conv["session_id"],),
        )
        # Explicitly seed the legacy publication generation, without a consultation pointer.
        # New consultation history retention is covered by test_consultation_inventory.
        c.execute("UPDATE tickets SET publication='{}',consultation_publication_id=NULL,inventory_version=1 WHERE id=%s", (conv["ticket_id"],))
    r = admin.put("/api/hm/staff/properties/PX-01", json={**saved, "price": 3100000000})
    assert r.status_code == 200, r.text
    with database.db() as c:
        assert (
            c.execute("SELECT status FROM recommendation_publications WHERE draft_id=%s", (draft,)).fetchone()["status"]
            == "WITHDRAWN"
        )
        assert (
            c.execute("SELECT public_hash FROM customer_sessions WHERE id=%s", (conv["session_id"],)).fetchone()[
                "public_hash"
            ]
            is None
        )
        assert (
            c.execute("SELECT publication FROM tickets WHERE id=%s", (conv["ticket_id"],)).fetchone()["publication"]
            is None
        )
    messages = customer.get(root + "/messages").json()["messages"]
    assert [m for m in messages if m["kind"] == "RECOMMENDATION"][0]["payload"]["status"] == "WITHDRAWN"
