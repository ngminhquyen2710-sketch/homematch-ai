"""Read state and private snapshots remain under the existing restricted tenant role."""
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row

from src.api.routes.conversations import ReadPosition, mark_conversation_read, sale_conversations, unread_summary
from src.core import database
from src.core.tenant_context import apply_connection_context, tenant_scope
from src.services.conversation_service import get_conversation
from src.services.sales_match_snapshot import attach_snapshot
from tests.integration.test_internal_agency_ai import internal_ai  # noqa: F401
from tests.integration.test_internal_agency_bootstrap import internal_env, pilot_cluster, pilot_database  # noqa: F401


def test_inbox_read_and_match_snapshot_are_isolated_under_runtime_rls(internal_ai):  # noqa: F811
    env, ctx = internal_ai
    second = uuid4()
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        c.execute('GRANT SELECT ON conversations,tickets,messages,projects,properties,criteria_proposals TO pilot_runtime')
        c.execute('GRANT UPDATE ON conversations TO pilot_runtime')
        # Agreement recovery locks the conversation and its ticket before reading proposals.
        c.execute('GRANT UPDATE(id) ON tickets TO pilot_runtime')
        c.execute('GRANT UPDATE(id) ON memberships TO pilot_runtime')
        c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,'synthetic-second','Synthetic second','SANDBOX','ACTIVE')", (second,))
        for identifier, tid, assigned in [('owned',ctx.tenant_id,'old-sale'),('foreign',second,None)]:
            c.execute('INSERT INTO customer_sessions(id,tenant_id) VALUES (%s,%s)',(identifier,tid))
            c.execute('INSERT INTO tickets(id,session_id,tenant_id,assigned_sale) VALUES (%s,%s,%s,%s)',(identifier,identifier,tid,assigned))
            c.execute("INSERT INTO conversations(id,session_id,ticket_id,tenant_id,last_message_seq) VALUES (%s,%s,%s,%s,1)",(identifier,identifier,identifier,tid))
            c.execute("INSERT INTO messages(id,conversation_id,tenant_id,seq,sender_role,kind,text,client_message_id) VALUES (%s,%s,%s,1,'CUSTOMER','TEXT',%s,%s)",(identifier,identifier,tid,'Synthetic '+identifier,identifier))
        with tenant_scope(ctx):
            apply_connection_context(c, enforce_role=False)
            c.execute("UPDATE properties SET published=true,archived=false,availability='AVAILABLE',bedrooms=2 WHERE id='legacy-unit'")
    actor = {'id':'old-sale'}
    with tenant_scope(ctx):
        assert unread_summary(actor) == {'conversations':1,'messages':1}
        assert sale_conversations(limit=50,offset=0,queue='all',actor=actor)['total'] == 1
        mark_conversation_read('owned',ReadPosition(through_seq=1),actor)
        assert unread_summary(actor)['messages'] == 0
        with pytest.raises(HTTPException):
            mark_conversation_read('foreign',ReadPosition(through_seq=1),actor)
        result=attach_snapshot({'criteria':{'budget_max':3_000_000_000,'bedrooms_min':2},'recommendations':[{'apartment':{'id':'legacy-unit'}}]},'owned',actor,1)
        assert result['recommendations'][0]['match_assessment']['percentage'] == 100
        with database.db() as c:
            public=get_conversation(c,'owned')
            assert 'sale_search_snapshot' not in public and 'sale_read_positions' not in public
            assert c.execute("SELECT id FROM conversations WHERE id='foreign'").fetchone() is None


def test_rollout_backfills_existing_forced_rls_tables_and_restores_flags(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database,'settings',replace(database.settings,tenant_enforcement=False,
        database_url=pilot_database.migration_url,migration_database_url=pilot_database.migration_url))
    database.run_migrations(target_version=9)
    with database.db() as c:
        c.execute("INSERT INTO sales(id,username,password_hash) VALUES ('s1','synthetic-sales','unused')")
        c.execute("INSERT INTO customer_sessions(id) VALUES ('history')")
        c.execute("INSERT INTO tickets(id,session_id,assigned_sale) VALUES ('history','history','s1')")
        c.execute("INSERT INTO conversations(id,session_id,ticket_id,last_message_seq,created_at) VALUES ('history','history','history',1,now()-interval '10 days')")
        c.execute("INSERT INTO messages(id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES ('msg','history',1,'CUSTOMER','TEXT','Synthetic history','msg')")
    database.run_migrations(tenant_upgrade=True,target_version=39)
    database.run_migrations(tenant_upgrade=True)
    with psycopg.connect(pilot_database.admin_url,row_factory=dict_row) as c:
        row=c.execute("SELECT sale_read_positions,last_activity_at>created_at AS moved FROM conversations WHERE id='history'").fetchone()
        assert row['sale_read_positions']=={'s1':1} and row['moved']
        flags=c.execute("SELECT relforcerowsecurity FROM pg_class WHERE relname IN ('conversations','messages','tickets')").fetchall()
        assert len(flags)==3 and all(row['relforcerowsecurity'] for row in flags)
