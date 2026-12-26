"""Real scoped credential lifecycle using synthetic tenants and runtime RLS."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import api_credential_service as keys
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def credential_api(lifecycle, monkeypatch):  # noqa: F811
    clients, env, _ = lifecycle
    selected = replace(database.settings, api_key_secret='synthetic-server-hmac-secret-only-000000')
    monkeypatch.setattr(keys, 'settings', selected)
    database.run_migrations(tenant_upgrade=True, target_version=15)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT,INSERT,UPDATE ON api_credentials TO pilot_runtime')
        c.execute('GRANT SELECT,INSERT ON api_key_events TO pilot_runtime')
        c.execute('GRANT SELECT ON api_key_capacity,sandbox_allowances,tenant_public_routes TO pilot_runtime')
        for agency in (AGENCY_A,AGENCY_B):
            c.execute("INSERT INTO api_key_capacity VALUES (%s,2,'SYNTHETIC')",(agency.tenant_id,))
            c.execute("INSERT INTO sandbox_allowances(tenant_id,expires_at,max_provider_attempts,cost_ceiling_microunits) VALUES (%s,now()+interval '1 day',10,10000)",(agency.tenant_id,))
    return clients,env


def issue(client, scopes=None):
    return client.post('/api/hm/workspace/api-keys',json={
        'name':'Synthetic integration','scopes':scopes or ['properties:read','usage:read'],
        'expires_at':(datetime.now(UTC)+timedelta(days=1)).isoformat()})


def machine(token):
    client = TestClient(__import__('src.api.main',fromlist=['app']).app,base_url='http://localhost:3000')
    client.headers['Authorization']='Bearer '+token
    return client


def test_key_secret_is_shown_once_and_machine_ignores_dashboard_identity(credential_api):
    clients, env = credential_api
    response=issue(clients['owner-a'])
    assert response.status_code==201,response.text
    value=response.json()
    assert value['key'].startswith('hm_sbx_')
    listed=clients['owner-a'].get('/api/hm/workspace/api-keys')
    assert value['key'] not in listed.text and 'secret_digest' not in listed.text
    with machine(value['key']) as client:
        client.cookies.update(clients['owner-b'].cookies)
        client.headers['X-HomeMatch-Workspace']=str(AGENCY_B.tenant_id)
        result=client.get('/api/v1/service/health')
        assert result.status_code==200,result.text
        assert result.json()['tenant_id']==str(AGENCY_A.tenant_id)
        assert client.get('/api/hm/staff/accounts').status_code==403
        assert client.get('/api/hm/catalog/media?ids='+AGENCY_A.property_id).status_code==403
        client.headers['Origin']='http://localhost:3000'
        assert client.get('/api/v1/service/health').status_code==403
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM api_key_events WHERE action=\'AUTHENTICATED\'').fetchone()[0]==1
        assert c.execute('SELECT secret_digest FROM api_credentials').fetchone()[0]!=value['key']


def test_key_scope_runtime_isolation_and_cached_revocation(credential_api):
    clients,env=credential_api
    value=issue(clients['owner-a']).json()
    with machine(value['key']) as client,database.db() as c:
        ctx=keys.authenticate(c,client,'properties:read')
    with tenant_scope(ctx),database.db() as c:
        ids={r['id'] for r in c.execute('SELECT id FROM properties').fetchall()}
        assert AGENCY_A.property_id in ids and AGENCY_B.property_id not in ids
        assert c.execute('SELECT count(*) AS n FROM media_assets').fetchone()['n']==0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE api_credentials SET scopes=ARRAY['properties:write'] WHERE id=%s",(ctx.api_credential_id,))
    with machine(value['key']) as client,database.db() as c:
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as denied:
            keys.authenticate(c,client,'analysis:write')
        assert denied.value.status_code==403
    assert clients['owner-b'].delete('/api/hm/workspace/api-keys/'+value['credential']['id']).status_code==404
    assert clients['owner-a'].delete('/api/hm/workspace/api-keys/'+value['credential']['id']).status_code==200
    with tenant_scope(ctx),database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM properties').fetchone()['n']==0
    with machine(value['key']) as client:
        assert client.get('/api/v1/service/health').status_code==401


def test_key_expiry_environment_and_sandbox_allowance(credential_api):
    clients,env=credential_api
    value=issue(clients['owner-a']).json()
    with machine(value['key']) as client:
        with psycopg.connect(env.admin_url) as c:
            c.execute('UPDATE sandbox_allowances SET used_provider_attempts=max_provider_attempts WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
        assert client.get('/api/v1/service/health').status_code==403
        with psycopg.connect(env.admin_url) as c:
            c.execute('UPDATE sandbox_allowances SET used_provider_attempts=0 WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
            c.execute("UPDATE api_credentials SET environment='PRODUCTION' WHERE id=%s",(value['credential']['id'],))
        assert client.get('/api/v1/service/health').status_code==401
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE api_credentials SET environment='SANDBOX',expires_at=now()-interval '1 second' WHERE id=%s",(value['credential']['id'],))
        assert client.get('/api/v1/service/health').status_code==401


def test_key_capacity_race_rotation_overlap_and_permissions(credential_api):
    clients,env=credential_api
    assert issue(clients['sale-a']).status_code==403
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE api_key_capacity SET capacity=1 WHERE tenant_id=%s',(AGENCY_A.tenant_id,))
    def create():
        with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
            try:
                return keys.issue(c,'Concurrent',['usage:read'],datetime.now(UTC)+timedelta(days=1))
            except Exception as exc:
                from fastapi import HTTPException
                if isinstance(exc,HTTPException):
                    return exc.status_code
                raise
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:create(),range(2)))
    assert sum(isinstance(item,dict) for item in results)==1 and 409 in results
    first=next(item for item in results if isinstance(item,dict))
    rotation=clients['owner-a'].post('/api/hm/workspace/api-keys/'+str(first['credential']['id'])+'/rotate',json={'overlap_seconds':60})
    assert rotation.status_code==201,rotation.text
    second=rotation.json()
    for token in (first['key'],second['key']):
        with machine(token) as client:
            assert client.get('/api/v1/service/health').status_code==200
    third=clients['owner-a'].post('/api/hm/workspace/api-keys/'+second['credential']['id']+'/rotate',json={'overlap_seconds':0})
    assert third.status_code==201,third.text
    for token in (first['key'],second['key']):
        with machine(token) as client:
            assert client.get('/api/v1/service/health').status_code==401
    assert issue(clients['owner-a']).status_code==409


def test_key_rotation_race_and_disabled_tenant_recheck(credential_api):
    clients,env=credential_api
    first=issue(clients['owner-a']).json()
    def rotate():
        from uuid import UUID

        from fastapi import HTTPException
        with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
            try:
                return keys.rotate(c,UUID(first['credential']['id']),60)
            except HTTPException as exc:
                return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        values=list(pool.map(lambda _:rotate(),range(2)))
    assert sum(isinstance(value,dict) for value in values)==1 and 409 in values
    current=next(value for value in values if isinstance(value,dict))
    with machine(current['key']) as client,database.db() as c:
        ctx=keys.authenticate(c,client,'properties:read')
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s",(AGENCY_A.tenant_id,))
    with tenant_scope(ctx),database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM properties').fetchone()['n']==0
    with machine(current['key']) as client:
        assert client.get('/api/v1/service/health').status_code==401


def test_key_production_requires_entitlement_and_admin_delegation(credential_api):
    clients,env=credential_api
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET role='ADMIN',key_manage=false WHERE legacy_sale_id='sale-a'")
    from tests.integration.test_identity_lifecycle import PASSWORD
    login=clients['sale-a'].post('/api/hm/auth/login',json={'username':'sale-a@synthetic.invalid','password':PASSWORD})
    assert login.status_code==200,login.text
    assert issue(clients['sale-a']).status_code==403
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE memberships SET key_manage=true WHERE legacy_sale_id='sale-a'")
    assert clients['sale-a'].post('/api/hm/auth/login',json={'username':'sale-a@synthetic.invalid','password':PASSWORD}).status_code==200
    assert issue(clients['sale-a']).status_code==201
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenants SET environment='PRODUCTION' WHERE id=%s",(AGENCY_A.tenant_id,))
    assert issue(clients['owner-a']).status_code==409
