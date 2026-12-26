"""Agency public routing and buyer capabilities through actual runtime RLS."""
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from src.core import database
from src.core.security import digest
from src.core.tenant_context import tenant_scope
from src.services import public_tenant_service as public
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def public_api(lifecycle, monkeypatch):  # noqa: F811
    clients, env, _ = lifecycle
    monkeypatch.setattr(public, 'settings', database.settings)
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO customer_credentials(token_hash,tenant_id,session_id,expires_at) VALUES (%s,%s,'session-a',now()+interval '1 day')",
                  (digest('legacy-guest-token'), AGENCY_A.tenant_id))
        c.execute("UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '1 day' WHERE id='session-a'", (digest('legacy-result-token'),))
    database.run_migrations(tenant_upgrade=True, target_version=14)
    # Current consultation commands require the additive confirmation/contact contract.
    with psycopg.connect(env.migration_url) as c:
        from pathlib import Path
        migrations = Path(database.__file__).parent / 'migrations'
        for name in ('043_consultation_workflow.sql','044_consultation_feedback_authority.sql','045_consultation_sharing.sql','046_consultation_followups.sql','047_consultation_outcomes.sql','048_consultation_inventory_dependencies.sql','050_chat_consultation_followups.sql','051_result_publication_read.sql','052_inventory_freshness.sql','053_consultation_origin.sql'):
            if c.execute('SELECT version FROM schema_version WHERE version=%s', (int(name[:3]),)).fetchone():
                continue
            c.execute((migrations/name).read_text(encoding='utf-8'),prepare=False)
            c.execute('INSERT INTO schema_version VALUES(%s) ON CONFLICT DO NOTHING',(int(name[:3]),))
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON tenant_public_routes TO pilot_runtime')
        for agency in (AGENCY_A, AGENCY_B):
            c.execute("INSERT INTO tenant_public_routes(id,tenant_id,host,slug,approved,catalog_enabled,intake_enabled) "
                      "VALUES (%s,%s,'localhost',%s,true,true,true)", (uuid4(), agency.tenant_id, agency.slug))
            c.execute("UPDATE properties SET published=true,availability='AVAILABLE' WHERE tenant_id=%s", (agency.tenant_id,))
        c.execute("INSERT INTO properties(id,tenant_id,price,area,published,description) VALUES ('private-a',%s,1000000000,45,false,'PRIVATE_A_UNPUBLISHED')", (AGENCY_A.tenant_id,))
    return clients, env


def prefix(agency):
    return '/api/hm/agencies/' + agency.slug


def test_dedicated_host_restores_legacy_catalog_and_private_chat(public_api, monkeypatch):
    from src.api import main

    _, env = public_api
    with psycopg.connect(env.admin_url) as c:
        # Later policy helpers need access to their authority tables. This role
        # exists only in the isolated test cluster; RLS still limits every read.
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
        c.execute("UPDATE properties SET project_id=NULL WHERE tenant_id=%s", (AGENCY_A.tenant_id,))
        c.execute("INSERT INTO properties(id,tenant_id,price,area,published,description) VALUES ('private-standalone',%s,1000000000,45,false,'PRIVATE_STANDALONE')", (AGENCY_A.tenant_id,))
    database.run_migrations(tenant_upgrade=True, target_version=33)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
    configured = replace(database.settings, public_host_routing=True)
    monkeypatch.setattr(main, 'settings', configured)
    monkeypatch.setattr(public, 'settings', configured)
    # A shared host is ambiguous and must never guess a tenant.
    with buyer() as client:
        assert client.get('/api/hm/catalog/properties').status_code == 404
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenant_public_routes SET host='second.invalid' WHERE tenant_id=%s", (AGENCY_B.tenant_id,))
    with buyer() as first, buyer() as second:
        catalog = first.get('/api/hm/catalog/properties')
        assert catalog.status_code == 200
        assert AGENCY_A.property_id in catalog.text
        assert AGENCY_B.confidential_marker not in catalog.text
        assert 'PRIVATE_STANDALONE' not in catalog.text
        a = first.post('/api/hm/customer/session', json={})
        b = second.post('/api/hm/customer/session', json={})
        assert a.status_code == b.status_code == 201
        conversation = a.json()['conversation_id']
        assert first.post('/api/hm/conversations/' + conversation + '/messages',
                          json={'text': 'Synthetic buyer message', 'client_message_id': str(uuid4())}).status_code == 201
        assert first.get('/api/hm/conversations/' + conversation + '/messages').status_code == 200
        assert second.get('/api/hm/conversations/' + conversation + '/messages').status_code in (401, 404)
        assert first.get('/api/hm/catalog/properties', headers={'Host': 'unapproved.invalid'}).status_code == 404
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE tenant_public_routes SET approved=false WHERE tenant_id=%s', (AGENCY_A.tenant_id,))
    with buyer() as client:
        assert client.get('/api/hm/catalog/properties').status_code == 404


def test_forwarded_host_only_trusts_configured_service_dns(monkeypatch):
    from starlette.requests import Request

    configured = replace(database.settings, trusted_proxies='', trusted_proxy_hosts='web.internal')
    monkeypatch.setattr(public, 'settings', configured)
    monkeypatch.setattr(public, '_proxy_addresses', lambda host, bucket: frozenset({'10.2.3.4'}))
    def request(peer):
        return Request({'type': 'http', 'scheme': 'http', 'path': '/', 'query_string': b'',
                        'client': (peer, 123), 'headers': [(b'host', b'internal.invalid'),
                                                        (b'x-forwarded-host', b'localhost')]})
    assert public.public_host(request('10.2.3.4')) == 'localhost'
    assert public.public_host(request('10.2.3.5')) == 'internal.invalid'
    monkeypatch.setattr(public, '_proxy_addresses', lambda host, bucket: frozenset())
    assert public.public_host(request('10.2.3.4')) == 'internal.invalid'


def buyer():
    from src.api.main import app
    client = TestClient(app, base_url='http://localhost:3000')
    client.headers.update({'Origin':'http://localhost:3000', 'X-HomeMatch':'1', 'X-HomeMatch-Role':'CUSTOMER'})
    return client


def create(client, agency):
    response = client.post(prefix(agency) + '/customer/session', json={})
    assert response.status_code==201, response.text
    return response.json()


def test_explicit_new_chat_rotates_only_closed_buyer_in_current_agency(public_api):
    _, env = public_api
    with buyer() as client:
        old = create(client, AGENCY_A)
        other = create(client, AGENCY_B)
        endpoint = prefix(AGENCY_A) + '/customer/session/new'
        assert client.post(endpoint, json={}).json() == old  # Open-chat retry is safe.
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE conversations SET status='CLOSED',version=version+1 WHERE id=%s", (old['conversation_id'],))
        assert client.post(prefix(AGENCY_A)+'/customer/session', json={}).json() == old
        response = client.post(endpoint, json={})
        assert response.status_code == 201, response.text
        fresh = response.json()
        assert fresh['conversation_id'] != old['conversation_id']
        assert fresh['session_id'] != old['session_id']
        assert client.get(prefix(AGENCY_A)+'/conversations/'+fresh['conversation_id']).json()['status'] == 'OPEN'
        assert client.post(endpoint, json={}).json() == fresh
        assert client.get(prefix(AGENCY_B)+'/customer/session').json() == other
        with psycopg.connect(env.admin_url) as c:
            previous = c.execute('SELECT status,tenant_id FROM conversations WHERE id=%s', (old['conversation_id'],)).fetchone()
            assert previous == ('CLOSED', AGENCY_A.tenant_id)
            c.execute("UPDATE conversations SET status='CLOSED' WHERE id=%s", (fresh['conversation_id'],))
            c.execute('UPDATE tenant_public_routes SET intake_enabled=false WHERE tenant_id=%s', (AGENCY_A.tenant_id,))
        assert client.post(endpoint,json={}).status_code == 404


def guest_context(client, env, agency, suffix='customer/session'):
    from starlette.requests import Request
    request = Request({'type':'http','method':'GET','scheme':'http','server':('localhost',3000),
                       'path':prefix(agency)+'/'+suffix,'query_string':b'', 'client':('127.0.0.1',1),
                       'headers':[(b'host',b'localhost:3000'),(b'cookie',
                         ('; '.join(f'{key}={value}' for key,value in client.cookies.items())).encode()),
                         (b'x-homematch-role',b'CUSTOMER')]})
    with database.db() as c:
        return public.resolve_public_request(c, request, agency.slug, suffix)


def test_public_catalog_is_opt_in_and_private_inventory_is_hidden(public_api):
    _, env = public_api
    with buyer() as client:
        response = client.get(prefix(AGENCY_A)+'/catalog/properties')
        assert response.status_code==200, response.text
        assert AGENCY_A.property_id in response.text and AGENCY_B.confidential_marker not in response.text
        assert 'PRIVATE_A_UNPUBLISHED' not in response.text
        assert client.get(prefix(AGENCY_A)+'/catalog/properties/private-a').status_code==404
        assert client.get(prefix(AGENCY_A)+'/catalog/properties/'+AGENCY_B.property_id).status_code==404
        with psycopg.connect(env.admin_url) as c:
            c.execute('UPDATE tenant_public_routes SET catalog_enabled=false WHERE tenant_id=%s', (AGENCY_A.tenant_id,))
        response = client.get(prefix(AGENCY_A)+'/catalog/properties')
        assert response.status_code==200 and AGENCY_A.property_id not in response.text


def test_public_host_slug_and_header_forgery_do_not_select_an_agency(public_api, monkeypatch):
    with buyer() as client:
        assert client.get('/api/hm/agencies/not-approved/catalog/properties').status_code==404
        assert client.get(prefix(AGENCY_A)+'/catalog/properties', headers={'Host':'unapproved.invalid'}).status_code==404
        # An untrusted peer's forwarded host cannot replace its real host.
        assert client.get(prefix(AGENCY_A)+'/catalog/properties', headers={'Host':'unapproved.invalid','X-Forwarded-Host':'localhost'}).status_code==404
        response = client.get(prefix(AGENCY_A)+'/catalog/properties', headers={'X-HomeMatch-Workspace':str(AGENCY_B.tenant_id)})
        assert response.status_code==200 and AGENCY_B.property_id not in response.text
    monkeypatch.setattr(public, 'settings', replace(database.settings, trusted_proxies='127.0.0.0/8'))
    from src.api.main import app
    with TestClient(app, base_url='http://internal.invalid', client=('127.0.0.1',123)) as client:
        assert client.get(prefix(AGENCY_A)+'/catalog/properties', headers={'X-Forwarded-Host':'localhost'}).status_code==200
        assert client.get(prefix(AGENCY_A)+'/catalog/properties', headers={'X-Forwarded-Host':'localhost,other.invalid'}).status_code==404


def test_public_two_tabs_and_cookie_switching_remain_separate(public_api):
    _, env = public_api
    with buyer() as client:
        first, second = create(client, AGENCY_A), create(client, AGENCY_B)
        assert first['session_id']!=second['session_id']
        assert client.get(prefix(AGENCY_A)+'/customer/session').json()==first
        assert client.get(prefix(AGENCY_B)+'/customer/session').json()==second
        assert create(client, AGENCY_A)==first
        assert client.get(prefix(AGENCY_A)+'/conversations/'+second['conversation_id']).status_code in (401,404)
        assert client.get(prefix(AGENCY_B)+'/conversations/'+first['conversation_id']).status_code in (401,404)
        assert public.guest_cookie_name(AGENCY_A.tenant_id) in client.cookies
        assert public.guest_cookie_name(AGENCY_B.tenant_id) in client.cookies
        ctx = guest_context(client, env, AGENCY_A)
        with tenant_scope(ctx), database.db() as c:
            assert c.execute('SELECT count(*) AS n FROM customer_sessions').fetchone()['n']==1
            assert c.execute('SELECT count(*) AS n FROM memberships').fetchone()['n']==0
            assert c.execute('SELECT count(*) AS n FROM recommendation_drafts').fetchone()['n']==0
            assert c.execute('SELECT count(*) AS n FROM ai_traces').fetchone()['n']==0


def test_public_guest_discussion_preserves_reviewed_work_and_drafts_stay_private(public_api):
    _, env = public_api
    with buyer() as client:
        session = create(client, AGENCY_A)
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE customer_credentials SET session_id='session-a' WHERE session_id=%s", (session['session_id'],))
        message = client.post(prefix(AGENCY_A)+'/conversations/conversation-a/messages',
                              json={'text':'New synthetic criteria','client_message_id':'guest-a-message'})
        assert message.status_code==201, message.text
        ctx = guest_context(client, env, AGENCY_A)
        with tenant_scope(ctx), database.db() as c:
            assert c.execute('SELECT count(*) AS n FROM recommendation_drafts').fetchone()['n']==0
            assert c.execute("SELECT current_setting('app.guest_invalidation',true) AS marker").fetchone()['marker']==''
        with tenant_scope(context(AGENCY_A)), database.db() as c:
            assert c.execute("SELECT status FROM recommendation_drafts WHERE id='draft-a'").fetchone()['status']=='EDITABLE'
            assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-a'").fetchone()['status']=='CURRENT'
        with tenant_scope(context(AGENCY_B)), database.db() as c:
            assert c.execute("SELECT status FROM recommendation_drafts WHERE id='draft-b'").fetchone()['status']=='EDITABLE'
            assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-b'").fetchone()['status']=='CURRENT'


def test_public_expired_revoked_and_legacy_credentials_fail_closed(public_api):
    _, env = public_api
    with buyer() as client:
        first = create(client, AGENCY_A)
        ctx = guest_context(client, env, AGENCY_A)
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE customer_credentials SET expires_at=now()-interval '1 second' WHERE session_id=%s", (first['session_id'],))
        assert client.get(prefix(AGENCY_A)+'/customer/session').status_code==401
        with tenant_scope(ctx), database.db() as c:
            assert c.execute('SELECT count(*) AS n FROM messages').fetchone()['n']==0
        assert client.get(prefix(AGENCY_A)+'/result', headers={'Authorization':'Bearer legacy-result-token'}).status_code==404
        client.cookies.set(public.guest_cookie_name(AGENCY_A.tenant_id), 'legacy-guest-token', domain='localhost.local',path=prefix(AGENCY_A))
        assert client.get(prefix(AGENCY_A)+'/customer/session').status_code==401
        create(client, AGENCY_B)
        with psycopg.connect(env.admin_url) as c:
            c.execute('UPDATE tenant_public_routes SET approved=false WHERE tenant_id=%s', (AGENCY_B.tenant_id,))
        assert client.get(prefix(AGENCY_B)+'/customer/session').status_code==404


def test_public_result_capability_and_feedback_are_tenant_bound(public_api):
    _, env = public_api
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '1 hour' WHERE id='session-a'", (digest('new-approved-result'),))
        c.execute("UPDATE tickets SET state='RELEASED',publication='{\"items\":[],\"note\":\"Approved A only\"}' WHERE id='ticket-a'")
    with buyer() as client:
        response = client.get(prefix(AGENCY_A)+'/result',headers={'Authorization':'Bearer new-approved-result'})
        assert response.status_code==200 and response.json()['note']=='Approved A only', response.text
        assert client.get(prefix(AGENCY_B)+'/result',headers={'Authorization':'Bearer new-approved-result'}).status_code==404
        feedback = client.post(prefix(AGENCY_A)+'/feedback', headers={'Authorization':'Bearer new-approved-result'},
                               json={'kind':'CALLBACK','message':'Synthetic follow-up','phone':'0900000000'})
        assert feedback.status_code==201, feedback.text
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id='session-a'")
        assert client.get(prefix(AGENCY_A)+'/result',headers={'Authorization':'Bearer new-approved-result'}).status_code==404


def test_public_sse_replay_audience_and_revocation(public_api, monkeypatch):
    from starlette.requests import Request
    _, env = public_api
    with buyer() as client:
        first = create(client, AGENCY_A)
        response = client.post(prefix(AGENCY_A)+'/conversations/'+first['conversation_id']+'/messages',
                               json={'text':'PUBLIC_A_ONLY','client_message_id':'public-event'})
        assert response.status_code==201, response.text
        with psycopg.connect(env.admin_url) as c:
            c.execute("INSERT INTO conversation_events(tenant_id,conversation_id,audience,type,resource_id,payload) "
                      "VALUES (%s,%s,'SALE','assistant.run.updated','private','{\"marker\":\"PRIVATE_SALE_ONLY\"}')", (AGENCY_A.tenant_id,first['conversation_id']))
            c.execute("INSERT INTO conversation_events(tenant_id,conversation_id,audience,type,resource_id,payload) "
                      "VALUES (%s,'conversation-b','PUBLIC','message.created','other','{\"marker\":\"B_ONLY\"}')", (AGENCY_B.tenant_id,))
        async def revoke_after_first_batch(request):
            count = request.scope.get('test_batches',0)
            request.scope['test_batches']=count+1
            if count==1:
                with psycopg.connect(env.admin_url) as c:
                    c.execute('DELETE FROM customer_credentials WHERE session_id=%s', (first['session_id'],))
            return count>2
        monkeypatch.setattr(Request, 'is_disconnected', revoke_after_first_batch)
        response = client.get(prefix(AGENCY_A)+'/conversations/'+first['conversation_id']+'/events')
        assert response.status_code==200, response.text
        assert 'PUBLIC_A_ONLY' in response.text and 'access.revoked' in response.text
        assert 'PRIVATE_SALE_ONLY' not in response.text and 'B_ONLY' not in response.text


def test_public_same_agency_buyers_and_v1_cookie_paths_do_not_mix(public_api):
    _, env = public_api
    with buyer() as first, buyer() as second:
        a = create(first, AGENCY_A)
        b = create(second, AGENCY_A)
        assert a['session_id'] != b['session_id']
        assert first.get(prefix(AGENCY_A)+'/conversations/'+b['conversation_id']).status_code in (401,404)
        versioned = '/api/v1/agencies/'+AGENCY_B.slug+'/customer/session'
        response = first.post(versioned, json={})
        assert response.status_code==201, response.text
        assert first.get(versioned).json()==response.json()


def test_public_migration_preserves_verified_invites_and_owner_media(public_api):
    from src.services import media_service
    from tests.integration.test_identity_lifecycle import PASSWORD, fake_delivery, public_client
    clients, env = public_api
    response = clients['owner-a'].post('/api/hm/workspace/invitations',
                                      json={'email':'after-public@synthetic.invalid','role':'SALE'})
    assert response.status_code==202, response.text
    token = fake_delivery(env, 'after-public@synthetic.invalid')
    with public_client() as client:
        response = client.post('/api/hm/auth/invitation/accept', json={'token':token,'password':PASSWORD})
        assert response.status_code==200, response.text
        login = client.post('/api/hm/auth/login', json={'username':'after-public@synthetic.invalid','password':PASSWORD})
        assert login.status_code==200, login.text
        assert client.get('/api/hm/tickets').status_code==200
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE sales SET role='SALE' WHERE id='owner-a'")
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        media_service.require_active_admin(c, 'owner-a')


def test_shared_host_default_preserves_buyer_and_selected_sales_workspaces(public_api, monkeypatch):
    from src.api import main
    clients, env = public_api
    configured = replace(database.settings, public_host_routing=True, public_default_agency_slug=AGENCY_A.slug)
    monkeypatch.setattr(main, 'settings', configured)
    monkeypatch.setattr(public, 'settings', configured)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
    with buyer() as client:
        catalog = client.get('/api/hm/catalog/properties')
        assert catalog.status_code == 200, catalog.text
        assert AGENCY_A.property_id in catalog.text and AGENCY_B.property_id not in catalog.text
        assert client.get('/api/hm/capabilities').json()['agency']['slug'] == AGENCY_A.slug
        assert client.get('/api/hm/catalog/properties', headers={'Host':'unapproved.invalid'}).status_code == 404
        assert client.get(prefix(AGENCY_B)+'/capabilities').json()['agency']['slug'] == AGENCY_B.slug
        # A staff cookie in a buyer tab must not turn the public consultation into staff access.
        client.cookies.update(clients['sale-b'].cookies)
        session = client.post('/api/hm/customer/session', json={})
        assert session.status_code == 201, session.text
        conversation = session.json()['conversation_id']
        sent = client.post('/api/hm/conversations/'+conversation+'/messages',
                           json={'text':'DEFAULT_BUYER_MESSAGE', 'client_message_id':'default-buyer'})
        assert sent.status_code == 201, sent.text
        assert client.get('/api/hm/conversations/'+conversation+'/messages').status_code == 200
        inbox = clients['sale-a'].get('/api/hm/sale/conversations?queue=unassigned')
        assert inbox.status_code == 200, inbox.text
        assert conversation in inbox.text
        assert conversation not in clients['sale-b'].get('/api/hm/sale/conversations').text
    own = clients['sale-b'].get('/api/hm/conversations/conversation-b', headers={'X-HomeMatch-Role':'SALE'})
    assert own.status_code == 200, own.text
    assert clients['sale-b'].get('/api/hm/conversations/conversation-a', headers={'X-HomeMatch-Role':'SALE'}).status_code == 404
    own_catalog = clients['sale-b'].get('/api/hm/catalog/properties', headers={'X-HomeMatch-Role':'SALE'})
    assert own_catalog.status_code == 200, own_catalog.text
    assert AGENCY_B.property_id in own_catalog.text and AGENCY_A.property_id not in own_catalog.text
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE tenant_public_routes SET approved=false WHERE tenant_id=%s', (AGENCY_A.tenant_id,))
    with buyer() as client:
        assert client.get('/api/hm/catalog/properties').status_code == 404
        assert client.get(prefix(AGENCY_B)+'/catalog/properties').status_code == 200


def test_default_agency_never_guesses_a_missing_or_unapproved_slug(public_api, monkeypatch):
    from src.api import main
    configured = replace(database.settings, public_host_routing=True, public_default_agency_slug='missing-agency')
    monkeypatch.setattr(main, 'settings', configured)
    monkeypatch.setattr(public, 'settings', configured)
    with buyer() as client:
        assert client.get('/api/hm/capabilities').status_code == 404
        assert client.get(prefix(AGENCY_A)+'/capabilities').status_code == 200
