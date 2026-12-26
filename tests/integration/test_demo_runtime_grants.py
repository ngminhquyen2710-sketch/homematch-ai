"""Demo grants must fix SQL access without bypassing tenant policies."""
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest

from src.core import database
from src.core.tenant_context import TenantContext, apply_connection_context, tenant_scope
from tests.fixtures.tenants import AGENCIES, AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401


def test_demo_grants_preserve_isolation(pilot_database, monkeypatch):  # noqa: F811
    env = pilot_database
    monkeypatch.setattr(database, 'settings', replace(database.settings,
                        database_url=env.runtime_url, migration_database_url=env.migration_url))
    database.run_migrations(tenant_upgrade=True, target_version=10)
    with psycopg.connect(env.admin_url) as c:
        c.execute('CREATE ROLE hm_api LOGIN NOSUPERUSER NOBYPASSRLS')
        c.execute('CREATE ROLE hm_sale_ai LOGIN NOSUPERUSER NOBYPASSRLS')
        c.execute('CREATE ROLE hm_ai_worker LOGIN NOSUPERUSER NOBYPASSRLS')
        for agency in AGENCIES:
            c.execute("INSERT INTO tenants(id,slug,name,environment,state) VALUES (%s,%s,%s,'SANDBOX','ACTIVE')",
                      (agency.tenant_id, agency.slug, agency.slug))
            c.execute("INSERT INTO users(id,password_hash,state) VALUES (%s,'synthetic','ACTIVE')", (agency.owner_id,))
            c.execute("INSERT INTO memberships(id,tenant_id,user_id,role,state) VALUES (%s,%s,%s,'OWNER','ACTIVE')",
                      (agency.owner_id, agency.tenant_id, agency.owner_id))
            c.execute('INSERT INTO properties(id,tenant_id,price,area,archived,published) VALUES (%s,%s,100,45,true,false)',
                      (agency.property_id, agency.tenant_id))
    database.run_migrations(tenant_upgrade=True, target_version=41)
    # Replaying the permission repair is safe, including the sequence grant.
    repair = Path('src/core/migrations/041_demo_runtime_grants.sql').read_text(encoding='utf-8')
    with psycopg.connect(env.migration_url) as c:
        c.execute(repair, prepare=False)
    with psycopg.connect(env.admin_url) as c:
        with pytest.raises(psycopg.errors.RaiseException), c.transaction():
            c.execute('ALTER ROLE hm_api BYPASSRLS')
            c.execute(repair, prepare=False)
    for role in ('hm_sale_ai', 'hm_ai_worker'):
        with psycopg.connect(env.runtime_url.replace('pilot_runtime@', role + '@')) as c:
            apply_connection_context(c)
            assert c.execute('SELECT count(*) FROM properties').fetchone()[0] == 0
            assert c.execute("SELECT has_function_privilege(current_user,'customer_chatbot_authority(text)','EXECUTE')").fetchone()[0]
    runtime = env.runtime_url.replace('pilot_runtime@', 'hm_api@')
    with psycopg.connect(runtime) as c:
        apply_connection_context(c)
        assert c.execute('SELECT count(*) FROM properties').fetchone()[0] == 0
        assert c.execute("SELECT has_sequence_privilege(current_user,'conversation_events_id_seq','USAGE')").fetchone()[0]
        assert not c.execute("SELECT has_function_privilege(current_user,'ai_logs_maintenance()','EXECUTE')").fetchone()[0]
        assert not c.execute("SELECT has_table_privilege(current_user,'platform_grants','INSERT')").fetchone()[0]
        assert c.execute("SELECT has_table_privilege(current_user,'identity_mfa','UPDATE')").fetchone()[0]
    ctx = TenantContext(AGENCY_A.tenant_id, str(AGENCY_A.owner_id), 'MEMBER', AGENCY_A.owner_id)
    with tenant_scope(ctx), psycopg.connect(runtime) as c:
        apply_connection_context(c)
        assert c.execute('SELECT id FROM properties ORDER BY id').fetchall() == [(AGENCY_A.property_id,)]
        assert c.execute('UPDATE properties SET area=46 WHERE id=%s RETURNING id',
                         (AGENCY_A.property_id,)).fetchone()[0] == AGENCY_A.property_id
        assert c.execute('UPDATE properties SET area=46 WHERE id=%s RETURNING id',
                         (AGENCY_B.property_id,)).fetchone() is None
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute('UPDATE properties SET tenant_id=%s WHERE id=%s',
                      (AGENCY_B.tenant_id, AGENCY_A.property_id))
