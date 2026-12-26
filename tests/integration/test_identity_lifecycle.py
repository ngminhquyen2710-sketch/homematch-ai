"""Real identity/seat/MFA acceptance using disposable runtime credentials and fake mail."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.core import config, database
from src.core.security import hasher, verify_password
from src.core.tenant_context import tenant_scope
from src.services import identity_service as identity
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401

PASSWORD = 'synthetic-password-only'


@pytest.fixture
def lifecycle(business_api, isolation_database, monkeypatch):  # noqa: F811
    from src.api import main
    from src.api.routes import auth

    selected = replace(database.settings, identity_secret=Fernet.generate_key().decode())
    for module in (database, config, main, auth, identity):
        monkeypatch.setattr(module, 'settings', selected)
    database.run_migrations(tenant_upgrade=True, target_version=13)
    operator = uuid4()
    with psycopg.connect(isolation_database.admin_url) as c:
        c.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON identity_tokens,identity_mail_outbox,identity_mfa TO pilot_runtime')
        c.execute('GRANT SELECT ON platform_grants,identity_seat_limits TO pilot_runtime')
        c.execute('GRANT UPDATE(password_hash,session_version) ON users TO pilot_runtime')
        c.execute('GRANT UPDATE(password_hash,version) ON sales TO pilot_runtime')
        for agency, label in ((AGENCY_A, 'a'), (AGENCY_B, 'b')):
            c.execute("INSERT INTO identity_seat_limits VALUES (%s,3,'SYNTHETIC')", (agency.tenant_id,))
            c.execute('UPDATE users SET password_hash=%s WHERE id=%s', (hasher.hash(PASSWORD), agency.owner_id))
            c.execute('UPDATE users SET password_hash=%s,verified_email=%s WHERE legacy_sale_id=%s',
                      (hasher.hash(PASSWORD), f'sale-{label}@synthetic.invalid', f'sale-{label}'))
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('operator','operator',%s,'ADMIN')", (hasher.hash(PASSWORD),))
        c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state,verified_email) VALUES (%s,'operator',%s,'ACTIVE','operator@synthetic.invalid')",
                  (operator, hasher.hash(PASSWORD)))
        c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'OPERATOR')", (operator,))
    return business_api, isolation_database, operator


def fake_delivery(env, email, purpose='INVITE'):
    """Only the fixture transport can inspect decrypted synthetic mail."""
    import json
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        row = c.execute('SELECT encrypted_payload FROM identity_mail_outbox WHERE recipient=%s AND purpose=%s ORDER BY created_at DESC LIMIT 1',
                        (email, purpose)).fetchone()
    return json.loads(identity.cipher().decrypt(row['encrypted_payload'].encode()))['token']


def invitation(lifecycle, email, agency='a'):
    clients, env, _ = lifecycle
    response = clients['owner-' + agency].post('/api/hm/workspace/invitations', json={'email': email, 'role': 'SALE'})
    assert response.status_code==202, response.text
    assert 'token' not in response.json()
    return fake_delivery(env, email)


def public_client():
    client = TestClient(__import__('src.api.main', fromlist=['app']).app, base_url='http://localhost:3000')
    client.headers.update({'Origin': 'http://localhost:3000', 'X-HomeMatch': '1'})
    return client


def test_identity_verified_invite_is_single_use_and_email_login_works(lifecycle):
    clients, env, _ = lifecycle
    token = invitation(lifecycle, 'new@synthetic.invalid')
    with public_client() as client:
        response = client.post('/api/hm/auth/invitation/accept', json={'token': token, 'password': PASSWORD})
        assert response.status_code==200, response.text
        assert response.json()['tenant_id']==str(AGENCY_A.tenant_id)
        assert client.post('/api/hm/auth/invitation/accept', json={'token': token, 'password': PASSWORD}).status_code==400
        login = client.post('/api/hm/auth/login', json={'username': 'new@synthetic.invalid', 'password': PASSWORD})
        assert login.status_code==200, login.text
        assert login.json()['show_first_login_guide'] is True
        assert client.get('/api/hm/auth/me').json()['show_first_login_guide'] is True
        assert client.post('/api/hm/auth/guide/dismiss').status_code == 200
        assert client.get('/api/hm/auth/me').json()['show_first_login_guide'] is False
        assert client.get('/api/hm/tickets').status_code==200
        assert client.get('/api/hm/staff/accounts').status_code==403
        assert client.get('/api/hm/catalog/properties/' + AGENCY_B.property_id).status_code==404
    assert clients['owner-a'].post('/api/hm/staff/accounts', json={'username': 'unverified', 'password': PASSWORD, 'role': 'SALE'}).status_code==409
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT accepted_at IS NOT NULL AS used FROM invitations WHERE token_digest=%s", (identity.digest(token),)).fetchone()['used']


def test_identity_invite_expiry_and_existing_password_protection(lifecycle):
    _, env, _ = lifecycle
    token = invitation(lifecycle, 'sale-b@synthetic.invalid')
    with public_client() as client:
        assert client.post('/api/hm/auth/invitation/accept', json={'token': token, 'password': 'different-synthetic-password'}).status_code==401
        accepted = client.post('/api/hm/auth/invitation/accept', json={'token': token, 'password': PASSWORD})
        assert accepted.status_code==200, accepted.text
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        user = c.execute("SELECT password_hash FROM users WHERE verified_email='sale-b@synthetic.invalid'").fetchone()
        assert verify_password(user['password_hash'], PASSWORD)
    expired = invitation(lifecycle, 'expired@synthetic.invalid', 'b')
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE invitations SET expires_at=now()-interval \'1 second\' WHERE token_digest=%s', (identity.digest(expired),))
    with public_client() as client:
        assert client.post('/api/hm/auth/invitation/accept', json={'token': expired, 'password': PASSWORD}).status_code==400


def test_identity_concurrent_invites_accept_only_last_available_seat(lifecycle):
    _, env, _ = lifecycle
    tokens = [invitation(lifecycle, f'race-{number}@synthetic.invalid') for number in range(2)]
    def accept(token):
        with public_client() as client:
            return client.post('/api/hm/auth/invitation/accept', json={'token': token, 'password': PASSWORD}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(accept, tokens))==[200,409]
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM memberships WHERE tenant_id=%s AND state='ACTIVE'", (AGENCY_A.tenant_id,)).fetchone()['n']==3
        assert c.execute('SELECT count(*) AS n FROM invitations WHERE tenant_id=%s AND accepted_at IS NOT NULL', (AGENCY_A.tenant_id,)).fetchone()['n']==1
        assert c.execute("SELECT count(*) AS n FROM users WHERE verified_email LIKE 'race-%%'").fetchone()['n']==1


def test_identity_recovery_is_neutral_single_use_and_revokes_sessions(lifecycle):
    clients, env, _ = lifecycle
    with public_client() as client:
        known = client.post('/api/hm/auth/recovery', json={'email': 'sale-a@synthetic.invalid'})
        unknown = client.post('/api/hm/auth/recovery', json={'email': 'absent@synthetic.invalid'})
        assert known.status_code==unknown.status_code==202 and known.json()==unknown.json()
        token = fake_delivery(env, 'sale-a@synthetic.invalid', 'RESET')
        reset = client.post('/api/hm/auth/reset', json={'token': token, 'password': 'new-synthetic-password'})
        assert reset.status_code==200, reset.text
        assert client.post('/api/hm/auth/reset', json={'token': token, 'password': PASSWORD}).status_code==400
        assert clients['sale-a'].get('/api/hm/tickets').status_code==401
        assert client.post('/api/hm/auth/login', json={'username':'sale-a', 'password':PASSWORD}).status_code==401
        assert client.post('/api/hm/auth/login', json={'username':'sale-a', 'password':'new-synthetic-password'}).status_code==200


def test_identity_ownership_transfer_requires_verified_successor_and_reauth(lifecycle):
    clients, env, _ = lifecycle
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        member = c.execute("SELECT id FROM memberships WHERE tenant_id=%s AND legacy_sale_id='sale-a'", (AGENCY_A.tenant_id,)).fetchone()['id']
    payload = {'successor_membership_id':str(member), 'password':'incorrect'}
    assert clients['owner-a'].post('/api/hm/workspace/ownership/transfer', json=payload).status_code==401
    payload['password']=PASSWORD
    transferred = clients['owner-a'].post('/api/hm/workspace/ownership/transfer', json=payload)
    assert transferred.status_code==200, transferred.text
    assert clients['owner-a'].get('/api/hm/staff/accounts').status_code==401
    assert clients['sale-a'].get('/api/hm/tickets').status_code==401
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        roles = {row['legacy_sale_id']: row['role'] for row in c.execute('SELECT legacy_sale_id,role FROM memberships WHERE tenant_id=%s', (AGENCY_A.tenant_id,))}
        assert roles=={'owner-a':'ADMIN','sale-a':'OWNER'}


def test_identity_ownership_transfer_failure_rolls_back_promotion(lifecycle, monkeypatch):
    clients, env, _ = lifecycle
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        member = c.execute("SELECT id FROM memberships WHERE tenant_id=%s AND legacy_sale_id='sale-a'",
                           (AGENCY_A.tenant_id,)).fetchone()['id']
    original_audit = identity.audit
    promoted = []

    def fail_after_promotion(c, ticket_id, actor, action, detail=None):
        if action == 'OWNERSHIP_TRANSFERRED':
            assert c.execute('SELECT role FROM memberships WHERE id=%s', (member,)).fetchone()['role'] == 'OWNER'
            promoted.append(member)
            raise RuntimeError('Synthetic failure after successor promotion')
        return original_audit(c, ticket_id, actor, action, detail)

    monkeypatch.setattr(identity, 'audit', fail_after_promotion)
    response = clients['owner-a'].post('/api/hm/workspace/ownership/transfer',
                                      json={'successor_membership_id': str(member), 'password': PASSWORD})
    assert response.status_code == 503
    assert promoted == [member]
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        roles = {row['legacy_sale_id']: row['role'] for row in c.execute(
            'SELECT legacy_sale_id,role FROM memberships WHERE tenant_id=%s', (AGENCY_A.tenant_id,))}
        assert roles == {'owner-a': 'OWNER', 'sale-a': 'SALE'}
        assert c.execute("SELECT count(*) AS n FROM audit_events WHERE action='OWNERSHIP_TRANSFERRED'").fetchone()['n'] == 0
    assert clients['owner-a'].get('/api/hm/staff/accounts').status_code == 200
    assert clients['sale-a'].get('/api/hm/tickets').status_code == 200


def test_identity_platform_mfa_enrollment_replay_and_recovery(lifecycle, caplog):
    clients, env, operator = lifecycle
    with public_client() as client:
        primary = client.post('/api/hm/auth/login', json={'username':'operator','password':PASSWORD})
        assert primary.status_code==200 and primary.json()['mfa_required']
        assert not client.cookies.get('hm_sale')
        challenge = primary.json()['challenge']
        setup = client.post('/api/hm/auth/mfa/setup', json={'challenge':challenge})
        assert setup.status_code==200, setup.text
        code = pyotp.TOTP(setup.json()['secret']).now()
        verified = client.post('/api/hm/auth/mfa/verify', json={'challenge':challenge, 'code':code})
        assert verified.status_code==200, verified.text
        recovery_codes = verified.json()['recovery_codes']
        assert len(recovery_codes)==10 and client.cookies.get('hm_sale')
        assert verified.headers['Cache-Control'] == 'no-store'
        with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
            stored = c.execute('SELECT recovery_digests FROM identity_mfa WHERE user_id=%s', (operator,)).fetchone()
            assert stored['recovery_digests'] == [identity.digest(value) for value in recovery_codes]
        assert all(value not in caplog.text for value in recovery_codes)
        assert client.post('/api/hm/auth/mfa/verify', json={'challenge':challenge,'code':code}).status_code==401
        with database.db() as c:
            assert identity.require_platform(c, client, 'OPERATOR')['id']==operator
            with pytest.raises(HTTPException):
                identity.require_platform(c, client, 'DEV')
        assert client.get('/api/hm/staff/accounts').status_code==400
        second = client.post('/api/hm/auth/login', json={'username':'operator','password':PASSWORD}).json()['challenge']
        assert client.post('/api/hm/auth/mfa/verify', json={'challenge':second,'code':code}).status_code==401
        recovered = client.post('/api/hm/auth/mfa/verify', json={'challenge':second,'code':recovery_codes[0], 'recovery':True})
        assert recovered.status_code==200 and recovered.json()['recovery_codes'] is None
        rotated = client.post('/api/hm/auth/mfa/rotate', json={'password':PASSWORD})
        assert rotated.status_code==200 and rotated.json()['enrollment_required'], rotated.text
        assert not client.cookies.get('hm_sale')
        assert client.post('/api/hm/auth/mfa/verify', json={'challenge':second,'code':recovery_codes[1], 'recovery':True}).status_code==401
        third = client.post('/api/hm/auth/login', json={'username':'operator','password':PASSWORD}).json()['challenge']
        assert client.post('/api/hm/auth/mfa/verify', json={'challenge':third,'code':recovery_codes[0], 'recovery':True}).status_code==401
    with database.db() as c:
        with pytest.raises(HTTPException):
            identity.require_platform(c, clients['owner-a'], 'OPERATOR')


def test_identity_key_rotation_keeps_existing_mfa_and_queued_mail_readable(lifecycle, monkeypatch):
    _, env, _ = lifecycle
    with public_client() as client:
        challenge = client.post('/api/hm/auth/login', json={'username': 'operator', 'password': PASSWORD}).json()['challenge']
        secret = client.post('/api/hm/auth/mfa/setup', json={'challenge': challenge}).json()['secret']
        assert client.post('/api/hm/auth/recovery', json={'email': 'operator@synthetic.invalid'}).status_code == 202
        old_token = fake_delivery(env, 'operator@synthetic.invalid', 'RESET')
        old_key = identity.settings.identity_secret
        monkeypatch.setattr(identity, 'settings', replace(identity.settings,
                            identity_secret=Fernet.generate_key().decode(), identity_previous_secrets=old_key))
        assert fake_delivery(env, 'operator@synthetic.invalid', 'RESET') == old_token
        verified = client.post('/api/hm/auth/mfa/verify', json={'challenge': challenge, 'code': pyotp.TOTP(secret).now()})
        assert verified.status_code == 200, verified.text
        assert len(verified.json()['recovery_codes']) == 10


@pytest.mark.parametrize('recovery', [False, True])
def test_identity_password_recovery_preserves_mfa_and_requires_proof_to_rotate(lifecycle, recovery):
    _, env, operator = lifecycle
    secret = pyotp.random_base32()
    recovery_codes = ['synthetic-reset-recovery-code', 'synthetic-login-recovery-code']
    recovery_code = recovery_codes[1]
    encrypted_secret = identity.cipher().encrypt(secret.encode()).decode()
    with psycopg.connect(env.admin_url) as c:
        c.execute('INSERT INTO identity_mfa(user_id,encrypted_secret,confirmed,recovery_digests) VALUES (%s,%s,true,%s)',
                  (operator, encrypted_secret, Jsonb([identity.digest(value) for value in recovery_codes])))
    with database.db(write=True) as c:
        user = identity.primary_identity(c, 'operator', PASSWORD)
        session = identity.new_session(c, user, mfa=True)
    new_password = 'new-synthetic-operator-password'
    with public_client() as client:
        client.cookies.set('hm_sale', session, domain='localhost.local', path='/api/hm')
        old_challenge = client.post('/api/hm/auth/login', json={'username': 'operator', 'password': PASSWORD}).json()['challenge']
        assert client.post('/api/hm/auth/recovery', json={'email': 'operator@synthetic.invalid'}).status_code == 202
        token = fake_delivery(env, 'operator@synthetic.invalid', 'RESET')
        assert client.post('/api/hm/auth/recovery', json={'email': 'operator@synthetic.invalid'}).status_code == 202
        other_token = fake_delivery(env, 'operator@synthetic.invalid', 'RESET')
        assert other_token != token
        assert client.post('/api/hm/auth/reset', json={'token': token, 'password': new_password}).status_code == 403
        assert client.post('/api/hm/auth/reset', json={'token': token, 'password': new_password,
                                                    'code': 'invalid-synthetic-code'}).status_code == 401
        with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
            assert verify_password(c.execute('SELECT password_hash FROM users WHERE id=%s', (operator,)).fetchone()['password_hash'], PASSWORD)
            assert c.execute('SELECT consumed_at FROM identity_tokens WHERE token_digest=%s', (identity.digest(token),)).fetchone()['consumed_at'] is None
        reset_code = recovery_codes[0] if recovery else pyotp.TOTP(secret).now()
        assert client.post('/api/hm/auth/reset', json={'token': token, 'password': new_password,
                                                    'code': reset_code, 'recovery': recovery}).status_code == 200
        assert client.post('/api/hm/auth/reset', json={'token': other_token, 'password': PASSWORD,
                                                    'code': reset_code, 'recovery': recovery}).status_code == 400
        with database.db() as c:
            with pytest.raises(HTTPException):
                identity.require_platform(c, client, 'OPERATOR')
        assert client.post('/api/hm/auth/mfa/verify', json={
            'challenge': old_challenge, 'code': recovery_code, 'recovery': True}).status_code == 401
        with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
            mfa = c.execute('SELECT * FROM identity_mfa WHERE user_id=%s', (operator,)).fetchone()
            assert mfa['confirmed'] and mfa['encrypted_secret'] == encrypted_secret
            remaining = recovery_codes[1:] if recovery else recovery_codes
            assert mfa['recovery_digests'] == [identity.digest(value) for value in remaining]
            assert c.execute('SELECT count(*) AS n FROM identity_tokens WHERE user_id=%s AND consumed_at IS NULL', (operator,)).fetchone()['n'] == 0
            assert c.execute("SELECT count(*) AS n FROM auth_sessions WHERE sale_id='operator'").fetchone()['n'] == 0
        login = client.post('/api/hm/auth/login', json={'username': 'operator', 'password': new_password}).json()
        assert login['mfa_required'] and not login['enrollment_required']
        challenge = login['challenge']
        assert client.post('/api/hm/auth/mfa/setup', json={'challenge': challenge}).status_code == 409
        assert client.post('/api/hm/auth/mfa/rotate', json={'password': new_password}).status_code in (401, 403)
        assert client.post('/api/hm/auth/mfa/verify', json={
            'challenge': challenge, 'code': recovery_code, 'recovery': True}).status_code == 200
        rotated = client.post('/api/hm/auth/mfa/rotate', json={'password': new_password})
        assert rotated.status_code == 200 and rotated.json()['enrollment_required']
        fresh_challenge = rotated.json()['challenge']
        assert client.post('/api/hm/auth/mfa/verify', json={
            'challenge': fresh_challenge, 'code': pyotp.TOTP(secret).now()}).status_code == 401
        assert client.post('/api/hm/auth/mfa/setup', json={'challenge': fresh_challenge}).status_code == 200


def test_identity_concurrent_same_invitation_without_global_writer_lock_is_single_use(lifecycle):
    _, env, _ = lifecycle
    token = invitation(lifecycle, 'same-token@synthetic.invalid')
    ready = Barrier(2)

    def accept():
        try:
            with database.db() as c:
                ready.wait(timeout=10)
                identity.accept_invitation(c, token, PASSWORD)
            return 200
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: accept(), range(2))) == [200, 400]
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM users WHERE verified_email='same-token@synthetic.invalid'").fetchone()['n'] == 1
        assert c.execute("SELECT count(*) AS n FROM memberships m JOIN users u ON u.id=m.user_id WHERE u.verified_email='same-token@synthetic.invalid'").fetchone()['n'] == 1


def test_identity_totp_clock_rollback_never_reaccepts_used_counter(lifecycle, monkeypatch):
    _, env, operator = lifecycle
    secret = pyotp.random_base32()
    initial = int(identity.time.time() // 30) * 30
    with psycopg.connect(env.admin_url) as c:
        c.execute('INSERT INTO identity_mfa(user_id,encrypted_secret,confirmed) VALUES (%s,%s,true)',
                  (operator, identity.cipher().encrypt(secret.encode()).decode()))

    def verify_at(timestamp):
        monkeypatch.setattr(identity, 'time', SimpleNamespace(time=lambda: timestamp))
        with database.db(write=True) as c:
            user = identity.primary_identity(c, 'operator', PASSWORD)
            challenge = identity.begin_mfa(c, user)['challenge']
            identity.complete_mfa(c, challenge, pyotp.TOTP(secret).at(timestamp))

    verify_at(initial)
    for timestamp in (initial - 30, initial):
        with pytest.raises(HTTPException) as error:
            verify_at(timestamp)
        assert error.value.status_code == 401
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT last_counter FROM identity_mfa WHERE user_id=%s', (operator,)).fetchone()[0] == initial // 30
    verify_at(initial + 30)


def test_identity_context_cannot_create_claim_without_operator_mfa(lifecycle):
    clients, _, _ = lifecycle
    payload = {'tenant_id':str(AGENCY_B.tenant_id),'email':'claim@synthetic.invalid'}
    assert clients['owner-a'].post('/api/hm/platform/owner-claims', json=payload).status_code==403
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        with pytest.raises(HTTPException):
            identity.provision_owner_claim(c, AGENCY_A.owner_id, AGENCY_B.tenant_id, 'claim@synthetic.invalid')
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("INSERT INTO owner_claims(id,expected_verified_email,token_digest,expires_at,created_by_platform_user_id) "
                      "VALUES (%s,'forged@synthetic.invalid','forged-digest',now()+interval '1 hour',%s)", (uuid4(), AGENCY_A.owner_id))


def test_identity_owner_claim_is_bounded_and_recent_mfa_is_required(lifecycle):
    _, env, operator = lifecycle
    tenant_id = uuid4()
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,%s,'Synthetic claim','SANDBOX','PROVISIONING')",
                  (tenant_id, 'claim-' + tenant_id.hex))
        c.execute("INSERT INTO identity_seat_limits VALUES (%s,1,'OWNER_BOOTSTRAP')", (tenant_id,))
    with database.db(write=True) as c:
        user = identity.primary_identity(c, 'operator', PASSWORD)
        token = identity.new_session(c, user, mfa=True)
    with public_client() as client:
        client.cookies.set('hm_sale', token, domain='localhost.local', path='/api/hm')
        result = client.post('/api/hm/platform/owner-claims', json={'tenant_id':str(tenant_id),'email':'claim@synthetic.invalid'})
        assert result.status_code==202, result.text
        assert client.get('/api/hm/catalog/properties/' + AGENCY_A.property_id).status_code==400
        claim = fake_delivery(env, 'claim@synthetic.invalid', 'OWNER_CLAIM')
        with public_client() as recipient:
            accepted = recipient.post('/api/hm/auth/owner-claim/accept', json={'token':claim,'password':PASSWORD})
            assert accepted.status_code==200, accepted.text
            assert recipient.post('/api/hm/auth/owner-claim/accept', json={'token':claim,'password':PASSWORD}).status_code==400
            login = recipient.post('/api/hm/auth/login', json={'username':'claim@synthetic.invalid','password':PASSWORD})
            assert login.status_code==200 and login.json()['role']=='ADMIN', login.text
            assert recipient.get('/api/hm/auth/me').json()['membership_role']=='OWNER'
            assert recipient.get('/api/hm/staff/accounts').status_code==200
        with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
            owner = c.execute('SELECT m.role,u.verified_email FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.tenant_id=%s', (tenant_id,)).fetchone()
            assert owner=={'role':'OWNER','verified_email':'claim@synthetic.invalid'}
            c.execute("UPDATE auth_sessions SET mfa_verified_until=now()-interval '1 second' WHERE sale_id='operator'")
        assert client.post('/api/hm/platform/owner-claims', json={'tenant_id':str(tenant_id),'email':'other@synthetic.invalid'}).status_code==403
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute('SELECT created_by_platform_user_id FROM owner_claims WHERE tenant_id=%s', (tenant_id,)).fetchone()['created_by_platform_user_id']==operator


def test_identity_concurrent_owner_claims_without_global_writer_lock_have_one_winner(lifecycle):
    _, env, operator = lifecycle
    tenant_id = uuid4()
    tokens = [identity.new_token(), identity.new_token()]
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,%s,'Synthetic claim race','SANDBOX','PROVISIONING')",
                  (tenant_id, 'claim-race-' + tenant_id.hex))
        # Two seats deliberately allow both inserts: ownership must be the guard.
        c.execute("INSERT INTO identity_seat_limits VALUES (%s,2,'OWNER_BOOTSTRAP')", (tenant_id,))
        for index, token in enumerate(tokens):
            c.execute('INSERT INTO owner_claims(id,tenant_id,expected_verified_email,token_digest,expires_at,created_by_platform_user_id) '
                      "VALUES (%s,%s,%s,%s,now()+interval '1 hour',%s)",
                      (uuid4(), tenant_id, f'claim-race-{index}@synthetic.invalid', identity.digest(token), operator))
    ready = Barrier(2)

    def accept(token):
        try:
            # Ordinary transaction, intentionally without the HTTP writer lock.
            with database.db() as c:
                ready.wait(timeout=10)
                identity.accept_invitation(c, token, PASSWORD, owner=True)
            return 200
        except HTTPException as error:
            assert error.status_code == 409
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(accept, tokens)) == [200, 409]
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM memberships WHERE tenant_id=%s AND role='OWNER' AND state='ACTIVE'",
                         (tenant_id,)).fetchone()['n'] == 1
        assert c.execute('SELECT count(*) AS n FROM owner_claims WHERE tenant_id=%s AND claimed_at IS NOT NULL',
                         (tenant_id,)).fetchone()['n'] == 1
        assert c.execute("SELECT count(*) AS n FROM users WHERE verified_email LIKE 'claim-race-%%'").fetchone()['n'] == 1


def test_identity_reset_expiry_and_layered_account_limit(lifecycle):
    _, env, _ = lifecycle
    with public_client() as client:
        assert client.post('/api/hm/auth/recovery', json={'email':'sale-a@synthetic.invalid'}).status_code==202
        token = fake_delivery(env, 'sale-a@synthetic.invalid', 'RESET')
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE identity_tokens SET expires_at=now()-interval '1 second' WHERE token_digest=%s", (identity.digest(token),))
        assert client.post('/api/hm/auth/reset', json={'token':token,'password':'new-synthetic-password'}).status_code==400
        for index in range(10):
            response = client.post('/api/hm/auth/login', json={'username':'sale-a' if index%2 else ' SALE-A ', 'password':'incorrect'})
            assert response.status_code==401, response.text
        assert client.post('/api/hm/auth/login', json={'username':'sale-a','password':PASSWORD}).status_code==429
        # A separate account retains its allowance on the same IP.
        assert client.post('/api/hm/auth/login', json={'username':'owner-b','password':PASSWORD}).status_code==200


def test_identity_operator_cli_uses_password_and_enrolled_mfa(lifecycle, monkeypatch, capsys):
    from src import manage
    _, env, operator = lifecycle
    tenant_id, secret = uuid4(), pyotp.random_base32()
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,%s,'Synthetic CLI claim','SANDBOX','PROVISIONING')",
                  (tenant_id, 'cli-claim-' + tenant_id.hex))
        c.execute("INSERT INTO identity_seat_limits VALUES (%s,1,'OWNER_BOOTSTRAP')", (tenant_id,))
        c.execute('INSERT INTO identity_mfa(user_id,encrypted_secret,confirmed) VALUES (%s,%s,true)',
                  (operator, identity.cipher().encrypt(secret.encode()).decode()))
    answers = iter((PASSWORD, pyotp.TOTP(secret).now()))
    monkeypatch.setattr(manage.getpass, 'getpass', lambda prompt: next(answers))
    manage.issue_owner_claim('operator', str(tenant_id), 'cli-owner@synthetic.invalid')
    output = capsys.readouterr().out
    assert 'Owner claim queued:' in output and PASSWORD not in output and secret not in output
    assert fake_delivery(env, 'cli-owner@synthetic.invalid', 'OWNER_CLAIM') not in output
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM auth_sessions WHERE sale_id='operator'").fetchone()['n']==0
