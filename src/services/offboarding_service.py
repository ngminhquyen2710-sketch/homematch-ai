"""Absolute business cutoffs and short, identity-bound private exports."""

import json

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core.tenant_context import current_tenant
from src.services import billing_service, identity_service


def enabled(c):
    return bool(c.execute("SELECT to_regprocedure('offboarding_current_window()') AS name").fetchone()["name"])


def window(c):
    return c.execute("SELECT offboarding_current_window() AS value").fetchone()["value"]


def require_request_access(c, request):
    if not current_tenant() or not enabled(c):
        return
    path = request.url.path
    suffix = path.split("/", 3)[-1]
    if suffix.startswith("workspace/billing"):
        return  # Finance has its own current owner/delegate authority.
    phase = window(c)["phase"]
    if phase in ("SUPPORT", "DELETE_ELIGIBLE"):
        raise HTTPException(403, "SELF_SERVICE_ACCESS_EXPIRED")
    if request.method in ("GET", "HEAD", "OPTIONS") or phase in ("ACTIVE", "UNPAID"):
        return
    # Paid-end grace permits only work on existing consultations and exports.
    if suffix == "search" and path.startswith("/api/public/v1/"):
        return  # Explicit structured search is a read, never AI extraction.
    if phase == "MANUAL" and (suffix.startswith("workspace/exports") or
        ("conversations/" in suffix and not any(part in suffix for part in
        ("publish", "analysis", "jobs", "assistant-runs")))):
        return
    if phase == "READ" and suffix.startswith("workspace/exports"):
        return
    raise HTTPException(403, "PAID_TERM_ENDED_MANUAL_ONLY" if phase == "MANUAL" else "READ_ONLY_WINDOW")


def command(c, name, data=None):
    try:
        return c.execute("SELECT offboarding_command(%s,%s) AS value", (name, Jsonb(data or {}))).fetchone()["value"]
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "OWNER_EXPORT_AUTHORITY_OR_WINDOW_REQUIRED") from None
    except psycopg.errors.CheckViolation:
        raise HTTPException(409, "EXPORT_LIMIT_OR_STATE_CONFLICT") from None


def export(c, password):
    identity_service.reauthenticate(c, password)
    payload = command(c, "capture")
    encrypted = identity_service.cipher().encrypt(json.dumps(payload, ensure_ascii=False).encode()).decode()
    return command(c, "store", {"encrypted_payload": encrypted})


def download(c, identifier):
    value = command(c, "download", {"export_id": str(identifier)})
    return identity_service.cipher().decrypt(value["encrypted_payload"].encode())


def close(c, password, version, reason):
    identity_service.reauthenticate(c, password)
    value = command(c, "status")  # Requires owner, not a billing delegate.
    subscription = billing_service.command(c, 'view')['subscription']
    if not subscription or subscription['version'] != version:
        raise HTTPException(409, 'SUBSCRIPTION_VERSION_CHANGED')
    billing_service.command(c, "cancel")
    from src.core.database import audit
    from src.core.tenant_context import current_tenant
    audit(c, None, current_tenant().actor_id, 'OWNER_CLOSURE_REQUESTED', {'reason': reason, 'version': version})
    return {**value, "cancel_at_term_end": True, "current_paid_term_preserved": True}


def support_export(c, request, grant_id):
    with billing_service.operator_scope(c, request):
        proof = {"grant_id": str(grant_id)}
        payload = command(c, "capture", proof)
        encrypted = identity_service.cipher().encrypt(json.dumps(payload, ensure_ascii=False).encode()).decode()
        return command(c, "store", {**proof, "encrypted_payload": encrypted})


def support_download(c, request, grant_id, identifier):
    with billing_service.operator_scope(c, request):
        value = command(c, "download", {"grant_id": str(grant_id), "export_id": str(identifier)})
        return identity_service.cipher().decrypt(value["encrypted_payload"].encode())


def retention(c, request, name, data):
    with billing_service.operator_scope(c, request):
        try:
            return c.execute('SELECT retention_command(%s,%s) AS value', (name, Jsonb(data))).fetchone()['value']
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(403, 'RETENTION_OPERATOR_MFA_REQUIRED') from None
        except (psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation):
            raise HTTPException(409, 'RETENTION_POLICY_HOLD_OR_EVIDENCE_CONFLICT') from None
