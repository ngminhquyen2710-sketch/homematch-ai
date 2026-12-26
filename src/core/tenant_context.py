"""Trusted task-local authorization, applied to the actual SQL transaction."""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal
from uuid import UUID


@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID
    actor_id: str
    kind: Literal["MEMBER", "GUEST", "API", "SERVICE", "PUBLIC", "INTAKE", "RESULT"]
    membership_id: UUID | None = None
    authority_version: int = 1
    identity_version: int = 1
    public_route_id: UUID | None = None
    guest_session_id: str | None = None
    chatbot_conversation_id: str | None = None
    credential_digest: str | None = None
    api_credential_id: UUID | None = None
    api_digest: str | None = None
    job_id: UUID | None = None
    job_fence: int | None = None
    job_lease_digest: str | None = None
    maintenance_id: UUID | None = None
    maintenance_digest: str | None = None


_context: ContextVar[TenantContext | None] = ContextVar("homematch_tenant", default=None)


def current_tenant() -> TenantContext | None:
    return _context.get()


@contextmanager
def tenant_scope(context: TenantContext):
    existing = current_tenant()
    if existing is not None and existing != context:
        raise ValueError("Cannot switch tenant/authority inside an active scope")
    token = _context.set(context)
    try:
        yield context
    finally:
        _context.reset(token)


ROLE_CHECK = """
SELECT r.rolsuper,r.rolbypassrls,
       EXISTS (SELECT 1 FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
               WHERE t.relowner=r.oid AND n.nspname=current_schema()
                 AND t.relkind IN ('r','p')) AS owns_tables
FROM pg_roles r WHERE r.rolname=current_user
"""
CONTEXT_SQL = """SELECT set_config('app.tenant_id', %s, true), set_config('app.actor_id', %s, true),
    set_config('app.membership_id', %s, true), set_config('app.authority_version', %s, true),
    set_config('app.identity_version', %s, true), set_config('app.actor_kind', %s, true), set_config('app.user_id', '', true),
    set_config('app.invite_digest','',true), set_config('app.claim_operator','',true),
    set_config('app.public_route_id',%s,true), set_config('app.guest_session_id',%s,true),
    set_config('app.credential_digest',%s,true), set_config('app.guest_invalidation','',true), set_config('app.api_credential_id',%s,true),
    set_config('app.api_digest',%s,true), set_config('app.job_id',%s,true),
    set_config('app.job_fence',%s,true), set_config('app.job_lease_digest',%s,true),
    set_config('app.maintenance_id',%s,true), set_config('app.maintenance_digest',%s,true),
    set_config('app.maintenance_session_hash','',true), set_config('app.ai_scope','',true), set_config('app.ai_log_internal','',true),
    set_config('app.billing_session_hash','',true), set_config('app.billing_internal','',true),
    set_config('app.platform_internal','',true), set_config('app.internal_bootstrap','',true), set_config('app.diagnostic_session_hash','',true), set_config('app.commercial_inventory_internal','',true), set_config('app.lifecycle_internal','',true), set_config('app.offboarding_internal','',true), set_config('app.retention_internal','',true)"""


def apply_connection_context(connection, *, enforce_role: bool = True):
    if connection.autocommit:
        raise ValueError("Tenant context requires a transaction, never autocommit")
    if enforce_role:
        row = connection.execute(ROLE_CHECK).fetchone()
        values = tuple(row.values()) if isinstance(row, dict) else row
        if not values or any(values):
            raise PermissionError("Tenant runtime must not own tables, be superuser or bypass RLS")
    context = current_tenant()
    connection.execute(CONTEXT_SQL, (str(context.tenant_id) if context else "", context.actor_id if context else "",
                                     str(context.membership_id) if context and context.membership_id else "",
                                     str(context.authority_version) if context else "", str(context.identity_version) if context else "",
                                     context.kind if context else "", str(context.public_route_id) if context and context.public_route_id else "",
                                     context.guest_session_id if context and context.guest_session_id else "",
                                     context.credential_digest if context and context.credential_digest else "",
                                     str(context.api_credential_id) if context and context.api_credential_id else "",
                                     context.api_digest if context and context.api_digest else "",
                                     str(context.job_id) if context and context.job_id else "",
                                     str(context.job_fence) if context and context.job_fence is not None else "",
                                     context.job_lease_digest if context and context.job_lease_digest else "",
                                     str(context.maintenance_id) if context and context.maintenance_id else "",
                                     context.maintenance_digest if context and context.maintenance_digest else ""))


def install_sqlalchemy_context(engine):
    """Set LOCAL context at each transaction, including reused pooled connections."""
    from sqlalchemy import event, text

    @event.listens_for(engine, "begin")
    def bind_context(connection):
        if connection.dialect.name != "postgresql":
            return
        context = current_tenant()
        if context is not None or os.getenv("HM_TENANT_ENFORCEMENT", "false").lower() == "true":
            row = connection.execute(text(ROLE_CHECK)).one()
            if any(row):
                raise PermissionError("Tenant runtime must not own tables, be superuser or bypass RLS")
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true), "
                                "set_config('app.actor_id', :actor, true), set_config('app.membership_id', :membership, true), "
                                "set_config('app.authority_version', :version, true), set_config('app.actor_kind', :kind, true), "
                                "set_config('app.identity_version', :identity, true), "
                                "set_config('app.user_id', '', true), set_config('app.invite_digest','',true), "
                                "set_config('app.claim_operator','',true), set_config('app.public_route_id',:route,true), "
                                "set_config('app.guest_session_id',:guest,true), set_config('app.credential_digest',:credential,true), "
                                "set_config('app.guest_invalidation','',true), set_config('app.api_credential_id',:key,true), "
                                "set_config('app.api_digest',:key_digest,true), set_config('app.job_id',:job,true), "
                                "set_config('app.job_fence',:fence,true), set_config('app.job_lease_digest',:lease,true), "
                                "set_config('app.maintenance_id',:maintenance,true), set_config('app.maintenance_digest',:maintenance_digest,true), "
                                "set_config('app.maintenance_session_hash','',true), set_config('app.ai_scope','',true), set_config('app.ai_log_internal','',true), "
                                "set_config('app.billing_session_hash','',true), set_config('app.billing_internal','',true), "
                                "set_config('app.platform_internal','',true), set_config('app.diagnostic_session_hash','',true), set_config('app.commercial_inventory_internal','',true), set_config('app.lifecycle_internal','',true), set_config('app.offboarding_internal','',true), set_config('app.retention_internal','',true)"),
                           {"tenant": str(context.tenant_id) if context else "",
                            "actor": context.actor_id if context else "",
                            "membership": str(context.membership_id) if context and context.membership_id else "",
                            "version": str(context.authority_version) if context else "",
                            "identity": str(context.identity_version) if context else "",
                            "kind": context.kind if context else "",
                            "route": str(context.public_route_id) if context and context.public_route_id else "",
                            "guest": context.guest_session_id if context and context.guest_session_id else "",
                            "credential": context.credential_digest if context and context.credential_digest else "",
                            "key": str(context.api_credential_id) if context and context.api_credential_id else "",
                            "key_digest": context.api_digest if context and context.api_digest else "",
                            "job": str(context.job_id) if context and context.job_id else "",
                            "fence": str(context.job_fence) if context and context.job_fence is not None else "",
                            "lease": context.job_lease_digest if context and context.job_lease_digest else "",
                            "maintenance": str(context.maintenance_id) if context and context.maintenance_id else "",
                            "maintenance_digest": context.maintenance_digest if context and context.maintenance_digest else ""})


@contextmanager
def guest_invalidation(connection):
    context = current_tenant()
    if context is None or context.kind != 'GUEST':
        yield
        return
    with connection.transaction():
        connection.execute("SELECT set_config('app.guest_invalidation','verified',true)")
        yield
        connection.execute("SELECT set_config('app.guest_invalidation','',true)")
