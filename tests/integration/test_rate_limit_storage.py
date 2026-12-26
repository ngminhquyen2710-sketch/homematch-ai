"""Run with HM_RATE_LIMIT_TEST_DATABASE_URL against a disposable test database."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from fastapi import HTTPException
from psycopg import sql
from psycopg.rows import dict_row

from src.core import config, database, security


def test_postgres_counters_are_atomic_shared_and_preserve_hourly_budgets(monkeypatch):
    url = os.getenv("HM_RATE_LIMIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set HM_RATE_LIMIT_TEST_DATABASE_URL to verify real PostgreSQL counters")
    schema = "rate_limit_test_" + uuid.uuid4().hex
    with psycopg.connect(url) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(Path("src/core/migrations/007_api_rate_limits.sql").read_text(), prepare=False)
        connection.execute(Path("src/core/migrations/008_rate_limit_cleanup_index.sql").read_text(), prepare=False)
    try:
        @contextmanager
        def isolated_db(write=False):
            assert not write  # No global application writer lock for limiter operations.
            with psycopg.connect(url, row_factory=dict_row) as connection:
                connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
                yield connection
        monkeypatch.setattr(database, "db", isolated_db)
        monkeypatch.setattr(config, "settings", replace(config.settings, app_env="production"))
        clock = [3601]
        monkeypatch.setattr(security.time, "time", lambda: clock[0])

        def attempt(_):
            try:
                security.limit("shared-ip", 5)
                return True
            except HTTPException:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            assert sum(pool.map(attempt, range(30))) == 5
        security.buckets.clear()  # Simulates a worker restart; database allowance remains exhausted.
        with pytest.raises(HTTPException):
            security.limit("shared-ip", 5)
        security.limit("hourly", 1, 3600)
        clock[0] = 3901  # Several minute rollovers must not prune the hourly bucket.
        security.limit("another-ip", 1)
        with pytest.raises(HTTPException) as exc:
            security.limit("hourly", 1, 3600)
        assert exc.value.headers["Retry-After"] == "3299"
        clock[0] = 7200
        security.limit("hourly", 1, 3600)
    finally:
        with psycopg.connect(url) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
