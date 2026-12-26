"""Real session contracts, compatibility permissions and scoped DEV RLS."""
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from src.core import database
from src.core.security import digest, hasher
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_identity_lifecycle import PASSWORD, lifecycle, public_client  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, isolation_database  # noqa: F401


def test_real_profile_selects_and_switches_membership_without_role_fallback(lifecycle):  # noqa: F811
    _, env, _ = lifecycle
    second = uuid4()
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO memberships(id,tenant_id,user_id,legacy_sale_id,role,state,sales_capability) VALUES (%s,%s,%s,'owner-a','SALE','ACTIVE',true)",
                  (second, AGENCY_B.tenant_id, AGENCY_A.owner_id))
    with public_client() as client:
        login = client.post('/api/hm/auth/login', json={'username':'owner-a','password':PASSWORD})
        assert login.status_code == 200, login.text
        assert login.json()['workspace_selection_required'] and login.json()['membership_id'] is None
        assert len(login.json()['memberships']) == 2
        assert client.get('/api/hm/staff/accounts').status_code == 400
        forged = client.post('/api/hm/auth/workspace', json={'membership_id':str(AGENCY_B.owner_id)})
        assert forged.status_code == 404
        response = client.post('/api/hm/auth/workspace', json={'membership_id':str(second)})
        assert response.status_code == 200, response.text
        assert response.json()['role'] == 'SALE' and response.json()['sales_capability']
        assert not response.json()['permissions']['team_write']
        assert client.get('/api/hm/auth/me').json()['membership_id'] == str(second)
        assert client.get('/api/hm/staff/accounts').status_code == 403
        response = client.post('/api/hm/auth/workspace', json={'membership_id':str(AGENCY_A.owner_id)})
        assert response.status_code == 200, response.text
        assert client.get('/api/hm/auth/me').json()['membership_role'] == 'OWNER'
        assert client.get('/api/hm/staff/accounts').status_code == 200
        with psycopg.connect(env.admin_url) as c:
            c.execute('UPDATE memberships SET sales_capability=true WHERE id=%s', (AGENCY_A.owner_id,))
        assert client.get('/api/hm/auth/me').status_code == 401


def test_legacy_member_endpoint_cannot_bypass_owner_policy(lifecycle,monkeypatch):  # noqa: F811
    _, env, _ = lifecycle
    from src.api.routes import workspace
    monkeypatch.setattr(workspace,'settings',database.settings)
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET role='ADMIN' WHERE legacy_sale_id='sale-a'")
    with public_client() as client:
        login = client.post('/api/hm/auth/login', json={'username':'sale-a','password':PASSWORD})
        assert login.status_code == 200, login.text
        profile = client.get('/api/hm/auth/me').json()
        assert profile['membership_id'] and profile['membership_role']=='ADMIN'
        assert profile['permissions']['invite'] and not profile['permissions']['team_write']
        for path in ('settings','settings/history','summary'):
            assert client.get('/api/hm/staff/ai/'+path).status_code == 403
        rows = client.get('/api/hm/staff/accounts').json()['items']
        target = next(r for r in rows if r['id']=='sale-a')
        response = client.patch('/api/hm/staff/accounts/sale-a', json={'version':target['version'],'role':'SALE','active':True})
        assert response.status_code == 403, response.text
        team = client.get('/api/hm/workspace/team')
        assert team.status_code == 200, team.text
        member = next(r for r in team.json()['items'] if r['role']=='ADMIN')
        assert not team.json()['can_write']
        body = {k:member[k] for k in ('version','role','state','billing_manage','key_manage','sales_capability','personal_action_cap')}
        assert client.patch('/api/hm/workspace/team/'+str(member['id']),json=body).status_code == 403


def test_both_member_paths_preserve_consultation_assignment(lifecycle,monkeypatch):  # noqa: F811
    _, _, _ = lifecycle
    from src.api.routes import workspace
    monkeypatch.setattr(workspace,'settings',database.settings)
    with public_client() as client:
        assert client.post('/api/hm/auth/login',json={'username':'owner-a','password':PASSWORD}).status_code == 200
        target = next(r for r in client.get('/api/hm/staff/accounts').json()['items'] if r['id']=='sale-a')
        assert client.patch('/api/hm/staff/accounts/sale-a',json={'version':target['version'],'role':'SALE','active':False}).status_code == 409
        member = next(r for r in client.get('/api/hm/workspace/team').json()['items'] if r['role']=='SALE')
        body = {k:member[k] for k in ('version','role','state','billing_manage','key_manage','sales_capability','personal_action_cap')}
        assert client.patch('/api/hm/workspace/team/'+str(member['id']),json={**body,'sales_capability':False}).status_code == 409


def test_selection_preserves_finance_only_owner_scope(lifecycle):  # noqa: F811
    _, env, _ = lifecycle
    second = uuid4()
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO memberships(id,tenant_id,user_id,legacy_sale_id,role,state) VALUES (%s,%s,%s,'owner-a','OWNER','ACTIVE')", (second,AGENCY_B.tenant_id,AGENCY_A.owner_id))
        c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s", (AGENCY_B.tenant_id,))
    with public_client() as client:
        assert client.post('/api/hm/auth/login',json={'username':'owner-a','password':PASSWORD}).status_code==200
        selected = client.post('/api/hm/auth/workspace',json={'membership_id':str(second)})
        assert selected.status_code==200, selected.text
        assert selected.json()['permissions']['billing_manage']
        assert client.get('/api/hm/auth/me').json()['membership_id']==str(second)
        assert client.get('/api/hm/staff/accounts').status_code==404


@pytest.fixture
def diagnostics_env(lifecycle, monkeypatch):  # noqa: F811
    _, env, _ = lifecycle
    from src.services import diagnostic_scope
    monkeypatch.setattr(diagnostic_scope, 'settings', database.settings)
    database.run_migrations(tenant_upgrade=True, target_version=30)
    identifier = uuid4()
    token = 'diagnostic-session-' + uuid4().hex
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON provider_cost_attempts TO pilot_runtime')
        c.execute('GRANT SELECT,INSERT ON ai_diagnostic_access,ai_quota_attempts TO pilot_runtime')
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES ('scoped-dev','scoped-dev',%s,'DEV')", (hasher.hash(PASSWORD),))
        c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES (%s,'scoped-dev',%s,'ACTIVE')", (identifier,hasher.hash(PASSWORD)))
        c.execute("INSERT INTO platform_grants(user_id,role) VALUES (%s,'DEV')", (identifier,))
        c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,user_version,mfa_verified_until) VALUES (%s,'scoped-dev',now()+interval '1 hour',1,now()+interval '10 minutes')", (digest(token),))
        for agency,label in ((AGENCY_A,'a'),(AGENCY_B,'b')):
            c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(agency.tenant_id),))
            c.execute("INSERT INTO ai_traces(id,tenant_id,service,operation,environment,outcome) VALUES (%s,%s,'synthetic','scope-check',%s,'COMPLETED')",
                      ('diagnostic-'+label,agency.tenant_id,database.settings.app_env))
            c.execute("INSERT INTO ai_spans(id,trace_id,tenant_id,service,operation,started_at,duration_ms,outcome,attributes) VALUES (%s,%s,%s,'synthetic','scope-check',now(),1,'COMPLETED','{\"text\":\"[FREE_TEXT_OMITTED]\"}')",
                      ('span-'+label,'diagnostic-'+label,agency.tenant_id))
            c.execute("INSERT INTO ai_product_events(id,tenant_id,name,source,actor_key,actor_role,dedup_key) VALUES (%s,%s,'scope-check','SYNTHETIC','synthetic','SALE',%s)",('event-'+label,agency.tenant_id,'event-'+label))
            c.execute("INSERT INTO ai_output_feedback(id,tenant_id,target_type,target_id,actor_key,actor_role,helpful) VALUES (%s,%s,'TRACE',%s,'synthetic','SALE',true)",('feedback-'+label,agency.tenant_id,'diagnostic-'+label))
            c.execute("INSERT INTO ai_quota_attempts(id,tenant_id,day,service,trace_id,model,settings_version,state) VALUES (%s,%s,current_date,'synthetic',%s,'synthetic',1,'SUCCEEDED')",
                      ('attempt-'+label,agency.tenant_id,'diagnostic-'+label))
        # Wrongly attributed ledger rows must not leak through a matching trace ID.
        c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(AGENCY_B.tenant_id),))
        c.execute("INSERT INTO ai_quota_attempts(id,tenant_id,day,service,trace_id,model,settings_version,state) VALUES ('wrong-attribution',%s,current_date,'synthetic','diagnostic-a','synthetic',1,'SUCCEEDED')", (AGENCY_B.tenant_id,))
    client = public_client()
    client.cookies.set('hm_sale',token)
    yield client,env,identifier,token
    client.close()


def test_dev_scope_reads_only_selected_diagnostics_and_exports(diagnostics_env):
    client,env,_,token = diagnostics_env
    assert client.get('/api/hm/dev/ai/scopes').status_code == 200
    assert client.get('/api/hm/dev/ai/traces').status_code == 400
    query = '?tenant_id='+str(AGENCY_A.tenant_id)
    response = client.get('/api/hm/dev/ai/traces'+query)
    assert response.status_code == 200, response.text
    assert [r['id'] for r in response.json()['items']] == ['diagnostic-a']
    assert response.json()['items'][0]['provider_attempts'] == 1
    for dataset in ('events','feedback'):
        result = client.get('/api/hm/dev/ai/'+dataset+query)
        assert result.status_code == 200, result.text
        assert len(result.json()['items']) == 1
        assert result.json()['items'][0]['tenant_id'] == str(AGENCY_A.tenant_id)
    detail = client.get('/api/hm/dev/ai/traces/diagnostic-a'+query)
    assert detail.status_code == 200, detail.text
    assert [r['id'] for r in detail.json()['attempts']] == ['attempt-a']
    assert client.get('/api/hm/dev/ai/traces/diagnostic-b'+query).status_code == 404
    assert client.get('/api/hm/dev/ai/traces?tenant_id='+str(uuid4())).status_code == 404
    summary = client.get('/api/hm/dev/ai/overview'+query)
    assert summary.status_code == 200, summary.text
    assert summary.json()['attempts']['attempts'] == 1
    exported = client.post('/api/hm/dev/ai/export'+query, json={'dataset':'traces','format':'jsonl'})
    assert exported.status_code == 200, exported.text
    assert 'diagnostic-a' in exported.text and 'diagnostic-b' not in exported.text
    assert client.get('/api/hm/staff/accounts').status_code == 403
    with psycopg.connect(env.runtime_url, row_factory=dict_row) as c:
        from src.core.tenant_context import apply_connection_context
        apply_connection_context(c)
        c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.diagnostic_session_hash',%s,true)", (str(AGENCY_A.tenant_id),digest(token)))
        assert c.execute('SELECT count(*) AS n FROM ai_traces').fetchone()['n']==1
        assert c.execute('SELECT count(*) AS n FROM conversations').fetchone()['n']==0
        assert c.execute("UPDATE ai_traces SET outcome='ERROR' RETURNING id").fetchall()==[]
        assert c.execute('DELETE FROM ai_traces RETURNING id').fetchall()==[]
        c.commit()
        apply_connection_context(c)
        assert c.execute('SELECT count(*) AS n FROM ai_traces').fetchone()['n']==0
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        targets = c.execute("SELECT target FROM ai_diagnostic_access WHERE action='TRACE_VIEW'").fetchall()
        assert any(r['target'].startswith(str(AGENCY_A.tenant_id)+':') for r in targets)


@pytest.mark.parametrize('change', ['mfa','grant','identity'])
def test_dev_diagnostic_authority_is_revocable(diagnostics_env,change):
    client,env,identifier,_ = diagnostics_env
    with psycopg.connect(env.admin_url) as c:
        if change=='mfa':
            c.execute("UPDATE auth_sessions SET mfa_verified_until=now()-interval '1 second' WHERE sale_id='scoped-dev'")
        elif change=='grant':
            c.execute('UPDATE platform_grants SET enabled=false WHERE user_id=%s',(identifier,))
        else:
            c.execute('UPDATE users SET session_version=session_version+1 WHERE id=%s',(identifier,))
    assert client.get('/api/hm/dev/ai/traces?tenant_id='+str(AGENCY_A.tenant_id)).status_code == 403
