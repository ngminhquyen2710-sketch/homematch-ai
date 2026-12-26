import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api.routes.payment_demo import router
from src.services import payment_demo_service as payments
from src.services.subscription_catalog import PLANS


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv('HM_PAYMENT_DEMO_DB', str(tmp_path / 'payments.sqlite3'))


def test_qr_capability_confirms_only_its_attempt_without_exposing_credentials(monkeypatch):
    from src.services import payment_account_service
    monkeypatch.setattr(payment_account_service, 'reconcile', lambda session, order: order)
    order = payments.create('buyer', 'one')
    checkout = payments.checkout('buyer', order['id'], 'start')
    attempt = checkout['attempts'][-1]
    token = attempt['qr']['url'].split('#token=')[1]
    assert attempt['qr']['image'].startswith('data:image/svg+xml;base64,')
    details = payments.qr_payment(token)
    assert details['amount_vnd'] == order['amount_vnd']
    assert 'account_setup' not in details and 'qr' not in details
    assert payments.qr_payment(token, confirm=True)['status'] == 'PAID'
    receipt = payments.get('buyer', order['id'])['receipt']
    assert payments.qr_payment(token, confirm=True)['status'] == 'PAID'
    assert payments.get('buyer', order['id'])['receipt'] == receipt
    with pytest.raises(HTTPException) as error:
        payments.qr_payment('x'*43)
    assert error.value.status_code == 404


def test_qr_expiry_cancellation_and_provider_boundary(monkeypatch):
    order = payments.create('buyer', 'one')
    first = payments.checkout('buyer', order['id'], 'start')['attempts'][-1]
    token = first['qr']['url'].split('#token=')[1]
    monkeypatch.setattr(payments.time, 'time', lambda: first['expires_at'])
    with pytest.raises(HTTPException) as error:
        payments.qr_payment(token, confirm=True)
    assert error.value.status_code == 409
    assert payments.qr_payment(token)['status'] == 'EXPIRED'
    assert 'receipt' not in payments.get('buyer', order['id'])
    retry = payments.checkout('buyer', order['id'], 'retry')['attempts'][-1]
    assert retry['qr']['url'] != first['qr']['url']
    payments.complete('buyer', order['id'], retry['id'], 'CANCELLED')
    with pytest.raises(HTTPException):
        payments.qr_payment(retry['qr']['url'].split('#token=')[1], confirm=True)
    monkeypatch.setenv('HM_CHECKOUT_PROVIDER', 'vnpay')
    with pytest.raises(HTTPException) as error:
        payments.checkout('buyer', order['id'], 'third')
    assert error.value.status_code == 503


def test_success_persistence_activation_and_duplicate_delivery():
    order = payments.create('a', 'order-key')
    assert payments.create('a', 'order-key') == order
    checkout = payments.checkout('a', order['id'], 'checkout-key')
    attempt = checkout['attempts'][-1]['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: payments.complete('a', order['id'], attempt, 'PAID'), range(2)))
    assert results[0]['receipt'] == results[1]['receipt']
    assert payments.complete('a', order['id'], attempt, 'FAILED')['status'] == 'PAID'
    active = payments.activate('a', order['id'])
    assert payments.activate('a', order['id']) == active
    assert active['activation']['ends_at'] - active['activation']['starts_at'] == 30 * 86400
    assert payments.history('a')[0] == active
    assert payments.history('b') == []
    with pytest.raises(HTTPException) as exc:
        payments.get('b', order['id'])
    assert exc.value.status_code == 404


@pytest.mark.parametrize('outcome', ['FAILED', 'CANCELLED'])
def test_failed_or_cancelled_can_retry(outcome):
    order = payments.create('a', 'key')
    with pytest.raises(HTTPException):
        payments.activate('a', order['id'])
    first = payments.checkout('a', order['id'], 'first')['attempts'][-1]
    assert len(payments.checkout('a', order['id'], 'duplicate')['attempts']) == 1
    failed = payments.complete('a', order['id'], first['id'], outcome)
    assert 'receipt' not in failed
    retry = payments.checkout('a', order['id'], 'retry')['attempts'][-1]
    assert retry['id'] != first['id']
    assert payments.complete('a', order['id'], first['id'], 'PAID')['status'] == 'PENDING'
    assert payments.complete('a', order['id'], retry['id'], 'PAID')['status'] == 'PAID'


def test_expired_attempt_cannot_pay(monkeypatch):
    order = payments.create('a', 'key')
    attempt = payments.checkout('a', order['id'], 'first')['attempts'][-1]
    monkeypatch.setattr(payments.time, 'time', lambda: attempt['expires_at'] + 1)
    result = payments.complete('a', order['id'], attempt['id'], 'PAID')
    assert result['status'] == 'EXPIRED'
    assert 'receipt' not in result
    retry = payments.checkout('a', order['id'], 'after-expiry')
    assert retry['id'] == order['id']
    assert len(retry['attempts']) == 2
    assert retry['attempts'][-1]['id'] != attempt['id']
    assert retry['attempts'][-1]['status'] == 'PENDING'


def test_http_session_and_amount_contract():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.post('/api/payment-demo/orders', json={'request_key': 'key'}).status_code == 401
    assert client.get('/api/payment-demo').status_code == 200
    assert client.post('/api/payment-demo/orders', json={'request_key': 'key', 'amount_vnd': 1}).status_code == 422
    order = client.post('/api/payment-demo/orders', json={'request_key': 'key'}).json()
    checkout = client.post(f"/api/payment-demo/orders/{order['id']}/checkout", json={'request_key': 'checkout'}).json()
    result = client.post(f"/api/payment-demo/orders/{order['id']}/result", json={'attempt_id': checkout['attempts'][-1]['id'], 'outcome': 'PAID'})
    assert result.status_code == 200
    assert result.json()['receipt']['amount_vnd'] == 2_000_000
    other = TestClient(app)
    other.get('/api/payment-demo')
    assert other.get(f"/api/payment-demo/orders/{order['id']}").status_code == 404


@pytest.mark.parametrize('plan', PLANS, ids=lambda p: p['name'])
def test_each_plan_preserves_price_and_entitlements(plan, monkeypatch):
    order = payments.create('a', 'plan-key', plan['id'])
    assert order['amount_vnd'] == plan['first_price_vnd']
    assert order['plan_id'] == plan['id']
    # Catalog changes after purchase must not change an existing invoice's quota.
    monkeypatch.setitem(plan, 'actions', plan['actions'] + 77)
    attempt = payments.checkout('a', order['id'], 'checkout')['attempts'][-1]
    paid = payments.complete('a', order['id'], attempt['id'], 'PAID')
    assert paid['receipt']['amount_vnd'] == order['amount_vnd']
    active = payments.activate('a', order['id'])
    for key in ('actions', 'listings', 'memberships', 'key_families'):
        assert active['activation'][key] == order[key]


def test_unknown_plan_and_conflicting_request_key():
    with pytest.raises(HTTPException) as exc:
        payments.create('a', 'key', 'made-up-plan')
    assert exc.value.status_code == 422
    payments.create('a', 'key', PLANS[0]['id'])
    with pytest.raises(HTTPException) as exc:
        payments.create('a', 'key', PLANS[-1]['id'])
    assert exc.value.status_code == 409


def test_different_keys_and_concurrent_tabs_reuse_one_unfinished_order():
    with ThreadPoolExecutor(max_workers=6) as pool:
        orders = list(pool.map(lambda index: payments.create('browser', f'click-{index}'), range(12)))
    assert len({order['id'] for order in orders}) == 1
    assert len(payments.history('browser')) == 1
    assert payments.create('other-browser', 'click-0')['id'] != orders[0]['id']
    attempt = payments.checkout('browser', orders[0]['id'], 'checkout')['attempts'][-1]
    payments.complete('browser', orders[0]['id'], attempt['id'], 'PAID')
    # A lost response retried after settlement must not create another invoice.
    assert payments.create('browser', 'click-11')['status'] == 'PAID'
    new = payments.create('browser', 'next-purchase')
    assert new['id'] != orders[0]['id']
    assert len(payments.history('browser')) == 2


def test_plan_change_keeps_order_and_setup_but_cannot_change_pending_amount():
    first = payments.create('browser', 'starter', PLANS[0]['id'])
    with payments.store() as c:
        first['account_setup'] = {'username':'saved-admin'}
        payments.save(c, first)
    changed = payments.create('browser', 'growth', PLANS[1]['id'])
    assert changed['id'] == first['id']
    assert changed['account_setup'] == first['account_setup']
    assert changed['amount_vnd'] == PLANS[1]['first_price_vnd']
    attempt = payments.checkout('browser', first['id'], 'checkout')['attempts'][-1]
    with pytest.raises(HTTPException) as exc:
        payments.create('browser', 'pro', PLANS[2]['id'])
    assert exc.value.status_code == 409
    payments.complete('browser', first['id'], attempt['id'], 'CANCELLED')
    changed = payments.create('browser', 'pro', PLANS[2]['id'])
    assert changed['id'] == first['id']
    assert changed['amount_vnd'] == PLANS[2]['first_price_vnd']
    assert changed['attempts'][0]['amount_vnd'] == PLANS[1]['first_price_vnd']


def test_existing_duplicate_orders_keep_progress_and_cannot_settle_superseded():
    saved = payments.create('browser', 'saved')
    with payments.store() as c:
        saved['account_setup'] = {'username':'saved-admin'}
        payments.save(c, saved)
        duplicate = {**saved, 'id':str(uuid4()), 'created_at':saved['created_at']+1}
        duplicate.pop('account_setup')
        c.execute('INSERT INTO orders VALUES(?,?,?,?)', (duplicate['id'], 'browser', 'old-duplicate', json.dumps(duplicate)))
    history = payments.history('browser')
    assert len(history)==1 and history[0]['id']==saved['id']
    assert payments.get('browser', duplicate['id'])['status']=='SUPERSEDED'
    for action in (
        lambda: payments.checkout('browser', duplicate['id'], 'checkout'),
        lambda: payments.complete('browser', duplicate['id'], 'anything', 'PAID'),
    ):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.status_code==409
    assert payments.create('browser', 'refresh')['id']==saved['id']


def test_retry_expires_pending_attempt_without_result_delivery(monkeypatch):
    order = payments.create('a', 'key')
    attempt = payments.checkout('a', order['id'], 'first')['attempts'][-1]
    monkeypatch.setattr(payments.time, 'time', lambda: attempt['expires_at'] + 1)
    retry = payments.checkout('a', order['id'], 'retry')
    assert retry['attempts'][0]['status'] == 'EXPIRED'
    assert retry['attempts'][-1]['status'] == 'PENDING'
    assert len(retry['attempts']) == 2
    assert payments.complete('a', order['id'], attempt['id'], 'PAID')['status'] == 'PENDING'


def test_payment_rate_limit_is_persistent_and_expires(monkeypatch):
    payments.limit_requests('ip:a', 1)
    with pytest.raises(HTTPException) as exc:
        payments.limit_requests('ip:a', 1)
    assert exc.value.status_code == 429
    assert int(exc.value.headers['Retry-After']) > 0
    payments.limit_requests('ip:b', 1)
    now = payments.time.time()
    monkeypatch.setattr(payments.time, 'time', lambda: now + 61)
    payments.limit_requests('ip:a', 1)


def test_full_app_payment_does_not_require_postgres(monkeypatch):
    from dataclasses import replace

    from src.api import main

    def unavailable(*args, **kwargs):
        raise RuntimeError('PostgreSQL unavailable')

    monkeypatch.setattr(main, 'settings', replace(main.settings, app_env='production'))
    monkeypatch.setattr(main, 'limit', unavailable)
    client = TestClient(main.app)
    assert client.get('/api/payment-demo').status_code == 200
    assert client.post('/api/payment-demo/orders', json={'request_key': 'blocked-origin'}).status_code == 403
    response = client.post('/api/payment-demo/orders', headers={'Origin': next(iter(main.settings.allowed_origins)), 'X-HomeMatch': '1'}, json={'request_key': 'guard-test'})
    assert response.status_code == 201
