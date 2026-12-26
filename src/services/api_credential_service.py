"""Machine credential lifecycle; dashboard cookies never confer machine authority."""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException

from src.core.config import settings
from src.core.tenant_context import TenantContext, apply_connection_context, current_tenant, tenant_scope

SCOPES = frozenset({'properties:read', 'properties:write', 'inventory:read', 'inventory:write', 'analysis:read', 'search:read', 'analysis:write', 'jobs:read', 'usage:read'})
PUBLIC_FIELDS = 'id,tenant_id,family_id,name,public_prefix,environment,scopes,state,version,expires_at,action_cap_per_term,created_at,last_used_at'


def secret_digest(token):
    if len(settings.api_key_secret) < 32:
        raise HTTPException(503, 'Machine credential configuration is unavailable')
    return hmac.new(settings.api_key_secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def key_manager(c):
    ctx = current_tenant()
    if not ctx or ctx.kind != 'MEMBER':
        raise HTTPException(403, 'Workspace key management is required')
    member = c.execute("SELECT role,key_manage FROM memberships WHERE id=%s AND state='ACTIVE' AND version=%s",
                       (ctx.membership_id, ctx.authority_version)).fetchone()
    if not member or not (member['role']=='OWNER' or (member['role']=='ADMIN' and member['key_manage'])):
        raise HTTPException(403, 'Workspace key management is required')
    return ctx


def event(c, identifier, action):
    ctx = current_tenant()
    c.execute('INSERT INTO api_key_events(id,tenant_id,credential_id,actor_id,action) VALUES (%s,%s,%s,%s,%s)',
              (uuid4(), ctx.tenant_id, identifier, ctx.actor_id, action))


def list_keys(c):
    key_manager(c)
    items = c.execute('SELECT '+PUBLIC_FIELDS+' FROM api_credentials ORDER BY created_at,id').fetchall()
    term = None
    if c.execute("SELECT to_regclass('usage_operations') AS present").fetchone()['present']:
        term = c.execute("SELECT id,ends_at FROM tenant_entitlement_snapshots WHERE kind='TERM' AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() ORDER BY starts_at DESC LIMIT 1").fetchone()
        counts = c.execute("SELECT actor_scope,count(*) FILTER(WHERE state='COMMITTED') AS used,count(*) FILTER(WHERE state IN ('RESERVED','UNKNOWN')) AS reserved FROM usage_operations WHERE entitlement_id=%s AND payer='TENANT' GROUP BY actor_scope", (term['id'] if term else None,)).fetchall()
        indexed = {row['actor_scope']: row for row in counts}
        for item in items:
            value = indexed.get('key:' + str(item['family_id']), {'used':0, 'reserved':0})
            item.update({'term_used':value['used'], 'term_reserved':value['reserved']})
    return {'items':items, 'resets_at':term['ends_at'] if term else None,
            'server_time':c.execute('SELECT clock_timestamp() AS instant').fetchone()['instant']}


def issue(c, name, scopes, expires_at, action_cap=None, *, family_id=None):
    ctx = key_manager(c)
    secret_digest('configuration-check')
    now = datetime.now(UTC)
    if expires_at.tzinfo is None or not now < expires_at <= now+timedelta(days=366):
        raise HTTPException(422, 'Expiry must be timezone-aware and within one year')
    scopes = sorted(set(scopes))
    if not scopes or not set(scopes)<=SCOPES:
        raise HTTPException(422, 'Unsupported credential scopes')
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-keys:'||%s,0))", (str(ctx.tenant_id),))
    tenant = c.execute('SELECT environment,state FROM tenants WHERE id=%s', (ctx.tenant_id,)).fetchone()
    from src.services import entitlement_service
    if entitlement_service.enabled(c):
        try:
            entitlement_service.require(c,'API_KEYS')
        except entitlement_service.CapabilityDeniedError as exc:
            raise HTTPException(409,exc.reason) from None
        capacity = {'capacity':c.execute("SELECT tenant_capacity('API_KEYS') AS capacity").fetchone()['capacity'],'source':'ENTITLEMENT'}
    else:
        capacity = c.execute('SELECT capacity,source FROM api_key_capacity').fetchone()
    if not tenant or tenant['state'] not in ('ACTIVE','PROVISIONING') or not capacity or (capacity['source']=='SYNTHETIC' and tenant['environment']!='SANDBOX'):
        raise HTTPException(409, 'An active key entitlement is required')
    if family_id is None:
        used = c.execute("SELECT count(DISTINCT family_id) AS n FROM api_credentials WHERE state='ACTIVE' AND expires_at>now()").fetchone()['n']
        if used >= capacity['capacity']:
            raise HTTPException(409, 'Active key capacity is exhausted')
        family_id = uuid4()
    identifier = uuid4()
    prefix = ('hm_sbx_' if tenant['environment']=='SANDBOX' else 'hm_live_')+identifier.hex[:16]
    token = prefix+'.'+secrets.token_urlsafe(32)
    c.execute('INSERT INTO api_credentials(id,tenant_id,family_id,name,public_prefix,secret_digest,environment,scopes,expires_at,action_cap_per_term,created_by) '
              'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
              (identifier,ctx.tenant_id,family_id,name,prefix,secret_digest(token),tenant['environment'],scopes,expires_at,action_cap,ctx.actor_id))
    event(c, identifier, 'CREATED')
    return {'credential': c.execute('SELECT '+PUBLIC_FIELDS+' FROM api_credentials WHERE id=%s',(identifier,)).fetchone(), 'key':token}


def rotate(c, identifier, overlap_seconds):
    ctx = key_manager(c)
    if not 0 <= overlap_seconds <= 86400:
        raise HTTPException(422, 'Rotation overlap must be at most one day')
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-keys:'||%s,0))", (str(ctx.tenant_id),))
    old = c.execute("SELECT * FROM api_credentials WHERE id=%s AND state='ACTIVE' AND expires_at>now() FOR UPDATE", (identifier,)).fetchone()
    if not old:
        raise HTTPException(404, 'Active credential is unavailable')
    if c.execute("SELECT id FROM api_credentials WHERE family_id=%s AND id<>%s AND created_at>%s AND state='ACTIVE' AND expires_at>now()",
                 (old['family_id'],identifier,old['created_at'])).fetchone():
        raise HTTPException(409, 'Rotate the current credential rather than its overlap predecessor')
    # Revoke any older predecessor before allowing another overlap.
    c.execute("UPDATE api_credentials SET state='REVOKED',version=version+1 WHERE family_id=%s AND id<>%s AND state='ACTIVE'", (old['family_id'],identifier))
    result = issue(c, old['name'], old['scopes'], old['expires_at'], old['action_cap_per_term'], family_id=old['family_id'])
    c.execute("UPDATE api_credentials SET expires_at=LEAST(expires_at,now()+%s*interval '1 second'),state=%s,version=version+1 WHERE id=%s",
              (overlap_seconds,'ACTIVE' if overlap_seconds else 'REVOKED',identifier))
    event(c, identifier, 'ROTATED')
    return result


def revoke(c, identifier):
    ctx = key_manager(c)
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-keys:'||%s,0))", (str(ctx.tenant_id),))
    row = c.execute("UPDATE api_credentials SET state='REVOKED',version=version+1 WHERE id=%s RETURNING id", (identifier,)).fetchone()
    if not row:
        raise HTTPException(404, 'Credential is unavailable')
    event(c, identifier, 'REVOKED')
    return {'id':identifier,'state':'REVOKED'}


def authenticate(c, request, required_scope=None):
    if not settings.tenant_enforcement:
        raise HTTPException(404, 'Machine service is unavailable')
    if request.headers.get('origin') or request.headers.get('sec-fetch-site'):
        raise HTTPException(403, 'Use machine credentials from your backend')
    authorization = request.headers.get('authorization','')
    token = authorization[7:] if authorization.startswith('Bearer ') else ''
    if not 40 <= len(token) <= 160 or not token.startswith(('hm_sbx_','hm_live_')):
        raise HTTPException(401, 'Machine credential is unavailable')
    keyed = secret_digest(token)
    c.execute("SELECT set_config('app.api_digest',%s,true)", (keyed,))
    try:
        row = c.execute("SELECT k.*,t.state AS tenant_state,t.environment AS tenant_environment FROM api_credentials k JOIN tenants t ON t.id=k.tenant_id WHERE k.secret_digest=%s",
                        (keyed,)).fetchone()
    finally:
        c.execute("SELECT set_config('app.api_digest','',true)")
    if not row or row['state']!='ACTIVE' or row['expires_at']<=datetime.now(UTC) or row['tenant_state'] not in ('ACTIVE','PROVISIONING') or row['environment']!=row['tenant_environment']:
        raise HTTPException(401, 'Machine credential is unavailable')
    expected = 'hm_sbx_' if row['environment']=='SANDBOX' else 'hm_live_'
    aliases = {'inventory:read': {'inventory:read', 'inventory:write', 'properties:read', 'properties:write'}, 'inventory:write': {'inventory:write', 'properties:write'}}
    allowed_scope = required_scope is None or bool(set(row['scopes']) & aliases.get(required_scope, {required_scope}))
    if not token.startswith(expected) or not allowed_scope:
        raise HTTPException(403, 'Credential scope is insufficient')
    ctx = TenantContext(row['tenant_id'],str(row['id']),'API',authority_version=row['version'],
                        api_credential_id=row['id'],api_digest=keyed)
    with tenant_scope(ctx):
        apply_connection_context(c)
        from src.services.entitlement_service import enabled
        if row['tenant_state']=='PROVISIONING' and (not enabled(c) or not c.execute("SELECT tenant_capacity('API_KEYS') AS capacity").fetchone()['capacity']):
            raise HTTPException(403,'SETUP_WINDOW_EXPIRED')
        if row['environment']=='SANDBOX' and not enabled(c):
            allowance = c.execute('SELECT * FROM sandbox_allowances WHERE expires_at>now() AND used_provider_attempts<max_provider_attempts').fetchone()
            if not allowance:
                raise HTTPException(403, 'Sandbox allowance is unavailable')
        c.execute('UPDATE api_credentials SET last_used_at=now() WHERE id=%s', (row['id'],))
        event(c, row['id'], 'AUTHENTICATED')
    return ctx
