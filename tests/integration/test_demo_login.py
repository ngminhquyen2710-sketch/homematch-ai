"""Shared account login uses normal runtime authority, never a separate database."""
from dataclasses import replace
from uuid import uuid4

import psycopg

from src.api.routes import auth
from tests.fixtures.tenants import AGENCY_A
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle, public_client  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, isolation_database  # noqa: F401


def enable(lifecycle_env, monkeypatch):
    _, env, _ = lifecycle_env
    monkeypatch.setattr(auth, 'settings', replace(auth.settings,
                        demo_login_accounts='owner-a,sale-a,operator'))
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET slug='fixture-original-legacy' WHERE slug='legacy-homematch'")
        c.execute("UPDATE tenants SET slug='legacy-homematch' WHERE id=%s", (AGENCY_A.tenant_id,))
    return env


def test_demo_sessions_repeat_guide_independently_and_keep_normal_permissions(lifecycle, monkeypatch):  # noqa: F811
    env = enable(lifecycle, monkeypatch)
    with public_client() as first, public_client() as second:
        assert len(first.get('/api/hm/auth/demo').json()['accounts']) == 3
        for client in (first, second):
            result = client.post('/api/hm/auth/demo', json={'account': '1'})
            assert result.status_code == 200, result.text
            assert result.json()['tenant_id'] == str(AGENCY_A.tenant_id)
            assert result.json()['role'] == 'SALE'
            assert result.json()['show_first_login_guide'] is True
            assert client.get('/api/hm/staff/accounts').status_code == 403
            assert client.get('/api/hm/auth/me').json()['show_first_login_guide'] is True
        assert first.post('/api/hm/auth/guide/dismiss').status_code == 200
        assert first.get('/api/hm/auth/me').json()['show_first_login_guide'] is False
        assert second.get('/api/hm/auth/me').json()['show_first_login_guide'] is True
        assert first.post('/api/hm/auth/logout').status_code == 200
        assert first.post('/api/hm/auth/demo', json={'account': '1'}).json()['show_first_login_guide'] is True
        assert first.post('/api/hm/auth/demo', json={'account': '0'}).json()['membership_role'] == 'OWNER'
        assert first.post('/api/hm/auth/demo', json={'account': '2'}).status_code == 403  # platform MFA must remain intact
        assert first.post('/api/hm/auth/demo', json={'account': 'sale-b'}).status_code == 422
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT first_login_at FROM sales WHERE username='sale-a'").fetchone()[0] is None


def test_demo_disabled_and_wrong_agency_fail_closed(lifecycle, monkeypatch):  # noqa: F811
    with public_client() as client:
        monkeypatch.setattr(auth, 'settings', replace(auth.settings, demo_login_accounts=''))
        assert client.get('/api/hm/auth/demo').json() == {'accounts': []}
        assert client.post('/api/hm/auth/demo', json={'account': '0'}).status_code == 404
        monkeypatch.setattr(auth, 'settings', replace(auth.settings,
                            demo_login_accounts='owner-a,sale-a,operator'))
        assert client.post('/api/hm/auth/demo', json={'account': '1'}).status_code == 403


def test_demo_rejects_accounts_with_another_workspace_or_revoked_membership(lifecycle, monkeypatch):  # noqa: F811
    env = enable(lifecycle, monkeypatch)
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO memberships(id,tenant_id,user_id,role,state) "
                  "SELECT %s,(SELECT id FROM tenants WHERE id<>%s LIMIT 1),user_id,'SALE','ACTIVE' "
                  "FROM memberships WHERE legacy_sale_id='sale-a'", (uuid4(), AGENCY_A.tenant_id))
    with public_client() as client:
        assert client.post('/api/hm/auth/demo', json={'account': '1'}).status_code == 403
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE memberships SET state='REVOKED' WHERE user_id=(SELECT id FROM users WHERE legacy_sale_id='sale-a')")
        assert client.post('/api/hm/auth/demo', json={'account': '1'}).status_code == 403
