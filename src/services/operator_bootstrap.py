"""Deployment-shell-only first operator creation; never imported by an API route."""
import getpass
import re
import warnings
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.identity_crypto import identity_cipher
from src.core.security import hasher


def bootstrap_operator(username):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{2,63}', username):
        raise ValueError('Username must contain 3 to 64 safe characters')
    if not settings.tenant_enforcement:
        raise ValueError('HM_TENANT_ENFORCEMENT must be true; complete the tenant rollout first')
    try:
        identity_cipher(settings)
    except (ValueError, TypeError):
        raise ValueError('Configure a valid HM_IDENTITY_SECRET before creating an operator') from None
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            password = getpass.getpass('New operator password (12-200 characters): ')
            confirmation = getpass.getpass('Confirm operator password: ')
        except getpass.GetPassWarning:
            raise ValueError('Run in an interactive terminal with hidden password input') from None
    if not 12 <= len(password) <= 200:
        raise ValueError('Password must contain 12 to 200 characters')
    if password != confirmation:
        raise ValueError('Password confirmation does not match')
    password_hash = hasher.hash(password)
    del password, confirmation
    # Same transaction lock as migrations/writes: concurrent attempts cannot create two first operators.
    with psycopg.connect(settings.migration_database_url or settings.database_url,
                         row_factory=dict_row, connect_timeout=5) as c:
        c.execute('SELECT pg_advisory_xact_lock(108)')
        tables = ('sales', 'users', 'platform_grants', 'identity_tokens', 'platform_audit_events')
        for table in tables:
            relation = c.execute(
                'SELECT r.rolsuper OR t.relowner=r.oid AS privileged FROM pg_class t '
                'JOIN pg_roles r ON r.rolname=current_user WHERE t.oid=to_regclass(%s)', (table,),
            ).fetchone()
            if not relation:
                raise ValueError('Apply the tenant/platform migrations through 023 before bootstrapping')
            if not relation['privileged']:
                raise ValueError('Use the schema-owner migration connection (HM_MIGRATION_DATABASE_URL)')
        if c.execute("SELECT 1 FROM platform_grants WHERE role='OPERATOR' LIMIT 1").fetchone():
            raise ValueError('An OPERATOR already exists; bootstrap cannot replace or add operators')
        if c.execute('SELECT 1 FROM sales WHERE username=%s', (username,)).fetchone():
            raise ValueError('Username already exists; existing accounts cannot be promoted or replaced')
        legacy_id, user_id = str(uuid4()), uuid4()
        # Match the existing operator identity shape; no agency authority exists without a membership.
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,'ADMIN')",
                  (legacy_id, username, password_hash))
        c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES (%s,%s,%s,'ACTIVE')",
                  (user_id, legacy_id, password_hash))
        c.execute("INSERT INTO platform_grants(user_id,role,enabled,mfa_required) VALUES (%s,'OPERATOR',true,true)",
                  (user_id,))
        # Only the checked command-owner connection can satisfy this private audit policy.
        c.execute("SELECT set_config('app.platform_internal','verified',true)")
        c.execute("INSERT INTO platform_audit_events(actor_id,actor_version,action,reason,detail) "
                  "VALUES (%s,1,'OPERATOR_BOOTSTRAPPED','First operator created from deployment shell',%s)",
                  (user_id, Jsonb({'username': username})))
        c.execute("SELECT set_config('app.platform_internal','',true)")
    print(f'First OPERATOR created: {username}. Open /platform/login and enroll MFA.')
