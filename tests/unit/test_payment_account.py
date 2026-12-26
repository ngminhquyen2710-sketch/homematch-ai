import sqlite3
from contextlib import contextmanager
from dataclasses import replace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from psycopg.errors import UniqueViolation

from src.api.routes.payment_demo import router
from src.core.security import verify_password
from src.services import payment_account_service as accounts
from src.services import payment_demo_service as payments


@pytest.fixture
def account_store(tmp_path, monkeypatch):
    monkeypatch.setenv('HM_PAYMENT_DEMO_DB', str(tmp_path / 'payment.sqlite3'))
    monkeypatch.setattr(accounts, 'settings', replace(accounts.settings, tenant_enforcement=False))
    connection = sqlite3.connect(tmp_path / 'accounts.sqlite3', check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute('CREATE TABLE sales(id TEXT PRIMARY KEY,username TEXT UNIQUE,password_hash TEXT,role TEXT,active BOOLEAN DEFAULT 1,first_login_at INTEGER)')
    connection.execute('CREATE TABLE auth_sessions(token_hash TEXT PRIMARY KEY,sale_id TEXT,expires_at INTEGER,show_first_login_guide BOOLEAN DEFAULT 0)')

    class Adapter:
        def execute(self, query, params=()):
            try:
                query = query.replace("now()+interval '8 hours'", 'unixepoch()+28800').replace('now()', 'unixepoch()')
                return connection.execute(query.replace('%s', '?'), params)
            except sqlite3.IntegrityError as exc:
                raise UniqueViolation() from exc

    @contextmanager
    def database(**kwargs):
        with connection:
            yield Adapter()

    monkeypatch.setattr(accounts, 'db', database)
    monkeypatch.setattr(accounts, 'audit', lambda *args: None)
    from src.api.routes import auth
    monkeypatch.setattr(auth, 'db', database)
    monkeypatch.setattr(auth, 'settings', replace(accounts.settings, secure=False))
    yield connection
    connection.close()


def paid_order():
    order = payments.create('browser', 'key')
    accounts.prepare('browser', order['id'], 'buyer.admin', 'long-enough-password')
    attempt = payments.checkout('browser', order['id'], 'checkout')['attempts'][-1]
    return payments.complete('browser', order['id'], attempt['id'], 'PAID')


def test_paid_account_uses_normal_admin_hash_and_survives_partial_commit(account_store, monkeypatch):
    order = paid_order()
    password = 'long-enough-password'
    real_save = payments.save
    monkeypatch.setattr(payments, 'save', lambda *args: (_ for _ in ()).throw(OSError('storage interrupted')))
    with pytest.raises(OSError):
        accounts.provision('browser', order['id'])
    monkeypatch.setattr(payments, 'save', real_save)
    result = accounts.provision('browser', order['id'])
    assert result['account']['username'] == 'buyer.admin'
    assert result['account']['role'] == 'ADMIN'
    assert account_store.execute('SELECT count(*) FROM sales').fetchone()[0] == 1
    row = account_store.execute('SELECT * FROM sales').fetchone()
    assert verify_password(row['password_hash'], password)
    assert not verify_password(row['password_hash'], 'different-password')
    assert password not in str(payments.history('browser'))


def test_unpaid_other_session_existing_username_and_tenant_mode(account_store, monkeypatch):
    pending = payments.create('browser', 'pending')
    with pytest.raises(HTTPException) as exc:
        accounts.provision('browser', pending['id'])
    assert exc.value.status_code == 409
    order = paid_order()
    with pytest.raises(HTTPException) as exc:
        accounts.provision('other-browser', order['id'])
    assert exc.value.status_code == 404
    account_store.execute("INSERT INTO sales(id,username,password_hash,role,active) VALUES('existing','buyer','original','SALE',1)")
    account_store.commit()
    with pytest.raises(HTTPException) as exc:
        accounts.prepare('browser', order['id'], 'buyer', 'long-enough-password')
    assert exc.value.status_code == 409
    assert account_store.execute("SELECT role FROM sales WHERE id='existing'").fetchone()[0] == 'SALE'
    monkeypatch.setattr(accounts, 'settings', replace(accounts.settings, tenant_enforcement=True))
    with pytest.raises(HTTPException) as exc:
        accounts.prepare('browser', order['id'], 'new-buyer', 'long-enough-password')
    assert exc.value.status_code == 409


def test_account_http_contract_rejects_role_and_short_password(account_store):
    from src.api.routes.auth import router as auth_router

    app = FastAPI()
    app.include_router(router)
    app.include_router(auth_router, prefix='/api/hm')
    client = TestClient(app)
    client.get('/api/payment-demo')
    order = client.post('/api/payment-demo/orders', json={'request_key': 'http'}).json()
    url = f"/api/payment-demo/orders/{order['id']}/account"
    assert client.post(url, json={'username': 'buyer', 'password': 'long-enough-password', 'role': 'OWNER'}).status_code == 422
    assert client.post(url, json={'username': 'buyer', 'password': 'short'}).status_code == 422
    prepared = client.post(url, json={'username': 'buyer', 'password': 'long-enough-password'})
    assert prepared.status_code == 200
    assert 'account' not in prepared.json()
    assert 'password_hash' not in prepared.text
    assert client.post('/api/hm/auth/login', json={'username': 'buyer', 'password': 'long-enough-password'}).status_code == 401
    checkout = client.post(f"/api/payment-demo/orders/{order['id']}/checkout", json={'request_key': 'checkout'}).json()
    created = client.post(f"/api/payment-demo/orders/{order['id']}/result", json={'attempt_id': checkout['attempts'][-1]['id'], 'outcome': 'PAID'})
    assert created.status_code == 200
    assert created.json()['account']['role'] == 'ADMIN'
    login = client.post('/api/hm/auth/login', json={'username': 'buyer', 'password': 'long-enough-password'})
    assert login.status_code == 200
    assert login.json()['role'] == 'ADMIN'
    assert client.cookies.get('hm_sale')


@pytest.mark.parametrize('outcome', ['FAILED', 'CANCELLED'])
def test_prepared_account_is_not_created_until_success(account_store, outcome):
    order = payments.create('browser', 'setup')
    prepared = accounts.prepare('browser', order['id'], 'prepayment.admin', 'long-enough-password')
    assert prepared['account_setup']['username'] == 'prepayment.admin'
    assert account_store.execute('SELECT count(*) FROM sales').fetchone()[0] == 0
    assert 'password' not in str(payments.history('browser'))
    attempt = payments.checkout('browser', order['id'], 'first')['attempts'][-1]
    failed = payments.complete('browser', order['id'], attempt['id'], outcome)
    assert 'account' not in accounts.reconcile('browser', failed)
    assert account_store.execute('SELECT count(*) FROM sales').fetchone()[0] == 0
    retry = payments.checkout('browser', order['id'], 'retry')['attempts'][-1]
    paid = payments.complete('browser', order['id'], retry['id'], 'PAID')
    assert accounts.reconcile('browser', paid)['account']['role'] == 'ADMIN'
    with payments.store() as store:
        assert store.execute('SELECT count(*) FROM account_drafts').fetchone()[0] == 0


def test_provision_failure_preserves_payment_and_reconciles_on_refresh(account_store, monkeypatch):
    order = paid_order()
    real_db = accounts.db
    def unavailable(**kwargs):
        raise RuntimeError('login database offline')
    monkeypatch.setattr(accounts, 'db', unavailable)
    failed = accounts.reconcile('browser', order)
    assert failed['status'] == 'PAID'
    assert 'account_setup_error' in failed
    assert account_store.execute('SELECT count(*) FROM sales').fetchone()[0] == 0
    monkeypatch.setattr(accounts, 'db', real_db)
    result = accounts.reconcile('browser', payments.get('browser', order['id']))
    assert result['account']['username'] == 'buyer.admin'


def test_username_taken_during_payment_can_be_corrected_without_paying_again(account_store):
    paid = paid_order()
    account_store.execute("INSERT INTO sales(id,username,password_hash,role,active) VALUES('existing','buyer.admin','original','SALE',1)")
    account_store.commit()
    conflicted = accounts.reconcile('browser', paid)
    assert conflicted['status'] == 'PAID'
    assert 'account' not in conflicted
    assert 'Tên đăng nhập' in conflicted['account_setup_error']
    corrected = accounts.prepare('browser', paid['id'], 'another.admin', 'replacement-password')
    created = accounts.reconcile('browser', corrected)
    assert created['receipt'] == paid['receipt']
    assert created['account']['username'] == 'another.admin'
    assert account_store.execute("SELECT role FROM sales WHERE id='existing'").fetchone()[0] == 'SALE'
