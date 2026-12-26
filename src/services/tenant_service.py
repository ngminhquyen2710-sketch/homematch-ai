"""Resolve a tenant selector only against an authenticated global identity."""
from uuid import UUID

from fastapi import HTTPException

from src.core.security import digest
from src.core.tenant_context import TenantContext, apply_connection_context


def resolve_membership(connection, user_id: UUID, tenant_id: UUID, *, billing_only=False) -> TenantContext:
    apply_connection_context(connection)
    connection.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
    try:
        row = connection.execute(
            "SELECT m.id,m.tenant_id,m.version,m.role,m.sales_capability,t.state,u.session_version "
            "FROM memberships m JOIN users u ON u.id=m.user_id JOIN tenants t ON t.id=m.tenant_id "
            "WHERE m.user_id=%s AND m.tenant_id=%s AND m.state='ACTIVE' AND u.state='ACTIVE' "
            "AND (t.state IN ('PROVISIONING','ACTIVE') OR (%s AND t.state IN ('SUSPENDED','CLOSING') "
            "AND (m.role='OWNER' OR (m.role='ADMIN' AND m.billing_manage))))",
            (user_id, tenant_id, billing_only),
        ).fetchone()
    finally:
        connection.execute("SELECT set_config('app.user_id', '', true)")
    if not row:
        raise HTTPException(404, "Workspace is unavailable")
    return TenantContext(row["tenant_id"], str(user_id), "MEMBER", row["id"], row["version"], row['session_version'])


def browser_context(connection, request, *, selected_tenant=None) -> TenantContext:
    session = connection.execute(
        "SELECT a.selected_membership_id,a.user_version,a.membership_version,u.id AS user_id,u.session_version "
        "FROM auth_sessions a JOIN sales s ON s.id=a.sale_id JOIN users u ON u.legacy_sale_id=s.id "
        "WHERE a.token_hash=%s AND a.expires_at>now() AND s.active AND u.state='ACTIVE'",
        (digest(request.cookies.get('hm_sale', '')),),
    ).fetchone()
    if not session or session['user_version'] != session['session_version']:
        raise HTTPException(401, 'Sign in again')
    raw = request.headers.get('x-homematch-workspace')
    if selected_tenant is not None:
        if raw and raw!=str(selected_tenant):
            raise HTTPException(404, 'Workspace is unavailable')
        tenant_id = selected_tenant
    elif raw:
        try:
            tenant_id = UUID(raw)
        except ValueError:
            raise HTTPException(400, 'Select a valid workspace') from None
    else:
        connection.execute("SELECT set_config('app.user_id',%s,true)", (str(session['user_id']),))
        try:
            memberships = connection.execute(
                "SELECT id,tenant_id FROM memberships WHERE user_id=%s AND state='ACTIVE' "
                "AND (%s::uuid IS NULL OR id=%s)",
                (session['user_id'], session['selected_membership_id'], session['selected_membership_id']),
            ).fetchall()
        finally:
            connection.execute("SELECT set_config('app.user_id','',true)")
        if len(memberships) != 1:
            raise HTTPException(400, 'Select an authorized workspace')
        tenant_id = memberships[0]['tenant_id']
    billing_only = any(request.url.path == prefix or request.url.path.startswith(prefix + '/')
                       for prefix in ('/api/hm/workspace/billing', '/api/v1/workspace/billing'))
    chosen = resolve_membership(connection, session['user_id'], tenant_id, billing_only=billing_only)
    if chosen.membership_id == session['selected_membership_id'] and session['membership_version'] != chosen.authority_version:
        raise HTTPException(401, 'Membership changed; sign in again')
    return chosen
