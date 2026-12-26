"""Durable dispatch under separate non-owner roles and forced process death."""
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row
from sqlalchemy import create_engine, text

from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import job_service as jobs
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_api_credentials import credential_api  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def queue(credential_api, monkeypatch):  # noqa: F811
    _, env = credential_api
    database.run_migrations(tenant_upgrade=True, target_version=18)
    with psycopg.connect(env.admin_url) as c:
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='pilot_worker'").fetchone():
            c.execute('CREATE ROLE pilot_worker LOGIN NOSUPERUSER NOBYPASSRLS')
        c.execute('GRANT USAGE ON SCHEMA public TO pilot_worker')
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_worker')
        c.execute('GRANT SELECT,INSERT ON jobs,job_outbox TO pilot_runtime')
        c.execute('GRANT UPDATE(cancel_requested) ON jobs TO pilot_runtime')
        c.execute('GRANT UPDATE ON jobs TO pilot_worker')
        c.execute('GRANT UPDATE(state,available_at,lease_until,lease_digest,fence) ON job_dispatch_directory TO pilot_worker')
        c.execute('GRANT UPDATE(last_dispatch_at) ON job_tenant_slots TO pilot_worker')
        c.execute('GRANT UPDATE ON properties TO pilot_worker')
    selected = replace(database.settings, worker_database_url=env.runtime_url.replace('pilot_runtime@', 'pilot_worker@'))
    monkeypatch.setattr(jobs, 'settings', selected)
    return env


def enqueue(agency=AGENCY_A, kind='INDEX', key='synthetic-job', **kwargs):
    with tenant_scope(context(agency)), database.db(write=True) as c:
        return jobs.enqueue(c, kind, {'property_id': agency.property_id, 'version': 1}, key, **kwargs)


def expire(env, identifier):
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE job_dispatch_directory SET lease_until=now()-interval '1 second',available_at=now()-interval '1 second' WHERE job_id=%s", (identifier,))


def visible(identifier, agency=AGENCY_A):
    with tenant_scope(context(agency)), database.db() as c:
        return jobs.get(c, identifier)


def test_atomic_encryption_dedup_and_tenant_visibility(queue):
    result = enqueue()
    assert enqueue()['id'] == result['id']
    with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
        with pytest.raises(HTTPException) as error:
            jobs.enqueue(c, 'INDEX', {'different': True}, 'synthetic-job')
        assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        visible(result['id'], AGENCY_B)
    assert error.value.status_code == 404
    with psycopg.connect(queue.admin_url, row_factory=dict_row) as c:
        row = c.execute('SELECT * FROM jobs').fetchone()
        assert AGENCY_A.property_id not in row['encrypted_payload']
        assert jobs.decrypt(row['encrypted_payload'])['property_id'] == AGENCY_A.property_id
        assert c.execute('SELECT count(*) AS n FROM job_outbox').fetchone()['n'] == 1
        assert c.execute('SELECT count(*) AS n FROM job_dispatch_directory').fetchone()['n'] == 1
    with pytest.raises(RuntimeError), tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
        jobs.enqueue(c, 'INDEX', {}, 'rolled-back')
        raise RuntimeError('synthetic rollback')
    with psycopg.connect(queue.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 1
        assert c.execute('SELECT count(*) FROM job_outbox').fetchone()[0] == 1
        assert c.execute('SELECT count(*) FROM job_dispatch_directory').fetchone()[0] == 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege), database.db() as c:
        c.execute('SELECT * FROM job_dispatch_directory')


def test_expired_fence_replay_and_before_after_commit(queue):
    result = enqueue()
    first = jobs.claim()
    assert jobs.ready(first)
    expire(queue, first.job_id)
    second = jobs.claim()
    assert second.recovered and second.fence == first.fence + 1
    with pytest.raises(HTTPException):
        jobs.finish(first, result={'late': True})
    with tenant_scope(jobs.actor_context(first)), jobs.worker_db() as c:
        assert c.execute('UPDATE properties SET title=\'late\' WHERE id=%s', (AGENCY_A.property_id,)).rowcount == 0
    assert jobs.ready(second)
    assert jobs.finish(second, result={'saved': True})['state'] == 'SUCCEEDED'
    assert visible(result['id'])['result'] == {'saved': True}
    with pytest.raises(HTTPException):
        jobs.finish(second, result={'double': True})
    assert jobs.claim() is None


def test_lease_expiry_inside_existing_transaction_and_sqlalchemy_pool(queue):
    from src.core.tenant_context import install_sqlalchemy_context
    enqueue()
    lease=jobs.claim()
    ctx=jobs.actor_context(lease)
    engine=create_engine(jobs.settings.worker_database_url.replace('postgresql://','postgresql+psycopg://'),pool_size=1,max_overflow=0)
    install_sqlalchemy_context(engine)
    try:
        with tenant_scope(ctx),engine.begin() as c:
            assert c.execute(text('SELECT tenant_job_lease_valid(true)')).scalar()
            expire(queue,lease.job_id)
            assert not c.execute(text('SELECT tenant_job_lease_valid(true)')).scalar()
            assert c.execute(text("UPDATE properties SET title='expired' WHERE id=:id"),{'id':AGENCY_A.property_id}).rowcount==0
        with engine.begin() as c:
            assert c.execute(text("SELECT current_setting('app.job_id',true)")).scalar()==''
            assert c.execute(text('SELECT count(*) FROM properties')).scalar()==0
    finally:
        engine.dispose()


def test_real_202_assignment_recheck_and_transactional_index(queue, monkeypatch):
    # Reuse verified browser clients already established by the fixture.
    from fastapi.testclient import TestClient

    from src.api.main import app
    from src.api.routes import sale_ai
    from src.services.inventory_service import invalidate_inventory
    monkeypatch.setattr(sale_ai,'settings',database.settings)
    client=TestClient(app,base_url='http://localhost:3000')
    client.headers.update({'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    login=client.post('/api/hm/auth/login',json={'username':'sale-a','password':'synthetic-password-only'})
    assert login.status_code==200,login.text
    response=client.post('/api/hm/sale-ai/jobs',json={'conversation_id':'conversation-a'},headers={'Idempotency-Key':'route-job'})
    assert response.status_code==202,response.text
    identifier=response.json()['id']
    assert client.get('/api/hm/sale-ai/jobs/'+identifier).status_code==200
    with psycopg.connect(queue.admin_url) as c:
        assert c.execute('SELECT count(*) FROM job_dispatch_directory WHERE job_id=%s',(identifier,)).fetchone()[0]==1
        c.execute("UPDATE tickets SET assigned_sale=NULL WHERE id=(SELECT ticket_id FROM conversations WHERE id='conversation-a')")
    assert client.get('/api/hm/sale-ai/jobs/'+identifier).status_code==403
    assert not jobs.ready(jobs.claim())
    with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
        invalidate_inventory(c,str(AGENCY_A.owner_id),'properties',AGENCY_A.property_id)
    with psycopg.connect(queue.admin_url) as c:
        assert c.execute("SELECT count(*) FROM jobs WHERE kind='INDEX'").fetchone()[0]==1
        assert c.execute('SELECT count(*) FROM job_outbox').fetchone()[0]==2


def test_fairness_and_concurrent_claims(queue):
    enqueue(key='a1')
    enqueue(key='a2')
    enqueue(AGENCY_B, key='b1')
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = list(pool.map(lambda _: jobs.claim(), range(3)))
    active = [lease for lease in claims if lease]
    assert len(active) == 2
    assert {lease.tenant_id for lease in active} == {AGENCY_A.tenant_id, AGENCY_B.tenant_id}
    for lease in active:
        jobs.finish(lease, result={'ok': True})
    assert jobs.claim().tenant_id == AGENCY_A.tenant_id


def test_business_write_serializes_with_replacement_claim(queue):
    enqueue()
    lease=jobs.claim()
    with tenant_scope(jobs.actor_context(lease)),jobs.worker_db() as c:
        assert c.execute("UPDATE properties SET title='fenced commit' WHERE id=%s",(AGENCY_A.property_id,)).rowcount==1
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(jobs.claim).result(timeout=5) is None
    assert jobs.finish(lease,result={'written':True})['state']=='SUCCEEDED'


def test_worker_cycle_renews_lease_and_commits_durable_result(queue):
    from src.worker import run_once
    result=enqueue()
    def handler(lease):
        threading.Event().wait(1.3)
        return {'synthetic_handler':True}
    assert run_once(handler,lease_seconds=1)==result['id']
    assert visible(result['id'])['state']=='SUCCEEDED'
    assert visible(result['id'])['result']=={'synthetic_handler':True}


def test_write_scoped_api_can_enqueue_index_and_revocation_blocks_completion(queue, credential_api):  # noqa: F811
    from src.services import api_credential_service as keys
    from tests.integration.test_api_credentials import issue, machine
    clients,_=credential_api
    issued=issue(clients['owner-a'],['properties:write']).json()
    with machine(issued['key']) as client,database.db() as c:
        ctx=keys.authenticate(c,client,'properties:write')
    with tenant_scope(ctx),database.db(write=True) as c:
        result=jobs.enqueue(c,'INDEX',{'property_id':AGENCY_A.property_id},'api-index')
    lease=jobs.claim()
    assert jobs.ready(lease)
    assert clients['owner-a'].delete('/api/hm/workspace/api-keys/'+issued['credential']['id']).status_code==200
    assert jobs.finish(lease,result={'must_not_save':True})['state']=='CANCELLED'
    with psycopg.connect(queue.admin_url) as c:
        assert c.execute('SELECT encrypted_result FROM jobs WHERE id=%s',(result['id'],)).fetchone()[0] is None


@pytest.mark.parametrize('change', ['inventory', 'authority', 'cancel', 'deadline'])
def test_current_policy_blocks_late_completion(queue, change):
    result = enqueue(kind='ANALYSIS', deadline_seconds=1 if change == 'deadline' else 300)
    lease = jobs.claim()
    if change == 'cancel':
        with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
            jobs.cancel(c, result['id'])
    else:
        with psycopg.connect(queue.admin_url) as c:
            if change == 'inventory':
                c.execute('UPDATE tenants SET inventory_version=inventory_version+1 WHERE id=%s', (AGENCY_A.tenant_id,))
            elif change == 'authority':
                c.execute('UPDATE memberships SET version=version+1 WHERE id=%s', (AGENCY_A.owner_id,))
            else:
                c.execute("UPDATE job_dispatch_directory SET deadline=now()-interval '1 second' WHERE job_id=%s", (lease.job_id,))
    assert jobs.finish(lease, result={'must_not_commit': True})['state'] == 'CANCELLED'
    with psycopg.connect(queue.admin_url) as c:
        assert c.execute('SELECT encrypted_result FROM jobs WHERE id=%s', (result['id'],)).fetchone()[0] is None


def test_retry_exhaustion_cancel_and_ambiguous_analysis(queue):
    result = enqueue(max_attempts=2)
    first = jobs.claim()
    assert jobs.finish(first, state='FAILED', error_code='SYNTHETIC', retry=True)['state'] == 'QUEUED'
    expire(queue, first.job_id)
    second = jobs.claim()
    assert jobs.finish(second, state='FAILED', retry=True)['state'] == 'FAILED'
    assert visible(result['id'])['attempt'] == 2
    analysis = enqueue(kind='ANALYSIS', key='analysis')
    lease = jobs.claim()
    jobs.mark_external_dispatch(lease)
    expire(queue, lease.job_id)
    replacement = jobs.claim()
    assert not jobs.ready(replacement)
    assert visible(analysis['id'])['state'] == 'UNKNOWN'
    cancelled = enqueue(key='cancelled')
    with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
        jobs.cancel(c, cancelled['id'])
    assert not jobs.ready(jobs.claim())
    assert visible(cancelled['id'])['state'] == 'CANCELLED'


@pytest.mark.parametrize('phase', ['claimed', 'dispatch', 'before_commit', 'committed'])
def test_forced_process_restart(queue, phase):
    result = enqueue(kind='ANALYSIS' if phase == 'dispatch' else 'INDEX')
    script = """
import json,sys
from contextlib import contextmanager
from src.services import job_service as j
lease=j.claim()
if sys.argv[1]=='dispatch': j.mark_external_dispatch(lease)
if sys.argv[1]=='before_commit':
    original=j.worker_db
    @contextmanager
    def blocked_commit():
        with original() as c:
            yield c
            print(json.dumps({'id':str(lease.job_id),'fence':lease.fence}),flush=True)
            sys.stdin.read()
    j.worker_db=blocked_commit
    j.finish(lease,result={'uncommitted':True})
if sys.argv[1]=='committed': j.finish(lease,result={'durable':True})
print(json.dumps({'id':str(lease.job_id),'fence':lease.fence}),flush=True)
sys.stdin.read()
"""
    process_env = {**os.environ, 'HM_WORKER_DATABASE_URL': jobs.settings.worker_database_url,
                   'HM_IDENTITY_SECRET': jobs.settings.identity_secret}
    process = subprocess.Popen([sys.executable, '-c', script, phase], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=process_env)
    try:
        message = process.stdout.readline()
        assert message, process.stderr.read() if process.poll() is not None else 'Worker did not claim'
        assert json.loads(message)['id'] == str(result['id'])
    finally:
        process.terminate()
        # Confirm termination before communicate closes stdin: closing that pipe
        # would otherwise release the synthetic pre-commit barrier.
        process.wait(timeout=10)
        process.communicate(timeout=10)
    if phase == 'before_commit':
        with psycopg.connect(queue.admin_url, row_factory=dict_row) as c:
            saved=c.execute('SELECT state,encrypted_result FROM jobs WHERE id=%s',(result['id'],)).fetchone()
            assert saved['state']=='RUNNING' and saved['encrypted_result'] is None
    if phase == 'committed':
        assert jobs.claim() is None
        assert visible(result['id'])['result'] == {'durable': True}
    else:
        expire(queue, result['id'])
        replacement = jobs.claim()
        assert replacement.recovered
        if phase == 'dispatch':
            assert not jobs.ready(replacement)
            assert visible(result['id'])['state'] == 'UNKNOWN'
        else:
            assert jobs.ready(replacement)
            jobs.finish(replacement, result={'recovered': True})
            assert visible(result['id'])['result'] == {'recovered': True}
