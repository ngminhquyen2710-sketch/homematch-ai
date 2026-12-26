from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.tenant_context import apply_connection_context, current_tenant


@contextmanager
def db(write: bool = False):
    with psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=10) as connection:
        if settings.tenant_enforcement or current_tenant() is not None:
            apply_connection_context(connection)
        if write:
            connection.execute("SELECT pg_advisory_xact_lock(108)")
            context = current_tenant()
            if context is not None and context.kind == 'MEMBER':
                # Linearize business writes before membership/identity revocation.
                # Existing global writer locking prevents lock-order cycles here.
                authority = connection.execute(
                    "SELECT m.id FROM memberships m JOIN users u ON u.id=m.user_id "
                    "WHERE m.id=%s AND m.version=%s AND m.state='ACTIVE' AND u.state='ACTIVE' "
                    "AND u.id=%s AND u.session_version=%s FOR SHARE OF m",
                    (context.membership_id, context.authority_version, context.actor_id, context.identity_version),
                ).fetchone()
                if not authority:
                    from fastapi import HTTPException
                    raise HTTPException(401, 'Workspace authority changed')
        yield connection


def audit(connection, ticket_id: str | None, actor: str, action: str, detail: dict | None = None):
    connection.execute(
        "INSERT INTO audit_events(ticket_id,actor,action,detail) VALUES (%s,%s,%s,%s)",
        (ticket_id, actor, action, Jsonb(detail or {})),
    )


def run_migrations(*, tenant_upgrade: bool = False, target_version: int | None = None):
    schema_path = Path(__file__).with_name("schema.sql")
    migrations_dir = Path(__file__).parent / "migrations"
    # Expansion/cutover is explicit and uses the migration identity, never tenant RLS.
    with psycopg.connect(settings.migration_database_url or settings.database_url,
                         row_factory=dict_row, connect_timeout=10) as c:
        c.execute("SELECT pg_advisory_xact_lock(108)")
        # Bootstrap once. Replaying the old baseline after a table rename would
        # silently recreate a second catalog and redirect old foreign keys.
        if c.execute("SELECT to_regclass('schema_version') AS name").fetchone()["name"] is None:
            c.execute(schema_path.read_text(encoding="utf-8"), prepare=False)
        applied = {r["version"] for r in c.execute("SELECT version FROM schema_version").fetchall()}
        if migrations_dir.exists():
            for migration in sorted(migrations_dir.glob("*.sql")):
                version = int(migration.name.split("_", 1)[0])
                if version >= 10 and version not in (40, 43, 45, 46, 47, 48, 52, 53, 56, 64) and not tenant_upgrade:
                    continue
                if target_version is not None and version > target_version:
                    continue
                if version not in applied:
                    c.execute(migration.read_text(encoding="utf-8"), prepare=False)
                    c.execute("INSERT INTO schema_version VALUES (%s) ON CONFLICT DO NOTHING", (version,))
