"""Real non-owner PostgreSQL billing commands; synthetic transfers only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import HTTPException
from psycopg import sql
from psycopg.rows import dict_row
from pydantic import ValidationError

from src.core import config, database
from src.core.security import digest
from src.core.tenant_context import tenant_scope
from src.models.billing import BillingActivation, BillingOrder, BusinessReadiness, ManualSettlement
from src.services import billing_service as billing
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def billing_env(lifecycle, monkeypatch):  # noqa: F811
    clients, env, op = lifecycle
    database.run_migrations(tenant_upgrade=True, target_version=22)
    monkeypatch.setattr(config, "settings", replace(database.settings, payment_mode="manual_bank"))
    token = "synthetic-operator-billing-" + uuid4().hex
    with psycopg.connect(env.admin_url) as c:
        c.execute(
            "GRANT SELECT ON billing_plan_versions,billing_pack_versions,billing_subscriptions,billing_invoices,billing_terms,billing_receipts,billing_readiness,billing_adjustments,tenant_entitlement_snapshots,usage_grants TO pilot_runtime"
        )
        c.execute(
            "INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,mfa_verified_until) VALUES(%s,'operator',clock_timestamp()+interval '1 hour',1,clock_timestamp()+interval '15 minutes')",
            (digest(token),),
        )
        for agency in (AGENCY_A, AGENCY_B):
            c.execute("UPDATE tenants SET environment='PRODUCTION' WHERE id=%s", (agency.tenant_id,))
            c.execute(
                "UPDATE users SET verified_email=%s WHERE id=%s",
                (str(agency.owner_id) + "@synthetic.invalid", agency.owner_id),
            )
        c.execute(
            "INSERT INTO billing_pack_versions(id,price_vnd,actions,approval_reference,published) VALUES('fixture-pack',100000,10,'SYNTHETIC-NOT-PUBLISHED-OFFER',true)"
        )
    instant = datetime.now(UTC).replace(microsecond=0)
    fixture = SimpleNamespace(
        clients=clients, db=env, operator=op, request=SimpleNamespace(cookies={"hm_sale": token}), instant=instant
    )
    clock(fixture, instant)
    return fixture


def clock(env, instant):
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            sql.SQL(
                "CREATE OR REPLACE FUNCTION billing_clock() RETURNS timestamptz LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS {}"
            ).format(sql.Literal("SELECT " + str(sql.Literal(instant).as_string(c)) + "::timestamptz"))
        )


def owner(env, command="view", body=None, agency=AGENCY_A):
    with tenant_scope(context(agency)), database.db() as c:
        return billing.command(c, command, body)


def order(env, kind="BASE_TERM", key=None, agency=AGENCY_A):
    return owner(
        env,
        "order",
        BillingOrder(
            kind=kind,
            version_id="fixture-pack" if kind == "TOP_UP" else "pilot-v1-2026-10-04",
            request_key=key or uuid4().hex,
        ),
        agency,
    )


def settlement(
    env,
    invoice,
    *,
    reference=None,
    amount=None,
    account="synthetic-receiving-account",
    evidence="synthetic-bank-evidence",
):
    body = ManualSettlement(
        invoice_id=UUID(invoice["id"]),
        receiving_account_reference=account,
        transaction_reference=reference or uuid4().hex,
        amount_vnd=invoice["amount_vnd"] if amount is None else amount,
        evidence_reference=evidence,
        reason="Synthetic independent bank verification",
    )
    with database.db() as c:
        return billing.settle_manual(c, env.request, invoice["tenant_id"], body)


def readiness(env, **changes):
    data = {
        "evidence_reference": "fixture-only-readiness-proof",
        "integration_owner": "synthetic-developer",
        "terms_and_data_rights": True,
        "inventory_mapping": True,
        "safe_policy": True,
        "sandbox_contract": True,
        "human_review": True,
        **changes,
    }
    with database.db() as c:
        return billing.attest_readiness(c, env.request, AGENCY_A.tenant_id, BusinessReadiness(**data))


def activate(env, invoice):
    return owner(env, "activate", BillingActivation(invoice_id=UUID(invoice["id"])))


def active(env):
    invoice = order(env)
    settlement(env, invoice)
    readiness(env)
    activate(env, invoice)
    return invoice


def counts(env, agency=AGENCY_A):
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        return tuple(
            c.execute(
                sql.SQL("SELECT count(*) AS n FROM {} WHERE tenant_id=%s").format(sql.Identifier(table)),
                (agency.tenant_id,),
            ).fetchone()["n"]
            for table in ("billing_terms", "usage_grants", "billing_receipts")
        )


def schedule(env):
    with database.db() as c:
        return billing.reconcile_terms(c, env.request, AGENCY_A.tenant_id)


def test_first_payment_has_no_term_or_grant_until_verified_owner_activation(billing_env):
    env = billing_env
    invoice = order(env, key="same-order")
    assert invoice["amount_vnd"] == 2000000 and invoice["purpose"] == "FIRST_TERM"
    assert order(env, key="same-order")["id"] == invoice["id"]
    assert settlement(env, invoice)["fulfillment"] == "AWAITING_ACTIVATION"
    assert counts(env) == (0, 0, 1)
    with pytest.raises(HTTPException):
        activate(env, invoice)
    readiness(env, human_review=False)
    with pytest.raises(HTTPException):
        activate(env, invoice)
    clock(env, env.instant + timedelta(seconds=1))
    readiness(env)
    assert activate(env, invoice)["fulfillment"] == "FULFILLED"
    assert activate(env, invoice)["id"] == invoice["id"]
    assert counts(env) == (1, 1, 1)
    term = owner(env)["terms"][0]
    assert datetime.fromisoformat(term["ends_at"]) - datetime.fromisoformat(term["starts_at"]) == timedelta(days=30)
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute("SELECT included_actions FROM tenant_entitlement_snapshots WHERE kind='SETUP'").fetchone()[
                "included_actions"
            ]
            == 0
        )


def test_receipt_and_activation_races_fulfill_once(billing_env):
    env = billing_env
    invoice = order(env)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: settlement(env, invoice, reference="same-transfer"), range(3)))
    assert all(r["status"] == "PAID" for r in results)
    readiness(env)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: activate(env, invoice), range(3)))
    assert all(r["fulfillment"] == "FULFILLED" for r in results)
    assert counts(env) == (1, 1, 1)


@pytest.mark.parametrize("difference", [-1, 1])
def test_wrong_amount_enters_review_without_grants(billing_env, difference):
    invoice = order(billing_env)
    assert settlement(billing_env, invoice, amount=invoice["amount_vnd"] + difference)["status"] == "REVIEW"
    assert counts(billing_env) == (0, 0, 1)


def test_double_transfer_is_distinct_receipt_and_review(billing_env):
    invoice = order(billing_env)
    settlement(billing_env, invoice, reference="transfer-one")
    assert settlement(billing_env, invoice, reference="transfer-two")["status"] == "REVIEW"
    assert counts(billing_env) == (0, 0, 2)
    with pytest.raises(HTTPException):
        activate(billing_env, invoice)


def test_global_bank_reference_conflict_cannot_fulfill_another_tenant(billing_env):
    env = billing_env
    a = order(env)
    b = order(env, agency=AGENCY_B)
    settlement(env, a, reference="global-ref")
    assert settlement(env, b, reference="global-ref")["status"] == "REVIEW"
    assert counts(env, AGENCY_B) == (0, 0, 0)
    assert settlement(env, b, reference="global-ref", account="other-synthetic-account")["status"] == "REVIEW"


def test_receipt_conflicting_evidence_is_reviewed(billing_env):
    invoice = order(billing_env)
    settlement(billing_env, invoice, reference="same-ref")
    assert settlement(billing_env, invoice, reference="same-ref", evidence="conflicting-evidence")["status"] == "REVIEW"


def test_early_renewal_has_no_grant_until_recorded_boundary_and_missed_scheduler(billing_env):
    env = billing_env
    active(env)
    clock(env, env.instant + timedelta(days=29))
    renewal = order(env)
    assert renewal["amount_vnd"] == 2500000 and renewal["purpose"] == "RENEWAL"
    settled = settlement(env, renewal)
    assert settled["fulfillment"] == "SCHEDULED" and counts(env) == (1, 1, 2)
    schedule(env)
    assert counts(env) == (1, 1, 2)
    clock(env, env.instant + timedelta(days=32))
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: schedule(env), range(2)))
    assert counts(env) == (2, 2, 2)
    terms = owner(env)["terms"]
    assert terms[0]["starts_at"] == terms[1]["ends_at"]
    assert datetime.fromisoformat(terms[0]["starts_at"]) == env.instant + timedelta(days=30)


def test_only_one_pending_renewal_and_cancel_preserves_current_term(billing_env):
    env = billing_env
    active(env)
    renewal = order(env)
    with pytest.raises(HTTPException):
        order(env)
    settlement(env, renewal)
    owner(env, "cancel")
    clock(env, env.instant + timedelta(days=31))
    schedule(env)
    assert counts(env) == (1, 1, 2)
    assert next(i for i in owner(env)["invoices"] if i["id"] == renewal["id"])["status"] == "REVIEW"


def test_expired_renewal_starts_at_actual_settlement_not_original_end(billing_env):
    env = billing_env
    active(env)
    clock(env, env.instant + timedelta(days=35))
    renewal = order(env)
    clock(env, env.instant + timedelta(days=36))
    settlement(env, renewal)
    assert counts(env) == (2, 2, 2)
    assert datetime.fromisoformat(owner(env)["terms"][0]["starts_at"]) == env.instant + timedelta(days=36)


def test_topup_creates_ninety_day_grant_no_term_and_late_topup_review(billing_env):
    env = billing_env
    active(env)
    clock(env, env.instant + timedelta(days=29))
    topup = order(env, "TOP_UP")
    settlement(env, topup, reference="pack-one")
    settlement(env, topup, reference="pack-one")
    assert counts(env) == (1, 2, 2)
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        g = c.execute("SELECT * FROM usage_grants WHERE kind='TOP_UP'").fetchone()
        assert g["expires_at"] - g["starts_at"] == timedelta(days=90)
    late = order(env, "TOP_UP")
    clock(env, env.instant + timedelta(days=30))
    assert settlement(env, late)["status"] == "REVIEW"
    assert counts(env) == (1, 2, 3)


def test_fixed_retention_boundaries_and_deletion_cutoff(billing_env):
    env = billing_env
    active(env)
    term = owner(env)["terms"][0]
    assert datetime.fromisoformat(term["manual_until"]) == env.instant + timedelta(days=37)
    assert datetime.fromisoformat(term["read_until"]) == env.instant + timedelta(days=60)
    assert datetime.fromisoformat(term["delete_after"]) == env.instant + timedelta(days=90)
    clock(env, env.instant + timedelta(days=89))
    late = order(env)
    clock(env, env.instant + timedelta(days=90))
    assert settlement(env, late)["status"] == "REVIEW"
    with pytest.raises(HTTPException):
        order(env)


def test_activation_deadline_and_audited_extension(billing_env):
    from src.models.billing import ActivationExtension

    env = billing_env
    invoice = order(env)
    settlement(env, invoice)
    readiness(env)
    clock(env, env.instant + timedelta(days=7))
    with pytest.raises(HTTPException):
        activate(env, invoice)
    with database.db() as c:
        billing.extend_activation(
            c,
            env.request,
            AGENCY_A.tenant_id,
            ActivationExtension(invoice_id=UUID(invoice["id"]), days=1, reason="Synthetic readiness reschedule"),
        )
    activate(env, invoice)
    assert counts(env) == (1, 1, 1)


def test_unverified_owner_and_operator_mfa_cannot_activate_or_settle(billing_env):
    env = billing_env
    invoice = order(env)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE users SET verified_email=NULL WHERE id=%s", (AGENCY_A.owner_id,))
    settlement(env, invoice)
    readiness(env)
    with pytest.raises(HTTPException):
        activate(env, invoice)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE auth_sessions SET mfa_verified_until=clock_timestamp()-interval '1 second' WHERE sale_id='operator'"
        )
    with pytest.raises(HTTPException):
        settlement(env, invoice)


def test_customer_cannot_forge_receipt_role_amount_or_financial_marker(billing_env):
    env = billing_env
    invoice = order(env)
    with pytest.raises(ValidationError):
        BillingOrder(kind="BASE_TERM", request_key="x", amount_vnd=1)
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("SELECT set_config('app.billing_internal','verified',true)")
        assert c.execute("SELECT billing_internal() AS valid").fetchone()["valid"] is False
        with pytest.raises(HTTPException):
            billing.command(c, "settle", {"invoice_id": invoice["id"]})
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM billing_invoices")
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO usage_grants SELECT * FROM usage_grants")
    assert env.clients["owner-a"].post("/api/hm/workspace/billing/settle", json={}).status_code == 404


def test_invoice_and_receipt_immutability_and_rollback(billing_env):
    env = billing_env
    invoice = order(env)
    settlement(env, invoice)
    with psycopg.connect(env.db.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE billing_receipts SET amount_vnd=1")
    with pytest.raises(RuntimeError), database.db() as c:
        with billing.operator_scope(c, env.request):
            billing.command(
                c,
                "readiness",
                BusinessReadiness(
                    evidence_reference="rollback",
                    integration_owner="fixture",
                    terms_and_data_rights=True,
                    inventory_mapping=True,
                    safe_policy=True,
                    sandbox_contract=True,
                    human_review=True,
                ),
                tenant_id=AGENCY_A.tenant_id,
            )
        raise RuntimeError("before commit")
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM billing_readiness").fetchone()["n"] == 0
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT current_setting('app.billing_internal',true) AS marker").fetchone()["marker"] == ""


def test_customer_routes_are_scoped_and_manual_provider_paths_absent(billing_env, monkeypatch):
    env = billing_env
    invoice = order(env)
    assert (
        env.clients["owner-b"]
        .post("/api/hm/workspace/billing/activate", json={"invoice_id": invoice["id"]})
        .status_code
        == 403
    )
    assert env.clients["sale-a"].get("/api/hm/workspace/billing").status_code == 403
    response = env.clients["owner-a"].get("/api/hm/workspace/billing")
    assert response.status_code == 200, response.text
    assert response.json()["provider_checkout_enabled"] is False
    monkeypatch.setattr(config, "settings", replace(config.settings, payment_mode="payos"))
    with pytest.raises(HTTPException) as error:
        order(env)
    assert error.value.status_code == 503


def test_suspension_preserves_billing_read_but_denies_purchase_activation_and_business(billing_env):
    env = billing_env
    invoice = order(env)
    settlement(env, invoice)
    readiness(env)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s", (AGENCY_A.tenant_id,))
    assert env.clients["owner-a"].get("/api/hm/workspace/billing").status_code == 200
    assert env.clients["owner-a"].get("/api/hm/tickets").status_code == 404
    with pytest.raises(HTTPException):
        activate(env, invoice)
    with pytest.raises(HTTPException):
        order(env)
    assert counts(env) == (0, 0, 1)


def test_late_initial_transfer_and_setup_topup_cannot_create_credits(billing_env):
    env = billing_env
    invoice = order(env)
    with pytest.raises(HTTPException):
        order(env, "TOP_UP")
    clock(env, env.instant + timedelta(days=7))
    assert settlement(env, invoice)["status"] == "REVIEW"
    assert counts(env) == (0, 0, 1)


def test_owner_cannot_use_operator_proof_to_activate_another_tenant(billing_env):
    env = billing_env
    invoice = order(env, agency=AGENCY_B)
    settlement(env, invoice)
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        with billing.operator_scope(c, env.request), pytest.raises(HTTPException):
            billing.command(
                c, "activate", BillingActivation(invoice_id=UUID(invoice["id"])), tenant_id=AGENCY_B.tenant_id
            )
    assert counts(env, AGENCY_B) == (0, 0, 1)
