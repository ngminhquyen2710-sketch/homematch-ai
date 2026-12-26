"""Verified identity lifecycle; mail is durable and transport-independent."""
import json
import re
import secrets
import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pyotp
from fastapi import HTTPException
from psycopg import sql
from psycopg.errors import CheckViolation, UniqueViolation
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.database import audit
from src.core.identity_crypto import identity_cipher
from src.core.security import DUMMY_HASH, digest, hasher, new_token, verify_password
from src.core.tenant_context import TenantContext, apply_connection_context, current_tenant, tenant_scope


def require_lifecycle(c):
    if not settings.tenant_enforcement or not c.execute("SELECT to_regclass('identity_tokens') AS name").fetchone()['name']:
        raise HTTPException(503, 'Identity lifecycle is not enabled')


def cipher():
    try:
        return identity_cipher(settings)
    except (ValueError, TypeError):
        raise HTTPException(503, 'Identity security configuration is unavailable') from None


def normalize_email(value):
    value = value.strip().lower()
    if len(value)>254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value):
        raise HTTPException(422, 'Enter a valid email address')
    return value


def reauthenticate(c, password):
    ctx = current_tenant()
    if not ctx or ctx.kind != 'MEMBER' or not c.execute('SELECT tenant_member_authority_valid() AS valid').fetchone()['valid']:
        raise HTTPException(403, 'WORKSPACE_AUTHORITY_REQUIRED')
    row = c.execute('SELECT password_hash,verified_email FROM users WHERE id=%s', (ctx.actor_id,)).fetchone()
    if not row or not row['verified_email'] or not password or not verify_password(row['password_hash'], password):
        raise HTTPException(403, 'VERIFIED_PASSWORD_REAUTHENTICATION_REQUIRED')


def queue_mail(c, email, purpose, token, *, tenant_id=None):
    payload = cipher().encrypt(json.dumps({'token': token, 'purpose': purpose}).encode()).decode()
    if c.execute("SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_name='identity_mail_outbox' AND column_name='tenant_id') AS enabled").fetchone()['enabled']:
        c.execute('INSERT INTO identity_mail_outbox(id,recipient,purpose,encrypted_payload,tenant_id) VALUES (%s,%s,%s,%s,coalesce(%s::uuid,nullif(current_setting(\'app.tenant_id\',true),\'\')::uuid))',
                  (uuid4(),email,purpose,payload,tenant_id))
    else:
        c.execute('INSERT INTO identity_mail_outbox(id,recipient,purpose,encrypted_payload) VALUES (%s,%s,%s,%s)',
                  (uuid4(), email, purpose, payload))


def issue_invitation(c, email, role):
    require_lifecycle(c)
    ctx = current_tenant()
    actor = c.execute('SELECT role FROM memberships WHERE id=%s', (ctx.membership_id,)).fetchone()
    if not actor or actor['role'] not in ('OWNER', 'ADMIN'):
        raise HTTPException(403, 'Member administration is required')
    email = normalize_email(email)
    if role not in ('ADMIN', 'SALE'):
        raise HTTPException(422, 'Select admin or sales membership')
    token, invitation_id = new_token(), uuid4()
    try:
        c.execute("INSERT INTO invitations(id,email,intended_role,token_digest,expires_at,invited_by) "
                  "VALUES (%s,%s,%s,%s,now()+interval '48 hours',%s)",
                  (invitation_id, email, role, digest(token), ctx.membership_id))
    except CheckViolation:
        raise HTTPException(409, 'MEMBERSHIP_CAPACITY_OR_SETUP_WINDOW_CONFLICT') from None
    queue_mail(c, email, 'INVITE', token)
    audit(c, None, ctx.actor_id, 'INVITATION_ISSUED', {'id': str(invitation_id), 'role': role})
    return {'id': str(invitation_id), 'delivery': 'QUEUED'}


def accept_invitation(c, token, password, *, owner=False):
    require_lifecycle(c)
    if not 12<=len(password)<=200:
        raise HTTPException(422, 'Password must contain 12 to 200 characters')
    apply_connection_context(c)
    c.execute("SELECT set_config('app.invite_digest',%s,true)", (digest(token),))
    table = 'owner_claims' if owner else 'invitations'
    invitation = c.execute(sql.SQL('SELECT * FROM {} WHERE token_digest=%s').format(sql.Identifier(table)),
                           (digest(token),)).fetchone()
    if not invitation:
        raise HTTPException(400, 'Link is expired or unavailable')
    tenant = c.execute("SELECT state FROM tenants WHERE id=%s AND state IN ('ACTIVE','PROVISIONING')",
                       (invitation['tenant_id'],)).fetchone()
    if not tenant:
        raise HTTPException(400, 'Link is expired or unavailable')
    # Same lock as membership/seat triggers, held through token consumption.
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-owner:' || %s::text,0))",
              (str(invitation['tenant_id']),))
    # Another acceptance may have consumed this token while we waited.
    invitation = c.execute(sql.SQL('SELECT * FROM {} WHERE token_digest=%s').format(sql.Identifier(table)),
                           (digest(token),)).fetchone()
    if not invitation:
        raise HTTPException(400, 'Link is expired or unavailable')
    if owner:
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(invitation['tenant_id']),))
        if c.execute("SELECT 1 FROM memberships WHERE role='OWNER' AND state='ACTIVE'").fetchone():
            raise HTTPException(409, 'Workspace ownership is already claimed')
    email = invitation['expected_verified_email'] if owner else invitation['email']
    user = c.execute('SELECT * FROM users WHERE verified_email=%s', (email,)).fetchone()
    if user:
        if user['state']!='ACTIVE' or not verify_password(user['password_hash'], password):
            raise HTTPException(401, 'Link or credentials are unavailable')
    else:
        user_id = uuid4()
        password_hash = hasher.hash(password)
        legacy_id = str(uuid4())
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,'SALE')",
                  (legacy_id, 'identity_' + user_id.hex, password_hash))
        user = c.execute("INSERT INTO users(id,legacy_sale_id,verified_email,password_hash,state) "
                         "VALUES (%s,%s,%s,%s,'ACTIVE') RETURNING *",
                         (user_id, legacy_id, email, password_hash)).fetchone()
    c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.actor_id',%s,true)",
              (str(invitation['tenant_id']), str(user['id'])))
    role = 'OWNER' if owner else invitation['intended_role']
    member_id = uuid4()
    try:
        with c.transaction():
            c.execute("INSERT INTO memberships(id,user_id,legacy_sale_id,role,state,sales_capability) "
                      "VALUES (%s,%s,%s,%s,'ACTIVE',%s)",
                      (member_id, user['id'], user['legacy_sale_id'], role, role=='SALE'))
    except (CheckViolation, UniqueViolation):
        raise HTTPException(409, 'Membership or seat capacity is unavailable') from None
    ctx = TenantContext(invitation['tenant_id'], str(user['id']), 'MEMBER', member_id,
                        identity_version=user['session_version'])
    with tenant_scope(ctx):
        apply_connection_context(c)
        if owner:
            c.execute("SELECT set_config('app.invite_digest',%s,true)", (digest(token),))
        timestamp = 'claimed_at' if owner else 'accepted_at'
        c.execute(sql.SQL('UPDATE {} SET {}=now() WHERE id=%s').format(
            sql.Identifier(table), sql.Identifier(timestamp)), (invitation['id'],))
        audit(c, None, str(user['id']), 'OWNER_CLAIMED' if owner else 'INVITATION_ACCEPTED', {'membership_id': str(member_id)})
    apply_connection_context(c)
    return {'tenant_id': str(invitation['tenant_id']), 'membership_id': str(member_id)}


RECOVERY_MESSAGE = 'If the address is eligible, recovery instructions will be sent.'


def request_reset(c, email):
    require_lifecycle(c)
    cipher()  # Same configuration/error behavior for known and unknown addresses.
    email = normalize_email(email)
    token = new_token()
    user = c.execute("SELECT id,session_version FROM users WHERE verified_email=%s AND state='ACTIVE'", (email,)).fetchone()
    if user:
        c.execute("INSERT INTO identity_tokens(token_digest,user_id,purpose,user_version,expires_at) "
                  "VALUES (%s,%s,'RESET',%s,now()+interval '30 minutes')",
                  (digest(token), user['id'], user['session_version']))
        queue_mail(c, email, 'RESET', token)
    return {'message': RECOVERY_MESSAGE}


def reset_password(c, token, password, *, code='', recovery=False):
    require_lifecycle(c)
    if not 12<=len(password)<=200:
        raise HTTPException(422, 'Password must contain 12 to 200 characters')
    row = c.execute("SELECT t.user_id FROM identity_tokens t JOIN users u ON u.id=t.user_id "
                    "WHERE t.token_digest=%s AND t.purpose='RESET' AND t.consumed_at IS NULL AND t.expires_at>now() "
                    "AND u.state='ACTIVE' AND t.user_version=u.session_version FOR UPDATE OF t,u", (digest(token),)).fetchone()
    if not row:
        raise HTTPException(400, 'Link is expired or unavailable')
    mfa = c.execute('SELECT * FROM identity_mfa WHERE user_id=%s FOR UPDATE', (row['user_id'],)).fetchone()
    if mfa and mfa['confirmed']:
        if not code:
            raise HTTPException(403, 'MFA_REQUIRED_FOR_PASSWORD_RESET')
        verify_mfa_factor(c, row['user_id'], mfa, code, recovery=recovery)
    password_hash = hasher.hash(password)
    user = c.execute('UPDATE users SET password_hash=%s,session_version=session_version+1 WHERE id=%s RETURNING legacy_sale_id',
                     (password_hash, row['user_id'])).fetchone()
    c.execute('UPDATE sales SET password_hash=%s,version=version+1 WHERE id=%s', (password_hash, user['legacy_sale_id']))
    c.execute('DELETE FROM auth_sessions WHERE sale_id=%s', (user['legacy_sale_id'],))
    c.execute("UPDATE identity_tokens SET consumed_at=now() WHERE user_id=%s AND consumed_at IS NULL", (row['user_id'],))
    # Preserve enrollment after proof; device replacement is a separate flow.
    return {'ok': True}


def transfer_owner(c, successor, password):
    require_lifecycle(c)
    ctx = current_tenant()
    owner = c.execute('SELECT m.role,u.password_hash FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.id=%s',
                      (ctx.membership_id,)).fetchone()
    if not owner or owner['role']!='OWNER':
        raise HTTPException(403, 'Only an owner can transfer ownership')
    if not verify_password(owner['password_hash'], password):
        raise HTTPException(401, 'Reauthentication is required')
    target = c.execute("SELECT m.id,u.verified_email FROM memberships m JOIN users u ON u.id=m.user_id "
                       "WHERE m.id=%s AND m.state='ACTIVE' AND u.state='ACTIVE'", (successor,)).fetchone()
    if not target or not target['verified_email'] or target['id']==ctx.membership_id:
        raise HTTPException(409, 'Select another verified active member')
    # The caller's db(write=True) transaction atomically commits both updates
    # and the audit. Promote first to preserve the database last-owner invariant.
    c.execute("UPDATE memberships SET role='OWNER' WHERE id=%s", (target['id'],))
    audit(c, None, ctx.actor_id, 'OWNERSHIP_TRANSFERRED', {'successor_membership_id': str(target['id'])})
    # Last statement: demotion invalidates the current scoped authority/session.
    c.execute("UPDATE memberships SET role='ADMIN',billing_manage=false,key_manage=false WHERE id=%s", (ctx.membership_id,))
    return {'ok': True}


def primary_identity(c, username, password):
    row = c.execute("SELECT u.*,s.username,s.role FROM users u JOIN sales s ON s.id=u.legacy_sale_id "
                    "WHERE ((%s AND u.verified_email=%s) OR (NOT %s AND s.username=%s)) AND u.state='ACTIVE' AND s.active",
                    ('@' in username, username.strip().lower(), '@' in username, username.strip())).fetchone()
    if not verify_password(row['password_hash'] if row else DUMMY_HASH, password) or not row:
        raise HTTPException(401, 'Credentials are unavailable')
    return row


def platform_granted(c, user_id):
    return bool(c.execute('SELECT 1 FROM platform_grants WHERE user_id=%s AND enabled', (user_id,)).fetchone())


def new_session(c, user, *, mfa=False):
    from src.services.first_login_guide import claim_first_login

    token = new_token()
    c.execute("SELECT set_config('app.user_id',%s,true)", (str(user['id']),))
    try:
        memberships = c.execute("SELECT id,version FROM memberships WHERE user_id=%s AND state='ACTIVE'", (user['id'],)).fetchall()
    finally:
        c.execute("SELECT set_config('app.user_id','',true)")
    selected = memberships[0] if len(memberships)==1 else None
    first_login = claim_first_login(c, user['legacy_sale_id'])
    c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version,mfa_verified_until,show_first_login_guide) "
              "VALUES (%s,%s,now()+interval '8 hours',%s,%s,%s,CASE WHEN %s THEN now()+interval '15 minutes' END,%s)",
              (digest(token), user['legacy_sale_id'], user['session_version'], selected['id'] if selected else None,
               selected['version'] if selected else None, mfa, first_login))
    return token


def identity_profile(c, user, *, selected_membership_id=None):
    c.execute("SELECT set_config('app.user_id',%s,true)", (str(user['id']),))
    try:
        memberships = c.execute("SELECT m.*,t.name AS tenant_name,t.state AS tenant_state,t.environment "
                                "FROM memberships m JOIN tenants t ON t.id=m.tenant_id "
                                "WHERE m.user_id=%s AND m.state='ACTIVE' ORDER BY t.name,m.id", (user['id'],)).fetchall()
    finally:
        c.execute("SELECT set_config('app.user_id','',true)")
    selected = next((m for m in memberships if m['id']==selected_membership_id), None) if selected_membership_id else (
        memberships[0] if len(memberships)==1 else None)
    from src.services.workspace_service import permissions
    grants = [g['role'] for g in c.execute("SELECT role FROM platform_grants WHERE user_id=%s AND enabled ORDER BY role", (user['id'],)).fetchall()]
    role = ('SALE' if selected['role']=='SALE' else 'ADMIN') if selected else user['role']
    return {'id': user['legacy_sale_id'], 'username': user['verified_email'] or user['username'], 'role': role,
            'membership_role': selected['role'] if selected else None,
            'tenant_id': str(selected['tenant_id']) if selected else None,
            'tenant_mode': True, 'membership_id': str(selected['id']) if selected else None,
            'tenant_name': selected['tenant_name'] if selected else None,
            'sales_capability': selected['sales_capability'] if selected else False,
            'permissions': permissions(selected) if selected else {}, 'platform_roles': grants,
            'workspace_selection_required': not selected and bool(memberships),
            'memberships': [{'id': str(m['id']), 'tenant_id': str(m['tenant_id']), 'name': m['tenant_name'],
                             'role': m['role'], 'state': m['tenant_state'], 'environment': m['environment']} for m in memberships]}


def session_profile(c, request):
    user = c.execute("SELECT u.*,s.username,s.role,a.selected_membership_id,a.membership_version,a.show_first_login_guide FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id "
                     "JOIN sales s ON s.id=a.sale_id WHERE a.token_hash=%s AND a.expires_at>now() "
                     "AND a.user_version=u.session_version AND u.state='ACTIVE' AND s.active",
                     (digest(request.cookies.get('hm_sale','')),)).fetchone()
    if not user:
        raise HTTPException(401, 'Sign in again')
    if platform_granted(c, user['id']):
        require_platform(c, request)
    profile = identity_profile(c, user, selected_membership_id=user['selected_membership_id'])
    profile['show_first_login_guide'] = user['show_first_login_guide']
    if user['selected_membership_id'] and profile['membership_id'] is None:
        raise HTTPException(401, 'Membership changed; sign in again')
    if user['selected_membership_id']:
        c.execute("SELECT set_config('app.user_id',%s,true)", (str(user['id']),))
        try:
            row = c.execute('SELECT version FROM memberships WHERE id=%s', (user['selected_membership_id'],)).fetchone()
        finally:
            c.execute("SELECT set_config('app.user_id','',true)")
        if not row or row['version'] != user['membership_version']:
            raise HTTPException(401, 'Membership changed; sign in again')
    return profile


def select_workspace(c, request, membership_id):
    profile = session_profile(c, request)
    chosen = next((m for m in profile['memberships'] if m['id']==str(membership_id)), None)
    if not chosen:
        raise HTTPException(404, 'Workspace is unavailable')
    # Resolve current versions under the requesting identity; a client ID is only a selector.
    user = c.execute('SELECT u.*,s.username,s.role FROM users u JOIN sales s ON s.id=u.legacy_sale_id WHERE s.id=%s',
                     (profile['id'],)).fetchone()
    from src.services.tenant_service import resolve_membership
    verified = resolve_membership(c, user['id'], UUID(chosen['tenant_id']), billing_only=True)
    c.execute("SELECT set_config('app.user_id',%s,true)", (str(user['id']),))
    try:
        # Selection changes the session, not a membership. Do not request UPDATE
        # visibility via FOR SHARE: finance-only suspended Owners lack that authority.
        membership = c.execute("SELECT id,version FROM memberships WHERE id=%s AND user_id=%s AND state='ACTIVE'",
                               (membership_id,user['id'])).fetchone()
        if not membership or membership['version'] != verified.authority_version:
            raise HTTPException(404, 'Workspace is unavailable')
        updated = c.execute('UPDATE auth_sessions SET selected_membership_id=%s,membership_version=%s WHERE token_hash=%s '
                            'AND user_version=%s AND expires_at>now() RETURNING token_hash',
                            (membership_id,membership['version'],digest(request.cookies.get('hm_sale','')),user['session_version'])).fetchone()
        if not updated:
            raise HTTPException(401, 'Sign in again')
    finally:
        c.execute("SELECT set_config('app.user_id','',true)")
    return identity_profile(c, user, selected_membership_id=membership_id)


def begin_mfa(c, user):
    cipher()
    token = new_token()
    c.execute("INSERT INTO identity_tokens(token_digest,user_id,purpose,user_version,expires_at) "
              "VALUES (%s,%s,'MFA',%s,now()+interval '5 minutes')", (digest(token), user['id'], user['session_version']))
    configured = c.execute('SELECT confirmed FROM identity_mfa WHERE user_id=%s', (user['id'],)).fetchone()
    return {'challenge': token, 'mfa_required': True, 'enrollment_required': not configured or not configured['confirmed']}


def mfa_challenge(c, token):
    user = c.execute("SELECT u.*,s.username,s.role FROM identity_tokens t JOIN users u ON u.id=t.user_id "
                     "JOIN sales s ON s.id=u.legacy_sale_id WHERE t.token_digest=%s AND t.purpose='MFA' "
                     "AND t.expires_at>now() AND t.consumed_at IS NULL AND t.user_version=u.session_version "
                     "AND u.state='ACTIVE' AND s.active FOR UPDATE OF t,u", (digest(token),)).fetchone()
    if not user or not platform_granted(c, user['id']):
        raise HTTPException(401, 'MFA challenge is unavailable')
    return user


def setup_mfa(c, challenge):
    user = mfa_challenge(c, challenge)
    existing = c.execute('SELECT confirmed FROM identity_mfa WHERE user_id=%s', (user['id'],)).fetchone()
    if existing and existing['confirmed']:
        raise HTTPException(409, 'MFA is already enrolled')
    secret = pyotp.random_base32()
    encrypted = cipher().encrypt(secret.encode()).decode()
    c.execute('INSERT INTO identity_mfa(user_id,encrypted_secret) VALUES (%s,%s) '
              'ON CONFLICT(user_id) DO UPDATE SET encrypted_secret=excluded.encrypted_secret,last_counter=-1', (user['id'], encrypted))
    return {'secret': secret, 'uri': pyotp.TOTP(secret).provisioning_uri(user['verified_email'] or user['username'], issuer_name='HomeMatch Platform')}


def complete_mfa(c, challenge, code, *, recovery=False, now=None):
    user = mfa_challenge(c, challenge)
    row = c.execute('SELECT * FROM identity_mfa WHERE user_id=%s FOR UPDATE', (user['id'],)).fetchone()
    recovery_codes = verify_mfa_factor(c, user['id'], row, code, recovery=recovery, now=now, allow_enrollment=True)
    c.execute('UPDATE identity_tokens SET consumed_at=now() WHERE token_digest=%s', (digest(challenge),))
    return user, new_session(c, user, mfa=True), recovery_codes


def verify_mfa_factor(c, user_id, row, code, *, recovery=False, now=None, allow_enrollment=False):
    """Caller locks the user and MFA row; proof and consumption share its transaction."""
    if not row or (not row['confirmed'] and not allow_enrollment):
        raise HTTPException(401, 'MFA verification failed')
    recovery_codes = None
    if recovery:
        hashed = digest(code)
        if not row['confirmed'] or hashed not in row['recovery_digests']:
            raise HTTPException(401, 'MFA verification failed')
        remaining = [value for value in row['recovery_digests'] if value!=hashed]
        c.execute('UPDATE identity_mfa SET recovery_digests=%s WHERE user_id=%s', (Jsonb(remaining), user_id))
    else:
        totp = pyotp.TOTP(cipher().decrypt(row['encrypted_secret'].encode()).decode())
        timestamp = time.time() if now is None else now
        counter = int(timestamp//totp.interval)
        if counter<=row['last_counter'] or not totp.verify(code, for_time=datetime.fromtimestamp(timestamp, UTC)):
            raise HTTPException(401, 'MFA verification failed')
        if not row['confirmed']:
            recovery_codes = [secrets.token_urlsafe(18) for _ in range(10)]
            c.execute('UPDATE identity_mfa SET recovery_digests=%s WHERE user_id=%s',
                      (Jsonb([digest(value) for value in recovery_codes]), user_id))
        c.execute('UPDATE identity_mfa SET confirmed=true,last_counter=%s WHERE user_id=%s', (counter, user_id))
    return recovery_codes


def require_platform(c, request, role=None):
    user = c.execute("SELECT u.id,u.session_version FROM auth_sessions a JOIN users u ON u.legacy_sale_id=a.sale_id "
                     "JOIN sales s ON s.id=u.legacy_sale_id JOIN platform_grants g ON g.user_id=u.id WHERE a.token_hash=%s AND a.expires_at>now() "
                     "AND a.mfa_verified_until>now() AND a.user_version=u.session_version AND u.state='ACTIVE' "
                     "AND (g.role=%s OR %s::text IS NULL) AND g.enabled AND s.active", (digest(request.cookies.get('hm_sale','')), role, role)).fetchone()
    if not user:
        raise HTTPException(403, 'An active platform grant and recent MFA are required')
    return user


def rotate_mfa(c, request, password):
    require_lifecycle(c)
    actor = require_platform(c, request)
    user = c.execute('SELECT u.*,s.username,s.role FROM users u JOIN sales s ON s.id=u.legacy_sale_id WHERE u.id=%s FOR UPDATE OF u',
                     (actor['id'],)).fetchone()
    if not verify_password(user['password_hash'], password):
        raise HTTPException(401, 'Reauthentication is required')
    cipher()
    c.execute('DELETE FROM identity_mfa WHERE user_id=%s', (user['id'],))
    c.execute('UPDATE users SET session_version=session_version+1 WHERE id=%s', (user['id'],))
    c.execute('UPDATE identity_tokens SET consumed_at=now() WHERE user_id=%s AND consumed_at IS NULL', (user['id'],))
    c.execute('DELETE FROM auth_sessions WHERE sale_id=%s', (user['legacy_sale_id'],))
    user['session_version']+=1
    return begin_mfa(c, user)


def provision_owner_claim(c, operator_user, tenant_id: UUID, email):
    require_lifecycle(c)
    if not c.execute("SELECT 1 FROM platform_grants WHERE user_id=%s AND role='OPERATOR' AND enabled", (operator_user,)).fetchone():
        raise HTTPException(403, 'Operator grant is required')
    email = normalize_email(email)
    c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.claim_operator','verified',true)", (str(tenant_id),))
    try:
        if not c.execute("SELECT 1 FROM tenants WHERE id=%s AND state='PROVISIONING'", (tenant_id,)).fetchone():
            raise HTTPException(409, 'Tenant must be provisioning')
        if c.execute("SELECT 1 FROM memberships WHERE role='OWNER' AND state='ACTIVE'").fetchone():
            raise HTTPException(409, 'Tenant already has an owner')
        token, claim_id = new_token(), uuid4()
        c.execute("INSERT INTO owner_claims(id,expected_verified_email,token_digest,expires_at,created_by_platform_user_id) "
                  "VALUES (%s,%s,%s,now()+interval '48 hours',%s)", (claim_id, email, digest(token), operator_user))
        queue_mail(c, email, 'OWNER_CLAIM', token)
    finally:
        apply_connection_context(c)
    return {'id': str(claim_id), 'delivery': 'QUEUED'}
