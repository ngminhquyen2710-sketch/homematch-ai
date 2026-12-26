"""Training progress is current-member state, never paid business authority."""

import psycopg
import pytest

from src.core import database
from tests.fixtures.tenants import AGENCY_A
from tests.integration.test_workspace import (  # noqa: F401
    billing_env,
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
    workspace_env,
)


@pytest.fixture
def onboarding_env(workspace_env):  # noqa: F811
    clients, env = workspace_env
    database.run_migrations(tenant_upgrade=True, target_version=26)
    with psycopg.connect(env.admin_url) as c:
        c.execute("GRANT SELECT,INSERT,UPDATE ON onboarding_progress TO pilot_runtime")
    return clients, env


def body(**changes):
    return {"tour_version": 1, "revision": 0, "step": 0, "dismissed": False, "completed": False} | changes


def test_progress_skip_resume_and_restart_are_membership_scoped(onboarding_env):
    clients, _ = onboarding_env
    owner = clients["owner-a"]
    value = owner.get("/api/hm/workspace/onboarding")
    assert value.status_code == 200, value.text
    assert value.json()["applicable_tours"] == ["admin", "developer"]
    assert value.json()["progress"] == []
    first = owner.patch("/api/hm/workspace/onboarding/developer", json=body(step=1, dismissed=True))
    assert first.status_code == 200, first.text
    resumed = owner.get("/api/hm/workspace/onboarding").json()["progress"][0]
    assert resumed["step"] == 1 and resumed["dismissed"] and resumed["revision"] == 1
    assert clients["owner-b"].get("/api/hm/workspace/onboarding").json()["progress"] == []
    assert clients["sale-a"].get("/api/hm/workspace/onboarding").json()["progress"] == []
    assert owner.patch("/api/hm/workspace/onboarding/developer", json=body(revision=1, step=2)).json()["revision"] == 2
    restart = owner.patch("/api/hm/workspace/onboarding/developer", json=body(revision=2))
    assert restart.status_code == 200 and restart.json()["step"] == 0


def test_stale_revision_and_role_cannot_replace_progress(onboarding_env):
    clients, _ = onboarding_env
    owner = clients["owner-a"]
    assert owner.patch("/api/hm/workspace/onboarding/admin", json=body(step=1)).status_code == 200
    assert owner.patch("/api/hm/workspace/onboarding/admin", json=body(step=2)).status_code == 409
    assert owner.patch("/api/hm/workspace/onboarding/admin", json=body(revision=1, tour_version=2)).status_code == 409
    assert clients["sale-a"].patch("/api/hm/workspace/onboarding/developer", json=body()).status_code == 403
    assert clients["sale-a"].patch("/api/hm/workspace/onboarding/sales", json=body()).status_code == 200


def test_completion_cannot_forge_readiness_or_finance(onboarding_env):
    clients, env = onboarding_env
    owner = clients["owner-a"]
    with psycopg.connect(env.admin_url) as c:
        before = tuple(
            c.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            for name in (
                "usage_grants",
                "billing_terms",
                "billing_receipts",
                "billing_readiness",
                "tenant_entitlement_snapshots",
            )
        )
    assert owner.patch("/api/hm/workspace/onboarding/admin", json=body(step=1, completed=True)).status_code == 409
    assert (
        owner.patch(
            "/api/hm/workspace/onboarding/admin", json=body(step=3, completed=True, terms_and_data_rights=True)
        ).status_code
        == 422
    )
    response = owner.patch("/api/hm/workspace/onboarding/admin", json=body(step=3, completed=True))
    assert response.status_code == 200, response.text
    checklist = owner.get("/api/hm/workspace/onboarding").json()["checklist"]
    assert checklist["verified_owner"] and not checklist["payment_received"]
    assert checklist["readiness"] is None and checklist["optional_training_only"]
    with psycopg.connect(env.admin_url) as c:
        after = tuple(
            c.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            for name in (
                "usage_grants",
                "billing_terms",
                "billing_receipts",
                "billing_readiness",
                "tenant_entitlement_snapshots",
            )
        )
    assert before == after


def test_rls_prevents_another_membership_tour_insertion(onboarding_env):

    from src.core.tenant_context import tenant_scope
    from tests.integration.test_tenant_isolation import context

    _, env = onboarding_env
    with psycopg.connect(env.admin_url) as c:
        sale = c.execute("SELECT id FROM memberships WHERE legacy_sale_id='sale-a'").fetchone()[0]
    with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "INSERT INTO onboarding_progress(tenant_id,membership_id,tour,tour_version) VALUES(%s,%s,'sales',1)",
                (AGENCY_A.tenant_id, sale),
            )


def test_sales_checklist_does_not_disclose_financial_readiness(onboarding_env):
    clients, _ = onboarding_env
    result = clients["sale-a"].get("/api/hm/workspace/onboarding")
    assert result.status_code == 200, result.text
    assert result.json()["applicable_tours"] == ["sales"]
    assert result.json()["checklist"]["finance_visible"] is False
    assert result.json()["checklist"]["readiness"] is None
    assert result.json()["checklist"]["subscription"] is None


def test_review_receipt_does_not_mark_first_payment_ready(onboarding_env, billing_env):  # noqa: F811
    from tests.integration.test_billing_lifecycle import order, settlement

    clients, _ = onboarding_env
    invoice = order(billing_env)
    settlement(billing_env, invoice, amount=invoice["amount_vnd"] - 1)
    result = clients["owner-a"].get("/api/hm/workspace/onboarding")
    assert result.status_code == 200, result.text
    assert result.json()["checklist"]["payment_received"] is False
    assert result.json()["checklist"]["readiness"] is None
