"""Legacy sales interaction with real RLS/queue/quota; no live provider calls."""
from dataclasses import replace

import psycopg
import pytest
from fastapi import HTTPException

from src.api.routes import sale_ai
from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import entitlement_service as entitlements
from src.services import job_service as jobs
from src.services import sales_ai_workflow as sales
from src.services import usage_service as usage
from tests.integration.test_internal_agency_ai import internal_ai  # noqa: F401
from tests.integration.test_internal_agency_bootstrap import internal_env, pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture
def sales_env(internal_ai, monkeypatch):  # noqa: F811
    env, ctx = internal_ai
    monkeypatch.setattr(sales, 'settings', replace(database.settings, commercial_model='test-model'))
    monkeypatch.setattr(sale_ai, 'settings', database.settings)
    monkeypatch.setattr(jobs, 'settings', database.settings)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime')
        c.execute('GRANT INSERT ON jobs,job_outbox,usage_operations,usage_input_revisions,usage_request_keys TO pilot_runtime')
        c.execute('GRANT UPDATE ON usage_input_revisions TO pilot_runtime')
        c.execute('GRANT UPDATE(id) ON memberships,conversations TO pilot_runtime')
        c.execute('GRANT UPDATE(inventory_version) ON tenants TO pilot_runtime')
        c.execute("INSERT INTO platform_ai_policy_versions SELECT 2,approved_models,approved_presets,max_input_characters,true,provenance,approval_reference,now() FROM platform_ai_policy_versions WHERE version=1")
        c.execute('UPDATE platform_ai_policy_current SET version=2')
        owner = c.execute("SELECT user_id FROM memberships WHERE role='OWNER'").fetchone()[0]
        c.execute("INSERT INTO tenant_ai_policy_versions SELECT tenant_id,2,enabled,preset_version,language,tone,true,allowed_project_ids,input_character_limit,%s,now() FROM tenant_ai_policy_versions WHERE version=1", (owner,))
        c.execute("INSERT INTO customer_sessions(id,tenant_id) VALUES('sales-session',%s)", (ctx.tenant_id,))
        c.execute("INSERT INTO tickets(id,tenant_id,session_id,assigned_sale) VALUES('sales-ticket',%s,'sales-session','old-sale')", (ctx.tenant_id,))
        c.execute("INSERT INTO conversations(id,tenant_id,session_id,ticket_id,last_message_seq) VALUES('sales-conversation',%s,'sales-session','sales-ticket',2)", (ctx.tenant_id,))
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES('m1',%s,'sales-conversation',1,'CUSTOMER','TEXT','Find a home under two billion','req-1')", (ctx.tenant_id,))
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,sender_sale_id,kind,text,client_message_id) VALUES('m2',%s,'sales-conversation',2,'SALE','old-sale','TEXT','I will check','req-2')", (ctx.tenant_id,))
    return env, ctx


def test_legacy_poll_find_and_sales_reply_reuse_one_durable_analysis(sales_env):
    env, ctx = sales_env
    with tenant_scope(ctx):
        first = sales.copilot('sales-conversation', {'id':'old-sale'})
        assert first['advice']['1']['status']=='pending'
        assert first['quota']['remaining']==2
        assert sales.copilot('sales-conversation', {'id':'old-sale'})['advice']==first['advice']
        assert sales.find('sales-conversation', {'id':'old-sale'})['loading'] is True
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0]==1
        assert c.execute('SELECT count(*) FROM usage_credit_entries').fetchone()[0]==0
        assert c.execute('SELECT input_revision,source_sequence,actions,prompt_version FROM usage_operations').fetchone()==(1,1,0,'sales-legacy-v1')
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,sender_sale_id,kind,text,client_message_id) VALUES('m3',%s,'sales-conversation',3,'SALE','old-sale','TEXT','Another staff reply','req-3')", (ctx.tenant_id,))
    with tenant_scope(ctx), database.db() as c:
        row = c.execute('SELECT * FROM usage_operations').fetchone()
        assert usage.revision_valid(c, row)
    with tenant_scope(ctx):
        assert sales.copilot('sales-conversation', {'id':'old-sale'})['advice']==first['advice']
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tenant_provider_budgets SET used_provider_attempts=2,reserved_cost_microunits=2000")
    with tenant_scope(ctx):
        # Exhaustion blocks new analysis, but never starts duplicate work on polling.
        replay = sales.copilot('sales-conversation', {'id':'old-sale'})
        assert replay['quota']['remaining']==0
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES('m4',%s,'sales-conversation',4,'CUSTOMER','TEXT','Need two bedrooms','req-4')", (ctx.tenant_id,))
    with tenant_scope(ctx), pytest.raises(HTTPException, match='PROVIDER_BUDGET_UNAVAILABLE'):
        sales.copilot('sales-conversation', {'id':'old-sale'})
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0]==1


def test_admin_disabled_automation_and_unassigned_conversation_cannot_admit(sales_env):
    env, ctx = sales_env
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO tenant_ai_policy_versions SELECT tenant_id,3,enabled,preset_version,language,tone,false,allowed_project_ids,input_character_limit,changed_by,now() FROM tenant_ai_policy_versions WHERE version=2")
    with tenant_scope(ctx), pytest.raises(HTTPException, match='AUTOMATIC_ANALYSIS_DISABLED'):
        sales.copilot('sales-conversation', {'id':'old-sale'})
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE tickets SET assigned_sale=NULL WHERE id='sales-ticket'")
    with tenant_scope(ctx), pytest.raises(HTTPException):
        sales.copilot('sales-conversation', {'id':'old-sale'})
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0]==0


def test_manual_sales_mode_has_no_background_spend_and_explicit_analysis_is_fenced(sales_env):
    env, ctx = sales_env
    with psycopg.connect(env.admin_url) as c:
        c.execute("INSERT INTO tenant_ai_policy_versions SELECT tenant_id,3,enabled,preset_version,language,tone,false,allowed_project_ids,input_character_limit,changed_by,now() FROM tenant_ai_policy_versions WHERE version=2")
    with tenant_scope(ctx):
        assert sales.availability()['mode'] == 'MANUAL'
        assert sales.copilot('sales-conversation', {'id':'old-sale'}, initiate=False)['advice'] == {}
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 0
    with tenant_scope(ctx):
        first = sales.copilot('sales-conversation', {'id':'old-sale'}, automatic=False)
        assert first['advice']['1']['status'] == 'pending'
        assert sales.find('sales-conversation', {'id':'old-sale'}, automatic=False)['loading']
        with database.db() as c:
            operation = c.execute('SELECT * FROM usage_operations').fetchone()
            assert operation['prompt_version'] == 'sales-manual-v1'
            assert usage.revision_valid(c, operation)
            assert entitlements.job_policy_valid(c, c.execute('SELECT * FROM jobs WHERE id=%s', (operation['job_id'],)).fetchone())
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 1
        c.execute("INSERT INTO tenant_ai_policy_versions SELECT tenant_id,4,false,preset_version,language,tone,false,allowed_project_ids,input_character_limit,changed_by,now() FROM tenant_ai_policy_versions WHERE version=3")
        c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES('manual-next',%s,'sales-conversation',3,'CUSTOMER','TEXT','A different budget','manual-next')", (ctx.tenant_id,))
    with tenant_scope(ctx), pytest.raises(HTTPException, match='AGENCY_AI_DISABLED'):
        sales.copilot('sales-conversation', {'id':'old-sale'}, automatic=False)
    with psycopg.connect(env.admin_url) as c:
        assert c.execute('SELECT count(*) FROM jobs').fetchone()[0] == 1
