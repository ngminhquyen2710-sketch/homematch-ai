"""Prepaid lifecycle, shared by operator settlement and customer activation.

The SQL command is the financial trust boundary. HTTP may not select an
amount/period for a customer invoice, nor attest business readiness.
"""

from contextlib import contextmanager

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core import config
from src.core.security import digest
from src.services import identity_service
from src.services.subscription_catalog import describe_plans


def command(c, name, body=None, *, tenant_id=None):
    if name == "order" and config.settings.payment_mode != "manual_bank":
        raise HTTPException(503, "PAYMENT_PROVIDER_NOT_ENABLED")
    data = body.model_dump(mode="json") if hasattr(body, "model_dump") else dict(body or {})
    if tenant_id is not None:
        data["tenant_id"] = str(tenant_id)
    try:
        return c.execute("SELECT billing_command(%s,%s) AS result", (name, Jsonb(data))).fetchone()["result"]
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "BILLING_AUTHORITY_REQUIRED") from None
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "BILLING_ORDER_OR_REFERENCE_CONFLICT") from None
    except psycopg.errors.CheckViolation:
        raise HTTPException(409, "BILLING_STATE_OR_READINESS_CONFLICT") from None


@contextmanager
def operator_scope(c, request):
    """Pass a verified bearer digest, never a caller-selected operator ID."""
    identity_service.require_platform(c, request, "OPERATOR")
    c.execute("SELECT set_config('app.billing_session_hash',%s,true)", (digest(request.cookies.get("hm_sale", "")),))
    try:
        yield
    finally:
        # A failed SQL command aborts the transaction; rollback discards LOCAL.
        if c.info.transaction_status != psycopg.pq.TransactionStatus.INERROR:
            c.execute("SELECT set_config('app.billing_session_hash','',true)")


def view(c):
    result = command(c, "view")
    result["plans"] = describe_plans(result.get("plans") or [])
    result["receipts"] = c.execute(
        "SELECT id,invoice_id,amount_vnd,currency,verified_at,evidence_reference,reason FROM billing_receipts ORDER BY verified_at DESC LIMIT 100"
    ).fetchall()
    if c.execute("SELECT to_regprocedure('billing_latest_readiness()') AS name").fetchone()["name"]:
        result["readiness"] = c.execute("SELECT billing_latest_readiness() AS value").fetchone()["value"]
    else:
        result["readiness"] = c.execute(
            "SELECT integration_owner,terms_and_data_rights,inventory_mapping,safe_policy,sandbox_contract,human_review,verified_at FROM billing_readiness ORDER BY verified_at DESC LIMIT 1"
        ).fetchone()
    result["billing_role"] = c.execute("SELECT billing_member() AS role").fetchone()["role"]
    result["server_time"] = c.execute("SELECT billing_clock() AS instant").fetchone()["instant"]
    return {
        **result,
        "payment_mode": config.settings.payment_mode,
        "provider_checkout_enabled": False,
        "bank_instructions_status": "VERIFIED_SELLER_ACCOUNT_REQUIRED",
    }


def order(c, body):
    return command(c, "order", body)


def activate(c, body):
    # Password is an HTTP proof, never part of financial command/audit data.
    return command(c, "activate", {"invoice_id": str(body.invoice_id)})


def settle_manual(c, request, tenant_id, body):
    with operator_scope(c, request):
        return command(c, "settle", body, tenant_id=tenant_id)


def attest_readiness(c, request, tenant_id, body):
    with operator_scope(c, request):
        return command(c, "readiness", body, tenant_id=tenant_id)


def reconcile_terms(c, request, tenant_id):
    with operator_scope(c, request):
        return command(c, "schedule", tenant_id=tenant_id)


def extend_activation(c, request, tenant_id, body):
    with operator_scope(c, request):
        return command(c, "extend", body, tenant_id=tenant_id)
