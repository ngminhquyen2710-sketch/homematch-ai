"""Internal AI authority and ceilings on disposable PostgreSQL; no provider calls."""
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from src.models.public_api import AnalysisRequest
from src.services import entitlement_service as entitlements
from src.services import internal_ai_bootstrap as bootstrap
from src.services import job_service as jobs
from src.services import usage_service as usage
from tests.integration.test_internal_agency_bootstrap import (  # noqa: F401
    internal_env,
    pilot_cluster,
    pilot_database,
    run,
)


@pytest.fixture
def internal_ai(internal_env):  # noqa: F811
    env, _ = internal_env
    run()
    tid = '10800000-0000-4000-8000-000000000001'
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        c.execute('UPDATE ai_runtime_settings SET assistance_enabled=true,daily_call_limit=100')
        c.execute('GRANT SELECT ON platform_ai_policy_versions,platform_ai_policy_current,tenant_ai_policy_versions,tenant_entitlement_snapshots,tenant_provider_budgets,ai_runtime_settings,internal_agency_access TO pilot_runtime')
        c.execute('GRANT UPDATE(used_provider_attempts,reserved_cost_microunits) ON tenant_provider_budgets TO pilot_runtime')
        c.execute("INSERT INTO platform_ai_policy_versions VALUES(1,ARRAY['test-model'],ARRAY['test-preset'],12000,false,'APPROVED','isolated-test-only',now())")
        c.execute('INSERT INTO platform_ai_policy_current VALUES(1,1)')
        member = c.execute("SELECT m.*,u.session_version FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.legacy_sale_id='old-sale'").fetchone()
        c.execute("INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,changed_by) VALUES(%s,1,'test-preset',12000,%s)", (tid,member['user_id']))
        c.execute("INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference) VALUES(%s,%s,'INTERNAL',now(),now()+interval '1 day','USD',2,1000,2000,'isolated-test-only')", (uuid4(),tid))
    with psycopg.connect(env.migration_url) as c:
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true),set_config('app.tenant_id',%s,true)",(tid,))
        c.execute("INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) VALUES(%s,%s,'INTERNAL','INTERNAL','test-internal',now(),now()+interval '1 day',now()+interval '1 day',2,5,2,0,12000)",(uuid4(),tid))
    ctx = TenantContext(member['tenant_id'],str(member['user_id']),'MEMBER',membership_id=member['id'],authority_version=member['version'],identity_version=member['session_version'])
    return env,ctx


def test_internal_admission_and_provider_ceiling(internal_ai):
    env,ctx = internal_ai
    with tenant_scope(ctx), database.db() as c:
        decision = entitlements.require(c,'ANALYSIS',model='test-model')
        assert decision.mode == 'INTERNAL'
        entitlements.reserve_provider(c,decision)
        entitlements.reserve_provider(c,decision)
        with pytest.raises(entitlements.CapabilityDeniedError,match='PROVIDER_BUDGET_UNAVAILABLE'):
            entitlements.require(c,'ANALYSIS')
        assert entitlements.require(c,'READ').mode == 'READ'
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_grants').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM billing_invoices').fetchone()[0] == 0


def test_internal_access_removed_with_owner_authority(internal_ai):
    env,ctx = internal_ai
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE users SET state='DISABLED' WHERE id=(SELECT user_id FROM memberships WHERE role='OWNER')")
    with tenant_scope(ctx),database.db() as c:
        with pytest.raises(entitlements.CapabilityDeniedError,match='ACTIVE_TERM_REQUIRED'):
            entitlements.require(c,'ANALYSIS')
        with pytest.raises(entitlements.CapabilityDeniedError,match='ACCESS_WINDOW_EXPIRED'):
            entitlements.require(c,'READ')


def test_runtime_cannot_issue_internal_snapshot(internal_ai):
    env,ctx = internal_ai
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT INSERT ON tenant_entitlement_snapshots TO pilot_runtime')
    with tenant_scope(ctx),psycopg.connect(env.runtime_url) as c:
        apply_connection_context(c)
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) VALUES(%s,%s,'INTERNAL','INTERNAL','forged',now(),now()+interval '1 day',now()+interval '1 day',2,5,2,0,12000)",(uuid4(),ctx.tenant_id))


def test_provisioning_is_bounded_and_cannot_repeat(internal_env,monkeypatch):  # noqa: F811
    env,_ = internal_env
    run()
    monkeypatch.setattr(bootstrap,'settings',database.settings)
    result = bootstrap.bootstrap_internal_ai('superadmin',reason='isolated test authorization',attempts=2,days=1)
    assert result['provider_attempts'] == 2
    with pytest.raises(ValueError,match='already issued'):
        bootstrap.bootstrap_internal_ai('superadmin',reason='cannot refill the cap',attempts=2,days=1)
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_grants').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM billing_invoices').fetchone()[0] == 0
        assert c.execute("SELECT payer,max_provider_attempts FROM tenant_provider_budgets").fetchone() == ('INTERNAL',2)


def test_internal_analysis_queues_without_customer_credit(internal_ai,monkeypatch):
    env,ctx = internal_ai
    monkeypatch.setattr(jobs,'settings',database.settings)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
        c.execute('GRANT INSERT ON jobs,job_outbox,usage_input_revisions,usage_operations,usage_request_keys TO pilot_runtime')
        c.execute('GRANT UPDATE(inventory_version) ON tenants TO pilot_runtime')
        c.execute('GRANT UPDATE ON usage_input_revisions TO pilot_runtime')
        c.execute("INSERT INTO customer_sessions(id,tenant_id) VALUES('internal-session',%s)",(ctx.tenant_id,))
        c.execute("INSERT INTO tickets(id,tenant_id,session_id,assigned_sale) VALUES('internal-ticket',%s,'internal-session','old-sale')",(ctx.tenant_id,))
        c.execute("INSERT INTO conversations(id,tenant_id,session_id,ticket_id) VALUES('internal-conversation',%s,'internal-session','internal-ticket')",(ctx.tenant_id,))
    request = AnalysisRequest(inquiry_external_id='internal-test',text='Find a suitable apartment',input_revision=1,inventory_version=1,policy_version=1)
    with tenant_scope(ctx),database.db() as c:
        result = usage.analyze(c,request,'internal-request',model_version='test-model',conversation_id='internal-conversation')
        assert result['payer'] == 'INTERNAL' and result['actions'] == 0
        assert usage.analyze(c,request,'internal-request',model_version='test-model',conversation_id='internal-conversation')['id'] == result['id']
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 1
        c.execute('CREATE ROLE pilot_internal_worker LOGIN NOSUPERUSER NOBYPASSRLS')
        c.execute('GRANT USAGE ON SCHEMA public TO pilot_internal_worker')
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_internal_worker')
        c.execute('GRANT UPDATE ON jobs,usage_operations,job_dispatch_directory,job_tenant_slots TO pilot_internal_worker')
        c.execute('GRANT UPDATE(id) ON conversations TO pilot_internal_worker')
        c.execute('GRANT UPDATE(resource_key) ON usage_input_revisions TO pilot_internal_worker')
        c.execute('GRANT INSERT ON usage_outputs TO pilot_internal_worker')
        c.execute('GRANT INSERT,UPDATE ON ai_quota_attempts,provider_cost_attempts TO pilot_runtime')
        c.execute("INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) VALUES(%s,'fake','test-model','USD',now(),now()+interval '1 day',100000,100000,100000,'APPROVED','isolated-test-only')",(uuid4(),))
    monkeypatch.setattr(jobs,'settings',replace(database.settings,worker_database_url=env.runtime_url.replace('pilot_runtime@','pilot_internal_worker@')))
    monkeypatch.setattr(runtime,'_db_factory',database.db)
    lease = jobs.claim()
    assert lease and jobs.ready(lease)
    with tenant_scope(jobs.actor_context(lease)):
        runtime.provider_call(lambda:SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}),provider='fake',model='test-model')
    output = {'mode':'AI','human_review_required':True,'input_revision':1,'draft':'Synthetic reviewed draft',
              'search':{'inventory_version':1,'criteria':{'hard':[]},'no_match':True,'candidates':[]}}
    assert jobs.finish(lease,result=output)['state'] == 'SUCCEEDED'
    with tenant_scope(ctx),database.db() as c:
        assert usage.get(c,result['id'])['state'] == 'COMMITTED'
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0] == 0
        assert c.execute('SELECT payer FROM provider_cost_attempts').fetchone()[0] == 'INTERNAL'
