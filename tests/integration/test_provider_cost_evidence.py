"""Durable financial evidence with synthetic prices; no external provider calls."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import entitlement_service as entitlements
from src.services import provider_cost_service as costs
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_entitlements import (  # noqa: F401
    business_api,
    context,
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


@pytest.fixture
def cost_env(entitlement_env, monkeypatch):  # noqa: F811
    _, env, *_ = entitlement_env
    database.run_migrations(tenant_upgrade=True,target_version=20)
    now = datetime.now(UTC)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON provider_price_versions TO pilot_runtime,pilot_worker')
        c.execute('GRANT SELECT,INSERT,UPDATE ON provider_cost_attempts TO pilot_runtime,pilot_worker')
        c.execute('INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,'
            'output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) '
            "VALUES (%s,'fake','synthetic-model','USD',%s,%s,1000000,2000000,500000,'SYNTHETIC','fixture-only')",
            (uuid4(),now-timedelta(days=1),now+timedelta(days=1)))
    monkeypatch.setattr(runtime,'emit',lambda *args:None)
    monkeypatch.setattr(runtime,'_db_factory',database.db)
    return env


def call(env, response=None, fn=None):
    with tenant_scope(sale_context(env,AGENCY_A)):
        return runtime.provider_call(fn or (lambda:response),provider='fake',model='synthetic-model')


def rows(env):
    with psycopg.connect(env.admin_url,row_factory=dict_row) as c:
        return c.execute('SELECT * FROM provider_cost_attempts ORDER BY dispatched_at').fetchall()


def test_receipt_survives_dropped_diagnostics_and_duplicate_completion(cost_env):
    response=SimpleNamespace(content='synthetic',usage_metadata={'input_tokens':10,'output_tokens':2,'input_token_details':{'cache_read':4}})
    assert call(cost_env,response) is response
    row=rows(cost_env)[0]
    assert (row['cost_coverage'],row['actual_cost_microunits'],row['state'])==('KNOWN',12,'SUCCEEDED')
    with tenant_scope(sale_context(cost_env,AGENCY_A)),database.db() as c:
        assert costs.settle(c,row['id'],SimpleNamespace())['actual_cost_microunits']==12
    with psycopg.connect(cost_env.admin_url) as c:
        assert c.execute('SELECT input_tokens,output_tokens,state FROM ai_quota_attempts').fetchone()==(10,2,'SUCCEEDED')


@pytest.mark.parametrize('usage',[None,{}, {'input_tokens':True,'output_tokens':2},
    {'input_tokens':10,'output_tokens':None}, {'prompt_token_count':10,'candidates_token_count':2,'tool_use_prompt_token_count':1}])
def test_missing_or_invalid_usage_is_unknown_never_zero(cost_env,usage):
    call(cost_env,SimpleNamespace(usage_metadata=usage))
    row=rows(cost_env)[0]
    assert row['cost_coverage']=='UNKNOWN' and row['actual_cost_microunits'] is None
    assert row['ceiling_microunits']==1000


def test_provider_timeout_remains_durable_unknown(cost_env):
    def fail():
        raise TimeoutError('synthetic timeout')
    with pytest.raises(TimeoutError):
        call(cost_env,fn=fail)
    row=rows(cost_env)[0]
    assert row['state']=='UNKNOWN' and row['cost_coverage']=='UNKNOWN'
    assert row['error_category']=='TimeoutError'


def test_parse_error_keeps_raw_provider_receipt(cost_env):
    class Inner:
        def with_structured_output(self,*args,**kwargs):
            assert kwargs['include_raw'] is True
            return self
        def invoke(self,*args,**kwargs):
            return {'raw':SimpleNamespace(usage_metadata={'prompt_token_count':10,'candidates_token_count':2,'thoughts_token_count':3}),
                    'parsed':None,'parsing_error':ValueError('synthetic parse failure')}
    with tenant_scope(sale_context(cost_env,AGENCY_A)),pytest.raises(ValueError):
        runtime.ObservedModel(Inner(),'fake','synthetic-model').with_structured_output(dict).invoke([])
    row=rows(cost_env)[0]
    assert (row['state'],row['actual_cost_microunits'],row['output_tokens'])==('SUCCEEDED',20,5)


def test_no_price_rolls_back_all_admission_and_never_dispatches(cost_env):
    with psycopg.connect(cost_env.admin_url) as c:
        c.execute("UPDATE tenants SET environment='PRODUCTION' WHERE id=%s",(AGENCY_A.tenant_id,))
    production(cost_env)
    with pytest.raises(runtime.PolicyBlockedError):
        call(cost_env,fn=lambda:pytest.fail('synthetic price cannot approve production dispatch'))
    with psycopg.connect(cost_env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM ai_quota_attempts').fetchone()[0]==0
        assert c.execute('SELECT sum(used_provider_attempts) FROM tenant_provider_budgets').fetchone()[0]==0


def test_price_and_receipt_immutable_cross_tenant_hidden(cost_env):
    call(cost_env,SimpleNamespace(usage_metadata={'input_tokens':1,'output_tokens':0}))
    with tenant_scope(sale_context(cost_env,AGENCY_B)),database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM provider_cost_attempts').fetchone()['n']==0
    with psycopg.connect(cost_env.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE provider_price_versions SET input_microunits_per_million=0')
    with psycopg.connect(cost_env.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('UPDATE provider_cost_attempts SET actual_cost_microunits=0')


def test_overrun_blocks_next_dispatch_without_erasing_cost(cost_env):
    call(cost_env,SimpleNamespace(usage_metadata={'input_tokens':2000,'output_tokens':0}))
    assert rows(cost_env)[0]['ceiling_exceeded'] is True
    with pytest.raises(runtime.PolicyBlockedError):
        call(cost_env,fn=lambda:pytest.fail('dispatch after a monetary overrun'))
    assert len(rows(cost_env))==1


def test_revocation_during_call_preserves_cost_without_new_dispatch(cost_env):
    original = sale_context(cost_env,AGENCY_A)
    def revoke():
        with psycopg.connect(cost_env.admin_url) as c:
            c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s",(original.membership_id,))
        return SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2})
    with tenant_scope(original):
        runtime.provider_call(revoke,provider='fake',model='synthetic-model')
        with pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:pytest.fail('revoked authority dispatch'),provider='fake',model='synthetic-model')
    assert rows(cost_env)[0]['actual_cost_microunits']==14


def test_price_captured_at_dispatch_survives_later_price_version(cost_env):
    def change_price():
        now=datetime.now(UTC)
        with psycopg.connect(cost_env.admin_url) as c:
            c.execute('INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,'
                'output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) '
                "VALUES (%s,'fake','synthetic-model','USD',%s,%s,9000000,9000000,9000000,'SYNTHETIC','fixture-only-revision')",
                (uuid4(),now-timedelta(seconds=1),now+timedelta(days=1)))
        return SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2})
    call(cost_env,fn=change_price)
    call(cost_env,SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}))
    assert [r['actual_cost_microunits'] for r in rows(cost_env)]==[14,108]


@pytest.mark.parametrize('payer',['TENANT','PLATFORM'])
def test_approved_price_uses_server_selected_budget_and_repair_authority(cost_env,payer):
    production(cost_env)
    now=datetime.now(UTC)
    with psycopg.connect(cost_env.admin_url) as c:
        c.execute('INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,'
            'output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) '
            "VALUES (%s,'fake','synthetic-model','USD',%s,%s,1000000,2000000,500000,'APPROVED','isolated-fixture-approved-state')",
            (uuid4(),now-timedelta(seconds=1),now+timedelta(days=1)))
    ctx=sale_context(cost_env,AGENCY_A)
    identifier=uuid4()
    if payer=='PLATFORM':
        with psycopg.connect(cost_env.admin_url) as c:
            c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'OPERATOR')",(ctx.actor_id,))
            c.execute('UPDATE memberships SET personal_action_cap=0 WHERE id=%s',(ctx.membership_id,))
        ctx=entitlements.maintenance_context(sale_context(cost_env,AGENCY_A),identifier,'synthetic-maintenance-secret')
        # Trusted service-state fixture only; issuance/MFA is independently
        # tested by T11. This row is not proof of a live operator approval.
        with psycopg.connect(cost_env.admin_url) as c:
            c.execute('INSERT INTO maintenance_authorizations(id,tenant_id,membership_id,membership_version,identity_version,'
                'operator_user_id,operator_version,secret_digest,reason,operation,expires_at) '
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'synthetic repair','ANALYSIS_REPAIR',%s)",
                (identifier,ctx.tenant_id,ctx.membership_id,ctx.authority_version,ctx.identity_version,ctx.actor_id,
                 ctx.identity_version,ctx.maintenance_digest,now+timedelta(minutes=10)))
    with tenant_scope(ctx):
        runtime.provider_call(lambda:SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}),provider='fake',model='synthetic-model')
    row=rows(cost_env)[0]
    assert (row['payer'],row['actual_cost_microunits'])==(payer,14)
    with psycopg.connect(cost_env.admin_url) as c:
        actual=dict(c.execute('SELECT payer,used_provider_attempts FROM tenant_provider_budgets').fetchall())
        assert actual[payer]==1 and actual['TENANT' if payer=='PLATFORM' else 'PLATFORM']==0
        if payer=='PLATFORM':
            assert row['maintenance_id']==identifier
            assert c.execute('SELECT personal_action_cap FROM memberships WHERE id=%s',(ctx.membership_id,)).fetchone()[0]==0
            c.execute('UPDATE maintenance_authorizations SET revoked_at=now() WHERE id=%s',(identifier,))
    if payer=='PLATFORM':
        with tenant_scope(ctx),pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:pytest.fail('revoked repair dispatch'),provider='fake',model='synthetic-model')
        with tenant_scope(replace(ctx,maintenance_id=None,maintenance_digest=None)),pytest.raises(runtime.PolicyBlockedError):
            runtime.provider_call(lambda:pytest.fail('repair payer cannot be selected without grant'),provider='fake',model='synthetic-model')
