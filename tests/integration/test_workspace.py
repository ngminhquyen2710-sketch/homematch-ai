"""Actual member permissions and ledger projections, no browser-minted authority."""

from dataclasses import replace

import psycopg
import pytest

from src.core import database
from tests.fixtures.tenants import AGENCY_A
from tests.integration.test_billing_lifecycle import billing_env, order, readiness, settlement  # noqa: F401
from tests.integration.test_commercial_api import (  # noqa: F401
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
)
from tests.integration.test_identity_lifecycle import PASSWORD
from tests.integration.test_usage_ledger import submit


@pytest.fixture
def workspace_env(commercial_env, monkeypatch):  # noqa: F811
    from src.api.routes import sale_ai, workspace

    monkeypatch.setattr(workspace, "settings", database.settings)
    monkeypatch.setattr(sale_ai, "settings", replace(database.settings, commercial_model="synthetic-model"))
    from fastapi.testclient import TestClient

    from src.api.main import app

    clients = {}
    with psycopg.connect(commercial_env.admin_url) as c:
        c.execute('GRANT SELECT ON billing_receipts,billing_readiness TO pilot_runtime')
    for label in ("owner-a", "sale-a", "owner-b", "sale-b"):
        client = TestClient(app, base_url="http://localhost:3000")
        client.headers.update({"Origin": "http://localhost:3000", "X-HomeMatch": "1"})
        # Existing fixture cookies bind selected membership; no fake dependency.
        from uuid import uuid4

        from src.core.security import digest

        token = "workspace-fixture-" + uuid4().hex
        with psycopg.connect(commercial_env.admin_url) as c:
            c.execute(
                "INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version) SELECT %s,%s,now()+interval '1 hour',u.session_version,m.id,m.version FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.legacy_sale_id=%s",
                (digest(token), label, label),
            )
        client.cookies.set("hm_sale", token)
        clients[label] = client
    return clients, commercial_env


def test_overview_and_personal_pending_are_ledger_based(workspace_env):
    clients, env = workspace_env
    first = clients["sale-a"].get("/api/hm/workspace")
    assert first.status_code == 200, first.text
    assert first.json()["permissions"]["key_manage"] is False
    assert first.json()["usage"]["shared"] == {"granted": 3, "used": 0, "reserved": 0, "available": 3}
    submit(env)
    value = clients["sale-a"].get("/api/hm/workspace/usage").json()
    assert value["personal"]["reserved"] == 1 and value["personal"]["used"] == 0
    assert value["shared"]["available"] == 2 and value["resets_at"]
    assert "conversation-a" not in str(value)


def test_team_is_scoped_and_sales_cannot_administer(workspace_env):
    clients, _ = workspace_env
    assert clients["sale-a"].get("/api/hm/workspace/team").status_code == 403
    value = clients["owner-a"].get("/api/hm/workspace/team")
    assert value.status_code == 200, value.text
    assert len(value.json()["items"]) == 2
    assert "sale-b@synthetic.invalid" not in value.text and "password" not in value.text
    assert clients["sale-a"].get("/api/hm/workspace/api-keys").status_code == 403
    assert clients["sale-a"].patch("/api/hm/workspace/ai-policy", json={"version": 1}).status_code in (403, 422)


def member_body(row, **changes):
    return {
        key: row[key]
        for key in (
            "version",
            "role",
            "state",
            "billing_manage",
            "key_manage",
            "sales_capability",
            "personal_action_cap",
        )
    } | changes


def test_admin_ai_dashboard_is_scoped_and_never_decrypts_customer_payloads(workspace_env):
    clients, env = workspace_env
    for endpoint in ('ai-dashboard', 'ai-activity'):
        assert clients['sale-a'].get('/api/hm/workspace/' + endpoint).status_code == 403
    response = clients['owner-a'].get('/api/hm/workspace/ai-dashboard?days=7')
    assert response.status_code == 200, response.text
    assert response.json()['balance']['available'] == 3
    assert len(response.json()['daily']) == 7
    assert response.json()['totals']['operations'] == 0
    submit(env)
    dashboard = clients['owner-a'].get('/api/hm/workspace/ai-dashboard?days=30')
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()['totals']['pending'] == 1
    assert dashboard.json()['balance']['available'] == 2
    activity = clients['owner-a'].get('/api/hm/workspace/ai-activity?state=RESERVED').json()
    assert len(activity['items']) == 1
    identifier = activity['items'][0]['id']
    assert clients['owner-b'].get('/api/hm/workspace/ai-activity').json()['items'] == []
    detail = clients['owner-a'].get('/api/hm/workspace/ai-activity/' + identifier)
    assert detail.status_code == 200, detail.text
    assert 'encrypted_result' not in detail.text and 'password' not in detail.text
    assert detail.json()['operation']['state'] == 'RESERVED'
    assert clients['owner-b'].get('/api/hm/workspace/ai-activity/' + identifier).status_code == 404
    assert clients['sale-a'].get('/api/hm/workspace/ai-activity/' + identifier).status_code == 403
    assert clients['owner-b'].get('/api/hm/workspace/ai-activity?before=' + identifier).status_code == 404
    assert clients['owner-a'].get('/api/hm/workspace/ai-dashboard?days=999').status_code == 422


def test_owner_change_revokes_selected_sessions_and_cannot_cross_tenant(workspace_env):
    clients, env = workspace_env
    rows = clients["owner-a"].get("/api/hm/workspace/team").json()["items"]
    target = next(row for row in rows if row["role"] == "SALE")
    result = clients["owner-a"].patch(
        "/api/hm/workspace/team/" + target["id"], json=member_body(target, personal_action_cap=1)
    )
    assert result.status_code == 200, result.text
    assert result.json()["version"] == target["version"] + 1
    assert clients["sale-a"].get("/api/hm/workspace/usage").status_code == 401
    assert (
        clients["owner-a"].patch("/api/hm/workspace/team/" + target["id"], json=member_body(target)).status_code == 409
    )
    other = clients["owner-b"].get("/api/hm/workspace/team").json()["items"][0]
    assert (
        clients["owner-a"].patch("/api/hm/workspace/team/" + other["id"], json=member_body(target)).status_code == 404
    )
    owner = next(row for row in rows if row["role"] == "OWNER")
    assert (
        clients["owner-a"].patch("/api/hm/workspace/team/" + owner["id"], json=member_body(target)).status_code == 409
    )
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT personal_action_cap FROM memberships WHERE id=%s", (target["id"],)).fetchone()[0] == 1


def test_admin_cannot_grant_its_own_financial_or_key_authority(workspace_env):
    clients, env = workspace_env
    with psycopg.connect(env.admin_url) as c:
        # A fresh admin session after its role changes.
        c.execute("UPDATE memberships SET role='ADMIN',version=version+1 WHERE legacy_sale_id='sale-a'")
    from src.core.security import digest

    with psycopg.connect(env.admin_url) as c:
        token = "new-admin-session"
        c.execute(
            "INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version) SELECT %s,'sale-a',now()+interval '1 hour',u.session_version,m.id,m.version FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.legacy_sale_id='sale-a'",
            (digest(token),),
        )
    clients["sale-a"].cookies.set("hm_sale", token)
    rows = clients["sale-a"].get("/api/hm/workspace/team").json()["items"]
    target = next(row for row in rows if row["role"] == "ADMIN")
    response = clients["sale-a"].patch(
        "/api/hm/workspace/team/" + target["id"], json=member_body(target, key_manage=True, billing_manage=True)
    )
    assert response.status_code == 403
    assert clients["sale-a"].get("/api/hm/workspace/billing").status_code == 403
    assert clients["sale-a"].get("/api/hm/workspace/api-keys").status_code == 403


def test_activation_requires_password_and_does_not_serialize_it(workspace_env, billing_env):  # noqa: F811
    clients, _ = workspace_env
    invoice = order(billing_env)
    settlement(billing_env, invoice)
    readiness(billing_env)
    body = {"invoice_id": invoice["id"]}
    owner = clients["owner-a"]
    assert owner.post("/api/hm/workspace/billing/activate", json=body).status_code == 403
    assert owner.post("/api/hm/workspace/billing/activate", json={**body, "password": "wrong"}).status_code == 403
    result = owner.post("/api/hm/workspace/billing/activate", json={**body, "password": PASSWORD})
    assert result.status_code == 200, result.text
    assert PASSWORD not in result.text
    with psycopg.connect(billing_env.db.admin_url) as c:
        assert (
            c.execute(
                "SELECT count(*) FROM usage_grants WHERE tenant_id=%s AND source_reference LIKE 'invoice:%%'",
                (AGENCY_A.tenant_id,),
            ).fetchone()[0]
            == 1
        )


def test_preview_and_charge_confirmation_are_assigned_and_closed(workspace_env):
    clients, env = workspace_env
    from uuid import uuid4

    with psycopg.connect(env.admin_url) as c:
        c.execute(
            "INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES(%s,%s,'conversation-a',1,'CUSTOMER','TEXT','Synthetic requirements',%s)",
            (str(uuid4()), AGENCY_A.tenant_id, str(uuid4())),
        )
    client = clients["sale-a"]
    assert client.get("/api/hm/sale-ai/analysis-preview/conversation-b").status_code in (403, 404)
    preview = client.get("/api/hm/sale-ai/analysis-preview/conversation-a")
    assert preview.status_code == 200, preview.text
    body = {key: preview.json()[key] for key in ("input_revision", "inventory_version", "policy_version")}
    body |= {"conversation_id": "conversation-a", "confirmed": False}
    response = client.post("/api/hm/sale-ai/analyses", json=body, headers={"Idempotency-Key": "confirmed-work"})
    assert response.status_code == 422, response.text
    assert (
        client.post(
            "/api/hm/sale-ai/analyses",
            json={**body, "confirmed": True, "payer": "PLATFORM"},
            headers={"Idempotency-Key": "confirmed-work"},
        ).status_code
        == 422
    )
    result = client.post(
        "/api/hm/sale-ai/analyses", json={**body, "confirmed": True}, headers={"Idempotency-Key": "confirmed-work"}
    )
    assert result.status_code == 202, result.text
    assert result.json()["state"] == "RESERVED"
    assert (
        client.post(
            "/api/hm/sale-ai/analyses", json={**body, "confirmed": True}, headers={"Idempotency-Key": "confirmed-work"}
        ).json()["id"]
        == result.json()["id"]
    )
    assert client.get("/api/hm/sale-ai/analyses/" + result.json()["id"]).status_code == 200
    assert clients["sale-b"].get("/api/hm/sale-ai/analyses/" + result.json()["id"]).status_code in (403, 404)
    # Manual assistance is allowed when automatic analysis is off; disabling
    # agency AI itself must still reject dispatch without another reservation.
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE conversations SET last_message_seq=1 WHERE id=%s', ('conversation-a',))
        c.execute('INSERT INTO tenant_ai_policy_versions '
                  '(tenant_id,version,enabled,preset_version,language,tone,automatic_analysis,allowed_project_ids,input_character_limit,changed_by) '
                  'SELECT tenant_id,version+1,false,preset_version,language,tone,automatic_analysis,allowed_project_ids,input_character_limit,changed_by '
                  'FROM tenant_ai_policy_versions WHERE tenant_id=%s ORDER BY version DESC LIMIT 1', (AGENCY_A.tenant_id,))
    assert client.post("/api/hm/sale-ai/find", json={"conversation_id": "conversation-a"}).status_code == 403
    with psycopg.connect(env.admin_url) as c:
        assert (
            c.execute(
                "SELECT count(*) FROM usage_operations WHERE resource_key='conversation:conversation-a'"
            ).fetchone()[0]
            == 1
        )


def test_suspended_owner_keeps_only_separate_billing_projection(workspace_env):
    clients, env = workspace_env
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s", (AGENCY_A.tenant_id,))
    assert clients["owner-a"].get("/api/hm/workspace").status_code == 404
    value = clients["owner-a"].get("/api/hm/workspace/billing")
    assert value.status_code == 200, value.text
    assert value.json()["billing_role"] == "OWNER"
    assert value.json()["provider_checkout_enabled"] is False
    assert clients["sale-a"].get("/api/hm/workspace/billing").status_code == 404
