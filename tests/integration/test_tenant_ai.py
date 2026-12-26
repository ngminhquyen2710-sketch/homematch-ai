"""Private worker, both data stacks and background analysis under real tenant RLS."""
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import current_tenant, install_sqlalchemy_context, tenant_scope
from src.core.worker_context import sign_worker_context
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_api_credentials import credential_api  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401

SECRET='synthetic-private-worker-secret-only'


@pytest.fixture
def tenant_ai(credential_api,monkeypatch):  # noqa: F811
    clients,env=credential_api
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'sale_ai'))
    from backend import bridge, server
    from db import database as worker_db
    from db.models import Property

    from src.api.routes import sale_ai
    database.run_migrations(tenant_upgrade=True,target_version=16)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT,INSERT ON worker_dispatches TO pilot_runtime')
        c.execute('GRANT SELECT,INSERT,UPDATE ON ai_quota_attempts TO pilot_runtime')
        c.execute('GRANT SELECT ON ai_runtime_settings,ai_usage TO pilot_runtime')
        c.execute('GRANT UPDATE(used_provider_attempts,reserved_cost_microunits) ON sandbox_allowances TO pilot_runtime')
        c.execute('UPDATE sandbox_allowances SET per_attempt_ceiling_microunits=1000')
        c.execute("INSERT INTO ai_runtime_settings(singleton,daily_call_limit) VALUES (1,100) ON CONFLICT DO NOTHING")
    engine=create_engine(env.runtime_url.replace('postgresql://','postgresql+psycopg://'))
    install_sqlalchemy_context(engine)
    monkeypatch.setattr(worker_db,'SessionLocal',sessionmaker(bind=engine,expire_on_commit=False))
    monkeypatch.setattr(server,'engine',engine)
    monkeypatch.setattr(sale_ai,'settings',replace(database.settings,sale_ai_token=SECRET))
    monkeypatch.setenv('HM_TENANT_ENFORCEMENT','true')
    monkeypatch.setenv('HM_SALE_AI_TOKEN',SECRET)
    cache=bridge.ConsultationCache(workers=2)
    monkeypatch.setattr(bridge,'_analysis_cache',cache)
    calls=[]
    @contextmanager
    def span(*args,**kwargs):
        yield {}
    monkeypatch.setattr(bridge.runtime,'span',span)
    def record(messages):
        ctx=current_tenant()
        with worker_db.get_session() as session:
            rows=session.scalars(select(Property)).all()
        own=AGENCY_A if ctx.tenant_id==AGENCY_A.tenant_id else AGENCY_B
        other=AGENCY_B if own==AGENCY_A else AGENCY_A
        assert all(other.confidential_marker not in (row.description or '') for row in rows)
        calls.append((ctx.tenant_id,[row.id for row in rows],messages))
        return {'mode':'rule','criteria':{'budget_max':1000000000},'status':'done'}
    monkeypatch.setattr(bridge,'analyze_conversation',record)
    try:
        with TestClient(server.app) as worker:
            yield clients,env,worker,bridge,calls,worker_db
    finally:
        cache.close()
        engine.dispose()


def sale_context(env,agency):
    from src.core.tenant_context import TenantContext
    label='a' if agency==AGENCY_A else 'b'
    with psycopg.connect(env.admin_url) as c:
        row=c.execute('SELECT tenant_id,user_id,id,version FROM memberships WHERE legacy_sale_id=%s',(f'sale-{label}',)).fetchone()
    return TenantContext(row[0],str(row[1]),'MEMBER',row[2],row[3])


def call(worker,ctx,operation,body,envelope=None):
    with tenant_scope(ctx):
        signed=envelope or sign_worker_context(SECRET,operation,body)
    return worker.post('/api/ai/'+operation,json=body,headers={'X-Sale-AI-Token':SECRET,'X-HomeMatch-Authority':signed})


def test_worker_signed_body_tenant_and_replay_binding(tenant_ai):
    _,env,worker,_,calls,_=tenant_ai
    ctx=sale_context(env,AGENCY_A)
    body={'conversation_id':'conversation-a','messages':[{'seq':1,'role':'customer','text':'Synthetic A criteria'}]}
    assert worker.post('/api/ai/copilot',json=body,headers={'X-Sale-AI-Token':SECRET}).status_code==403
    with tenant_scope(ctx):
        signed=sign_worker_context(SECRET,'copilot',body)
    assert call(worker,ctx,'copilot',body,signed).status_code==200
    assert call(worker,ctx,'copilot',body,signed).status_code==403
    assert call(worker,ctx,'find',body,signed).status_code==403
    assert call(worker,ctx,'copilot',{**body,'conversation_id':'conversation-b'}).status_code==403
    assert worker.post('/api/find',json=body).status_code==404
    assert all(AGENCY_B.property_id not in ids for _,ids,_ in calls)


def test_worker_thread_context_and_cache_versions_remain_local(tenant_ai):
    _,env,worker,bridge,calls,_=tenant_ai
    for agency,label in ((AGENCY_A,'a'),(AGENCY_B,'b')):
        ctx=sale_context(env,agency)
        body={'conversation_id':'conversation-'+label,'messages':[{'seq':1,'role':'customer','text':'Identical synthetic criteria'}]}
        assert call(worker,ctx,'copilot',body).status_code==200
        with tenant_scope(ctx):
            future,_,_=bridge._shared_analysis(bridge.CopilotRequest(**body))
            assert future.result(timeout=5)['status']=='done'
            assert bridge._shared_analysis(bridge.CopilotRequest(**body))[1]
    assert {tenant for tenant,_,_ in calls}=={AGENCY_A.tenant_id,AGENCY_B.tenant_id}
    before=len(calls)
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE tenants SET inventory_version=inventory_version+1 WHERE id=%s',(AGENCY_A.tenant_id,))
    ctx=sale_context(env,AGENCY_A)
    body={'conversation_id':'conversation-a','messages':[{'seq':1,'role':'customer','text':'Identical synthetic criteria'}]}
    with tenant_scope(ctx):
        future,reused,_=bridge._shared_analysis(bridge.CopilotRequest(**body))
        assert not reused
        future.result(timeout=5)
    assert len(calls)==before+1
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s",(ctx.membership_id,))
    assert call(worker,ctx,'copilot',body).status_code==403


def test_provider_gate_rechecks_scope_and_reserves_finite_sandbox_budget(tenant_ai):
    _,env,_,_,_,_=tenant_ai
    ctx=sale_context(env,AGENCY_A)
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE sandbox_allowances SET max_provider_attempts=1,cost_ceiling_microunits=1000 WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
    calls=[]
    with tenant_scope(ctx):
        result=runtime.provider_call(lambda:calls.append('A') or {'ok':True},provider='recording-fake',model='synthetic-model')
        assert result=={'ok':True}
        with pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:calls.append('denied'),provider='recording-fake',model='synthetic-model')
    assert calls==['A']
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT used_provider_attempts,reserved_cost_microunits FROM sandbox_allowances WHERE tenant_id=%s',(AGENCY_A.tenant_id,)).fetchone()==(1,1000)
        assert c.execute('SELECT tenant_id FROM ai_quota_attempts').fetchone()[0]==AGENCY_A.tenant_id


def test_main_extraction_and_worker_retrieval_never_use_other_tenant_facts(tenant_ai,monkeypatch):
    import json
    from types import SimpleNamespace

    from ai import retriever
    from ai.schemas import Criteria

    from src.agent import nodes
    _,env,_,_,_,_=tenant_ai
    with psycopg.connect(env.admin_url) as c:
        for agency in (AGENCY_A,AGENCY_B):
            c.execute("INSERT INTO projects(id,tenant_id,name,district,developer,legal_status,description,published) "
                      "VALUES (%s,%s,%s,'Synthetic','Synthetic','Synthetic','Synthetic',true)",
                      ('project-'+agency.slug,agency.tenant_id,agency.confidential_marker))
            c.execute("UPDATE properties SET published=true,availability='AVAILABLE' WHERE tenant_id=%s",(agency.tenant_id,))
    prompts=[]
    class Model:
        def generate_content(self,**kwargs):
            prompts.append(kwargs['contents'])
            return SimpleNamespace(text=json.dumps({'budget':1000000000}))
    @contextmanager
    def fake_client():
        yield SimpleNamespace(models=Model())
    monkeypatch.setattr(nodes,'client',fake_client)
    monkeypatch.setattr(nodes,'reserve',lambda _:True)
    for agency,other in ((AGENCY_A,AGENCY_B),(AGENCY_B,AGENCY_A)):
        ctx=sale_context(env,agency)
        with tenant_scope(ctx):
            assert nodes.extract_node({'text':'Synthetic housing criteria'})['mode']=='AI_PROPOSAL'
            found=retriever.retrieve(Criteria())
        assert agency.confidential_marker in prompts[-1] and other.confidential_marker not in prompts[-1]
        encoded=json.dumps(found)
        assert agency.property_id in encoded and other.confidential_marker not in encoded and other.property_id not in encoded


def test_identical_cache_identifiers_are_separated_and_context_is_captured(tenant_ai):
    _,env,_,bridge,_,_=tenant_ai
    cache=bridge.ConsultationCache(workers=2)
    try:
        futures=[]
        for agency in (AGENCY_A,AGENCY_B):
            ctx=sale_context(env,agency)
            with tenant_scope(ctx):
                future,reused=cache.get('same-external-conversation',[{'text':'same criteria'}],
                    lambda _:str(current_tenant().tenant_id),scope_key=(str(ctx.tenant_id),ctx.actor_id,ctx.authority_version))
            assert not reused
            futures.append((future,agency))
        assert all(future.result(timeout=5)==str(agency.tenant_id) for future,agency in futures)
        assert futures[0][0] is not futures[1][0]
    finally:
        cache.close()


def test_concurrent_provider_budget_and_known_revocation_block_dispatch(tenant_ai):
    from concurrent.futures import ThreadPoolExecutor
    _,env,_,_,_,_=tenant_ai
    ctx=sale_context(env,AGENCY_A)
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE sandbox_allowances SET max_provider_attempts=1,cost_ceiling_microunits=1000 WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
    calls=[]
    def dispatch():
        with tenant_scope(ctx):
            try:
                return runtime.provider_call(lambda:calls.append('called') or True,provider='recording-fake',model='synthetic-model')
            except runtime.PolicyBlockedError:
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _:dispatch(),range(2)))==[False,True]
    assert calls==['called']
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s",(ctx.membership_id,))
    assert dispatch() is False and calls==['called']


def test_main_api_refuses_tenant_ai_before_durable_usage_migration(tenant_ai,monkeypatch):
    import json
    from types import SimpleNamespace

    from src.api.routes import sale_ai
    clients,env,worker,_,calls,_=tenant_ai
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) "
                  "VALUES ('main-snapshot-a',%s,'conversation-a',1,'CUSTOMER','TEXT',%s,'main-snapshot-a')",
                  (AGENCY_A.tenant_id,AGENCY_A.confidential_marker))
        c.execute("UPDATE properties SET published=true,availability='AVAILABLE' WHERE tenant_id=%s",(AGENCY_A.tenant_id,))
    @contextmanager
    def worker_transport(request,**kwargs):
        headers=dict(request.header_items())
        body=json.loads(request.data)
        assert AGENCY_B.confidential_marker not in json.dumps(body)
        response=worker.post('/api/ai/find',json=body,headers=headers)
        assert response.status_code==200,response.text
        yield SimpleNamespace(read=lambda _:response.content)
    monkeypatch.setattr(sale_ai,'urlopen',worker_transport)
    response=clients['sale-a'].post('/api/hm/sale-ai/find',json={'conversation_id':'conversation-a'})
    assert response.status_code==503,response.text
    assert AGENCY_B.confidential_marker not in response.text
    assert calls == []


def test_api_worker_vectors_exclude_guessed_ids_and_recheck_key_scope(tenant_ai,monkeypatch):
    from ai import retriever

    from src.services import api_credential_service as keys
    from tests.integration.test_api_credentials import issue, machine
    clients,env,worker,_,_,_=tenant_ai
    created=issue(clients['owner-a'],['properties:read','search:read']).json()
    with machine(created['key']) as client,database.db() as c:
        ctx=keys.authenticate(c,client,'search:read')
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE properties SET published=true,availability='AVAILABLE'")
    documents=[]
    monkeypatch.setattr(retriever,'embeddings_available',lambda:True)
    monkeypatch.setattr(retriever,'embed_query',lambda _:[1.0,0.0])
    def embed(rows):
        documents.extend(rows)
        assert AGENCY_B.confidential_marker not in str(rows)
        return [[1.0,0.0] for _ in rows]
    monkeypatch.setattr(retriever,'embed_documents',embed)
    body={'properties':[{'id':AGENCY_A.property_id,'version':1},{'id':AGENCY_B.property_id,'version':1}],'query':'Synthetic park preference'}
    degraded=call(worker,ctx,'semantic_scores',body)
    assert degraded.status_code==200 and degraded.json()['scores']=={}
    assert documents==[]
    indexed=call(worker,context(AGENCY_A),'index_property',{'property_id':AGENCY_A.property_id})
    assert indexed.status_code==200,indexed.text
    response=call(worker,ctx,'semantic_scores',body)
    assert response.status_code==200,response.text
    assert AGENCY_A.property_id in response.json()['scores'] and AGENCY_B.property_id not in response.text
    assert documents and AGENCY_A.confidential_marker in str(documents)
    with tenant_scope(ctx),database.db() as c:
        assert c.execute('DELETE FROM property_embeddings WHERE property_id=%s RETURNING property_id',(AGENCY_A.property_id,)).fetchone() is None
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT tenant_id FROM property_embeddings WHERE property_id=%s',(AGENCY_A.property_id,)).fetchone()[0]==AGENCY_A.tenant_id
    assert clients['owner-a'].delete('/api/hm/workspace/api-keys/'+created['credential']['id']).status_code==200
    assert call(worker,ctx,'semantic_scores',body).status_code==403


def test_background_telemetry_retains_originating_tenant_context(tenant_ai):
    from uuid import uuid4
    _,env,_,_,_,_=tenant_ai
    identifiers=[]
    for agency in (AGENCY_A,AGENCY_B):
        identifier=uuid4().hex
        identifiers.append(identifier)
        with tenant_scope(sale_context(env,agency)):
            runtime.emit("INSERT INTO ai_traces(id,service,operation,environment,started_at) VALUES (%s,'recording-fake','scope-proof','test',now())",(identifier,))
    assert runtime.flush(timeout=5)
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT tenant_id FROM ai_traces WHERE id=%s',(identifiers[0],)).fetchone()[0]==AGENCY_A.tenant_id
        assert c.execute('SELECT tenant_id FROM ai_traces WHERE id=%s',(identifiers[1],)).fetchone()[0]==AGENCY_B.tenant_id
    with tenant_scope(sale_context(env,AGENCY_A)),database.db() as c:
        assert c.execute('SELECT id FROM ai_traces WHERE id=%s',(identifiers[1],)).fetchone() is None
