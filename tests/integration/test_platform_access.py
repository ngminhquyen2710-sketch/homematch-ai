"""Operator proof, financial mutation, summaries and owner-approved support."""

from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from src.core import database
from src.core.tenant_context import tenant_scope
from src.models.platform import BillingAdjustment, SupportApproval
from src.services import platform_service as platform
from tests.fixtures.tenants import AGENCY_A
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_billing_lifecycle import active, billing_env, order  # noqa: F401
from tests.integration.test_identity_lifecycle import PASSWORD, lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def platform_env(billing_env):  # noqa: F811
    database.run_migrations(tenant_upgrade=True, target_version=23)
    with psycopg.connect(billing_env.db.admin_url) as c:
        c.execute(
            "GRANT SELECT ON platform_audit_events,platform_support_grants,usage_grant_revocations TO pilot_runtime"
        )
    from src.api.main import app

    client = TestClient(app, base_url="http://localhost:3000")
    client.headers.update({"Origin": "http://localhost:3000", "X-HomeMatch": "1"})
    client.cookies.set("hm_sale", billing_env.request.cookies["hm_sale"])
    billing_env.client = client
    return billing_env


def test_ordinary_admin_sales_and_dev_cannot_use_control_plane(platform_env):
    env = platform_env
    for actor in ("owner-a", "sale-a"):
        assert env.clients[actor].get("/api/hm/platform/tenants").status_code == 403
        assert env.clients[actor].post("/api/hm/platform/billing/manual-settlements", json={}).status_code == 422
    assert env.client.get("/api/hm/platform/tenants").status_code == 200
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE platform_grants SET role='DEV' WHERE user_id=%s", (env.operator,))
    assert env.client.get("/api/hm/platform/tenants").status_code == 403


def test_operator_summaries_have_no_transcripts_or_inferred_tenant_authority(platform_env):
    env = platform_env
    response = env.client.get("/api/hm/platform/tenants/" + str(AGENCY_A.tenant_id))
    assert response.status_code == 200, response.text
    assert "messages" not in response.text and "private" not in response.text.lower()
    assert response.json()["billing"]["invoices"] == []
    assert env.client.get("/api/hm/conversations/conversation-a").status_code in (400, 404)
    with database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()["n"] == 0
        c.execute("SELECT set_config('app.platform_internal','verified',true)")
        assert c.execute("SELECT platform_internal() AS valid").fetchone()["valid"] is False
        assert c.execute("SELECT count(*) AS n FROM platform_audit_events").fetchone()["n"] == 0


def test_manual_settlement_endpoint_requires_mfa_and_uses_shared_domain(platform_env):
    env = platform_env
    invoice = order(env)
    body = {
        "tenant_id": str(AGENCY_A.tenant_id),
        "invoice_id": invoice["id"],
        "receiving_account_reference": "synthetic-account",
        "transaction_reference": "synthetic-unique-bank-ref",
        "amount_vnd": 2000000,
        "currency": "VND",
        "evidence_reference": "synthetic-bank-proof",
        "reason": "Verified synthetic transfer",
    }
    assert env.clients["owner-a"].post("/api/hm/platform/billing/manual-settlements", json=body).status_code == 403
    response = env.client.post("/api/hm/platform/billing/manual-settlements", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["fulfillment"] == "AWAITING_ACTIVATION"
    assert env.client.post("/api/hm/platform/billing/manual-settlements", json=body).json()["id"] == invoice["id"]
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM usage_grants").fetchone()["n"] == 0
        c.execute(
            "UPDATE auth_sessions SET mfa_verified_until=clock_timestamp()-interval '1 second' WHERE sale_id='operator'"
        )
    assert env.client.post("/api/hm/platform/billing/manual-settlements", json=body).status_code == 403


def test_provisioning_claim_mail_and_finite_bootstrap_are_atomic(platform_env):
    env = platform_env
    body = {
        "name": "Synthetic Agency C",
        "slug": "synthetic-agency-c",
        "owner_email": "owner-c@synthetic.invalid",
        "reason": "Synthetic pilot provisioning",
    }
    response = env.client.post("/api/hm/platform/tenants", json=body)
    assert response.status_code == 201, response.text
    data = response.json()
    assert "token" not in data and data["state"] == "PROVISIONING"
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute("SELECT capacity FROM identity_seat_limits WHERE tenant_id=%s", (data["id"],)).fetchone()[
                "capacity"
            ]
            == 1
        )
        assert (
            c.execute("SELECT expected_verified_email FROM owner_claims WHERE tenant_id=%s", (data["id"],)).fetchone()[
                "expected_verified_email"
            ]
            == body["owner_email"]
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM identity_mail_outbox WHERE recipient=%s", (body["owner_email"],)
            ).fetchone()["n"]
            == 1
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM tenant_entitlement_snapshots WHERE tenant_id=%s", (data["id"],)
            ).fetchone()["n"]
            == 0
        )
    assert (
        env.client.post(
            "/api/hm/platform/tenants/" + data["id"] + "/suspension",
            json={"version": 1, "state": "ACTIVE", "reason": "Cannot activate unpaid"},
        ).status_code
        == 409
    )
    assert env.client.post("/api/hm/platform/tenants", json=body).status_code == 409


def test_suspension_versions_budget_pause_and_audit(platform_env):
    env = platform_env
    path = "/api/hm/platform/tenants/" + str(AGENCY_A.tenant_id)
    response = env.client.post(
        path + "/suspension", json={"version": 1, "state": "SUSPENDED", "reason": "Synthetic safety pause"}
    )
    assert response.status_code == 200, response.text
    assert env.clients["owner-a"].get("/api/hm/tickets").status_code == 404
    assert (
        env.client.post(path + "/suspension", json={"version": 1, "state": "ACTIVE", "reason": "stale"}).status_code
        == 409
    )
    assert (
        env.client.post(
            path + "/suspension", json={"version": 2, "state": "ACTIVE", "reason": "Synthetic unpause"}
        ).status_code
        == 200
    )
    budget = {
        "payer": "PLATFORM",
        "currency": "USD",
        "hours": 1,
        "max_provider_attempts": 2,
        "per_attempt_ceiling_microunits": 100,
        "cost_ceiling_microunits": 200,
        "approval_reference": "synthetic-ceiling",
        "reason": "Synthetic repair safety budget",
    }
    response = env.client.post(path + "/provider-budgets", json=budget)
    assert response.status_code == 201, response.text
    response = env.client.patch(
        "/api/hm/platform/ai-pause", json={"version": 1, "enabled": False, "reason": "Synthetic global pause"}
    )
    assert response.status_code == 200, response.text
    assert (
        env.client.patch(
            "/api/hm/platform/ai-pause", json={"version": 1, "enabled": True, "reason": "stale"}
        ).status_code
        == 409
    )
    summary = env.client.get(path).json()
    assert len(summary["budgets"]) == 1 and len(summary["audit"]) == 3
    assert all(x["actor_id"] == str(env.operator) and x["actor_version"] == 1 and x["reason"] for x in summary["audit"])


def adjustment(env, invoice, kind="MANUAL_GRANT", **changes):
    body = BillingAdjustment(
        tenant_id=AGENCY_A.tenant_id,
        invoice_id=UUID(invoice["id"]),
        kind=kind,
        amount_vnd=0,
        action_delta=2,
        reason="Synthetic audited correction",
        external_reference="synthetic-support-ticket",
        request_key=uuid4().hex,
        **changes,
    )
    with database.db() as c:
        return platform.command(c, env.request, "adjust", body)


def test_manual_grant_and_unused_reversal_are_append_only_and_replay_safe(platform_env):
    env = platform_env
    invoice = active(env)
    body = {
        "tenant_id": str(AGENCY_A.tenant_id),
        "invoice_id": invoice["id"],
        "kind": "MANUAL_GRANT",
        "amount_vnd": 0,
        "action_delta": 2,
        "reason": "Synthetic authorized correction",
        "external_reference": "synthetic-ticket",
        "request_key": "same-correction",
    }
    response = env.client.post("/api/hm/platform/billing/adjustments", json=body)
    assert response.status_code == 201, response.text
    assert env.client.post("/api/hm/platform/billing/adjustments", json=body).json()["id"] == response.json()["id"]
    assert env.client.post("/api/hm/platform/billing/adjustments", json={**body, "action_delta": 3}).status_code == 409
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        grant = c.execute("SELECT * FROM usage_grants WHERE kind='ADJUSTMENT'").fetchone()
        assert grant["actions"] == 2
        assert c.execute("SELECT count(*) AS n FROM billing_terms").fetchone()["n"] == 1
    reverse = {
        **body,
        "kind": "REVERSAL",
        "action_delta": -2,
        "grant_id": str(grant["id"]),
        "request_key": "same-reversal",
    }
    summary = env.client.get("/api/hm/platform/tenants/" + str(AGENCY_A.tenant_id)).json()
    assert any(
        g["id"] == str(grant["id"]) and g["kind"] == "ADJUSTMENT" and not g["reversed"]
        for g in summary["credit_grants"]
    )
    response = env.client.post("/api/hm/platform/billing/adjustments", json=reverse)
    assert response.status_code == 201, response.text
    assert env.client.post("/api/hm/platform/billing/adjustments", json=reverse).json()["id"] == response.json()["id"]
    assert (
        env.client.post(
            "/api/hm/platform/billing/adjustments", json={**reverse, "request_key": "another-reversal"}
        ).status_code
        == 409
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM usage_grant_revocations").fetchone()["n"] == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM billing_adjustments")


def test_owner_support_approval_requires_password_and_is_scoped_revocable(platform_env):
    env = platform_env
    body = SupportApproval(
        operator_id=env.operator,
        scope="PRIVATE_READ",
        minutes=5,
        reason="Synthetic diagnostic permission",
        password=PASSWORD,
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        grant = platform.approve_support(c, body)
    with database.db() as c:
        assert platform.support_valid(c, env.request, UUID(grant["id"]), "PRIVATE_READ")
        assert not platform.support_valid(c, env.request, UUID(grant["id"]), "SUPPORT_EXPORT")
    with tenant_scope(context(AGENCY_A)), database.db() as c, pytest.raises(HTTPException):
        platform.approve_support(c, body.model_copy(update={"password": "incorrect"}))
    path = "/api/hm/platform/tenants/" + str(AGENCY_A.tenant_id) + "/support/" + grant["id"] + "/revoke"
    assert env.client.post(path, json={"reason": "Synthetic support complete"}).status_code == 200
    with database.db() as c:
        assert not platform.support_valid(c, env.request, UUID(grant["id"]), "PRIVATE_READ")


def test_policy_versions_are_immutable_and_no_owner_can_change_platform_ceiling(platform_env):
    env = platform_env
    body = {
        "version": 0,
        "approved_models": ["synthetic-model"],
        "approved_presets": ["synthetic-v1"],
        "max_input_characters": 2000,
        "approval_reference": "fixture-only-not-live-provider-approval",
        "reason": "Synthetic policy definition",
    }
    assert env.clients["owner-a"].patch("/api/hm/platform/ai-policy", json=body).status_code == 403
    response = env.client.patch("/api/hm/platform/ai-policy", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 1
    assert env.client.patch("/api/hm/platform/ai-policy", json=body).status_code == 409
    with psycopg.connect(env.db.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM platform_ai_policy_versions")


def test_ai_read_reports_authoritative_version_and_new_control_plane_starts_paused(platform_env):
    response = platform_env.client.get("/api/hm/platform/ai")
    assert response.status_code == 200, response.text
    assert response.json()["runtime"]["version"] == 1
    assert response.json()["runtime"]["assistance_enabled"] is False
    assert response.json()["runtime"]["daily_call_limit"] == 100
    assert response.json()["policy"] is None


def test_provision_mail_failure_rolls_back_tenant_claim_and_audit(platform_env, monkeypatch):
    from src.models.platform import TenantProvision
    from src.services import identity_service

    env = platform_env

    def failure(*args, **kwargs):
        raise RuntimeError("synthetic mail enqueue failure")

    monkeypatch.setattr(identity_service, "queue_mail", failure)
    with pytest.raises(RuntimeError), database.db() as c:
        platform.provision(
            c,
            env.request,
            TenantProvision(
                name="Rollback Agency",
                slug="rollback-agency",
                owner_email="rollback@synthetic.invalid",
                reason="Synthetic rollback verification",
            ),
        )
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM tenants WHERE slug='rollback-agency'").fetchone()["n"] == 0


def test_owner_authority_change_invalidates_support_without_platform_data_bypass(platform_env):
    env = platform_env
    body = SupportApproval(
        operator_id=env.operator,
        scope="SUPPORT_EXPORT",
        minutes=5,
        reason="Synthetic diagnostic permission",
        password=PASSWORD,
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        grant = platform.approve_support(c, body)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE users SET session_version=session_version+1 WHERE id=%s", (AGENCY_A.owner_id,))
    with database.db() as c:
        assert not platform.support_valid(c, env.request, UUID(grant["id"]), "SUPPORT_EXPORT")


def test_old_manual_invoice_can_be_reconciled_after_mode_configuration_change(platform_env, monkeypatch):
    from dataclasses import replace

    from src.core import config
    from tests.integration.test_billing_lifecycle import settlement

    env = platform_env
    invoice = order(env)
    monkeypatch.setattr(config, "settings", replace(config.settings, payment_mode="payos"))
    assert settlement(env, invoice)["status"] == "PAID"
    with pytest.raises(HTTPException):
        order(env)


def test_disabled_owner_legacy_identity_invalidates_its_support_grant(platform_env):
    env = platform_env
    body = SupportApproval(
        operator_id=env.operator, scope="PRIVATE_READ", minutes=5, reason="Synthetic support proof", password=PASSWORD
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        grant = platform.approve_support(c, body)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE sales SET active=false WHERE id='owner-a'")
    with database.db() as c:
        assert not platform.support_valid(c, env.request, UUID(grant["id"]), "PRIVATE_READ")
