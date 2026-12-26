"""Real restricted-role delegation, fixed credits and fenced bot publication."""
import importlib
import re
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row

from ai_ops import runtime
from src.core import database
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from src.core.worker_context import sign_worker_context
from src.services import customer_chatbot as bot
from src.services import internal_ai_bootstrap as bootstrap
from src.services import job_service as jobs
from tests.integration.test_internal_agency_ai import internal_ai  # noqa: F401
from tests.integration.test_internal_agency_bootstrap import internal_env, pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture
def chatbot(internal_ai, monkeypatch):  # noqa: F811
    env, member = internal_ai
    selected = replace(database.settings, commercial_model='test-model')
    monkeypatch.setattr(bootstrap, 'settings', selected)
    bootstrap.grant_demo_credits('superadmin', reason='isolated demo-credit test')
    monkeypatch.setattr(bot, 'settings', selected)
    from src.api.routes import assistant
    monkeypatch.setattr(assistant, 'settings', selected)
    worker = 'chatbot_worker_' + uuid4().hex
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        c.execute(f'CREATE ROLE {worker} LOGIN NOSUPERUSER NOBYPASSRLS')
        c.execute(f'GRANT USAGE ON SCHEMA public TO {worker}')
        c.execute(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime,{worker}')
        c.execute(f'GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO pilot_runtime,{worker}')
        c.execute('GRANT EXECUTE ON FUNCTION customer_chatbot_delegate(text),customer_chatbot_authority(text) TO pilot_runtime')
        c.execute(f'GRANT EXECUTE ON FUNCTION customer_chatbot_authority(text) TO {worker}')
        c.execute('GRANT INSERT ON jobs,job_outbox,usage_input_revisions,usage_operations,usage_request_keys,messages,conversation_events TO pilot_runtime')
        c.execute('GRANT UPDATE ON conversations,usage_input_revisions,usage_grants TO pilot_runtime')
        c.execute('GRANT UPDATE(id) ON memberships TO pilot_runtime')
        c.execute('GRANT UPDATE(inventory_version) ON tenants TO pilot_runtime')
        c.execute('GRANT UPDATE(status) ON recommendation_drafts,recommendation_publications TO pilot_runtime')
        c.execute(f'GRANT UPDATE ON jobs,usage_operations,job_dispatch_directory,job_tenant_slots,conversations,usage_input_revisions TO {worker}')
        c.execute(f'GRANT INSERT ON usage_outputs,messages,conversation_events TO {worker}')
        c.execute('GRANT INSERT,UPDATE ON ai_quota_attempts,provider_cost_attempts TO pilot_runtime')
        c.execute('GRANT INSERT ON worker_dispatches TO pilot_runtime')
        c.execute("INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,chatbot_enabled,changed_by) VALUES(%s,2,'test-preset',12000,true,%s)", (member.tenant_id, member.actor_id))
        route = uuid4()
        c.execute("INSERT INTO tenant_public_routes VALUES(%s,%s,'chatbot.test','chatbot',true,true,true)", (route, member.tenant_id))
        c.execute("INSERT INTO customer_sessions(id,tenant_id) VALUES('bot-session',%s)", (member.tenant_id,))
        c.execute("INSERT INTO customer_credentials(token_hash,tenant_id,session_id,expires_at) VALUES('bot-proof',%s,'bot-session',now()+interval '1 day')", (member.tenant_id,))
        c.execute("INSERT INTO tickets(id,tenant_id,session_id) VALUES('bot-ticket',%s,'bot-session')", (member.tenant_id,))
        c.execute("INSERT INTO conversations(id,tenant_id,session_id,ticket_id) VALUES('bot-conversation',%s,'bot-session','bot-ticket')", (member.tenant_id,))
        c.execute("INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) VALUES(%s,'fake','test-model','USD',now(),now()+interval '1 day',100000,100000,100000,'APPROVED','isolated-test-only')", (uuid4(),))
    monkeypatch.setattr(jobs,'settings',replace(selected,worker_database_url=env.runtime_url.replace('pilot_runtime@',worker+'@')))
    monkeypatch.setattr(runtime,'_db_factory',database.db)
    guest = TenantContext(member.tenant_id,'bot-session','GUEST',public_route_id=route,guest_session_id='bot-session',credential_digest='bot-proof')
    database.run_migrations(tenant_upgrade=True, target_version=60)
    return env, guest, {'session_id':'bot-session','conversation_id':'bot-conversation'}


def request(chatbot, key='turn-1', text='Tìm căn hộ 2 phòng ngủ ở Hà Nội'):
    _, guest, cust = chatbot
    with tenant_scope(guest):
        return bot.submit(cust, text, key)


def answer(lease):
    with tenant_scope(jobs.actor_context(lease)):
        runtime.provider_call(lambda:SimpleNamespace(usage_metadata={'input_tokens':10,'output_tokens':2}),provider='fake',model='test-model')
    return {'reply':'Một gợi ý phù hợp để anh/chị tham khảo.', 'mode':'llm', 'units':[],
            'input_revision':1,'inventory_version':1}


def test_chatbot_shared_credit_publication_and_replay(chatbot):
    env, guest, cust = chatbot
    accepted = request(chatbot)
    assert accepted['state'] == 'RESERVED'
    assert request(chatbot)['id'] == accepted['id']
    lease = jobs.claim()
    assert jobs.ready(lease)
    assert jobs.finish(lease,result=answer(lease))['state'] == 'SUCCEEDED'
    with tenant_scope(guest):
        public = bot.status(cust, accepted['id'])
    assert public['reply'] and public['state'] == 'COMMITTED'
    assert not {'payer','actions','job_id','input_revision','inventory_version','_ai_trace_id'} & public.keys()
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT type FROM usage_credit_entries ORDER BY created_at').fetchall() == [('RESERVE',),('COMMIT',)]
        assert c.execute("SELECT count(*) FROM messages WHERE sender_role='ASSISTANT'").fetchone()[0] == 1
        assert c.execute('SELECT count(*) FROM billing_invoices').fetchone()[0] == 0
    assert request(chatbot)['id'] == accepted['id']
    with pytest.raises(HTTPException,match='IDEMPOTENCY_CONFLICT'):
        request(chatbot, text='Tìm nhà riêng')


def test_next_turn_recovers_card_ids_from_durable_assistant_payload(chatbot, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'sale_ai'))
    bridge = importlib.import_module('backend.bridge')
    request(chatbot)
    lease = jobs.claim()
    assert jobs.ready(lease)
    result = {**answer(lease), 'units': [{'id': 'legacy-unit', 'title': 'Public home'}]}
    assert jobs.finish(lease, result=result)['state'] == 'SUCCEEDED'
    request(chatbot, key='features-followup', text='Nhà này có đặc điểm chính nào?')
    followup = jobs.claim()
    body = jobs.decrypt(followup.row['encrypted_payload'])['body']
    forwarded = bridge.AssistantRequest.model_validate(body).model_dump()['messages']
    previous = [message for message in forwarded if message['role'] == 'assistant'][-1]
    assert previous['presented_unit_ids'] == ['legacy-unit']
    assert previous['text'] == result['reply']
    assert forwarded[-1]['text'] == 'Nhà này có đặc điểm chính nào?'
    assert forwarded[-1]['presented_unit_ids'] == []


@pytest.mark.parametrize('consent_text,agreed', [('ok', True), ('ok nhưng ngân sách 6 tỷ', False), ('không', False)])
def test_ai_summary_agreement_survives_sales_claim_without_repeat_confirmation(chatbot, internal_ai, consent_text, agreed):  # noqa: F811
    from src.services import conversation_service
    from src.services.ai_chat_agreement import SEARCH_CONFIRMATION, recover

    env, guest, cust = chatbot
    _, member = internal_ai
    request(chatbot, text='Synthetic needs for budget and bedrooms')
    lease = jobs.claim()
    assert jobs.ready(lease)
    result = answer(lease)
    result.update(kind='ask', criteria={'budget_max': 4_500_000_000, 'bedrooms_min': 3,
                                       'districts': ['Quận Bắc Từ Liêm'], 'districts_hard': True,
                                       'amenities': ['gần trường học']},
                  reply='Dạ em ghi nhận ngân sách tối đa 4.5 tỷ; từ 3 phòng ngủ; khu vực Bắc Từ Liêm; ưu tiên gần trường học. ' + SEARCH_CONFIRMATION)
    assert jobs.finish(lease, result=result)['state'] == 'SUCCEEDED'
    with tenant_scope(guest), database.db(write=True) as c:
        consent = conversation_service.send_message(c, cust['conversation_id'], 'CUSTOMER', None, consent_text, 'buyer-ai-agreement')
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT INSERT ON requirements,idempotency_receipts TO pilot_runtime')
        c.execute('GRANT UPDATE ON tickets,customer_sessions,feedback TO pilot_runtime')
    with tenant_scope(member), database.db(write=True) as c:
        before = conversation_service.get_conversation(c, cust['conversation_id'])
        claimed = conversation_service.claim_conversation(c, cust['conversation_id'], 'old-sale', before['version'], 'claim-ai-agreed')
        if not agreed:
            assert not claimed['requirement_version']
            assert recover(c, cust['conversation_id']) is None
            assert not c.execute('SELECT * FROM requirements WHERE session_id=%s', (cust['session_id'],)).fetchone()
            return
        assert claimed['requirement_version'] == 1
        assert recover(c, cust['conversation_id']) == 1
        requirement = c.execute('SELECT * FROM requirements WHERE session_id=%s', (cust['session_id'],)).fetchone()
        assert requirement['confirmation_source'] == 'AI_CHAT'
        assert requirement['agreement_at'] == consent['created_at']
        assert requirement['profile']['budget'] == 4_500_000_000
        assert requirement['profile']['preferences'] == ['school']
        assert 'gần trường học' in requirement['profile']['unknown']
        assert c.execute('SELECT count(*) AS n FROM requirements WHERE session_id=%s', (cust['session_id'],)).fetchone()['n'] == 1
        assert not c.execute("SELECT id FROM messages WHERE conversation_id=%s AND kind='CRITERIA_PROPOSAL'", (cust['conversation_id'],)).fetchone()


def test_private_chatbot_boundary_persists_dispatch_evidence(chatbot, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'sale_ai'))
    bridge = importlib.import_module('backend.bridge')
    server = importlib.import_module('backend.server')
    env, _, _ = chatbot
    request(chatbot)
    lease = jobs.claim()
    assert jobs.ready(lease)

    class Session:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, statement, parameters=None):
            query = re.sub(r':([a-z_]+)', r'%(\1)s', str(statement))
            cursor = self.connection.execute(query, parameters)
            return SimpleNamespace(scalar=lambda:next(iter(cursor.fetchone().values())))

        def commit(self):
            self.connection.commit()

    @contextmanager
    def session():
        with database.db() as c:
            yield Session(c)

    monkeypatch.setattr(server, 'get_session', session)
    monkeypatch.setattr(bridge, 'answer_customer', lambda messages:{'reply':'Phản hồi mẫu an toàn.', 'mode':'rule','units':[]})
    monkeypatch.setenv('HM_TENANT_ENFORCEMENT','true')
    monkeypatch.setenv('HM_SALE_AI_TOKEN','synthetic-chatbot-token')
    body={'conversation_id':'bot-conversation','messages':[{'role':'customer','text':'Tìm căn hộ 2 phòng ngủ'}]}
    with tenant_scope(jobs.actor_context(lease)):
        signed=sign_worker_context('synthetic-chatbot-token','assistant',body)
    headers={'X-Sale-AI-Token':'synthetic-chatbot-token','X-HomeMatch-Authority':signed}
    # The deployed private role needs this explicit read dependency. Fail closed
    # before dispatch when it is missing, then exercise the exact same boundary.
    with psycopg.connect(env.admin_url) as c:
        c.execute('REVOKE SELECT ON usage_input_revisions FROM pilot_runtime')
    assert TestClient(bridge.app).post('/api/ai/assistant',json=body,headers=headers).status_code == 403
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON usage_input_revisions TO pilot_runtime')
    response=TestClient(bridge.app).post('/api/ai/assistant',json=body,headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()['input_revision'] == 1
    assert jobs.finish(lease,result=response.json())['state'] == 'SUCCEEDED'
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT operation FROM worker_dispatches").fetchall() == [('assistant',)]
        assert c.execute('SELECT state FROM usage_operations').fetchone()[0] == 'RELEASED'


@pytest.mark.parametrize('takeover', ['policy','credential'])
def test_chatbot_late_output_cannot_charge_or_publish(chatbot,takeover):
    env, _, _ = chatbot
    request(chatbot)
    lease = jobs.claim()
    assert jobs.ready(lease)
    result = answer(lease)
    with psycopg.connect(env.admin_url) as c:
        if takeover == 'policy':
            c.execute("INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,chatbot_enabled,changed_by) SELECT tenant_id,3,preset_version,input_character_limit,false,changed_by FROM tenant_ai_policy_versions WHERE version=2")
        elif takeover == 'credential':
            c.execute("UPDATE customer_credentials SET expires_at=now()-interval '1 second'")
    assert jobs.finish(lease,result=result)['state'] == 'CANCELLED'
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT type FROM usage_credit_entries ORDER BY created_at').fetchall() == [('RESERVE',),('RELEASE',)]
        assert c.execute("SELECT count(*) FROM messages WHERE sender_role='ASSISTANT'").fetchone()[0] == 0


def test_chatbot_agreement_handoff_is_durable_and_free(chatbot):
    env, _, _ = chatbot
    result = request(chatbot,text='Tôi muốn đặt cọc căn này')
    assert result['handoff_required'] is True
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0] == 0
        assert c.execute('SELECT responder_mode,chatbot_handoff FROM conversations').fetchone() == ('HUMAN',True)
    assert request(chatbot,key='turn-2')['state'] == 'RESERVED'


def test_demo_grant_idempotent_and_runtime_cannot_forge(chatbot):
    env, guest, _ = chatbot
    result = bootstrap.grant_demo_credits('superadmin',reason='same explicit demo grant')
    assert result['actions'] == 100000
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM usage_grants WHERE kind='DEMO'").fetchone()[0] == 1
        grant = c.execute('SELECT tenant_id,entitlement_id,starts_at,expires_at FROM usage_grants').fetchone()
        c.execute('GRANT INSERT ON usage_grants TO pilot_runtime')
    with tenant_scope(guest),psycopg.connect(env.runtime_url) as c:
        apply_connection_context(c)
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO usage_grants(id,tenant_id,kind,entitlement_id,source_reference,actions,starts_at,expires_at) VALUES(gen_random_uuid(),%s,'DEMO',%s,'forged',100000,%s,%s)", grant)


@pytest.mark.parametrize('old_handoff', [False, True])
def test_claim_not_handoff_controls_chatbot_availability(chatbot, old_handoff):
    from src.api.routes.assistant import assistant_settings
    env, guest, cust = chatbot
    with psycopg.connect(env.admin_url) as c:
        c.execute('UPDATE conversations SET chatbot_handoff=%s', (old_handoff,))
    with tenant_scope(guest):
        assert assistant_settings(cust)['enabled'] is True
        assert assistant_settings(cust)['handoff'] is False
    with tenant_scope(guest), database.db() as c:
        assert bot.sponsor(c, cust['conversation_id']).chatbot_conversation_id == cust['conversation_id']
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tickets SET assigned_sale='old-sale' WHERE id='bot-ticket'")
    with tenant_scope(guest):
        assert assistant_settings(cust)['enabled'] is False
        assert assistant_settings(cust)['handoff'] is True
    with pytest.raises(HTTPException, match='CHATBOT_UNAVAILABLE_USE_SALE'):
        request(chatbot, key='claimed')
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tickets SET assigned_sale=NULL WHERE id='bot-ticket'")
    assert request(chatbot, key='after-unassign')['state'] == 'RESERVED'


@pytest.mark.parametrize('takeover', ['claim', 'assignment-and-reply'])
def test_accepted_chatbot_reply_finishes_after_takeover(chatbot, takeover):
    env, guest, cust = chatbot
    accepted = request(chatbot)
    lease = jobs.claim()
    assert jobs.ready(lease)
    result = answer(lease)
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tickets SET assigned_sale='old-sale' WHERE id='bot-ticket'")
        if takeover == 'assignment-and-reply':
            c.execute("UPDATE tickets SET assigned_sale='old-admin' WHERE id='bot-ticket'")
            c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,sender_sale_id,kind,text,client_message_id) VALUES('sale-takeover',%s,'bot-conversation',2,'SALE','old-admin','TEXT','Tôi sẽ hỗ trợ anh/chị','sale-takeover')", (guest.tenant_id,))
            c.execute('UPDATE conversations SET last_message_seq=2')
        else:
            c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES('claim-note',%s,'bot-conversation',2,'SYSTEM','SYSTEM','Đã tiếp nhận','claim-note')", (guest.tenant_id,))
            c.execute('UPDATE conversations SET last_message_seq=2')
    assert jobs.ready(lease)
    with pytest.raises(HTTPException, match='CHATBOT_UNAVAILABLE_USE_SALE'):
        request(chatbot, key='new-turn-after-claim')
    assert jobs.finish(lease, result=result)['state'] == 'SUCCEEDED'
    with tenant_scope(guest):
        assert bot.status(cust, accepted['id'])['reply']
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM messages WHERE sender_role='ASSISTANT'").fetchone()[0] == 1
        assert c.execute('SELECT type FROM usage_credit_entries ORDER BY created_at').fetchall() == [('RESERVE',), ('COMMIT',)]
