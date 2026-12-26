"""Disposable PostgreSQL for pilot acceptance; never accepts a shared DB URL."""
import os
import re
import socket
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from scripts.postgres_binaries import resolve_postgres_bin


@dataclass(frozen=True)
class PilotDatabase:
    migration_url: str
    runtime_url: str
    admin_url: str
    name: str


def _run(arguments):
    # A daemon can inherit PIPE handles on Windows and keep communicate() waiting
    # after pg_ctl exits. A file preserves diagnostics without waiting for EOF.
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as output:
        result = subprocess.run(arguments, stdout=output, stderr=subprocess.STDOUT, timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            output.seek(0)
            raise RuntimeError(f"{Path(arguments[0]).name} failed: {output.read()}")


@pytest.fixture(scope="session")
def pilot_cluster(tmp_path_factory):
    try:
        directory = resolve_postgres_bin()
    except RuntimeError as exc:
        pytest.fail(str(exc))
    binary = directory / "initdb"
    if os.name == "nt":
        binary = binary.with_suffix(".exe")
    control = binary.with_name("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    root = tmp_path_factory.mktemp("homematch_pilot_cluster").resolve()
    data = root / "cluster"
    # Both data and log are children of this newly allocated fixture directory.
    assert data.parent == root and not data.exists()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    _run([str(binary), "-D", str(data), "-U", "pilot_cluster_admin", "--auth=trust", "--encoding=UTF8", "--no-locale"])
    started = False
    try:
        _run([str(control), "-D", str(data), "-l", str(root / "server.log"), "-w", "-t", "15",
              "-o", f"-h 127.0.0.1 -p {port} -F", "start"])
        started = True
        admin = f"postgresql://pilot_cluster_admin@127.0.0.1:{port}/postgres"
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute("CREATE ROLE pilot_migration LOGIN NOSUPERUSER NOBYPASSRLS")
            c.execute("CREATE ROLE pilot_runtime LOGIN NOSUPERUSER NOBYPASSRLS")
        yield admin, port
    finally:
        if started:
            _run([str(control), "-D", str(data), "-w", "-t", "15", "-m", "fast", "stop"])


@pytest.fixture
def pilot_database(pilot_cluster):
    admin, port = pilot_cluster
    name = "hm_pilot_" + uuid4().hex + "_test"
    assert re.fullmatch(r"hm_pilot_[0-9a-f]{32}_test", name)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {} OWNER pilot_migration").format(sql.Identifier(name)))
    result = PilotDatabase(
        f"postgresql://pilot_migration@127.0.0.1:{port}/{name}",
        f"postgresql://pilot_runtime@127.0.0.1:{port}/{name}",
        f"postgresql://pilot_cluster_admin@127.0.0.1:{port}/{name}", name,
    )
    try:
        with psycopg.connect(result.runtime_url, row_factory=dict_row) as c:
            assert c.execute("SELECT current_database() AS name").fetchone()["name"] == name
            role = c.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
            assert not role["rolsuper"] and not role["rolbypassrls"]
        yield result
    finally:
        # Only this fixture's freshly created, uniquely named database is dropped.
        assert re.fullmatch(r"hm_pilot_[0-9a-f]{32}_test", name)
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
