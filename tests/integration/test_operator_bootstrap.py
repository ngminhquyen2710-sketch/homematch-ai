"""First-operator CLI tests on disposable PostgreSQL; never a deployed database."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import psycopg
import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from src.core import config, database
from src.core.security import hasher
from src.services import identity_service as identity
from src.services import operator_bootstrap as bootstrap
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401

PASSWORD = 'synthetic-operator-password'


@pytest.fixture
def operator_db(pilot_database, monkeypatch):  # noqa: F811
    selected = replace(database.settings, database_url=pilot_database.runtime_url,
                       migration_database_url=pilot_database.migration_url,
                       tenant_enforcement=True, identity_secret=Fernet.generate_key().decode())
    for module in (config, database, bootstrap, identity):
        monkeypatch.setattr(module, 'settings', selected)
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda prompt: PASSWORD)
    database.run_migrations(tenant_upgrade=True, target_version=23)
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('old-admin','admin',%s,'ADMIN')",
                  (hasher.hash(PASSWORD),))
        c.execute('GRANT USAGE ON SCHEMA public TO pilot_runtime')
        c.execute('GRANT SELECT ON sales,users,tenants,platform_grants,memberships,identity_tokens,identity_mfa,auth_sessions TO pilot_runtime')
        c.execute('GRANT INSERT,UPDATE,DELETE ON auth_sessions,identity_tokens,identity_mfa TO pilot_runtime')
        c.execute('GRANT UPDATE(password_hash,session_version) ON users TO pilot_runtime')
        c.execute('GRANT UPDATE(password_hash,version) ON sales TO pilot_runtime')
    return pilot_database


def test_separate_identity_no_agency_membership_and_mfa_login(operator_db, monkeypatch, capsys):
    bootstrap.bootstrap_operator('superadmin')
    with psycopg.connect(operator_db.migration_url, row_factory=dict_row) as c:
        row = c.execute("SELECT u.*,s.role FROM users u JOIN sales s ON s.id=u.legacy_sale_id WHERE s.username='superadmin'").fetchone()
        assert row['role'] == 'ADMIN' and row['verified_email'] is None
        assert hasher.verify(row['password_hash'], PASSWORD)
        assert c.execute('SELECT count(*) AS n FROM memberships WHERE user_id=%s', (row['id'],)).fetchone()['n'] == 0
        assert c.execute('SELECT role,enabled,mfa_required FROM platform_grants WHERE user_id=%s', (row['id'],)).fetchall() == [{'role':'OPERATOR','enabled':True,'mfa_required':True}]
        assert c.execute("SELECT role FROM sales WHERE id='old-admin'").fetchone()['role'] == 'ADMIN'
        c.execute("SELECT set_config('app.platform_internal','verified',true)")
        audit = c.execute("SELECT action,actor_id,detail FROM platform_audit_events WHERE action='OPERATOR_BOOTSTRAPPED'").fetchone()
        assert audit['actor_id'] == row['id'] and audit['detail'] == {'username':'superadmin'}
    output = capsys.readouterr().out
    assert PASSWORD not in output and row['password_hash'] not in output
    from src.api import main
    from src.api.routes import auth
    monkeypatch.setattr(auth, 'settings', bootstrap.settings)
    monkeypatch.setattr(main, 'settings', bootstrap.settings)
    client = TestClient(main.app, base_url='http://localhost:3000')
    client.headers.update({'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    login = client.post('/api/hm/auth/login', json={'username':'superadmin','password':PASSWORD})
    assert login.status_code == 200, login.text
    assert login.json()['mfa_required'] and login.json()['enrollment_required']
    assert not client.cookies.get('hm_sale')
    challenge = login.json()['challenge']
    setup = client.post('/api/hm/auth/mfa/setup', json={'challenge':challenge})
    assert setup.status_code == 200, setup.text
    verified = client.post('/api/hm/auth/mfa/verify', json={'challenge':challenge,'code':pyotp.TOTP(setup.json()['secret']).now()})
    assert verified.status_code == 200, verified.text
    assert verified.json()['platform_roles'] == ['OPERATOR']
    assert verified.json()['membership_id'] is None
    assert client.cookies.get('hm_sale')
    control = client.get('/api/hm/platform/tenants')
    assert control.status_code == 200, control.text
    assert client.get('/api/hm/staff/properties').status_code == 400  # No authorized workspace membership.


def test_existing_username_and_existing_operator_are_not_changed(operator_db):
    with pytest.raises(ValueError, match='Username already exists'):
        bootstrap.bootstrap_operator('admin')
    bootstrap.bootstrap_operator('superadmin')
    with pytest.raises(ValueError, match='OPERATOR already exists'):
        bootstrap.bootstrap_operator('second-operator')
    with psycopg.connect(operator_db.migration_url) as c:
        c.execute("UPDATE platform_grants SET enabled=false WHERE role='OPERATOR'")
    with pytest.raises(ValueError, match='OPERATOR already exists'):
        bootstrap.bootstrap_operator('replacement')


def test_runtime_cannot_bootstrap_even_with_insert_permissions(operator_db, monkeypatch):
    with psycopg.connect(operator_db.migration_url) as c:
        c.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON sales,users,platform_grants,identity_tokens,platform_audit_events TO pilot_runtime')
    monkeypatch.setattr(bootstrap, 'settings', replace(bootstrap.settings, migration_database_url=''))
    with pytest.raises(ValueError, match='schema-owner'):
        bootstrap.bootstrap_operator('runtime-attack')
    with psycopg.connect(operator_db.migration_url) as c:
        assert c.execute("SELECT count(*) FROM platform_grants WHERE role='OPERATOR'").fetchone()[0] == 0


def test_audit_failure_rolls_back_all_identity_rows(operator_db):
    with psycopg.connect(operator_db.migration_url) as c:
        c.execute("ALTER TABLE platform_audit_events ADD CONSTRAINT reject_bootstrap CHECK (action <> 'OPERATOR_BOOTSTRAPPED')")
    with pytest.raises(psycopg.errors.CheckViolation):
        bootstrap.bootstrap_operator('rollback-operator')
    with psycopg.connect(operator_db.migration_url) as c:
        assert c.execute("SELECT count(*) FROM sales WHERE username='rollback-operator'").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM platform_grants WHERE role='OPERATOR'").fetchone()[0] == 0


def test_concurrent_first_operator_has_one_winner(operator_db):
    def create(username):
        try:
            bootstrap.bootstrap_operator(username)
            return True
        except ValueError as error:
            assert 'OPERATOR already exists' in str(error)
            return False
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sum(executor.map(create, ['first-operator','other-operator'])) == 1
    with psycopg.connect(operator_db.migration_url) as c:
        assert c.execute("SELECT count(*) FROM platform_grants WHERE role='OPERATOR'").fetchone()[0] == 1


def test_configuration_and_password_fail_before_database(monkeypatch):
    selected = replace(bootstrap.settings, tenant_enforcement=True, identity_secret=Fernet.generate_key().decode())
    monkeypatch.setattr(bootstrap, 'settings', selected)
    monkeypatch.setattr(bootstrap.psycopg, 'connect', lambda *a, **k: pytest.fail('Must not connect'))
    with pytest.raises(ValueError, match='Username'):
        bootstrap.bootstrap_operator('invalid@username')
    monkeypatch.setattr(bootstrap, 'settings', replace(selected, tenant_enforcement=False))
    with pytest.raises(ValueError, match='HM_TENANT_ENFORCEMENT'):
        bootstrap.bootstrap_operator('superadmin')
    monkeypatch.setattr(bootstrap, 'settings', replace(selected, identity_secret=''))
    with pytest.raises(ValueError, match='HM_IDENTITY_SECRET'):
        bootstrap.bootstrap_operator('superadmin')
    monkeypatch.setattr(bootstrap, 'settings', selected)
    answers = iter([PASSWORD, 'different-password'])
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda prompt: next(answers))
    with pytest.raises(ValueError, match='confirmation'):
        bootstrap.bootstrap_operator('superadmin')
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda prompt: 'short')
    with pytest.raises(ValueError, match='12 to 200'):
        bootstrap.bootstrap_operator('superadmin')

    def echoing_input(prompt):
        import warnings
        warnings.warn('No hidden terminal input', bootstrap.getpass.GetPassWarning)
        pytest.fail('Must not fall back to echoed input')
    monkeypatch.setattr(bootstrap.getpass, 'getpass', echoing_input)
    with pytest.raises(ValueError, match='interactive terminal'):
        bootstrap.bootstrap_operator('superadmin')
