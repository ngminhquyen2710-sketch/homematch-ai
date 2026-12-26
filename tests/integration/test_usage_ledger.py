"""Synthetic customer allocation, fenced settlement and ambiguous recovery."""
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import tenant_scope
from src.models.public_api import AnalysisRequest
from src.services import api_credential_service as keys
from src.services import entitlement_service as entitlements
from src.services import job_service as jobs
from src.services import usage_service as usage
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_job_recovery import expire
from tests.integration.test_provider_cost_evidence import (  # noqa: F401
    business_api,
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
)
from tests.integration.test_tenant_ai import sale_context
from tests.integration.test_tenant_isolation import context


@pytest.fixture
def usage_env(cost_env,request):  # noqa: F811
    database.run_migrations(tenant_upgrade=True,target_version=21)
    production(cost_env,end_minutes=getattr(request,'param',{}).get('end_minutes',1440))
    now=datetime.now(UTC)
    with psycopg.connect(cost_env.admin_url) as c:
        c.execute('GRANT SELECT ON usage_grants,usage_input_revisions,usage_operations,usage_request_keys,usage_credit_entries,usage_outputs TO pilot_runtime,pilot_worker')
        c.execute('GRANT INSERT ON usage_input_revisions,usage_operations,usage_request_keys TO pilot_runtime')
        c.execute('GRANT UPDATE(id) ON usage_grants TO pilot_runtime')
        c.execute('GRANT UPDATE ON usage_input_revisions TO pilot_runtime,pilot_worker')
        c.execute('GRANT UPDATE(state,finished_at) ON usage_operations TO pilot_worker')
        c.execute('GRANT INSERT ON usage_outputs TO pilot_worker')
        c.execute('GRANT UPDATE(id) ON conversations TO pilot_worker')
        c.execute('GRANT SELECT ON ai_runtime_settings,ai_usage TO pilot_worker')
        c.execute('GRANT INSERT,UPDATE ON ai_quota_attempts TO pilot_worker')
        c.execute('INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,'
            'output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) '
            "VALUES (%s,'fake','synthetic-model','USD',%s,%s,1000000,2000000,500000,'APPROVED','isolated-fixture-approved-state')",
            (uuid4(),now-timedelta(seconds=1),now+timedelta(days=1)))
        term=c.execute("SELECT id,starts_at,ends_at FROM tenant_entitlement_snapshots WHERE tenant_id=%s AND kind='TERM'",(AGENCY_A.tenant_id,)).fetchone()
        c.execute("INSERT INTO usage_grants(id,tenant_id,kind,entitlement_id,source_reference,actions,starts_at,expires_at) VALUES (%s,%s,'TERM',%s,'fixture-term',%s,%s,%s)",
            (uuid4(),AGENCY_A.tenant_id,term[0],getattr(request,'param',{}).get('credits',3),term[1],term[2]))
    return cost_env


def submit(env, *, key='request-a', revision=1, text='Synthetic requirements', inventory=1, policy=1, consent=None, external=None, ctx=None):
    request=AnalysisRequest(inquiry_external_id='INQUIRY-001',input_revision=revision,text=text,inventory_version=inventory,
        policy_version=policy,rerun_consent=consent,external_actor_reference=external)
    ctx=ctx or sale_context(env,AGENCY_A)
    with tenant_scope(ctx),database.db() as c:
        return usage.analyze(c,request,key,model_version='synthetic-model',conversation_id='conversation-a' if ctx.kind=='MEMBER' else None)


def totals(env):
    with tenant_scope(sale_context(env,AGENCY_A)),database.db() as c:
        return usage.summary(c)


def output(revision=1, inventory=1):
    return {'mode':'AI','human_review_required':True,'input_revision':revision,'draft':'Synthetic human-reviewed draft',
        'search':{'inventory_version':inventory,'criteria':{'hard':[]},'no_match':True,'candidates':[]}}


def provide(lease):
    with tenant_scope(jobs.actor_context(lease)):
        runtime.provider_call(lambda:SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}),provider='fake',model='synthetic-model')


def test_success_output_and_credit_commit_once_and_replay(usage_env):
    op=submit(usage_env)
    assert totals(usage_env)=={'granted':3,'used':0,'reserved':1,'available':2}
    lease=jobs.claim()
    assert jobs.ready(lease)
    provide(lease)
    assert jobs.finish(lease,result=output())['state']=='SUCCEEDED'
    assert totals(usage_env)=={'granted':3,'used':1,'reserved':0,'available':2}
    replay=submit(usage_env,key='fresh-key',external='attribution-only')
    assert replay['id']==op['id'] and replay['result']==output()
    with pytest.raises(HTTPException):
        jobs.finish(lease,result=output())
    assert totals(usage_env)['used']==1
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute('SELECT type FROM usage_credit_entries ORDER BY created_at').fetchall()==[('RESERVE',),('COMMIT',)]


def test_idempotency_conflict_and_fingerprint_alias(usage_env):
    first=submit(usage_env)
    assert submit(usage_env,key='new-request')['id']==first['id']
    assert submit(usage_env,key='new-revision-same-text',revision=2)['id']==first['id']
    with pytest.raises(HTTPException) as exc:
        submit(usage_env,text='different',revision=2)
    assert exc.value.detail=='IDEMPOTENCY_CONFLICT'
    assert totals(usage_env)['reserved']==1


@pytest.mark.parametrize('usage_env',[{'credits':1}],indirect=True)
def test_last_credit_concurrency(usage_env):
    barrier=threading.Barrier(2)
    def reserve(n):
        barrier.wait()
        try:
            return submit(usage_env,key='race-'+str(n),revision=n,text='Synthetic revision '+str(n))
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as executor:
        results=list(executor.map(reserve,[1,2]))
    assert sum(isinstance(result,dict) for result in results)==1
    assert totals(usage_env)=={'granted':1,'used':0,'reserved':1,'available':0}


def test_reservation_and_outbox_rollback_together(usage_env):
    with pytest.raises(RuntimeError),tenant_scope(sale_context(usage_env,AGENCY_A)),database.db() as c:
        request=AnalysisRequest(inquiry_external_id='INQUIRY-001',input_revision=1,text='synthetic',inventory_version=1,policy_version=1)
        usage.analyze(c,request,'rolled-back',model_version='synthetic-model',conversation_id='conversation-a')
        raise RuntimeError('synthetic disconnect before commit')
    with psycopg.connect(usage_env.admin_url) as c:
        for table in ('usage_operations','usage_credit_entries','jobs','job_outbox','job_dispatch_directory'):
            assert c.execute('SELECT count(*) FROM '+table).fetchone()[0]==0


@pytest.mark.parametrize('result',[{'mode':'MANUAL'}, {'mode':'rule'}, {'mode':'AI','human_review_required':True}, None])
def test_manual_invalid_or_missing_output_releases_credit(usage_env,result):
    submit(usage_env)
    lease=jobs.claim()
    jobs.finish(lease,result=result)
    assert totals(usage_env)=={'granted':3,'used':0,'reserved':0,'available':3}


def test_hidden_rerun_denied_and_exact_versions_confirmed(usage_env):
    submit(usage_env)
    jobs.finish(jobs.claim(),result={'mode':'MANUAL'})
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute('UPDATE tenants SET inventory_version=2 WHERE id=%s',(AGENCY_A.tenant_id,))
    for consent in (None,{'inventory_version':1,'policy_version':1,'action_cost':1,'confirmed':True}):
        with pytest.raises(HTTPException) as exc:
            submit(usage_env,key='rerun-denied',inventory=2,consent=consent)
        assert exc.value.detail=='VERSION_BOUND_RERUN_CONSENT_REQUIRED'
    rerun=submit(usage_env,key='confirmed',inventory=2,consent={'inventory_version':2,'policy_version':1,'action_cost':1,'confirmed':True})
    assert rerun['actions']==1 and totals(usage_env)['reserved']==1


def test_new_revision_or_actor_revocation_discards_and_releases(usage_env):
    submit(usage_env)
    lease=jobs.claim()
    provide(lease)
    submit(usage_env,key='changed-requirements',revision=2,text='Synthetic changed criteria')
    assert jobs.finish(lease,result=output())['state']=='CANCELLED'
    assert totals(usage_env)['reserved']==1 and totals(usage_env)['used']==0
    second=jobs.claim()
    ctx=sale_context(usage_env,AGENCY_A)
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s",(ctx.membership_id,))
    assert jobs.finish(second,result=output(revision=2))['state']=='CANCELLED'
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='RELEASE'").fetchone()[0]==2
        assert c.execute('SELECT count(*) FROM usage_outputs').fetchone()[0]==0


def test_unknown_holds_then_releases_without_duplicate_dispatch(usage_env,monkeypatch):
    submit(usage_env)
    lease=jobs.claim()
    jobs.mark_external_dispatch(lease)
    jobs.finish(lease,state='UNKNOWN',error_code='SYNTHETIC_TIMEOUT')
    assert totals(usage_env)['reserved']==1
    assert jobs.claim() is None
    with psycopg.connect(usage_env.admin_url) as c:
        recovery_at=c.execute('SELECT recovery_deadline FROM usage_operations').fetchone()[0]
        # Only fixture dispatch scheduling is advanced. Financial deadlines and
        # immutable-ledger triggers remain intact throughout the clock test.
        c.execute('UPDATE job_dispatch_directory SET available_at=now()')
    class RecoveryClock:
        @staticmethod
        def now(*args):
            return recovery_at+timedelta(seconds=1)
    monkeypatch.setattr(jobs,'datetime',RecoveryClock)
    recovery=jobs.claim()
    assert not jobs.ready(recovery)
    assert totals(usage_env)['reserved']==0 and totals(usage_env)['used']==0
    assert jobs.claim() is None


def test_financial_history_immutable_and_other_tenant_hidden(usage_env):
    op=submit(usage_env)
    with tenant_scope(sale_context(usage_env,AGENCY_B)),database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM usage_operations').fetchone()['n']==0
        with pytest.raises(HTTPException):
            usage.get(c,op['id'])
    with psycopg.connect(usage_env.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE usage_credit_entries SET actions=2')
    with psycopg.connect(usage_env.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('DELETE FROM usage_operations')


def test_expiry_order_uses_base_then_90_day_topup(usage_env):
    now=datetime.now(UTC)
    with psycopg.connect(usage_env.admin_url) as c:
        term=c.execute("SELECT id FROM tenant_entitlement_snapshots WHERE tenant_id=%s AND kind='TERM'",(AGENCY_A.tenant_id,)).fetchone()[0]
        c.execute("INSERT INTO usage_grants VALUES (%s,%s,'TOP_UP',%s,'fixture-topup',2,%s,%s,now())",
            (uuid4(),AGENCY_A.tenant_id,term,now,now+timedelta(days=90)))
    for n in range(1,5):
        submit(usage_env,key='req-'+str(n),revision=n,text='synthetic revision '+str(n))
        lease=jobs.claim()
        provide(lease)
        jobs.finish(lease,result=output(revision=n))
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute("SELECT g.kind,count(*) FROM usage_credit_entries e JOIN usage_grants g ON g.id=e.grant_id WHERE e.type='COMMIT' GROUP BY g.kind ORDER BY g.kind").fetchall()==[('TERM',3),('TOP_UP',1)]


@pytest.mark.parametrize('usage_env',[{'end_minutes':0.1}],indirect=True)
def test_expired_term_blocks_new_but_captured_job_can_finish_grace(usage_env):
    submit(usage_env)
    lease=jobs.claim()
    time.sleep(6.1)
    with pytest.raises(HTTPException):
        submit(usage_env,key='after-term',revision=2,text='new criteria after term')
    assert jobs.ready(lease)
    provide(lease)
    assert jobs.finish(lease,result=output())['state']=='SUCCEEDED'
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='COMMIT'").fetchone()[0]==1


def test_rotated_key_keeps_family_cap_and_external_reference_is_not_cap_identity(usage_env):
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        value=keys.issue(c,'synthetic',['analysis:write','jobs:read','usage:read'],datetime.now(UTC)+timedelta(days=1),action_cap=1)
    request=SimpleNamespace(headers={'authorization':'Bearer '+value['key']})
    with database.db() as c:
        ctx=keys.authenticate(c,request,'analysis:write')
    op=submit(usage_env,ctx=ctx,external='customer-user-1')
    lease=jobs.claim()
    provide(lease)
    jobs.finish(lease,result=output())
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        rotated=keys.rotate(c,ctx.api_credential_id,0)
    with database.db() as c:
        new_ctx=keys.authenticate(c,SimpleNamespace(headers={'authorization':'Bearer '+rotated['key']}),'analysis:write')
    assert submit(usage_env,key='replay-rotated',ctx=new_ctx,external='customer-user-2')['id']==op['id']
    with pytest.raises(HTTPException) as exc:
        submit(usage_env,key='new-actor-ref',ctx=new_ctx,external='customer-user-2',revision=2,text='different requirements')
    assert exc.value.detail=='ACTOR_ACTION_CAP_EXHAUSTED'
    assert totals(usage_env)['used']==1


def test_key_revocation_during_dispatch_discards_output_and_releases(usage_env):
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        value=keys.issue(c,'synthetic',['analysis:write','jobs:read'],datetime.now(UTC)+timedelta(days=1))
    with database.db() as c:
        ctx=keys.authenticate(c,SimpleNamespace(headers={'authorization':'Bearer '+value['key']}),'analysis:write')
    submit(usage_env,ctx=ctx)
    lease=jobs.claim()
    provide(lease)
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute("UPDATE api_credentials SET state='REVOKED' WHERE id=%s",(ctx.api_credential_id,))
    assert jobs.finish(lease,result=output())['state']=='CANCELLED'
    assert totals(usage_env)=={'granted':3,'used':0,'reserved':0,'available':3}


def repair_context(usage_env):
    now=datetime.now(UTC)
    original=sale_context(usage_env,AGENCY_A)
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'OPERATOR')",(original.actor_id,))
        c.execute('UPDATE memberships SET personal_action_cap=0 WHERE id=%s',(original.membership_id,))
    identifier=uuid4()
    ctx=entitlements.maintenance_context(sale_context(usage_env,AGENCY_A),identifier,'synthetic-maintenance-secret')
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute('INSERT INTO maintenance_authorizations(id,tenant_id,membership_id,membership_version,identity_version,'
            'operator_user_id,operator_version,secret_digest,reason,operation,expires_at) '
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'synthetic repair','ANALYSIS_REPAIR',%s)",
            (identifier,ctx.tenant_id,ctx.membership_id,ctx.authority_version,ctx.identity_version,ctx.actor_id,ctx.identity_version,
             ctx.maintenance_digest,now+timedelta(minutes=10)))
    return ctx,identifier


def test_repair_zero_customer_actions_and_revoked_authority_blocks_completion(usage_env):
    ctx,identifier=repair_context(usage_env)
    op=submit(usage_env,ctx=ctx)
    assert op['payer']=='PLATFORM' and op['actions']==0 and totals(usage_env)['reserved']==0
    lease=jobs.claim()
    provide(lease)
    jobs.finish(lease,result=output())
    assert totals(usage_env)=={'granted':3,'used':0,'reserved':0,'available':3}
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0]==0
        assert c.execute("SELECT actual_cost_microunits FROM provider_cost_attempts WHERE payer='PLATFORM'").fetchone()[0]==14
    submit(usage_env,key='repair-2',revision=2,text='synthetic second repair',ctx=ctx)
    lease=jobs.claim()
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute('UPDATE maintenance_authorizations SET revoked_at=now() WHERE id=%s',(identifier,))
    assert jobs.finish(lease,result=output(revision=2))['state']=='CANCELLED'
    with pytest.raises(HTTPException):
        submit(usage_env,key='forged-repair',revision=3,text='third',ctx=ctx)
    with pytest.raises(HTTPException):
        submit(usage_env,key='no-maintenance',ctx=replace(ctx,maintenance_id=None,maintenance_digest=None))


def test_closed_request_rejects_client_payer_and_personal_cap_selection():
    from pydantic import ValidationError
    for field,value in [('payer','PLATFORM'),('actor_scope','someone-else'),('grant_id',str(uuid4()))]:
        with pytest.raises(ValidationError):
            AnalysisRequest(inquiry_external_id='INQUIRY-001',input_revision=1,text='synthetic',inventory_version=1,policy_version=1,**{field:value})


@pytest.mark.parametrize('phase',['before_commit','committed'])
def test_process_death_preserves_atomic_output_and_ledger(usage_env,phase):
    op=submit(usage_env)
    original=jobs.claim()
    provide(original)
    jobs.mark_external_dispatch(original)
    expire(usage_env,op['job_id'])
    script="""
import json,sys
from contextlib import contextmanager
from src.services import job_service as j
lease=j.claim()
if sys.argv[1]=='before_commit':
    original=j.worker_db
    @contextmanager
    def blocked():
        with original() as c:
            yield c
            print(json.dumps({'id':str(lease.job_id)}),flush=True)
            sys.stdin.read()
    j.worker_db=blocked
j.finish(lease,result=json.loads(sys.argv[2]))
print(json.dumps({'id':str(lease.job_id)}),flush=True)
sys.stdin.read()
"""
    process_env={**os.environ,'HM_WORKER_DATABASE_URL':jobs.settings.worker_database_url,
        'HM_IDENTITY_SECRET':jobs.settings.identity_secret,'HM_TENANT_ENFORCEMENT':'true'}
    process=subprocess.Popen([sys.executable,'-c',script,phase,json.dumps(output())],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,text=True,env=process_env)
    try:
        message=process.stdout.readline()
        assert message,process.stderr.read() if process.poll() is not None else 'No child checkpoint'
        assert json.loads(message)['id']==str(op['job_id'])
    finally:
        process.terminate()
        process.communicate(timeout=10)
    with psycopg.connect(usage_env.admin_url) as c:
        committed=c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='COMMIT'").fetchone()[0]
        outputs=c.execute('SELECT count(*) FROM usage_outputs').fetchone()[0]
    assert (committed,outputs)==((1,1) if phase=='committed' else (0,0))
    if phase=='committed':
        assert submit(usage_env,key='after-disconnect')['result']==output()
        assert jobs.claim() is None
    else:
        expire(usage_env,op['job_id'])
        assert not jobs.ready(jobs.claim())
        assert totals(usage_env)['used']==0 and totals(usage_env)['reserved']==1


def test_transcript_change_cancels_old_output(usage_env):
    submit(usage_env)
    lease=jobs.claim()
    provide(lease)
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) "
            "SELECT %s,%s,'conversation-a',coalesce(max(seq),0)+1,'CUSTOMER','TEXT','synthetic new message',%s "
            "FROM messages WHERE conversation_id='conversation-a'",(str(uuid4()),AGENCY_A.tenant_id,str(uuid4())))
        c.execute("UPDATE conversations SET last_message_seq=(SELECT max(seq) FROM messages WHERE conversation_id='conversation-a') WHERE id='conversation-a'")
    assert jobs.finish(lease,result=output())['state']=='CANCELLED'
    assert totals(usage_env)['used']==0 and totals(usage_env)['reserved']==0


@pytest.mark.parametrize('usage_env',[{'credits':1}],indirect=True)
def test_expired_topup_excluded_and_cap_exhaustion_still_allows_replay(usage_env):
    now=datetime.now(UTC)
    with psycopg.connect(usage_env.admin_url) as c:
        term=c.execute("SELECT id FROM tenant_entitlement_snapshots WHERE tenant_id=%s AND kind='TERM'",(AGENCY_A.tenant_id,)).fetchone()[0]
        c.execute("INSERT INTO usage_grants VALUES (%s,%s,'TOP_UP',%s,'expired-topup',10,%s,%s,now())",
            (uuid4(),AGENCY_A.tenant_id,term,now-timedelta(days=91),now-timedelta(days=1)))
    first=submit(usage_env)
    lease=jobs.claim()
    provide(lease)
    jobs.finish(lease,result=output())
    assert totals(usage_env)=={'granted':1,'used':1,'reserved':0,'available':0}
    assert submit(usage_env,key='no-credits-replay')['id']==first['id']
    with pytest.raises(HTTPException) as exc:
        submit(usage_env,key='new-no-credits',revision=2,text='different requirements')
    assert exc.value.detail=='CUSTOMER_CREDITS_EXHAUSTED'


def test_platform_only_model_or_prompt_change_cannot_charge_customer(usage_env):
    submit(usage_env)
    request=AnalysisRequest(inquiry_external_id='INQUIRY-001',input_revision=1,text='Synthetic requirements',inventory_version=1,policy_version=1)
    with tenant_scope(sale_context(usage_env,AGENCY_A)),database.db() as c:
        with pytest.raises(HTTPException) as exc:
            usage.analyze(c,request,'platform-prompt-change',model_version='synthetic-model',prompt_version='changed-platform-prompt',conversation_id='conversation-a')
        assert exc.value.detail=='PLATFORM_CHANGE_REQUIRES_REPAIR'
    assert totals(usage_env)['reserved']==1


def test_sandbox_analysis_has_no_customer_or_personal_cap_spend(usage_env):
    with psycopg.connect(usage_env.admin_url) as c:
        c.execute("UPDATE tenants SET environment='SANDBOX' WHERE id=%s",(AGENCY_A.tenant_id,))
        c.execute('UPDATE memberships SET personal_action_cap=0 WHERE id=%s',(sale_context(usage_env,AGENCY_A).membership_id,))
    op=submit(usage_env)
    assert (op['payer'],op['actions'])==('SANDBOX',0)
    lease=jobs.claim()
    provide(lease)
    jobs.finish(lease,result=output())
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0]==0
        assert c.execute("SELECT used_provider_attempts FROM sandbox_allowances WHERE tenant_id=%s",(AGENCY_A.tenant_id,)).fetchone()[0]==1


@pytest.mark.parametrize('change',['pause','repair_revocation'])
def test_commit_holds_pause_and_repair_authority_until_transaction_end(usage_env,monkeypatch,change):
    ctx,identifier=repair_context(usage_env)
    submit(usage_env,ctx=ctx)
    lease=jobs.claim()
    provide(lease)
    prepared=threading.Event()
    release=threading.Event()
    original=jobs.worker_db
    @contextmanager
    def hold_commit():
        with original() as c:
            yield c
            prepared.set()
            assert release.wait(5)
    monkeypatch.setattr(jobs,'worker_db',hold_commit)
    started=threading.Event()
    def change_authority():
        with psycopg.connect(usage_env.admin_url) as c:
            started.set()
            if change=='pause':
                c.execute('UPDATE ai_runtime_settings SET assistance_enabled=false')
            else:
                c.execute('UPDATE maintenance_authorizations SET revoked_at=now() WHERE id=%s',(identifier,))
    with ThreadPoolExecutor(max_workers=2) as executor:
        completion=executor.submit(jobs.finish,lease,result=output())
        try:
            assert prepared.wait(3)
            mutation=executor.submit(change_authority)
            assert started.wait(2)
            with pytest.raises(FutureTimeout):
                mutation.result(timeout=0.2)
        finally:
            release.set()
        assert completion.result(timeout=3)['state']=='SUCCEEDED'
        mutation.result(timeout=3)
    with psycopg.connect(usage_env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_outputs').fetchone()[0]==1
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0]==0


def test_cancelled_paid_job_releases_reservation(usage_env):
    op=submit(usage_env)
    with tenant_scope(sale_context(usage_env,AGENCY_A)),database.db() as c:
        jobs.cancel(c,op['job_id'])
    assert not jobs.ready(jobs.claim())
    assert totals(usage_env)=={'granted':3,'used':0,'reserved':0,'available':3}


def test_index_job_cannot_be_attached_to_customer_credit(usage_env):
    submit(usage_env)
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        prototype=dict(c.execute('SELECT * FROM usage_operations').fetchone())
        ctx=context(AGENCY_A)
        index=jobs.enqueue(c,'INDEX',{'property_id':AGENCY_A.property_id},'not-a-customer-action')
        job=c.execute('SELECT * FROM jobs WHERE id=%s',(index['id'],)).fetchone()
        prototype.update(id=uuid4(),job_id=job['id'],actor_id=ctx.actor_id,actor_scope='member:'+str(ctx.membership_id),
            authority_version=ctx.authority_version,identity_version=ctx.identity_version,fingerprint='synthetic-forged-index',
            execution_deadline=job['deadline'],recovery_deadline=job['deadline']+timedelta(seconds=120))
        with pytest.raises(psycopg.errors.CheckViolation,match='usage source mismatch'):
            c.execute('INSERT INTO usage_operations('+','.join(prototype)+') VALUES ('+','.join(['%s']*len(prototype))+')',tuple(prototype.values()))
