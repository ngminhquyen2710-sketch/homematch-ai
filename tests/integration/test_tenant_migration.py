"""Real PostgreSQL rehearsal for additive ownership; never uses shared settings."""
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from src.core import database
from tests.fixtures.tenants import AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture
def legacy_database(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database, "settings", replace(database.settings,
                        database_url=pilot_database.runtime_url,
                        migration_database_url=pilot_database.migration_url))
    database.run_migrations()
    with psycopg.connect(pilot_database.migration_url) as c:
        c.execute("INSERT INTO sales(id,username,password_hash,role) VALUES "
                  "('legacy-admin','legacy-admin','synthetic-hash','ADMIN'),"
                  "('legacy-sale','legacy-sale','synthetic-hash','SALE'),"
                  "('legacy-dev','legacy-dev','synthetic-hash','DEV')")
        c.execute("INSERT INTO projects(id,name,district,developer,legal_status,description) "
                  "VALUES ('project-old','Original','','','','')")
        c.execute("INSERT INTO properties(id,project_id,price,area,source_provider,source_listing_id) "
                  "VALUES ('property-old','project-old',1000000000,45,'synthetic','LISTING-001')")
        c.execute("INSERT INTO customer_sessions(id) VALUES ('session-old')")
        c.execute("INSERT INTO requirements(session_id,version,profile,confirmed_by,confirmation_note) "
                  "VALUES ('session-old',1,'{}','legacy-sale','Synthetic confirmed')")
        c.execute("INSERT INTO tickets(id,session_id,assigned_sale,requirement_version) "
                  "VALUES ('ticket-old','session-old','legacy-sale',1)")
        c.execute("INSERT INTO conversations(id,session_id,ticket_id,entry_unit_id) "
                  "VALUES ('conversation-old','session-old','ticket-old','property-old')")
        c.execute("INSERT INTO messages(id,conversation_id,seq,sender_role,sender_sale_id,kind,text,client_message_id) "
                  "VALUES ('message-old','conversation-old',1,'SALE','legacy-sale','TEXT','Historical author','old-client')")
        c.execute("INSERT INTO assistant_runs(id,conversation_id,requested_by_sale_id,idempotency_key) "
                  "VALUES ('run-old','conversation-old','legacy-sale','request-old')")
        c.execute("INSERT INTO recommendation_drafts(id,run_id,ticket_id) VALUES ('draft-old','run-old','ticket-old')")
        c.execute("INSERT INTO recommendation_publications(id,conversation_id,draft_id,approved_by_sale_id,snapshot) "
                  "VALUES ('publication-old','conversation-old','draft-old','legacy-sale','{\"original\":true}')")
        c.execute("UPDATE inventory_state SET version=7")
    return pilot_database


def connect(env):
    return psycopg.connect(env.migration_url, row_factory=dict_row)


def upgrade_foundation():
    database.run_migrations(tenant_upgrade=True, target_version=10)


def test_preserves_ids_authorship_publications_and_row_counts(legacy_database):
    env = legacy_database
    names = ("projects", "properties", "sales", "customer_sessions", "requirements", "tickets", "conversations",
             "messages", "assistant_runs", "recommendation_drafts", "recommendation_publications")
    with connect(env) as c:
        before = {table: c.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] for table in names}
    upgrade_foundation()
    upgrade_foundation()
    with connect(env) as c:
        after = {table: c.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] for table in names}
        assert before == after
        tenant = c.execute("SELECT * FROM tenants WHERE slug='legacy-homematch'").fetchone()
        assert tenant["state"] == "PROVISIONING" and tenant["inventory_version"] == 7
        assert c.execute("SELECT sender_sale_id FROM messages WHERE id='message-old'").fetchone()["sender_sale_id"] == "legacy-sale"
        publication = c.execute("SELECT * FROM recommendation_publications WHERE id='publication-old'").fetchone()
        assert publication["draft_id"] == "draft-old" and publication["snapshot"] == {"original": True}
        assert publication["approved_by_sale_id"] == "legacy-sale" and publication["tenant_id"] == tenant["id"]
        assert c.execute("SELECT assigned_sale FROM tickets WHERE id='ticket-old'").fetchone()["assigned_sale"] == "legacy-sale"
        members = c.execute("SELECT legacy_sale_id,role FROM memberships ORDER BY legacy_sale_id").fetchall()
        assert members == [{"legacy_sale_id": "legacy-admin", "role": "ADMIN"}, {"legacy_sale_id": "legacy-sale", "role": "SALE"}]
        assert c.execute("SELECT role FROM platform_grants").fetchone()["role"] == "DEV"
        assert c.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 3


def test_source_ids_are_tenant_local_and_cross_tenant_project_is_rejected(legacy_database):
    env = legacy_database
    upgrade_foundation()
    with connect(env) as c:
        c.execute("INSERT INTO tenants(id,slug,name,environment) VALUES (%s,%s,'Synthetic B','SANDBOX')",
                  (AGENCY_B.tenant_id, AGENCY_B.slug))
        c.execute("INSERT INTO projects(id,tenant_id,name,district,developer,legal_status,description) "
                  "VALUES ('project-b',%s,'B','','','','')", (AGENCY_B.tenant_id,))
        c.execute("INSERT INTO properties(id,tenant_id,project_id,price,area,source_provider,source_listing_id) "
                  "VALUES ('property-b',%s,'project-b',1000000000,45,'synthetic','LISTING-001')", (AGENCY_B.tenant_id,))
        legacy = c.execute("SELECT id FROM tenants WHERE slug='legacy-homematch'").fetchone()["id"]
        with pytest.raises(psycopg.errors.ForeignKeyViolation), c.transaction():
            c.execute("INSERT INTO properties(id,tenant_id,project_id,price,area) "
                      "VALUES ('wrong-owner',%s,'project-b',1000000000,45)", (legacy,))
        with pytest.raises(psycopg.errors.UniqueViolation), c.transaction():
            c.execute("INSERT INTO properties(id,tenant_id,price,area,source_provider,source_listing_id) "
                      "VALUES ('duplicate-b',%s,1000000000,45,'synthetic','LISTING-001')", (AGENCY_B.tenant_id,))


def test_cross_tenant_authorship_and_guest_reference_are_rejected(legacy_database):
    env = legacy_database
    upgrade_foundation()
    with connect(env) as c:
        tenant = uuid4()
        c.execute("INSERT INTO tenants(id,slug,name,environment) VALUES (%s,'third','Third','SANDBOX')", (tenant,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation), c.transaction():
            c.execute("INSERT INTO messages(id,tenant_id,conversation_id,seq,sender_role,sender_sale_id,kind,client_message_id) "
                      "VALUES ('cross-author',%s,'conversation-old',2,'SALE','legacy-sale','TEXT','x')", (tenant,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation), c.transaction():
            c.execute("INSERT INTO customer_credentials(token_hash,tenant_id,session_id,expires_at) "
                      "VALUES ('cross-guest',%s,'session-old',now()+interval '1 hour')", (tenant,))


def test_dev_authored_business_rows_abort_and_rollback_all_expansion(legacy_database):
    env = legacy_database
    with connect(env) as c:
        c.execute("UPDATE messages SET sender_sale_id='legacy-dev' WHERE id='message-old'")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        upgrade_foundation()
    with connect(env) as c:
        assert c.execute("SELECT to_regclass('tenants') AS name").fetchone()["name"] is None
        assert c.execute("SELECT count(*) AS n FROM schema_version WHERE version=10").fetchone()["n"] == 0
        assert c.execute("SELECT sender_sale_id FROM messages WHERE id='message-old'").fetchone()["sender_sale_id"] == "legacy-dev"


def test_missing_root_ownership_aborts_without_partial_tables(legacy_database):
    with connect(legacy_database) as c:
        c.execute("DELETE FROM inventory_state")
    with pytest.raises(psycopg.errors.RaiseException, match="ownership is missing"):
        upgrade_foundation()
    with connect(legacy_database) as c:
        assert c.execute("SELECT to_regclass('tenants') AS name").fetchone()["name"] is None


def test_expansion_never_supplies_default_tenant_for_new_rows(legacy_database):
    upgrade_foundation()
    with connect(legacy_database) as c:
        row = c.execute("INSERT INTO properties(id,price,area) VALUES ('unowned',1000000000,45) RETURNING tenant_id").fetchone()
        assert row["tenant_id"] is None  # staging only; T03/T04 deny/enforce before tenant rollout
        default = c.execute("SELECT column_default FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name='properties' AND column_name='tenant_id'").fetchone()
        assert default["column_default"] is None


def test_ordinary_migrations_do_not_apply_incomplete_tenant_cutover(legacy_database):
    with connect(legacy_database) as c:
        assert c.execute("SELECT to_regclass('tenants') AS name").fetchone()["name"] is None
        # The additive inbox migration also supports legacy deployments; tenant
        # cutover remains opt-in. No other post-baseline migration may appear.
        assert c.execute("SELECT version FROM schema_version WHERE version>=10 ORDER BY version").fetchall() == [
            {'version': version} for version in (40,43,45,46,47,48,52,53)]
        role = c.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
        assert not role["rolsuper"] and not role["rolbypassrls"]
