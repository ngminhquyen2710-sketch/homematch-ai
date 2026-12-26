"""Use a disposable database, never a configured user's database."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.core import database
from src.core.security import hasher
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401

PASSWORD = 'synthetic-guide-password'


@pytest.fixture
def guide_env(pilot_database, monkeypatch):  # noqa: F811
    from src.api import main
    from src.api.routes import auth
    from src.core import config

    selected = replace(database.settings, database_url=pilot_database.migration_url,
                       migration_database_url=pilot_database.migration_url, tenant_enforcement=False)
    for module in (database, auth, main, config):
        monkeypatch.setattr(module, 'settings', selected)
    database.run_migrations()
    with database.db(write=True) as c:
        for role in ('ADMIN', 'SALE', 'DEV'):
            c.execute('INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,%s)',
                      (role.lower(), role.lower(), hasher.hash(PASSWORD), role))
    with TestClient(app, base_url='http://localhost:3000') as client:
        client.headers.update({'Origin': 'http://localhost:3000', 'X-HomeMatch': '1'})
        yield client


@pytest.mark.parametrize('role', ['admin', 'sale'])
def test_first_success_only_refresh_and_dismissal(guide_env, role):
    client = guide_env
    assert client.post('/api/hm/auth/login', json={'username': role, 'password': 'wrong'}).status_code == 401
    result = client.post('/api/hm/auth/login', json={'username': role, 'password': PASSWORD})
    assert result.status_code == 200, result.text
    assert result.json()['show_first_login_guide'] is True
    assert client.get('/api/hm/auth/me').json()['show_first_login_guide'] is True
    assert client.post('/api/hm/auth/guide/dismiss').status_code == 200
    assert client.get('/api/hm/auth/me').json()['show_first_login_guide'] is False
    assert client.post('/api/hm/auth/logout').status_code == 200
    assert client.post('/api/hm/auth/login', json={'username': role, 'password': PASSWORD}).json()['show_first_login_guide'] is False


def test_later_login_does_not_require_finishing_and_dismiss_is_authenticated(guide_env):
    assert guide_env.post('/api/hm/auth/guide/dismiss').status_code == 401
    for _ in range(2):
        result = guide_env.post('/api/hm/auth/login', json={'username': 'sale', 'password': PASSWORD})
        assert result.status_code == 200, result.text
        assert result.json()['show_first_login_guide'] is (_ == 0)
        guide_env.post('/api/hm/auth/logout')
    assert guide_env.post('/api/hm/auth/login', json={'username': 'dev', 'password': PASSWORD}).json()['show_first_login_guide'] is False


def test_concurrent_first_login_claim_is_unique(guide_env):
    from src.services.first_login_guide import claim_first_login

    def claim():
        with database.db(write=True) as c:
            return claim_first_login(c, 'admin')
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: claim(), range(2))) == [False, True]


def test_migration_grandfathers_accounts_and_new_accounts_remain_eligible(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database, 'settings', replace(database.settings, database_url=pilot_database.migration_url,
                       migration_database_url=pilot_database.migration_url, tenant_enforcement=False))
    database.run_migrations(target_version=9)
    with database.db(write=True) as c:
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('old','old','synthetic','ADMIN')")
    database.run_migrations()
    database.run_migrations()
    with database.db() as c:
        assert c.execute("SELECT first_login_at FROM sales WHERE id='old'").fetchone()['first_login_at'] is not None
