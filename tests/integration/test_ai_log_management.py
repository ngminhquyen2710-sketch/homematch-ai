"""Real span persistence, scoped operator access and independent evidence retention."""
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import ai_diagnostics, diagnostic_scope
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_tenant_isolation import context
from tests.integration.test_workspace import (  # noqa: F401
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

REAL_SPAN = runtime.span
REAL_EMIT = runtime.emit


@pytest.fixture
def logs_env(workspace_env, monkeypatch):  # noqa: F811
    clients, env = workspace_env
    database.run_migrations(tenant_upgrade=True, target_version=35)
    monkeypatch.setattr(runtime, 'span', REAL_SPAN)
    monkeypatch.setattr(runtime, 'emit', REAL_EMIT)
    monkeypatch.setattr(runtime, '_db_factory', database.db)
    monkeypatch.setattr(ai_diagnostics, 'settings', database.settings)
    monkeypatch.setattr(diagnostic_scope, 'settings', database.settings)
    monkeypatch.setenv('APP_ENV', database.settings.app_env)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ai_log_policies,ai_log_changes,provider_cost_attempts TO pilot_runtime')
        c.execute('GRANT INSERT ON ai_diagnostic_access TO pilot_runtime')
        c.execute('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO pilot_runtime')
        for agency in (AGENCY_A, AGENCY_B):
            c.execute('INSERT INTO ai_log_policies(tenant_id) VALUES(%s)', (agency.tenant_id,))
    yield clients, env
    assert runtime.flush()


def recorded(agency):
    with tenant_scope(context(agency)):
        with runtime.span('test.analysis', {'text':'SECRET CUSTOMER TEXT','job_id':'synthetic-job'}, service='worker'):
            identifier = runtime.current_trace()
            with runtime.span('provider.synthetic', {'model':'synthetic-model'}, service='sale-ai'):
                pass
    assert runtime.flush()
    return identifier


def test_private_retention_covers_log_configuration_and_immutable_history(logs_env):
    _, env = logs_env
    database.run_migrations(tenant_upgrade=True, target_version=36)
    with psycopg.connect(env.admin_url) as c:
        for agency in (AGENCY_A, AGENCY_B):
            c.execute("INSERT INTO ai_log_changes(tenant_id,actor_id,action,reason,detail) VALUES(%s,'test','SETTINGS','test','{}')", (agency.tenant_id,))
        owner = c.execute("SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid='retention_command(text,jsonb)'::regprocedure").fetchone()[0]
        c.execute(psycopg.sql.SQL('SET LOCAL ROLE {}').format(psycopg.sql.Identifier(owner)))
        c.execute("SELECT set_config('app.retention_internal','verified',true),set_config('app.tenant_id',%s,true)", (str(AGENCY_A.tenant_id),))
        assert c.execute('DELETE FROM ai_log_changes RETURNING tenant_id').fetchall() == [(AGENCY_A.tenant_id,)]
        assert c.execute('DELETE FROM ai_log_policies RETURNING tenant_id').fetchall() == [(AGENCY_A.tenant_id,)]
        c.execute('RESET ROLE')
        assert c.execute('SELECT tenant_id FROM ai_log_changes').fetchall() == [(AGENCY_B.tenant_id,)]
        assert c.execute('SELECT tenant_id FROM ai_log_policies').fetchall() == [(AGENCY_B.tenant_id,)]


def test_actual_span_tree_is_redacted_and_tenant_scoped(logs_env):
    clients, env = logs_env
    own, other = recorded(AGENCY_A), recorded(AGENCY_B)
    response = clients['owner-a'].get('/api/hm/workspace/ai-logs')
    assert response.status_code == 200, response.text
    assert [r['id'] for r in response.json()['items']] == [own]
    assert clients['sale-a'].get('/api/hm/workspace/ai-logs').status_code == 403
    detail = clients['owner-a'].get('/api/hm/workspace/ai-logs/traces/'+own)
    assert detail.status_code == 200, detail.text
    assert 'SECRET CUSTOMER TEXT' not in detail.text
    spans = detail.json()['spans']
    assert len(spans) == 2
    root = next(s for s in spans if s['parent_id'] is None)
    assert next(s for s in spans if s['operation']=='provider.synthetic')['parent_id'] == root['id']
    assert root['attributes']['input']['job_id'] == 'synthetic-job'
    assert clients['owner-a'].get('/api/hm/workspace/ai-logs/traces/'+other).status_code == 404
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM ai_diagnostic_access WHERE action='LOG_TRACE_VIEW'").fetchone()[0] == 1


def test_collection_setting_version_and_expiry_preserve_attempt_evidence(logs_env):
    clients, env = logs_env
    own, other = recorded(AGENCY_A), recorded(AGENCY_B)
    body = dict(version=1,collection_enabled=False,retention_days=1,payload_days=0,reason='Synthetic test')
    response = clients['owner-a'].patch('/api/hm/workspace/ai-logs/settings',json=body)
    assert response.status_code == 200, response.text
    assert clients['owner-a'].patch('/api/hm/workspace/ai-logs/settings',json=body).status_code == 409
    assert clients['sale-a'].patch('/api/hm/workspace/ai-logs/settings',json={**body,'version':2}).status_code == 403
    assert clients['owner-a'].patch('/api/hm/workspace/ai-logs/settings',json={**body,'version':2,'payload_days':2}).status_code == 422
    dropped = recorded(AGENCY_A)
    assert clients['owner-a'].get('/api/hm/workspace/ai-logs/traces/'+dropped).status_code == 404
    attempt = uuid4().hex
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE ai_traces SET started_at=now()-interval '2 days' WHERE id IN(%s,%s)",(own,other))
        c.execute("INSERT INTO ai_quota_attempts(id,day,service,trace_id,model,settings_version,state,tenant_id) VALUES(%s,current_date,'synthetic',%s,'synthetic-model',1,'SUCCEEDED',%s)",(attempt,own,AGENCY_A.tenant_id))
        before = c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0]
    expired = clients['owner-a'].post('/api/hm/workspace/ai-logs/expire',json={})
    assert expired.status_code == 200, expired.text
    assert expired.json()['traces_deleted'] == 1
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT id FROM ai_traces WHERE id=%s',(other,)).fetchone()
        assert c.execute('SELECT id FROM ai_quota_attempts WHERE id=%s',(attempt,)).fetchone()
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0] == before
        assert c.execute("SELECT action FROM ai_log_changes WHERE action='SETTINGS'").fetchone()


def test_operator_requires_mfa_explicit_scope_and_cannot_read_business(logs_env):
    clients, env = logs_env
    identifier = recorded(AGENCY_A)
    from src.core.security import digest
    token = 'operator-logs-'+uuid4().hex
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,mfa_verified_until) VALUES(%s,'operator',now()+interval '1 hour',1,now()+interval '15 minutes')",(digest(token),))
    from src.api.main import app
    operator = TestClient(app,base_url='http://localhost:3000')
    operator.cookies.set('hm_sale',token)
    operator.headers.update({'Origin':'http://localhost:3000','X-HomeMatch':'1'})
    assert operator.get('/api/hm/platform/ai-logs').status_code == 400
    path='/api/hm/platform/ai-logs?tenant_id='+str(AGENCY_A.tenant_id)
    response=operator.get(path)
    assert response.status_code == 200, response.text
    assert response.json()['items'][0]['id'] == identifier
    assert clients['owner-a'].get(path).status_code == 403
    assert operator.get('/api/hm/conversations/conversation-a').status_code in (400,404)
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE auth_sessions SET mfa_verified_until=now()-interval '1 second' WHERE token_hash=%s",(digest(token),))
    assert operator.get(path).status_code == 403


def test_worker_expiry_capability_is_not_public(logs_env):
    _, env = logs_env
    identifier = recorded(AGENCY_A)
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE ai_traces SET started_at=now()-interval '40 days' WHERE id=%s",(identifier,))
        result = c.execute('SELECT ai_logs_maintenance()').fetchone()[0]
        assert result['traces_deleted'] == 1
    with database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('SELECT ai_logs_maintenance()')


def test_fenced_api_job_records_spans_and_receipts_before_settlement(logs_env):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from src.services import api_credential_service as keys
    from src.worker import run_once
    from tests.integration.test_usage_ledger import output, submit
    clients, env = logs_env
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        token = keys.issue(c,'Synthetic trace integration',['analysis:write','jobs:read'],datetime.now(UTC)+timedelta(days=1))['key']
    with database.db() as c:
        ctx = keys.authenticate(c,SimpleNamespace(headers={'authorization':'Bearer '+token}),'analysis:write')
    operation = submit(env,ctx=ctx)
    identifier = None
    def execute(lease):
        nonlocal identifier
        identifier = runtime.current_trace()
        runtime.provider_call(lambda:SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}),provider='fake',model='synthetic-model')
        return output()
    assert run_once(handler=execute) == operation['job_id']
    assert runtime.flush()
    response = clients['owner-a'].get('/api/hm/workspace/ai-logs/traces/'+identifier)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['trace']['outcome'] == 'COMPLETED'
    assert len(data['spans']) == 2
    assert data['receipts'][0]['cost_coverage'] == 'KNOWN'
    assert data['receipts'][0]['actual_cost_microunits'] == 14
    assert data['receipts'][0]['job_id'] == str(operation['job_id'])
    activity = clients['owner-a'].get('/api/hm/workspace/ai-activity/'+str(operation['id']))
    assert activity.status_code == 200, activity.text
    assert activity.json()['attempts'][0]['trace_id'] == identifier
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT state FROM jobs WHERE id=%s',(operation['job_id'],)).fetchone()[0] == 'SUCCEEDED'
        c.execute("UPDATE ai_traces SET started_at=now()-interval '100 days' WHERE id=%s",(identifier,))
        assert c.execute('SELECT ai_logs_maintenance()').fetchone()[0]['traces_deleted'] == 1
        assert c.execute('SELECT count(*) FROM provider_cost_attempts').fetchone()[0] == 1


def test_legacy_tenant_extraction_cannot_bypass_credits(logs_env):
    clients, env = logs_env
    response = clients['sale-a'].post('/api/hm/tickets/ticket-a/extract',json={'version':1,'text':'Synthetic housing requirements'})
    assert response.status_code == 409, response.text
    assert 'credit reservation' in response.text
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM ai_quota_attempts').fetchone()[0] == 0


def test_admin_without_billing_permission_can_manage_logs(logs_env):
    clients, env = logs_env
    from src.core.security import digest
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET role='ADMIN',billing_manage=false,version=version+1 WHERE legacy_sale_id='sale-a'")
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,selected_membership_id,membership_version) SELECT %s,'sale-a',now()+interval '1 hour',u.session_version,m.id,m.version FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.legacy_sale_id='sale-a'",(digest('logs-admin-only'),))
    clients['sale-a'].cookies.set('hm_sale','logs-admin-only')
    response = clients['sale-a'].patch('/api/hm/workspace/ai-logs/settings',json=dict(version=1,collection_enabled=True,retention_days=14,payload_days=7,reason='Admin config without billing'))
    assert response.status_code == 200, response.text


def test_tenant_highlights_have_no_hidden_provider_dispatch(logs_env, monkeypatch):
    from unittest.mock import Mock

    from ai import highlights
    dispatch = Mock(side_effect=AssertionError('Free matching must not call a provider'))
    monkeypatch.setattr(highlights,'get_llm',dispatch)
    monkeypatch.setattr(highlights,'llm_available',lambda:True)
    with tenant_scope(context(AGENCY_A)):
        result = highlights.highlights_for([{'id':'synthetic-unit','description':'A quiet property near a public park.'}])
    assert result['synthetic-unit']
    dispatch.assert_not_called()
