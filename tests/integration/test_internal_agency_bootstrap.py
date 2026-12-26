"""Internal legacy setup on disposable databases, never a deployed database."""
from dataclasses import replace
from uuid import uuid4

import psycopg
import pyotp
import pytest
from cryptography.fernet import Fernet
from psycopg.rows import dict_row

from src.core import database
from src.core.identity_crypto import identity_cipher
from src.core.security import hasher
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from src.services import entitlement_service as entitlements
from src.services import identity_service as identity
from src.services import internal_agency_bootstrap as bootstrap
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401

PASSWORD = 'synthetic-password-for-internal-tests'


@pytest.fixture
def internal_env(pilot_database, monkeypatch):  # noqa: F811
    selected = replace(database.settings, database_url=pilot_database.runtime_url,
                       migration_database_url=pilot_database.migration_url,
                       tenant_enforcement=True, identity_secret=Fernet.generate_key().decode())
    for module in (database, bootstrap, identity):
        monkeypatch.setattr(module, 'settings', selected)
    database.run_migrations(target_version=9)
    stored = hasher.hash(PASSWORD)
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('old-admin','agency-admin',%s,'ADMIN')", (stored,))
        c.execute("INSERT INTO sales(id,username,password_hash) VALUES ('old-sale','sale',%s)", (stored,))
        c.execute("INSERT INTO properties(id,price,area) VALUES ('legacy-unit',1000000000,45)")
        c.execute("INSERT INTO properties(id,price,area) VALUES ('legacy-unit-2',2000000000,60)")
    database.run_migrations(tenant_upgrade=True)
    operator, secret = uuid4(), pyotp.random_base32()
    with psycopg.connect(pilot_database.admin_url) as c:
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('operator','superadmin',%s,'ADMIN')", (stored,))
        c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES (%s,'operator',%s,'ACTIVE')", (operator, stored))
        c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'OPERATOR')", (operator,))
        c.execute("INSERT INTO identity_mfa(user_id,encrypted_secret,confirmed) VALUES (%s,%s,true)",
                  (operator, identity_cipher(selected).encrypt(secret.encode()).decode()))
        c.execute('GRANT USAGE ON SCHEMA public TO pilot_runtime')
        c.execute('GRANT SELECT ON tenants,users,sales,memberships,properties,internal_agency_access TO pilot_runtime')
    # Password verification can cross a TOTP time window under concurrent load.
    # Pin issuance and validation together, retaining real code/replay checks.
    clock = {'now': 1_700_000_010}
    original_verify = identity.verify_mfa_factor

    def factor_input(prompt):
        if 'authenticator' not in prompt:
            return PASSWORD
        clock['now'] += 30
        return pyotp.TOTP(secret).at(clock['now'])

    def verify_factor(*args, **kwargs):
        kwargs.setdefault('now', clock['now'])
        return original_verify(*args, **kwargs)

    monkeypatch.setattr(bootstrap.getpass, 'getpass', factor_input)
    monkeypatch.setattr(identity, 'verify_mfa_factor', verify_factor)
    return pilot_database, stored


def run():
    bootstrap.bootstrap_internal_agency('superadmin', 'agency-admin', reason='Installation owner requested internal demo')


def test_preserves_data_and_login_without_paid_records(internal_env):
    env, stored = internal_env
    with psycopg.connect(env.admin_url) as c:
        membership = c.execute("SELECT id FROM memberships WHERE legacy_sale_id='old-admin'").fetchone()[0]
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,selected_membership_id,membership_version) "
                  "VALUES ('old-admin-session','old-admin',now()+interval '1 day',%s,1)", (membership,))
    run()
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        owner = c.execute("SELECT m.*,s.password_hash,u.verified_email FROM memberships m JOIN users u ON u.id=m.user_id "
                          "JOIN sales s ON s.id=m.legacy_sale_id WHERE s.username='agency-admin'").fetchone()
        assert owner['role'] == 'OWNER' and owner['version'] == 2
        assert owner['password_hash'] == stored and owner['verified_email'] is None
        assert c.execute("SELECT count(*) AS n FROM auth_sessions WHERE token_hash='old-admin-session'").fetchone()['n'] == 0
        assert c.execute("SELECT state FROM tenants WHERE id=%s", (bootstrap.LEGACY_ID,)).fetchone()['state'] == 'ACTIVE'
        assert c.execute("SELECT count(*) AS n FROM properties WHERE id='legacy-unit'").fetchone()['n'] == 1
        assert c.execute('SELECT count(*) AS n FROM internal_agency_access').fetchone()['n'] == 1
        assert c.execute("SELECT count(*) AS n FROM platform_audit_events WHERE action='INTERNAL_AGENCY_BOOTSTRAPPED'").fetchone()['n'] == 1
        for table in ('billing_invoices', 'billing_terms', 'billing_receipts', 'usage_grants', 'tenant_provider_budgets', 'tenant_entitlement_snapshots'):
            assert c.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'] == 0
    ctx = TenantContext(bootstrap.LEGACY_ID, str(owner['user_id']), 'MEMBER', owner['id'], authority_version=owner['version'])
    with tenant_scope(ctx), psycopg.connect(env.runtime_url, row_factory=dict_row) as c:
        apply_connection_context(c)
        assert entitlements.require(c, 'LISTINGS').mode == 'ADMINISTRATION'
        assert entitlements.require(c, 'MEMBERSHIPS').mode == 'ADMINISTRATION'
    with psycopg.connect(env.runtime_url) as c:
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(bootstrap.LEGACY_ID),))
        assert c.execute("SELECT tenant_capacity('MEMBERSHIPS'),tenant_capacity('LISTINGS')").fetchone() == (10, 10000)
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(uuid4()),))
        assert c.execute("SELECT tenant_capacity('MEMBERSHIPS')").fetchone()[0] is None


def test_runtime_cannot_forge_internal_authority(internal_env):
    env, _ = internal_env
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT ALL ON internal_agency_access,memberships TO pilot_runtime')
        membership, user = c.execute("SELECT id,user_id FROM memberships WHERE legacy_sale_id='old-admin'").fetchone()
    with psycopg.connect(env.runtime_url) as c:
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true),set_config('app.tenant_id',%s,true)",
                  (str(bootstrap.LEGACY_ID),))
        assert not c.execute('SELECT internal_bootstrap_authorized()').fetchone()[0]
        assert c.execute("UPDATE memberships SET role='OWNER' WHERE legacy_sale_id='old-admin'").rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("INSERT INTO internal_agency_access(tenant_id,owner_membership_id,authorized_by,ends_at,listing_capacity,membership_capacity,api_key_capacity,reason) "
                      "VALUES (%s,%s,%s,now()+interval '1 day',100,10,5,'forged')",
                      (bootstrap.LEGACY_ID, membership, user))


@pytest.mark.parametrize('mode', ['runtime', 'wrong_owner', 'bad_mfa', 'small_capacity', 'small_inventory', 'commercial_history'])
def test_rejected_setup_is_atomic(internal_env, monkeypatch, mode):
    env, _ = internal_env
    owner, members, listings = 'agency-admin', 10, 10000
    if mode == 'runtime':
        # Even DML privileges and a forged marker do not confer table ownership.
        monkeypatch.setattr(bootstrap, 'settings', replace(bootstrap.settings, migration_database_url=env.runtime_url))
        with psycopg.connect(env.admin_url) as c:
            c.execute('GRANT ALL ON ALL TABLES IN SCHEMA public TO pilot_runtime')
    elif mode == 'wrong_owner':
        owner = 'sale'
    elif mode == 'bad_mfa':
        monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda prompt: 'invalid' if 'authenticator' in prompt else PASSWORD)
    elif mode == 'small_capacity':
        members = 1
    elif mode == 'small_inventory':
        listings = 1
    else:
        with psycopg.connect(env.admin_url) as c:
            c.execute("INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,"
                      "listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) "
                      "VALUES (%s,%s,'SETUP','BILLING','test-history',now(),now()+interval '1 day',now()+interval '2 days',100,10,5,0,1000)",
                      (uuid4(), bootstrap.LEGACY_ID))
    with pytest.raises(ValueError):
        bootstrap.bootstrap_internal_agency('superadmin', owner, reason='Test refusal', members=members, listings=listings)
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM internal_agency_access').fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM memberships WHERE role='OWNER'").fetchone()[0] == 0
        assert c.execute('SELECT last_counter FROM identity_mfa').fetchone()[0] == -1


def test_internal_access_respects_expiry_and_suspension(internal_env):
    env, _ = internal_env
    run()
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s", (bootstrap.LEGACY_ID,))
    with psycopg.connect(env.runtime_url) as c:
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(bootstrap.LEGACY_ID),))
        assert c.execute("SELECT tenant_capacity('LISTINGS')").fetchone()[0] is None
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET state='ACTIVE' WHERE id=%s", (bootstrap.LEGACY_ID,))
        c.execute("UPDATE internal_agency_access SET starts_at=clock_timestamp()-interval '2 days',ends_at=clock_timestamp()-interval '1 day'")
    with psycopg.connect(env.runtime_url) as c:
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(bootstrap.LEGACY_ID),))
        assert c.execute("SELECT tenant_capacity('LISTINGS')").fetchone()[0] is None
