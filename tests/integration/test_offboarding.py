"""Absolute paid-end windows and private export authority on synthetic data."""

from datetime import timedelta

import psycopg
import pytest

from src.core import database
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_billing_lifecycle import active, clock
from tests.integration.test_identity_lifecycle import PASSWORD
from tests.integration.test_usage_ledger import submit
from tests.integration.test_workspace import (  # noqa: F401
    billing_env,
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
    workspace_env,
)


@pytest.fixture
def offboarding_env(workspace_env, billing_env):  # noqa: F811
    clients, db_env = workspace_env
    # The old entitlement fixture adds a false-only serializer shim before
    # migration 37. Remove that shim so the real chatbot schema can be applied.
    with psycopg.connect(db_env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM tenant_ai_policy_versions WHERE chatbot_enabled').fetchone()[0] == 0
        c.execute('ALTER TABLE tenant_ai_policy_versions DROP COLUMN chatbot_enabled')
    database.run_migrations(tenant_upgrade=True, target_version=59)
    # Preserve existing immutable synthetic snapshots; real first-term evidence
    # is an additional, independently settled finance domain.
    with psycopg.connect(db_env.admin_url) as c:
        c.execute("UPDATE tenants SET state='PROVISIONING' WHERE id=%s", (AGENCY_A.tenant_id,))
    active(billing_env)
    return clients, billing_env


def test_private_export_is_owner_bound_and_contains_no_credentials(offboarding_env):
    clients, env = offboarding_env
    owner = clients['owner-a']
    denied = clients['sale-a'].post('/api/hm/workspace/exports', json={'password': PASSWORD})
    assert denied.status_code == 403
    assert owner.post('/api/hm/workspace/exports', json={'password': 'wrong'}).status_code == 403
    response = owner.post('/api/hm/workspace/exports', json={'password': PASSWORD})
    assert response.status_code == 202, response.text
    path = '/api/hm/workspace/exports/' + response.json()['export_id']
    download = owner.get(path)
    assert download.status_code == 200, download.text
    assert 'conversation-b' not in download.text
    assert 'token_hash' not in download.text and 'password' not in download.text
    assert clients['owner-b'].get(path).status_code == 403
    assert download.headers['cache-control'] == 'no-store'


def test_absolute_day_seven_thirty_sixty_and_finance_separation(offboarding_env):
    clients, env = offboarding_env
    owner = clients['owner-a']
    end = env.instant + timedelta(days=30)
    for days, expected in ((0,'MANUAL'), (7,'READ'), (30,'SUPPORT'), (60,'DELETE_ELIGIBLE')):
        clock(env, end + timedelta(days=days))
        from src.core.tenant_context import tenant_scope
        from src.services import offboarding_service
        from tests.integration.test_tenant_isolation import context
        with tenant_scope(context(AGENCY_A)), database.db() as c:
            assert offboarding_service.window(c)['phase'] == expected
        assert owner.get('/api/hm/workspace/billing').status_code == 200
        assert owner.get('/api/hm/workspace').status_code == (200 if days<30 else 403)
        assert owner.post('/api/hm/workspace/exports', json={'password': PASSWORD}).status_code == (202 if days<30 else 403)


def retention(env, command, **data):
    from src.services.offboarding_service import retention as execute
    with database.db(write=True) as c:
        return execute(c, env.request, command, {
            'tenant_id': str(AGENCY_A.tenant_id), 'reason': 'Synthetic retention rehearsal', **data
        })


def prepare(env):
    retention(env, 'policy', version='synthetic-v1', approval_reference='SYNTHETIC-NOT-LIVE-LEGAL-APPROVAL')
    return retention(env, 'prepare', policy_version='synthetic-v1')


def test_support_export_requires_named_owner_consent_and_live_mfa(offboarding_env):
    clients, env = offboarding_env
    clock(env, env.instant + timedelta(days=60))  # E+30
    response = clients['owner-a'].post('/api/hm/workspace/billing/support/approve', json={
        'operator_id': str(env.operator), 'password': PASSWORD, 'scope': 'SUPPORT_EXPORT',
        'minutes': 1, 'reason': 'Synthetic requested recovery export'
    })
    assert response.status_code == 201, response.text
    from src.services import offboarding_service
    with database.db(write=True) as c:
        result = offboarding_service.support_export(c, env.request, response.json()['id'])
    with database.db() as c:
        payload = offboarding_service.support_download(c, env.request, response.json()['id'], result['export_id'])
        assert b'conversation-a' in payload and b'conversation-b' not in payload
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE platform_support_grants SET revoked_at=clock_timestamp()")
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        with database.db() as c:
            offboarding_service.support_download(c, env.request, response.json()['id'], result['export_id'])


def test_closed_retention_archive_and_replay_preserve_other_agency(offboarding_env):
    clients, env = offboarding_env
    database.run_migrations(tenant_upgrade=True, target_version=63)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("INSERT INTO website_visits(tenant_id,visit_digest) VALUES(%s,%s),(%s,%s)",
                  (AGENCY_A.tenant_id, 'a' * 64, AGENCY_B.tenant_id, 'b' * 64))
    # Ordinary runtime cannot read/delete visits or forge the retention marker.
    with psycopg.connect(env.db.runtime_url) as c:
        c.execute("SELECT set_config('app.retention_internal','verified',true)")
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(AGENCY_A.tenant_id),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM website_visits WHERE tenant_id=%s", (AGENCY_A.tenant_id,))
        c.rollback()
    submit(env.db, text='PRIVATE-SYNTHETIC-BUYER-CONTENT')
    from src.services import job_service as jobs
    lease = jobs.claim()
    assert jobs.finish(lease, state='FAILED', error_code='SYNTHETIC_FAILURE')['state'] == 'FAILED'
    clock(env, env.instant + timedelta(days=90))  # E+60
    tomb = prepare(env)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as missing_registry:
        retention(env, 'purge')
    assert missing_registry.value.status_code == 409
    retention(env, 'registry', evidence_reference='synthetic-separate-registry/' + tomb['decision_id'])
    result = retention(env, 'purge', runtime_drain_reference='synthetic-isolated-workers-drained')
    assert result['deleted'] and result['finance_retained']
    assert retention(env, 'purge')['replay']
    with psycopg.connect(env.db.admin_url) as c:
        assert c.execute("SELECT count(*) FROM website_visits WHERE tenant_id=%s", (AGENCY_A.tenant_id,)).fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM website_visits WHERE tenant_id=%s", (AGENCY_B.tenant_id,)).fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM website_visit_tracking").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM conversations WHERE tenant_id=%s", (AGENCY_A.tenant_id,)).fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM conversations WHERE id='conversation-b'").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM jobs WHERE tenant_id=%s", (AGENCY_A.tenant_id,)).fetchone()[0] == 0
        evidence = str(c.execute("SELECT evidence FROM retained_usage_finance").fetchone()[0])
        assert 'PRIVATE-SYNTHETIC-BUYER-CONTENT' not in evidence and 'conversation-a' not in evidence
        assert 'resource_key' not in evidence and 'input_digest' not in evidence
        assert c.execute("SELECT count(*) FROM billing_terms WHERE tenant_id=%s", (AGENCY_A.tenant_id,)).fetchone()[0] == 1
    assert clients['owner-a'].get('/api/hm/workspace/billing').status_code in (401,404)


def test_hold_and_unapproved_policy_block_deletion(offboarding_env):
    _, env = offboarding_env
    from datetime import UTC, datetime

    from fastapi import HTTPException
    clock(env, env.instant + timedelta(days=90))
    with pytest.raises(HTTPException):
        retention(env, 'prepare', policy_version='not-approved')
    prepare(env)
    hold = retention(env, 'hold', evidence_reference='synthetic-dispute', expires_at=(datetime.now(UTC)+timedelta(hours=1)).isoformat())
    with pytest.raises(HTTPException):
        retention(env, 'purge')
    assert retention(env, 'release_hold', id=hold['id'])['released']


def test_sql_cutoff_cannot_be_bypassed_by_forged_marker(offboarding_env):
    _, env = offboarding_env
    from src.core.tenant_context import tenant_scope
    from tests.integration.test_tenant_isolation import context
    clock(env, env.instant + timedelta(days=60))
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("SELECT set_config('app.offboarding_internal','verified',true),set_config('app.retention_internal','verified',true)")
        assert not c.execute('SELECT offboarding_internal() AS valid').fetchone()['valid']
        assert not c.execute('SELECT retention_internal() AS valid').fetchone()['valid']
        assert c.execute('SELECT count(*) AS n FROM conversations').fetchone()['n'] == 0


def test_closure_preserves_term_and_rejects_stale_version(offboarding_env):
    clients, env = offboarding_env
    owner = clients['owner-a']
    before = owner.get('/api/hm/workspace/billing').json()
    body = {'password':PASSWORD,'reason':'Synthetic close request','version':before['subscription']['version']}
    result = owner.post('/api/hm/workspace/closure',json=body)
    assert result.status_code == 200, result.text
    assert result.json()['current_paid_term_preserved']
    assert owner.get('/api/hm/workspace/billing').json()['terms'] == before['terms']
    assert owner.post('/api/hm/workspace/closure',json=body).status_code == 409


def test_buyer_link_and_private_download_are_clamped_and_expire(offboarding_env):
    clients, env = offboarding_env
    from src.core.tenant_context import tenant_scope
    from tests.integration.test_tenant_isolation import context
    with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
        row = c.execute("UPDATE customer_sessions SET public_hash='synthetic-result-digest',public_expires=%s RETURNING public_expires",(env.instant+timedelta(days=100),)).fetchone()
        assert row['public_expires'] == env.instant+timedelta(days=60)
    result = clients['owner-a'].post('/api/hm/workspace/exports',json={'password':PASSWORD}).json()
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE tenant_exports SET created_at=clock_timestamp()-interval '2 minutes',expires_at=clock_timestamp()-interval '1 second'")
    assert clients['owner-a'].get('/api/hm/workspace/exports/'+result['export_id']).status_code == 403


def test_late_renewal_invalidates_a_prepared_deletion(offboarding_env):
    _, env = offboarding_env
    from fastapi import HTTPException

    from tests.integration.test_billing_lifecycle import order, settlement
    clock(env, env.instant+timedelta(days=90))
    prepare(env)
    # Simulate a decision prepared against an old snapshot, followed by receipt
    # evidence whose actual transfer time was before the deletion cutoff.
    clock(env, env.instant+timedelta(days=89))
    invoice = order(env)
    assert settlement(env,invoice)['fulfillment'] == 'FULFILLED'
    clock(env, env.instant+timedelta(days=90))
    with pytest.raises(HTTPException):
        retention(env,'purge',runtime_drain_reference='synthetic-drain')


def test_deletion_replays_after_real_database_restore(offboarding_env, tmp_path):
    _, env = offboarding_env
    import os
    import subprocess
    from dataclasses import replace
    from uuid import uuid4

    from psycopg import sql

    from scripts.postgres_binaries import resolve_postgres_bin
    binary = resolve_postgres_bin()
    clock(env, env.instant+timedelta(days=90))
    tomb = prepare(env)
    backup = tmp_path/'synthetic-retention.dump'
    flags = {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
    subprocess.run([str(binary/('pg_dump.exe' if os.name=='nt' else 'pg_dump')),env.db.admin_url,'-Fc','-f',str(backup)],check=True,capture_output=True,**flags)
    retention(env,'registry',evidence_reference='synthetic-independent-registry/'+tomb['decision_id'])
    retention(env,'purge',runtime_drain_reference='synthetic-drained-original')
    restored_name = 'hm_pilot_'+uuid4().hex+'_test'
    admin_base = env.db.admin_url.rsplit('/',1)[0]
    with psycopg.connect(admin_base+'/postgres',autocommit=True) as c:
        c.execute(sql.SQL('CREATE DATABASE {} OWNER pilot_migration').format(sql.Identifier(restored_name)))
    try:
        restored_admin=admin_base+'/'+restored_name
        subprocess.run([str(binary/('pg_restore.exe' if os.name=='nt' else 'pg_restore')),'-d',restored_admin,str(backup)],check=True,capture_output=True,**flags)
        with psycopg.connect(restored_admin) as c:
            assert c.execute("SELECT count(*) FROM conversations WHERE id='conversation-a'").fetchone()[0] == 1
        previous = database.settings
        database.settings = replace(previous,database_url=env.db.runtime_url.rsplit('/',1)[0]+'/'+restored_name)
        try:
            retention(env,'registry',evidence_reference='synthetic-independent-registry/'+tomb['decision_id'])
            result=retention(env,'purge',runtime_drain_reference='synthetic-drained-restored')
            assert result['decision_id']==tomb['decision_id']
        finally:
            database.settings=previous
        with psycopg.connect(restored_admin) as c:
            assert c.execute("SELECT count(*) FROM conversations WHERE id='conversation-a'").fetchone()[0] == 0
            assert c.execute("SELECT count(*) FROM conversations WHERE id='conversation-b'").fetchone()[0] == 1
    finally:
        with psycopg.connect(admin_base+'/postgres',autocommit=True) as c:
            c.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(restored_name)))
