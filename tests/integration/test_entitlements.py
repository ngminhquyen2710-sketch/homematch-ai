"""Synthetic capability decisions and limits on a disposable ordinary-role DB."""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException

from ai_ops import runtime
from src.core import config, database
from src.core.security import digest
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from src.services import api_credential_service as keys
from src.services import entitlement_service as entitlements
from src.services import job_service as jobs
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_api_credentials import credential_api, issue, machine  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_job_recovery import queue  # noqa: F401
from tests.integration.test_tenant_ai import call, sale_context, tenant_ai  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def entitlement_env(queue, tenant_ai, monkeypatch, request):  # noqa: F811
    database.run_migrations(tenant_upgrade=True,target_version=19)
    selected=replace(database.settings,api_key_secret=keys.settings.api_key_secret)
    monkeypatch.setattr(config,'settings',selected)
    options=getattr(request,'param',{})
    now=datetime.now(UTC)
    with psycopg.connect(queue.admin_url) as c:
        # This suite intentionally covers pre-billing capability behavior. The
        # current policy serializer additionally requires the additive opt-in
        # column; enabling later billing migrations changes this suite's contract.
        # Full chatbot migrations and accounting are exercised separately.
        c.execute('ALTER TABLE tenant_ai_policy_versions ADD COLUMN chatbot_enabled boolean NOT NULL DEFAULT false')
        c.execute('GRANT SELECT ON platform_ai_policy_versions,platform_ai_policy_current,tenant_ai_policy_versions,tenant_entitlement_snapshots,tenant_provider_budgets,maintenance_authorizations TO pilot_runtime,pilot_worker')
        c.execute('GRANT INSERT ON tenant_ai_policy_versions,maintenance_authorizations TO pilot_runtime')
        c.execute('GRANT UPDATE(used_provider_attempts,reserved_cost_microunits) ON tenant_provider_budgets TO pilot_runtime,pilot_worker')
        c.execute("INSERT INTO platform_ai_policy_versions VALUES (1,ARRAY['synthetic-model','embedding-synthetic'],ARRAY['synthetic-v1'],2048,false,'SYNTHETIC','fixture-only-no-live-approval',now())")
        c.execute('INSERT INTO platform_ai_policy_current VALUES (1,1)')
        for agency in (AGENCY_A,AGENCY_B):
            c.execute('INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) '
                "VALUES (%s,%s,'SANDBOX','SYNTHETIC',%s,%s,%s,%s,2,5,2,1000,2000)",
                (uuid4(),agency.tenant_id,'fixture-sandbox',now-timedelta(hours=1),now+timedelta(minutes=options.get('end_minutes',1440)),now+timedelta(minutes=options.get('access_minutes',43200))))
            c.execute("INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,changed_by) VALUES (%s,1,'synthetic-v1',1800,%s)",(agency.tenant_id,agency.owner_id))
    return tenant_ai


def production(env, *, kind='TERM', end_minutes=1440, budget_attempts=10, budget_cost=10000):
    now=datetime.now(UTC)
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET environment='PRODUCTION' WHERE id=%s",(AGENCY_A.tenant_id,))
        # These APPROVED/BILLING rows simulate trusted states only inside the
        # fresh test DB. They are not real provider or payment approval evidence.
        c.execute("INSERT INTO platform_ai_policy_versions VALUES (2,ARRAY['synthetic-model','embedding-synthetic'],ARRAY['synthetic-v1'],2048,false,'APPROVED','fixture-only-approved-state',now())")
        c.execute('UPDATE platform_ai_policy_current SET version=2')
        c.execute('INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) '
            "VALUES (%s,%s,%s,'BILLING','fixture-billing-state',%s,%s,%s,2,5,2,1000,2000)",
            (uuid4(),AGENCY_A.tenant_id,kind,now-timedelta(minutes=30),now+timedelta(minutes=end_minutes),now+timedelta(days=30)))
        for payer in ('TENANT','PLATFORM'):
            c.execute('INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference) '
                "VALUES (%s,%s,%s,%s,%s,'USD',%s,1000,%s,'fixture-only-cost-ceiling')",
                (uuid4(),AGENCY_A.tenant_id,payer,now-timedelta(hours=1),now+timedelta(days=1),budget_attempts if payer=='TENANT' else 10,budget_cost if payer=='TENANT' else 10000))


def require(env, capability='ANALYSIS', **kwargs):
    with tenant_scope(sale_context(env,AGENCY_A)),database.db() as c:
        return entitlements.require(c,capability,**kwargs)


def test_one_policy_restricts_models_automatic_analysis_and_input(entitlement_env):
    _,env,*_=entitlement_env
    decision=require(env,model='synthetic-model')
    assert (decision.mode,decision.platform_version,decision.agency_version,decision.input_limit)==('SANDBOX',1,1,1800)
    for kwargs,reason in [({'model':'unapproved-model'},'MODEL_NOT_APPROVED'),({'automatic':True},'AUTOMATIC_ANALYSIS_DISABLED'),({'input_characters':1801},'INPUT_LIMIT_EXCEEDED')]:
        with pytest.raises(entitlements.CapabilityDeniedError) as error:
            require(env,**kwargs)
        assert error.value.reason==reason
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        with pytest.raises(entitlements.CapabilityDeniedError):
            entitlements.require(c,'ANALYSIS')


def test_pauses_propagate_to_main_private_backend_and_cached_analysis(entitlement_env):
    clients,env,worker,*_=entitlement_env
    ctx=sale_context(env,AGENCY_A)
    body={'conversation_id':'conversation-a','messages':[{'seq':1,'role':'customer','text':'Synthetic criteria'}]}
    assert call(worker,ctx,'copilot',body).status_code==403
    assert call(worker,ctx,'find',body).status_code==200
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE ai_runtime_settings SET assistance_enabled=false')
    assert call(worker,ctx,'find',body).status_code==403
    with tenant_scope(ctx):
        assert runtime.available() is False
        with pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:pytest.fail('provider must not dispatch'),provider='recording-fake',model='synthetic-model')
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE ai_runtime_settings SET assistance_enabled=true')
    response=clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={'version':1,'enabled':False,'preset_version':'synthetic-v1','input_character_limit':1800})
    assert response.status_code==200,response.text
    assert response.json()['version']==2
    assert call(worker,ctx,'find',body).status_code==403
    with tenant_scope(ctx):
        assert not runtime.available()


def test_preferences_are_bounded_versioned_and_snapshots_immutable(entitlement_env):
    clients,env,*_=entitlement_env
    payload={'version':1,'enabled':True,'preset_version':'synthetic-v1','input_character_limit':1800}
    assert clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={**payload,'credits':999}).status_code==422
    assert clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={**payload,'automatic_analysis':True}).status_code==409
    assert clients['sale-a'].get('/api/hm/workspace/ai-policy').status_code==403
    assert clients['sale-a'].get('/api/hm/workspace/ai-bounds').status_code==403
    assert clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={**payload,'preset_version':'arbitrary-prompt'}).status_code==409
    changed=clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={**payload,'language':'en','tone':'FRIENDLY'})
    assert changed.status_code==200,changed.text
    assert clients['owner-a'].patch('/api/hm/workspace/ai-policy',json=payload).status_code==409
    assert clients['sale-a'].patch('/api/hm/workspace/ai-policy',json=payload).status_code==403
    assert clients['owner-a'].patch('/api/hm/staff/ai/settings',json={'version':1,'assistance_enabled':False,'daily_call_limit':1}).status_code==403
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        assert 'English' in entitlements.presentation_instruction(c)
        assert c.execute('SELECT count(*) AS n FROM tenant_ai_policy_versions').fetchone()['n']==2
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE tenant_entitlement_snapshots SET included_actions=999999')
    with psycopg.connect(env.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE platform_ai_policy_versions SET max_input_characters=60000')


def test_setup_allows_bounded_administration_without_paid_analysis(entitlement_env):
    _,env,*_=entitlement_env
    production(env,kind='SETUP')
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        for capability in ('LISTINGS','MEMBERSHIPS','API_KEYS'):
            assert entitlements.require(c,capability).mode=='ADMINISTRATION'
        assert entitlements.require(c,'INDEX').mode=='TENANT'
    with pytest.raises(entitlements.CapabilityDeniedError) as error:
        require(env)
    assert error.value.reason=='ACTIVE_TERM_REQUIRED'


def test_expired_terms_retain_authorized_results_but_not_new_compute(entitlement_env):
    _,env,*_=entitlement_env
    production(env,end_minutes=-1)
    with pytest.raises(entitlements.CapabilityDeniedError):
        require(env)
    assert require(env,'READ').mode=='READ'


@pytest.mark.parametrize('entitlement_env',[{'end_minutes':-1,'access_minutes':-1}],indirect=True)
def test_expired_access_window_denies_result_access(entitlement_env):
    _,env,*_=entitlement_env
    with pytest.raises(entitlements.CapabilityDeniedError) as error:
        require(env,'READ')
    assert error.value.reason=='ACCESS_WINDOW_EXPIRED'


def test_last_sandbox_attempt_does_not_revoke_key_or_output_access(entitlement_env):
    clients,env,*_=entitlement_env
    created=issue(clients['owner-a'],['analysis:write','jobs:read']).json()
    with machine(created['key']) as client,database.db() as c:
        ctx=keys.authenticate(c,client,'analysis:write')
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE sandbox_allowances SET max_provider_attempts=1 WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
    with tenant_scope(ctx):
        assert runtime.provider_call(lambda:{'synthetic':True},provider='recording-fake',model='synthetic-model')=={'synthetic':True}
        with database.db() as c:
            assert entitlements.require(c,'READ').mode=='READ'
            assert entitlements.require(c,'ANALYSIS',check_budget=False).mode=='SANDBOX'
        with pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:pytest.fail('second dispatch'),provider='recording-fake',model='synthetic-model')
    with machine(created['key']) as client,database.db() as c:
        assert keys.authenticate(c,client,'jobs:read').api_credential_id==ctx.api_credential_id


def test_direct_listing_and_key_limits_serialize_across_callers(entitlement_env):
    clients,env,*_=entitlement_env
    def insert_listing(_):
        with tenant_scope(context(AGENCY_A)):
            try:
                with database.db() as c:
                    c.execute('INSERT INTO properties(id,price,area) VALUES (%s,1000000000,45)',(uuid4().hex,))
                return True
            except psycopg.errors.CheckViolation:
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(insert_listing,range(2)))==[False,True]
    assert issue(clients['owner-a']).status_code==201
    assert issue(clients['owner-a']).status_code==201
    assert issue(clients['owner-a']).status_code==409
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("INSERT INTO api_credentials(id,tenant_id,family_id,name,public_prefix,secret_digest,environment,scopes,expires_at,created_by) "
                "VALUES (%s,%s,%s,'direct','synthetic-direct-prefix','synthetic-direct-digest','SANDBOX',ARRAY['properties:read'],now()+interval '1 day',%s)",
                (uuid4(),AGENCY_A.tenant_id,uuid4(),AGENCY_A.owner_id))


def test_queued_policy_change_prevents_output_completion(entitlement_env):
    clients,env,*_=entitlement_env
    ctx=sale_context(env,AGENCY_A)
    with tenant_scope(ctx),database.db(write=True) as c:
        result=jobs.enqueue(c,'ANALYSIS',{'operation':'find','body':{'conversation_id':'conversation-a','messages':[]}},'policy-job')
    lease=jobs.claim()
    assert jobs.ready(lease)
    response=clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={'version':1,'enabled':False,'preset_version':'synthetic-v1','input_character_limit':1800})
    assert response.status_code==200,response.text
    assert jobs.finish(lease,result={'must_not_publish':True})['state']=='CANCELLED'
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT encrypted_result FROM jobs WHERE id=%s',(result['id'],)).fetchone()[0] is None


def test_membership_capacity_uses_current_snapshot_and_serializes_last_seat(entitlement_env):
    _,env,*_=entitlement_env
    def insert_member(_):
        with tenant_scope(context(AGENCY_A)):
            try:
                with database.db() as c:
                    identifier=uuid4()
                    c.execute("INSERT INTO users(id,password_hash,state) VALUES (%s,'synthetic','ACTIVE')",(identifier,))
                    c.execute("INSERT INTO memberships(id,user_id,role,state,sales_capability) VALUES (%s,%s,'SALE','ACTIVE',true)",(identifier,identifier))
                return True
            except psycopg.errors.CheckViolation:
                return False
    assert insert_member(None) and insert_member(None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(insert_member,range(2)))==[False,True]
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM memberships WHERE tenant_id=%s AND state='ACTIVE'",(AGENCY_A.tenant_id,)).fetchone()[0]==5


def test_production_provider_ceiling_is_atomic_and_approval_snapshots_persist(entitlement_env):
    _,env,*_=entitlement_env
    production(env,budget_attempts=1,budget_cost=1000)
    ctx=sale_context(env,AGENCY_A)
    calls=[]
    def dispatch(_):
        with tenant_scope(ctx):
            try:
                return runtime.provider_call(lambda:calls.append('dispatched') or True,provider='recording-fake',model='synthetic-model')
            except runtime.PolicyBlockedError:
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(dispatch,range(2)))==[False,True]
    assert calls==['dispatched']
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT used_provider_attempts,reserved_cost_microunits FROM tenant_provider_budgets WHERE payer='TENANT'").fetchone()==(1,1000)
        assert c.execute('SELECT platform_policy_version,agency_policy_version,provider_budget_id IS NOT NULL,entitlement_id IS NOT NULL FROM ai_quota_attempts').fetchone()==(2,1,True,True)
    with tenant_scope(ctx),database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE tenant_provider_budgets SET used_provider_attempts=0')


def test_project_preferences_filter_both_catalog_stacks(entitlement_env):
    from ai import retriever
    from ai.schemas import Criteria

    from src.agent.tools import eligible
    from src.models.schemas import Profile
    clients,env,*_=entitlement_env
    with tenant_scope(context(AGENCY_A)),psycopg.connect(env.admin_url) as c:
        apply_connection_context(c,enforce_role=False)
        for identifier in ('allowed-project','excluded-project'):
            c.execute("INSERT INTO projects(id,tenant_id,name,district,developer,legal_status,description,published) VALUES (%s,%s,%s,'Synthetic district','Synthetic developer','Synthetic legal status','Synthetic project',true)",(identifier,AGENCY_A.tenant_id,identifier))
        c.execute("UPDATE properties SET project_id='allowed-project',published=true,availability='AVAILABLE' WHERE id=%s",(AGENCY_A.property_id,))
        c.execute("INSERT INTO properties(id,tenant_id,project_id,price,area,published,availability,description) VALUES ('excluded-listing',%s,'excluded-project',1000000000,45,true,'AVAILABLE','Excluded synthetic content')",(AGENCY_A.tenant_id,))
    response=clients['owner-a'].patch('/api/hm/workspace/ai-policy',json={'version':1,'enabled':True,'preset_version':'synthetic-v1','input_character_limit':1800,'allowed_project_ids':['allowed-project']})
    assert response.status_code==200,response.text
    with tenant_scope(sale_context(env,AGENCY_A)):
        with database.db() as c:
            assert [row['id'] for row in eligible(c,Profile())]==[AGENCY_A.property_id]
        with retriever.get_session() as session:
            assert [row.id for row in retriever._hard_filter(session,Criteria())]==[AGENCY_A.property_id]


def test_platform_repair_requires_mfa_scoped_business_grant_and_separate_budget(entitlement_env):
    clients,env,*_=entitlement_env
    production(env,end_minutes=-1)
    ctx=sale_context(env,AGENCY_A)
    request=SimpleNamespace(cookies=dict(clients['sale-a'].cookies))
    with tenant_scope(ctx),database.db(write=True) as c:
        with pytest.raises(HTTPException):
            entitlements.issue_maintenance(c,request,reason='Synthetic repair')
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'OPERATOR')",(ctx.actor_id,))
        c.execute('UPDATE memberships SET personal_action_cap=0 WHERE id=%s',(ctx.membership_id,))
        # Cap changes correctly revoke existing sessions. Establish a new
        # synthetic step-up proof at the current versions for this service test.
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version,mfa_verified_until) "
            "SELECT %s,'sale-a',now()+interval '1 day',u.session_version,m.id,m.version,now()+interval '10 minutes' "
            "FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.id=%s",
            (digest(request.cookies['hm_sale']),ctx.membership_id))
    ctx=sale_context(env,AGENCY_A)
    with tenant_scope(ctx),database.db(write=True) as c:
        grant=entitlements.issue_maintenance(c,request,reason='Synthetic repair')
    repair=entitlements.maintenance_context(ctx,grant['id'],grant['token'])
    with tenant_scope(repair),database.db() as c:
        assert entitlements.require(c,'ANALYSIS',model='synthetic-model').mode=='PLATFORM'
    with tenant_scope(repair):
        assert runtime.provider_call(lambda:{'repair':True},provider='recording-fake',model='synthetic-model')=={'repair':True}
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT used_provider_attempts FROM tenant_provider_budgets WHERE payer='TENANT'").fetchone()[0]==0
        assert c.execute("SELECT used_provider_attempts FROM tenant_provider_budgets WHERE payer='PLATFORM'").fetchone()[0]==1
        c.execute('UPDATE maintenance_authorizations SET revoked_at=now() WHERE id=%s',(grant['id'],))
    with tenant_scope(repair),database.db() as c:
        with pytest.raises(entitlements.CapabilityDeniedError):
            entitlements.require(c,'ANALYSIS')


def test_guests_cannot_read_commercial_policy_or_entitlement_records(entitlement_env):
    _,env,*_=entitlement_env
    guest=TenantContext(AGENCY_A.tenant_id,'synthetic-guest','GUEST',guest_session_id='synthetic-guest')
    with tenant_scope(guest),database.db() as c:
        for table in ('tenant_ai_policy_versions','tenant_entitlement_snapshots','tenant_provider_budgets','maintenance_authorizations'):
            assert c.execute('SELECT count(*) AS n FROM '+table).fetchone()['n']==0


def test_invitation_acceptance_uses_modern_entitlement_snapshot(entitlement_env):
    from tests.integration.test_identity_lifecycle import fake_delivery, public_client
    clients,env,*_=entitlement_env
    invited=clients['owner-a'].post('/api/hm/workspace/invitations',json={'email':'modern-seat@synthetic.invalid','role':'SALE'})
    assert invited.status_code==202,invited.text
    token=fake_delivery(env,'modern-seat@synthetic.invalid')
    response=public_client().post('/api/hm/auth/invitation/accept',json={'token':token,'password':'synthetic-password-only'})
    assert response.status_code==200,response.text


def test_setup_expiry_is_enforced_inside_an_existing_transaction(entitlement_env):
    _,env,*_=entitlement_env
    production(env,kind='SETUP',end_minutes=2/60)
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        assert c.execute("SELECT tenant_capacity('LISTINGS') AS capacity").fetchone()['capacity']==2
        threading.Event().wait(2.1)
        assert c.execute("SELECT tenant_capacity('LISTINGS') AS capacity").fetchone()['capacity'] is None
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute('INSERT INTO properties(id,price,area) VALUES (%s,1000000000,45)',(uuid4().hex,))
