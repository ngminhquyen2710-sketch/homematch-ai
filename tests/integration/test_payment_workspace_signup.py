"""Paid signup against disposable PostgreSQL with a non-owner runtime role."""
from dataclasses import replace
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import identity_service as identity
from src.services import payment_account_service as accounts
from src.services import payment_demo_service as payments
from src.services.tenant_service import resolve_membership
from tests.integration.pilot_database import pilot_cluster  # noqa: F401
from tests.integration.pilot_database import pilot_database as pilot_database


@pytest.fixture
def signup(pilot_database, monkeypatch, tmp_path):
    selected = replace(database.settings, database_url=pilot_database.runtime_url,
        migration_database_url=pilot_database.migration_url, tenant_enforcement=True, origin='http://localhost:3000')
    from src.api import main
    from src.api.routes import auth, payment_demo
    from src.services import public_tenant_service
    selected = replace(selected, secure=False)
    for module in (database, accounts, identity, main, auth, payment_demo, public_tenant_service):
        monkeypatch.setattr(module, 'settings', selected)
    monkeypatch.setenv('HM_PAYMENT_DEMO_DB', str(tmp_path/'payments.sqlite3'))
    database.run_migrations(tenant_upgrade=True, target_version=56)
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute('GRANT USAGE ON SCHEMA public TO pilot_runtime')
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
        c.execute('GRANT INSERT,DELETE ON auth_sessions TO pilot_runtime')
        c.execute('GRANT UPDATE(first_login_at) ON sales TO pilot_runtime')
        c.execute('GRANT INSERT,UPDATE,DELETE ON api_rate_limits TO pilot_runtime')
        c.execute('GRANT EXECUTE ON FUNCTION payment_workspace_signup(uuid,text,text,text,text,text,text) TO pilot_runtime')
    return pilot_database


def register(browser, name, slug):
    order = payments.create(browser, 'create')
    accounts.prepare(browser, order['id'], name, 'synthetic-long-password', name+' Agency', slug)
    with database.db() as c:
        assert c.execute('SELECT id FROM sales WHERE username=%s', (name,)).fetchone() is None
    attempt = payments.checkout(browser, order['id'], 'checkout')['attempts'][-1]
    payments.complete(browser, order['id'], attempt['id'], 'PAID')
    return accounts.provision(browser, order['id'])


def test_paid_signup_isolated_admin_login_and_recovery(signup, monkeypatch):
    first = register('one', 'paid.admin.one', 'agency-one')
    second = register('two', 'paid.admin.two', 'agency-two')
    assert first['account']['workspace_id'] != second['account']['workspace_id']
    assert first['account']['agency_url'] == '/agencies/agency-one'
    assert first['account']['role'] == 'ADMIN'
    assert accounts.provision('one', first['id'])['account'] == first['account']
    with database.db(write=True) as c:
        user = identity.primary_identity(c, 'paid.admin.one', 'synthetic-long-password')
        profile = identity.identity_profile(c, user)
        assert profile['membership_role'] == 'ADMIN'
        assert profile['tenant_id'] == first['account']['workspace_id']
        assert profile['permissions']['billing_manage']
        ctx = resolve_membership(c, user['id'], UUID(profile['tenant_id']))
        token = identity.new_session(c, user)
        assert token
    with tenant_scope(ctx), database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM properties').fetchone()['n'] == 0
        assert c.execute('SELECT count(*) AS n FROM memberships').fetchone()['n'] == 1
        assert c.execute("SELECT tenant_capacity('LISTINGS') AS n").fetchone()['n'] == 1000
    with psycopg.connect(signup.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM memberships WHERE role='OWNER'").fetchone()['n'] == 0
        assert c.execute('SELECT count(*) AS n FROM billing_invoices').fetchone()['n'] == 0
        assert c.execute('SELECT count(*) AS n FROM platform_grants').fetchone()['n'] == 0
        assert c.execute('SELECT count(*) AS n FROM payment_workspace_registrations').fetchone()['n'] == 2
    # Runtime cannot elevate itself by setting the function's private marker.
    with database.db() as c:
        c.execute("SELECT set_config('app.payment_signup','verified',true)")
        assert not c.execute('SELECT payment_signup_internal() AS yes').fetchone()['yes']


def test_workspace_checkout_keeps_account_and_rejects_other_workspace(signup, monkeypatch):
    from src.api.routes.payment_demo import workspace_router
    one = register('one', 'checkout.one', 'checkout-one')
    register('two', 'checkout.two', 'checkout-two')
    def context(name):
        with database.db() as c:
            user = identity.primary_identity(c, name, 'synthetic-long-password')
            profile = identity.identity_profile(c, user)
            return resolve_membership(c, user['id'], UUID(profile['tenant_id']))
    ctx = context('checkout.one')
    app = FastAPI()
    app.include_router(workspace_router, prefix='/api/hm/workspace/billing')
    @app.middleware('http')
    async def bind(request, call_next):
        with tenant_scope(ctx):
            return await call_next(request)
    client = TestClient(app)
    base = '/api/hm/workspace/billing/payment-experience'
    data = client.get(base).json()
    assert data['workspace']['id'] == one['account']['workspace_id']
    assert not data['account_setup_available']
    order = client.post(base+'/orders', json={'request_key':'workspace'}).json()
    assert order['workspace_id'] == one['account']['workspace_id']
    assert client.post(base+f"/orders/{order['id']}/account",json={}).status_code == 404
    attempt = client.post(base+f"/orders/{order['id']}/checkout", json={'request_key':'checkout'}).json()['attempts'][-1]
    result = client.post(base+f"/orders/{order['id']}/result",json={'attempt_id':attempt['id'],'outcome':'PAID'}).json()
    assert result['status'] == 'PAID' and 'account' not in result
    ctx = context('checkout.two')
    assert client.get(base+f"/orders/{order['id']}").status_code == 404
    ctx = None
    assert client.get(base).status_code == 401


def test_http_signup_and_login_selects_created_workspace(signup):
    from src.api.main import app
    client = TestClient(app, base_url='http://localhost:3000')
    client.headers.update({'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    base = '/api/payment-demo'
    assert client.get(base).json()['agency_setup_required']
    order = client.post(base+'/orders',json={'request_key':'http-agency'}).json()
    path = base+'/orders/'+order['id']
    assert client.post(path+'/checkout',json={'request_key':'early'}).status_code == 409
    result = client.post(path+'/account',json={'username':'http.new.admin','password':'synthetic-long-password','agency_name':'HTTP Agency','agency_slug':' Team1 '})
    assert result.status_code == 200, result.text
    assert result.json()['account_setup']['agency_slug'] == 'team1'
    invalid = client.post(path+'/account',json={'username':'http.new.admin','password':'short','agency_name':'HTTP Agency','agency_slug':'bad/slug'})
    assert invalid.status_code == 422
    assert 'Mật khẩu' in invalid.json()['detail'] and 'Đường dẫn' in invalid.json()['detail']
    assert 'short' not in invalid.text and 'bad/slug' not in invalid.text
    attempt = client.post(path+'/checkout',json={'request_key':'checkout'}).json()['attempts'][-1]
    phone = TestClient(app, base_url='http://localhost:3000')
    phone.headers.update({'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    token = attempt['qr']['url'].split('#token=')[1]
    preview = phone.post(base+'/qr/status', json={'token':token})
    assert preview.status_code == 200
    assert preview.json()['amount_vnd'] == order['amount_vnd']
    assert 'account_setup' not in preview.json()
    result = phone.post(base+'/qr/confirm',json={'token':token})
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'PAID'
    account = client.get(path).json()['account']
    assert account['agency_url'] == '/agencies/team1'
    login = client.post('/api/hm/auth/login',json={'username':'http.new.admin','password':'synthetic-long-password'})
    assert login.status_code == 200, login.text
    assert login.json()['membership_role'] == 'ADMIN'
    assert login.json()['tenant_id'] == account['workspace_id']
    assert client.get('/api/hm/auth/me').json()['tenant_id'] == account['workspace_id']
    overview = client.get('/api/hm/workspace/billing/payment-experience')
    assert overview.status_code == 200, overview.text
    assert overview.json()['workspace']['id'] == account['workspace_id']
    public = client.get('/api/hm/agencies/team1/capabilities')
    assert public.status_code == 200, public.text
    assert public.json()['agency']['name'] == 'HTTP Agency'
