"""A closed control plane; operators gain no implicit business context."""

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core.security import digest, new_token, verify_password
from src.core.tenant_context import current_tenant
from src.services import billing_service as billing
from src.services import identity_service as identity


def command(c, request, name, body=None, *, tenant_id=None):
    data = body.model_dump(mode="json") if hasattr(body, "model_dump") else dict(body or {})
    if tenant_id is not None:
        data["tenant_id"] = str(tenant_id)
    with billing.operator_scope(c, request):
        try:
            return c.execute("SELECT platform_command(%s,%s) AS result", (name, Jsonb(data))).fetchone()["result"]
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(403, "PLATFORM_OPERATOR_REQUIRED") from None
        except (psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation):
            raise HTTPException(409, "PLATFORM_VERSION_OR_STATE_CONFLICT") from None


def provision(c, request, body):
    data = body.model_dump(mode="json")
    data["owner_email"] = identity.normalize_email(body.owner_email)
    token = new_token()
    data["claim_digest"] = digest(token)
    result = command(c, request, "create", data)
    identity.queue_mail(c, data["owner_email"], "OWNER_CLAIM", token, tenant_id=result["id"])
    return result


def approve_support(c, body):
    ctx = current_tenant()
    if not ctx or ctx.kind != "MEMBER":
        raise HTTPException(403, "OWNER_APPROVAL_REQUIRED")
    user = c.execute("SELECT password_hash FROM users WHERE id=%s", (ctx.actor_id,)).fetchone()
    if not user or not verify_password(user["password_hash"], body.password):
        raise HTTPException(403, "OWNER_REAUTHENTICATION_REQUIRED")
    try:
        return c.execute(
            "SELECT platform_support_approve(%s) AS result",
            (Jsonb(body.model_dump(mode="json", exclude={"password"})),),
        ).fetchone()["result"]
    except (psycopg.errors.CheckViolation, psycopg.errors.InsufficientPrivilege):
        raise HTTPException(403, "OWNER_SUPPORT_AUTHORITY_REQUIRED") from None


def support_valid(c, request, grant_id, scope):
    with billing.operator_scope(c, request):
        return c.execute("SELECT platform_support_valid(%s,%s) AS valid", (grant_id, scope)).fetchone()["valid"]


def console(c, request, name, body=None):
    data = body.model_dump(mode="json") if hasattr(body, "model_dump") else dict(body or {})
    with billing.operator_scope(c, request):
        try:
            return c.execute("SELECT platform_console(%s,%s) AS result", (name, Jsonb(data))).fetchone()["result"]
        except psycopg.errors.UndefinedFunction:
            raise HTTPException(503, "PLATFORM_CONSOLE_MIGRATION_057_REQUIRED") from None
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(403, "PLATFORM_OPERATOR_REQUIRED") from None
        except (psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation):
            raise HTTPException(409, "CONSOLE_DATA_CONFLICT") from None


def reissue_claim(c, request, tenant_id, body):
    token = new_token()
    email = identity.normalize_email(body.owner_email)
    result = console(
        c,
        request,
        "claim",
        {"tenant_id": str(tenant_id), "owner_email": email, "claim_digest": digest(token), "reason": body.reason},
    )
    identity.queue_mail(c, email, "OWNER_CLAIM", token, tenant_id=tenant_id)
    return result
