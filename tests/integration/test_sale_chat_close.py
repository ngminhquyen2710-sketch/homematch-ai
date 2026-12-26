"""Chat closure receipts remain scoped to current tenant and sales ownership."""
import psycopg
import pytest
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from src.core import database
from src.core.tenant_context import tenant_scope
from src.services.conversation_service import close_conversation
from tests.integration.test_internal_agency_ai import internal_ai  # noqa: F401
from tests.integration.test_internal_agency_bootstrap import internal_env, pilot_cluster, pilot_database  # noqa: F401


def test_restricted_tenant_close_and_retry(internal_ai):  # noqa: F811
    env, member = internal_ai
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA public TO pilot_runtime')
        c.execute('GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO pilot_runtime')
        c.execute("INSERT INTO customer_sessions(id,tenant_id) VALUES('close-session',%s)", (member.tenant_id,))
        c.execute("INSERT INTO tickets(id,tenant_id,session_id,assigned_sale) VALUES('close-ticket',%s,'close-session','old-sale')", (member.tenant_id,))
        c.execute("INSERT INTO conversations(id,tenant_id,session_id,ticket_id) VALUES('close-chat',%s,'close-session','close-ticket')", (member.tenant_id,))
    with tenant_scope(member), database.db(write=True) as c:
        version = c.execute("SELECT version FROM conversations WHERE id='close-chat'").fetchone()['version']
        closed = close_conversation(c, 'close-chat', 'old-sale', version, 'retry-close')
        assert closed['status'] == 'CLOSED'
    with tenant_scope(member), database.db(write=True) as c:
        assert close_conversation(c, 'close-chat', 'old-sale', version, 'retry-close') == jsonable_encoder(closed)
        assert c.execute("SELECT count(*) AS n FROM messages WHERE conversation_id='close-chat' AND kind='SYSTEM'").fetchone()['n'] == 1
    with tenant_scope(member), database.db(write=True) as c, pytest.raises(HTTPException) as conflict:
        close_conversation(c, 'close-chat', 'old-sale', version + 1, 'retry-close')
    assert conflict.value.status_code == 409
    # Even a stored successful receipt does not grant access to another specialist.
    with tenant_scope(member), database.db(write=True) as c, pytest.raises(HTTPException) as denied:
        close_conversation(c, 'close-chat', 'old-admin', version, 'retry-close')
    assert denied.value.status_code == 403
