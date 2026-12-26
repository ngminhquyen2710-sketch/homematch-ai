"""Runtime-role RLS/context checks through both PostgreSQL database stacks."""
import asyncio
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row
from sqlalchemy import create_engine, text

from scripts.pilot_inventory import TABLE_CLASSES
from src.core import database
from src.core.security import digest, hasher
from src.core.tenant_context import (
    TenantContext,
    apply_connection_context,
    current_tenant,
    install_sqlalchemy_context,
    tenant_scope,
)
from src.services.tenant_service import resolve_membership
from tests.fixtures.tenants import AGENCIES, AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture
def isolation_database(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database, "settings", replace(database.settings,
                        database_url=pilot_database.runtime_url,
                        migration_database_url=pilot_database.migration_url, tenant_enforcement=True))
    database.run_migrations(tenant_upgrade=True, target_version=10)
    with psycopg.connect(pilot_database.migration_url) as c:
        for agency in AGENCIES:
            c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,%s,%s,'SANDBOX','ACTIVE')",
                      (agency.tenant_id, agency.slug, agency.slug))
            c.execute("INSERT INTO users(id,password_hash,state) VALUES (%s,'synthetic-hash','ACTIVE')", (agency.owner_id,))
            c.execute("INSERT INTO memberships(id,tenant_id,user_id,role,state) VALUES (%s,%s,%s,'OWNER','ACTIVE')",
                      (agency.owner_id, agency.tenant_id, agency.owner_id))
            c.execute("INSERT INTO properties(id,tenant_id,price,area,source_provider,source_listing_id,description) "
                      "VALUES (%s,%s,1000000000,45,'synthetic',%s,%s)",
                      (agency.property_id, agency.tenant_id, agency.source_listing_id, agency.confidential_marker))
    database.run_migrations(tenant_upgrade=True, target_version=11)
    # Keep staged tenant tests on their historical cutover while including the
    # global login contract used by today's authentication code.
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute((Path(database.__file__).parent / 'migrations/056_first_login_guide.sql').read_text(encoding='utf-8'))
        c.execute('INSERT INTO schema_version VALUES (56)')
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute("GRANT USAGE ON SCHEMA public TO pilot_runtime")
        c.execute("GRANT SELECT ON tenants,users,sales,auth_sessions TO pilot_runtime")
        c.execute('GRANT UPDATE(first_login_at) ON sales TO pilot_runtime')
        for table, kind in TABLE_CLASSES.items():
            if kind in {"tenant", "guest"} and c.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]:
                c.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON {} TO pilot_runtime").format(sql.Identifier(table)))
        c.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO pilot_runtime")
    return pilot_database


def context(agency):
    return TenantContext(agency.tenant_id, str(agency.owner_id), "MEMBER", agency.owner_id)


def runtime_connection(env):
    return psycopg.connect(env.runtime_url, row_factory=dict_row)


def test_context_missing_hides_all_owned_tables_and_rejects_writes(isolation_database):
    with runtime_connection(isolation_database) as c:
        apply_connection_context(c)
        for table, kind in TABLE_CLASSES.items():
            if kind in {"tenant", "guest"} and c.execute("SELECT to_regclass(%s) AS relation", (table,)).fetchone()["relation"]:
                count = c.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(table))).fetchone()["n"]
                assert count == 0, table
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("INSERT INTO properties(id,tenant_id,price,area) VALUES ('no-context',%s,1000000000,45)",
                      (AGENCY_A.tenant_id,))


def test_context_psycopg_same_tenant_only_and_cross_writes_fail(isolation_database):
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        rows = c.execute("SELECT id,description FROM properties").fetchall()
        assert rows == [{"id": AGENCY_A.property_id, "description": AGENCY_A.confidential_marker}]
        assert c.execute("SELECT * FROM properties WHERE id=%s", (AGENCY_B.property_id,)).fetchone() is None
        assert c.execute("UPDATE properties SET title='attack' WHERE id=%s RETURNING id", (AGENCY_B.property_id,)).fetchone() is None
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("INSERT INTO properties(id,tenant_id,price,area) VALUES ('cross-write',%s,1000000000,45)", (AGENCY_B.tenant_id,))
        # RLS may reject before NOT NULL; either must deny the unowned write.
        with pytest.raises((psycopg.errors.NotNullViolation, psycopg.errors.InsufficientPrivilege)), c.transaction():
            c.execute("INSERT INTO properties(id,price,area) VALUES ('unowned',1000000000,45)")
        assert c.execute("SELECT attnotnull FROM pg_attribute WHERE attrelid='properties'::regclass "
                         "AND attname='tenant_id'").fetchone()["attnotnull"]


def test_context_connection_reuse_resets_after_commit_and_rollback(isolation_database):
    with runtime_connection(isolation_database) as c:
        with tenant_scope(context(AGENCY_A)):
            apply_connection_context(c)
            assert c.execute("SELECT description FROM properties").fetchone()["description"] == AGENCY_A.confidential_marker
            c.commit()
        apply_connection_context(c)
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()["n"] == 0
        c.rollback()
        with tenant_scope(context(AGENCY_B)):
            apply_connection_context(c)
            assert c.execute("SELECT description FROM properties").fetchone()["description"] == AGENCY_B.confidential_marker
            c.rollback()
        apply_connection_context(c)
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()["n"] == 0


def test_context_force_rls_and_runtime_identity_guard(isolation_database):
    with psycopg.connect(isolation_database.migration_url, row_factory=dict_row) as c:
        # FORCE RLS protects even the table owner in the absence of context.
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()["n"] == 0
        with pytest.raises(PermissionError, match="must not own"):
            apply_connection_context(c)
    with psycopg.connect(isolation_database.admin_url, row_factory=dict_row) as c:
        with pytest.raises(PermissionError, match="must not own"):
            apply_connection_context(c)
    with psycopg.connect(isolation_database.runtime_url, autocommit=True) as c:
        with pytest.raises(ValueError, match="never autocommit"):
            apply_connection_context(c)


def test_context_membership_selector_is_not_authority(isolation_database):
    with runtime_connection(isolation_database) as c:
        chosen = resolve_membership(c, AGENCY_A.owner_id, AGENCY_A.tenant_id)
        assert chosen == context(AGENCY_A)
        assert c.execute("SELECT count(*) AS n FROM memberships").fetchone()["n"] == 0
        with pytest.raises(HTTPException) as denied:
            resolve_membership(c, AGENCY_A.owner_id, AGENCY_B.tenant_id)
        assert denied.value.status_code == 404
    with tenant_scope(chosen), database.db() as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s", (AGENCY_A.owner_id,))
    with runtime_connection(isolation_database) as c:
        with pytest.raises(HTTPException):
            resolve_membership(c, AGENCY_A.owner_id, AGENCY_A.tenant_id)


def test_context_nested_scope_and_exceptions_restore_authority():
    assert current_tenant() is None
    with tenant_scope(context(AGENCY_A)):
        with tenant_scope(context(AGENCY_A)):
            assert current_tenant() == context(AGENCY_A)
        with pytest.raises(ValueError, match="Cannot switch"):
            with tenant_scope(context(AGENCY_B)):
                pytest.fail("Cross-tenant nesting must not execute")
    assert current_tenant() is None
    with pytest.raises(RuntimeError):
        with tenant_scope(context(AGENCY_A)):
            raise RuntimeError("Rollback")
    assert current_tenant() is None


def test_context_async_tasks_do_not_share_authority():
    async def task(agency):
        with tenant_scope(context(agency)):
            await asyncio.sleep(0)
            assert current_tenant() == context(agency)
            # asyncio.to_thread explicitly propagates context for DB work.
            assert await asyncio.to_thread(current_tenant) == context(agency)

    async def together():
        await asyncio.gather(task(AGENCY_A), task(AGENCY_B))

    asyncio.run(together())
    assert current_tenant() is None


def test_context_sqlalchemy_pool_reuse_isolated_after_exception(isolation_database):
    engine = create_engine(isolation_database.runtime_url.replace("postgresql://", "postgresql+psycopg://"),
                           pool_size=1, max_overflow=0)
    install_sqlalchemy_context(engine)
    try:
        with tenant_scope(context(AGENCY_A)), engine.begin() as c:
            pid = c.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert c.execute(text("SELECT description FROM properties")).scalar_one() == AGENCY_A.confidential_marker
        with engine.begin() as c:
            assert c.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
            assert c.execute(text("SELECT count(*) FROM properties")).scalar_one() == 0
        with pytest.raises(RuntimeError):
            with tenant_scope(context(AGENCY_A)), engine.begin() as c:
                assert c.execute(text("SELECT description FROM properties")).scalar_one() == AGENCY_A.confidential_marker
                raise RuntimeError("Discard transaction")
        with tenant_scope(context(AGENCY_B)), engine.begin() as c:
            assert c.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
            assert c.execute(text("SELECT description FROM properties")).scalar_one() == AGENCY_B.confidential_marker
    finally:
        engine.dispose()


@pytest.fixture
def business_api(isolation_database, monkeypatch):
    from src.api import main
    from src.api.routes import auth, staff

    monkeypatch.setattr(main, 'settings', database.settings)
    monkeypatch.setattr(auth, 'settings', database.settings)
    monkeypatch.setattr(staff, 'refresh_property_index', lambda identifier: None)
    database.run_migrations(tenant_upgrade=True, target_version=12)
    # Current HTTP handlers need the additive inbox columns. Apply only that
    # migration, preserving this fixture's pre-billing tenant contracts. The
    # migration's version record lets later fixture upgrades skip it safely.
    with psycopg.connect(isolation_database.migration_url) as c:
        c.execute((Path(database.__file__).parent / 'migrations/040_sales_inbox_match_snapshots.sql')
                  .read_text(encoding='utf-8'), prepare=False)
        for name in ('043_consultation_workflow.sql','045_consultation_sharing.sql','046_consultation_followups.sql','047_consultation_outcomes.sql','048_consultation_inventory_dependencies.sql','052_inventory_freshness.sql','053_consultation_origin.sql'):
            c.execute((Path(database.__file__).parent / 'migrations' / name).read_text(encoding='utf-8'), prepare=False)
            c.execute('INSERT INTO schema_version VALUES(%s) ON CONFLICT DO NOTHING', (int(name[:3]),))
    credentials = {}
    with psycopg.connect(isolation_database.admin_url) as c:
        c.execute("GRANT INSERT ON sales,users TO pilot_runtime")
        c.execute("GRANT INSERT,UPDATE,DELETE ON auth_sessions TO pilot_runtime")
        c.execute("GRANT UPDATE(inventory_version) ON tenants TO pilot_runtime")
        for agency, label in ((AGENCY_A, 'a'), (AGENCY_B, 'b')):
            c.execute("INSERT INTO inventory_state(tenant_id,singleton) VALUES (%s,1)", (agency.tenant_id,))
            c.execute("UPDATE users SET verified_email=%s WHERE id=%s", (f'owner-{label}@synthetic.invalid', agency.owner_id))
            for role in ('owner', 'sale'):
                legacy_id = f'{role}-{label}'
                user_id = agency.owner_id if role == 'owner' else uuid4()
                membership_id = agency.owner_id if role == 'owner' else uuid4()
                c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,%s)",
                          (legacy_id, legacy_id, hasher.hash('synthetic-password-only'), 'ADMIN' if role == 'owner' else 'SALE'))
                if role == 'owner':
                    c.execute("UPDATE users SET legacy_sale_id=%s WHERE id=%s", (legacy_id, user_id))
                    c.execute("UPDATE memberships SET legacy_sale_id=%s WHERE id=%s", (legacy_id, membership_id))
                else:
                    c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES (%s,%s,'synthetic','ACTIVE')", (user_id, legacy_id))
                    c.execute("INSERT INTO memberships(id,tenant_id,user_id,legacy_sale_id,role,state,sales_capability) "
                              "VALUES (%s,%s,%s,%s,'SALE','ACTIVE',true)", (membership_id, agency.tenant_id, user_id, legacy_id))
                token = 'synthetic-session-' + legacy_id
                c.execute("INSERT INTO auth_sessions(token_hash,sale_id,expires_at,selected_membership_id,membership_version) "
                          "VALUES (%s,%s,now()+interval '1 hour',%s,1)", (digest(token), legacy_id, membership_id))
                credentials[legacy_id] = token
            c.execute("INSERT INTO customer_sessions(id,tenant_id,intake) VALUES (%s,%s,%s)",
                      (f'session-{label}', agency.tenant_id, agency.confidential_marker))
            c.execute("INSERT INTO requirements(session_id,tenant_id,version,profile,confirmed_by,confirmation_note) "
                      "VALUES (%s,%s,1,'{\"budget\":4000000000,\"bedrooms\":2}',%s,'Synthetic')",
                      (f'session-{label}', agency.tenant_id, f'sale-{label}'))
            c.execute("INSERT INTO tickets(id,tenant_id,session_id,assigned_sale,requirement_version) VALUES (%s,%s,%s,%s,1)",
                      (f'ticket-{label}', agency.tenant_id, f'session-{label}', f'sale-{label}'))
            c.execute("INSERT INTO conversations(id,tenant_id,session_id,ticket_id) VALUES (%s,%s,%s,%s)",
                      (f'conversation-{label}', agency.tenant_id, f'session-{label}', f'ticket-{label}'))
            c.execute("INSERT INTO assistant_runs(id,tenant_id,conversation_id,requested_by_sale_id,idempotency_key) "
                      "VALUES (%s,%s,%s,%s,%s)", (f'run-{label}', agency.tenant_id, f'conversation-{label}', f'sale-{label}', 'same-request'))
            c.execute("INSERT INTO recommendation_drafts(id,tenant_id,run_id,ticket_id) VALUES (%s,%s,%s,%s)",
                      (f'draft-{label}', agency.tenant_id, f'run-{label}', f'ticket-{label}'))
            c.execute("INSERT INTO recommendation_publications(id,tenant_id,conversation_id,draft_id,approved_by_sale_id) "
                      "VALUES (%s,%s,%s,%s,%s)", (f'publication-{label}', agency.tenant_id, f'conversation-{label}', f'draft-{label}', f'sale-{label}'))
    clients = {}
    for name, token in credentials.items():
        client = TestClient(main.app, base_url='http://localhost:3000')
        client.headers.update({'Origin': 'http://localhost:3000', 'X-HomeMatch': '1'})
        client.cookies.set('hm_sale', token, domain='localhost.local', path='/api/hm')
        clients[name] = client
    try:
        yield clients
    finally:
        for client in clients.values():
            client.close()


def test_business_accounts_and_cross_tenant_guesses(business_api):
    owner, sale = business_api['owner-a'], business_api['sale-a']
    result = owner.get('/api/hm/staff/accounts')
    assert result.status_code == 200, result.text
    assert {item['id'] for item in result.json()['items']} == {'owner-a', 'sale-a'}
    for route in ('/api/hm/staff/conversations/conversation-b', '/api/hm/catalog/properties/' + AGENCY_B.property_id):
        assert owner.get(route).status_code == 404, route
    assert sale.get('/api/hm/conversations/conversation-a').status_code == 200
    assert sale.get('/api/hm/conversations/conversation-b').status_code == 404
    assert sale.get('/api/hm/conversations/conversation-b/drafts/draft-b').status_code == 404
    forged = owner.get('/api/hm/staff/accounts', headers={'X-HomeMatch-Workspace': str(AGENCY_B.tenant_id)})
    assert forged.status_code == 404
    assert AGENCY_B.confidential_marker not in result.text


def test_business_context_insert_and_local_inventory_invalidation(business_api):
    owner = business_api['owner-a']
    result = owner.post('/api/hm/staff/projects', json={
        'id': 'new-project-a', 'version': 0, 'name': 'Synthetic project', 'district': 'Synthetic',
        'developer': 'Synthetic', 'legal_status': 'Synthetic', 'description': 'Synthetic', 'published': True,
    })
    assert result.status_code == 201, result.text
    assert result.json()['tenant_id'] == str(AGENCY_A.tenant_id)
    with tenant_scope(context(AGENCY_B)), database.db() as c:
        assert c.execute("SELECT version FROM inventory_state").fetchone()['version'] == 1
        assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-b'").fetchone()['status'] == 'CURRENT'
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT version FROM inventory_state").fetchone()['version'] == 2
        assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-a'").fetchone()['status'] == 'WITHDRAWN'
    result = owner.put('/api/hm/staff/projects/new-project-a', json={
        'id': 'new-project-a', 'version': 0, 'name': 'Stale', 'district': 'Synthetic',
        'developer': 'Synthetic', 'legal_status': 'Synthetic', 'description': 'Synthetic', 'published': True,
    })
    assert result.status_code == 409


def test_business_assignment_cannot_use_another_agencys_sale(business_api):
    result = business_api['owner-a'].post('/api/hm/staff/conversations/conversation-a/assignment',
                                        json={'version': 1, 'sale_id': 'sale-b'})
    assert result.status_code in (403, 422)
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT assigned_sale FROM tickets WHERE id='ticket-a'").fetchone()['assigned_sale'] == 'sale-a'


def test_business_last_owner_cannot_be_removed(business_api):
    result = business_api['owner-a'].patch('/api/hm/staff/accounts/owner-a',
                                         json={'version': 1, 'role': 'ADMIN', 'active': False})
    assert result.status_code == 409, result.text
    assert business_api['owner-a'].get('/api/hm/staff/accounts').status_code == 200


def test_business_membership_revocation_invalidates_cookie(business_api):
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE legacy_sale_id='sale-a'")
    assert business_api['sale-a'].get('/api/hm/conversations/conversation-a').status_code == 401


def test_business_cached_authority_cannot_read_after_revocation(business_api):
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        row = c.execute("SELECT id,user_id,version FROM memberships WHERE legacy_sale_id='sale-a'").fetchone()
    stale = TenantContext(AGENCY_A.tenant_id, str(row['user_id']), 'MEMBER', row['id'], row['version'])
    with tenant_scope(stale), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 1
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("UPDATE memberships SET state='REVOKED' WHERE id=%s", (row['id'],))
    with tenant_scope(stale), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("INSERT INTO properties(id,price,area) VALUES ('stale-authority',1000000000,45)")


def test_business_identity_version_invalidates_session_and_cached_scope(business_api, isolation_database):
    with psycopg.connect(isolation_database.admin_url) as c:
        c.execute("UPDATE users SET session_version=session_version+1 WHERE id=%s", (AGENCY_A.owner_id,))
    assert business_api['owner-a'].get('/api/hm/staff/accounts').status_code == 401
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 0
    with tenant_scope(context(AGENCY_A)), pytest.raises(HTTPException) as denied:
        with database.db(write=True):
            pytest.fail('A stale identity cannot start a business write')
    assert denied.value.status_code == 401


def test_business_owner_removal_race_preserves_one_owner(business_api):
    second_id = uuid4()
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("INSERT INTO users(id,password_hash,state,verified_email) VALUES (%s,'synthetic','ACTIVE','second@synthetic.invalid')", (second_id,))
        c.execute("INSERT INTO memberships(id,user_id,role,state) VALUES (%s,%s,'OWNER','ACTIVE')", (second_id, second_id))

    def remove(member_id):
        try:
            actor = TenantContext(AGENCY_A.tenant_id, str(member_id), 'MEMBER', member_id)
            with tenant_scope(actor), database.db() as c:
                removed = c.execute("DELETE FROM memberships WHERE id=%s RETURNING id", (member_id,)).fetchone()
            return removed is not None
        except psycopg.errors.CheckViolation:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(remove, (AGENCY_A.owner_id, second_id)))
    assert sorted(outcomes) == [False, True]
    # Membership discovery/control rows remain visible to the scoped test actor;
    # business authorization is separately invalidated if that actor lost membership.
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM memberships WHERE role='OWNER' AND state='ACTIVE'").fetchone()['n'] == 1


def test_business_staff_creation_is_scoped_and_sale_cannot_administer(business_api):
    payload = {'username': 'new-synthetic-sale', 'password': 'synthetic-password-only', 'role': 'SALE'}
    assert business_api['sale-a'].post('/api/hm/staff/accounts', json=payload).status_code == 403
    result = business_api['owner-a'].post('/api/hm/staff/accounts', json=payload)
    assert result.status_code == 201, result.text
    assert result.json()['id'] in {item['id'] for item in business_api['owner-a'].get('/api/hm/staff/accounts').json()['items']}
    assert result.json()['id'] not in {item['id'] for item in business_api['owner-b'].get('/api/hm/staff/accounts').json()['items']}


def test_business_cross_tenant_mutations_and_audit_are_hidden(business_api):
    sale = business_api['sale-a']
    paths = [
        ('/api/hm/conversations/conversation-b/claim', {'version': 1, 'idempotency_key': 'cross-claim'}),
        ('/api/hm/conversations/conversation-b/close', {'version': 1, 'idempotency_key': 'cross-close'}),
        ('/api/hm/conversations/conversation-b/messages', {'text': 'Synthetic attack', 'client_message_id': 'cross-message'}),
        ('/api/hm/conversations/conversation-b/drafts/draft-b/approve-send',
         {'version': 1, 'ticket_version': 1, 'idempotency_key': 'cross-approve'}),
        ('/api/hm/tickets/ticket-b/claim', {'version': 1}),
    ]
    for path, payload in paths:
        response = sale.post(path, json=payload)
        assert response.status_code == 404, (path, response.text)
        assert AGENCY_B.confidential_marker not in response.text
    assert sale.get('/api/hm/tickets/ticket-b').status_code == 404
    assert sale.get('/api/hm/conversations/conversation-b/messages').status_code == 404
    assert sale.get('/api/hm/conversations/conversation-b/events').status_code == 404
    with tenant_scope(context(AGENCY_B)), database.db() as c:
        assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-b'").fetchone()['status'] == 'CURRENT'
        assert c.execute("SELECT count(*) AS n FROM messages").fetchone()['n'] == 0
        assert c.execute("SELECT count(*) AS n FROM audit_events").fetchone()['n'] == 0


def test_business_explicit_sales_capability_allows_admin_assignment(business_api):
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("UPDATE memberships SET role='ADMIN',sales_capability=true WHERE legacy_sale_id='sale-a'")
    # The changed member must sign in again; the unrelated owner's session survives.
    assert business_api['sale-a'].get('/api/hm/tickets').status_code == 401
    assigned = business_api['owner-a'].post('/api/hm/staff/conversations/conversation-a/assignment',
                                          json={'version': 1, 'sale_id': 'sale-a'})
    assert assigned.status_code == 200, assigned.text
    login = business_api['sale-a'].post('/api/hm/auth/login',
                                      json={'username': 'sale-a', 'password': 'synthetic-password-only'})
    assert login.status_code == 200, login.text
    assert business_api['sale-a'].get('/api/hm/conversations/conversation-a').status_code == 200
    assert business_api['sale-a'].get('/api/hm/staff/accounts').status_code == 200
    assert business_api['sale-a'].patch('/api/hm/staff/accounts/owner-a',
                                      json={'version': 1, 'role': 'ADMIN', 'active': False}).status_code == 403
    assert business_api['owner-a'].get('/api/hm/tickets').status_code == 403
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("UPDATE memberships SET role='SALE',sales_capability=false WHERE legacy_sale_id='sale-a'")
    login = business_api['sale-a'].post('/api/hm/auth/login',
                                      json={'username': 'sale-a', 'password': 'synthetic-password-only'})
    assert login.status_code == 200, login.text
    assert business_api['sale-a'].get('/api/hm/tickets').status_code == 403


def test_business_revocation_invalidates_sqlalchemy_scope(business_api, isolation_database):
    engine = create_engine(isolation_database.runtime_url.replace('postgresql://', 'postgresql+psycopg://'),
                           pool_size=1, max_overflow=0)
    install_sqlalchemy_context(engine)
    try:
        with tenant_scope(context(AGENCY_A)), engine.begin() as c:
            assert c.execute(text('SELECT count(*) FROM properties')).scalar_one() == 1
        with psycopg.connect(isolation_database.admin_url) as c:
            c.execute('UPDATE users SET session_version=session_version+1 WHERE id=%s', (AGENCY_A.owner_id,))
        with tenant_scope(context(AGENCY_A)), engine.begin() as c:
            assert c.execute(text('SELECT count(*) FROM properties')).scalar_one() == 0
    finally:
        engine.dispose()


def test_business_no_match_approval_and_replay_remain_tenant_scoped(business_api):
    sale = business_api['sale-a']
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        c.execute("DELETE FROM recommendation_publications WHERE id='publication-a'")
        c.execute("UPDATE recommendation_drafts SET introduction='No matching synthetic listings' WHERE id='draft-a'")
    payload = {'version': 1, 'ticket_version': 1, 'idempotency_key': 'approval-replay'}
    wrong = sale.post('/api/hm/conversations/conversation-a/drafts/draft-b/approve-send', json=payload)
    assert wrong.status_code == 404, wrong.text
    approved = sale.post('/api/hm/conversations/conversation-a/drafts/draft-a/approve-send', json=payload)
    assert approved.status_code == 201, approved.text
    replay = sale.post('/api/hm/conversations/conversation-a/drafts/draft-a/approve-send', json=payload)
    assert replay.status_code == 201 and replay.json() == approved.json()
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM recommendation_publications WHERE conversation_id='conversation-a'").fetchone()['n'] == 1
        assert c.execute("SELECT snapshot FROM recommendation_publications WHERE conversation_id='conversation-a'").fetchone()['snapshot']['items'] == []
        assert c.execute("SELECT count(*) AS n FROM idempotency_receipts WHERE operation='APPROVE_SEND'").fetchone()['n'] == 1
        assert c.execute("SELECT count(*) AS n FROM conversation_events").fetchone()['n'] > 0
    with tenant_scope(context(AGENCY_B)), database.db() as c:
        assert c.execute("SELECT count(*) AS n FROM idempotency_receipts").fetchone()['n'] == 0
        assert c.execute("SELECT count(*) AS n FROM conversation_events").fetchone()['n'] == 0
        assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-b'").fetchone()['status'] == 'CURRENT'


def test_business_preserves_legacy_approval_journeys(pilot_database):  # noqa: F811
    env = dict(os.environ)
    env.update({'HM_DATABASE_URL': pilot_database.migration_url, 'HM_MIGRATION_DATABASE_URL': pilot_database.migration_url,
                'HM_TENANT_ENFORCEMENT': 'false', 'HM_DAILY_AI_CALLS': '0', 'APP_ENV': 'test',
                'DATABASE_URL': pilot_database.migration_url.replace('postgresql://', 'postgresql+psycopg://'),
                'GEMINI_API_KEY': 'synthetic-test-key', 'GOOGLE_API_KEY': 'synthetic-test-key',
                'GROQ_API_KEY': 'synthetic-test-key', 'OPENAI_API_KEY': 'synthetic-test-key', 'MISTRAL_API_KEY': 'synthetic-test-key'})
    commands = [
        [sys.executable, '-m', 'src.manage', 'migrate'],
        [sys.executable, '-c', 'from tests.fixtures.catalog import seed; seed()'],
        [sys.executable, '-m', 'pytest', 'tests/integration/test_chat_approval.py', '-q', '-p', 'no:cacheprovider'],
    ]
    for command in commands:
        completed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
        assert completed.returncode == 0, completed.stdout + completed.stderr
