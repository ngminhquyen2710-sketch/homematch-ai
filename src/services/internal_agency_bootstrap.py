"""First internal legacy-agency setup from a privileged deployment terminal."""
import getpass
import warnings
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.identity_crypto import identity_cipher
from src.services import identity_service as identity

LEGACY_ID = UUID('10800000-0000-4000-8000-000000000001')


def bootstrap_internal_agency(operator_username, owner_username, *, reason,
                              days=365, listings=10000, members=10, keys=5):
    if not settings.tenant_enforcement:
        raise ValueError('Enable tenant enforcement before internal agency setup')
    if not operator_username or not owner_username or not reason or not 1 <= len(reason) <= 300:
        raise ValueError('Operator, existing Admin username and a reason are required')
    if not (1 <= days <= 365 and 1 <= listings <= 100000 and 1 <= members <= 1000 and 0 <= keys <= 1000):
        raise ValueError('Invalid duration or capacity; days must be 1-365')
    identity_cipher(settings)
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            password = getpass.getpass('Operator password: ')
            code = getpass.getpass('Current operator authenticator code: ')
        except getpass.GetPassWarning:
            raise ValueError('Use an interactive terminal with hidden input') from None
    with psycopg.connect(settings.migration_database_url or settings.database_url,
                         row_factory=dict_row, connect_timeout=5) as c:
        c.execute('SELECT pg_advisory_xact_lock(108)')
        for table in ('internal_agency_access', 'tenants', 'memberships', 'users', 'sales',
                      'identity_mfa', 'auth_sessions', 'platform_audit_events'):
            relation = c.execute(
                'SELECT r.rolsuper OR t.relowner=r.oid AS privileged FROM pg_class t '
                'JOIN pg_roles r ON r.rolname=current_user WHERE t.oid=to_regclass(%s)', (table,),
            ).fetchone()
            if not relation or not relation['privileged']:
                raise ValueError('Apply migration 031 and use the schema-owner migration connection')
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true),set_config('app.tenant_id',%s,true)",
                  (str(LEGACY_ID),))
        try:
            actor = identity.primary_identity(c, operator_username, password)
            if not c.execute("SELECT 1 FROM platform_grants WHERE user_id=%s AND role='OPERATOR' AND enabled",
                             (actor['id'],)).fetchone():
                raise ValueError('An enabled OPERATOR account is required')
            c.execute("SELECT set_config('app.actor_id',%s,true)", (str(actor['id']),))
            mfa = c.execute('SELECT * FROM identity_mfa WHERE user_id=%s FOR UPDATE', (actor['id'],)).fetchone()
            identity.verify_mfa_factor(c, actor['id'], mfa, code)
        except HTTPException:
            raise ValueError('Operator password or enrolled MFA verification failed') from None
        del password, code
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(LEGACY_ID),))
        tenant = c.execute('SELECT * FROM tenants WHERE id=%s FOR UPDATE', (LEGACY_ID,)).fetchone()
        if not tenant or tenant['slug'] != 'legacy-homematch' or tenant['state'] != 'PROVISIONING':
            raise ValueError('Only the PROVISIONING legacy installation can be initialized')
        if c.execute('SELECT 1 FROM internal_agency_access WHERE tenant_id=%s', (LEGACY_ID,)).fetchone():
            raise ValueError('Internal agency access already exists')
        if c.execute("SELECT 1 FROM memberships WHERE tenant_id=%s AND role='OWNER' AND state='ACTIVE'",
                     (LEGACY_ID,)).fetchone():
            raise ValueError('An Owner already exists; this command cannot replace one')
        if c.execute('SELECT 1 FROM tenant_entitlement_snapshots WHERE tenant_id=%s LIMIT 1', (LEGACY_ID,)).fetchone() or c.execute(
                'SELECT 1 FROM billing_invoices WHERE tenant_id=%s LIMIT 1', (LEGACY_ID,)).fetchone():
            raise ValueError('Existing commercial history requires a separate reviewed transition')
        owner = c.execute("SELECT m.id FROM memberships m JOIN users u ON u.id=m.user_id "
                          "JOIN sales s ON s.id=m.legacy_sale_id WHERE m.tenant_id=%s AND s.username=%s "
                          "AND m.role='ADMIN' AND m.state='ACTIVE' AND u.state='ACTIVE' AND s.active FOR UPDATE OF m,u,s",
                          (LEGACY_ID, owner_username)).fetchone()
        if not owner:
            raise ValueError('Owner must be an existing active Admin of the legacy agency')
        counts = c.execute('SELECT (SELECT count(*) FROM properties WHERE tenant_id=%s) AS listings, '
                           "(SELECT count(*) FROM memberships WHERE tenant_id=%s AND state='ACTIVE') AS members, "
                           "(SELECT count(*) FROM api_credentials WHERE tenant_id=%s AND state='ACTIVE') AS keys",
                           (LEGACY_ID, LEGACY_ID, LEGACY_ID)).fetchone()
        if any(counts[name] > limit for name, limit in (('listings', listings), ('members', members), ('keys', keys))):
            raise ValueError('Capacity must accommodate the existing listings, members and active keys')
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true)")
        c.execute("INSERT INTO internal_agency_access(tenant_id,owner_membership_id,authorized_by,ends_at,"
                  "listing_capacity,membership_capacity,api_key_capacity,reason) "
                  "VALUES (%s,%s,%s,clock_timestamp()+%s*interval '1 day',%s,%s,%s,%s)",
                  (LEGACY_ID, owner['id'], actor['id'], days, listings, members, keys, reason))
        # Membership trigger increments its version and invalidates selected sessions.
        c.execute("UPDATE memberships SET role='OWNER' WHERE id=%s", (owner['id'],))
        c.execute("UPDATE tenants SET state='ACTIVE',control_version=control_version+1 WHERE id=%s", (LEGACY_ID,))
        c.execute("SELECT set_config('app.platform_internal','verified',true)")
        c.execute("INSERT INTO platform_audit_events(tenant_id,actor_id,actor_version,action,reason,detail) "
                  "VALUES (%s,%s,%s,'INTERNAL_AGENCY_BOOTSTRAPPED',%s,%s)",
                  (LEGACY_ID, actor['id'], actor['session_version'], reason,
                   Jsonb({'owner_membership_id': str(owner['id']), 'days': days, 'listings': listings,
                          'members': members, 'api_keys': keys, 'funding': 'INTERNAL'})))
    print('Internal agency activated; existing Admin is now Owner. Login and data preserved. '
          'No invoice, payment, customer AI credits or provider budget created.')
