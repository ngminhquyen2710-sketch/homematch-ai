"""Resolve approved public routing before deriving a limited buyer capability."""
import ipaddress
import socket
import time
from dataclasses import replace
from functools import lru_cache
from uuid import uuid4

from fastapi import HTTPException

from src.core.config import settings
from src.core.security import digest, new_token
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from src.services.tenant_service import browser_context


@lru_cache(maxsize=32)
def _proxy_addresses(host, time_bucket):
    # Track private service DNS across redeploys; DNS failure must fail closed.
    try:
        return frozenset(row[4][0] for row in socket.getaddrinfo(host, None))
    except OSError:
        return frozenset()


def public_host(request):
    host = (request.url.hostname or '').lower()
    peer = request.client.host if request.client else ''
    forwarded = request.headers.get('x-forwarded-host')
    try:
        trusted = any(ipaddress.ip_address(peer) in ipaddress.ip_network(value.strip())
                      for value in settings.trusted_proxies.split(',') if value.strip())
    except ValueError:
        trusted = False
    if not trusted:
        trusted = any(peer in _proxy_addresses(value.strip(), int(time.monotonic() // 30))
                      for value in settings.trusted_proxy_hosts.split(',') if value.strip())
    if forwarded and trusted:
        if ',' in forwarded or '/' in forwarded or '@' in forwarded or len(forwarded)>255:
            raise HTTPException(404, 'Agency route is unavailable')
        host = forwarded.split(':', 1)[0].lower()
    return host


def guest_cookie_name(tenant_id):
    return 'hm_cust_' + tenant_id.hex


def guest_token(request):
    route = getattr(request.state, 'public_route', None)
    return request.cookies.get(guest_cookie_name(route['tenant_id']) if route else 'hm_cust', '')


def resolve_public_request(c, request, slug, suffix):
    if not settings.tenant_enforcement:
        raise HTTPException(404, 'Agency routing requires tenant mode')
    host = public_host(request)
    if slug is None:
        # An explicit approved default preserves the original site on shared hosts.
        if not settings.public_host_routing:
            raise HTTPException(404, 'Agency route is unavailable')
        if settings.public_default_agency_slug:
            route = c.execute("SELECT r.* FROM tenant_public_routes r JOIN tenants t ON t.id=r.tenant_id "
                              "WHERE r.host=%s AND r.slug=%s AND r.approved AND t.state='ACTIVE'",
                              (host, settings.public_default_agency_slug)).fetchone()
        else:
            routes = c.execute("SELECT r.* FROM tenant_public_routes r JOIN tenants t ON t.id=r.tenant_id "
                               "WHERE r.host=%s AND r.approved AND t.state='ACTIVE' LIMIT 2", (host,)).fetchall()
            route = routes[0] if len(routes) == 1 else None
    else:
        route = c.execute("SELECT r.* FROM tenant_public_routes r JOIN tenants t ON t.id=r.tenant_id "
                          "WHERE r.slug=%s AND r.host=%s AND r.approved AND t.state='ACTIVE'", (slug, host)).fetchone()
    if not route:
        raise HTTPException(404, 'Agency route is unavailable')
    request.state.public_route = route
    public = TenantContext(route['tenant_id'], str(route['id']), 'PUBLIC', public_route_id=route['id'])
    if suffix == 'customer/visit' and request.method == 'POST':
        if not route['catalog_enabled']:
            raise HTTPException(404, 'Agency route is unavailable')
        return public
    role_hint = (request.headers.get('x-homematch-role') or request.query_params.get('role') or '').upper()
    if suffix.startswith('conversations/') and request.cookies.get('hm_sale') and role_hint!='CUSTOMER':
        return browser_context(c, request, selected_tenant=route['tenant_id'])
    if suffix in ('result','feedback'):
        authorization = request.headers.get('authorization','')
        if not authorization.startswith('Bearer ') or len(authorization)>200:
            raise HTTPException(404, 'Result is unavailable')
        candidate = replace(public, kind='RESULT', credential_digest=digest(authorization[7:]))
        with tenant_scope(candidate):
            apply_connection_context(c)
            session = c.execute('SELECT id FROM customer_sessions WHERE public_hash=%s AND public_expires>now()',
                                (candidate.credential_digest,)).fetchone()
        if not session:
            raise HTTPException(404, 'Result is unavailable')
        return replace(candidate, actor_id=session['id'], guest_session_id=session['id'])
    if suffix.startswith('customer/') or suffix.startswith('conversations/'):
        token = guest_token(request)
        if token:
            candidate = replace(public, credential_digest=digest(token))
            with tenant_scope(candidate):
                apply_connection_context(c)
                credential = c.execute('SELECT session_id FROM customer_credentials WHERE token_hash=%s AND expires_at>now()',
                                       (candidate.credential_digest,)).fetchone()
            if credential:
                guest = replace(candidate, kind='GUEST', actor_id=credential['session_id'], guest_session_id=credential['session_id'])
                if suffix == 'customer/session/new' and request.method == 'POST':
                    if not route['intake_enabled']:
                        raise HTTPException(404, 'Agency route is unavailable')
                    with tenant_scope(guest):
                        apply_connection_context(c)
                        conversation = c.execute('SELECT status FROM conversations WHERE session_id=%s',
                                                 (credential['session_id'],)).fetchone()
                    if conversation and conversation['status'] == 'CLOSED':
                        session_id, token = str(uuid4()), new_token()
                        request.state.new_guest_token = token
                        return replace(public, kind='INTAKE', actor_id=session_id, guest_session_id=session_id, credential_digest=digest(token))
                return guest
        if suffix=='customer/session' and request.method=='POST' and route['intake_enabled']:
            session_id, token = str(uuid4()), new_token()
            request.state.new_guest_token = token
            return replace(public, kind='INTAKE', actor_id=session_id, guest_session_id=session_id, credential_digest=digest(token))
        raise HTTPException(401, 'Buyer session is unavailable')
    return public
