"""Exercise paid agency signup after the console policy removal."""

import psycopg
import pytest

from src.core import database
from tests.integration import test_payment_workspace_signup as signup_tests
from tests.integration.test_payment_workspace_signup import (  # noqa: F401
    pilot_cluster,
    pilot_database,
    signup,
)


@pytest.fixture
def signup59(signup):  # noqa: F811
    database.run_migrations(tenant_upgrade=True, target_version=59)
    # Migration 056 grants this to hm_api; the disposable runtime has a
    # different name, so mirror the existing first-login column grant.
    with psycopg.connect(signup.admin_url) as c:
        c.execute("GRANT UPDATE(first_login_at) ON sales TO pilot_runtime")
    return signup


def test_console_removal_preserves_paid_admin_signup(signup59, monkeypatch):
    signup_tests.test_paid_signup_isolated_admin_login_and_recovery(signup59, monkeypatch)


def test_console_removal_preserves_http_signup_and_workspace(signup59):
    signup_tests.test_http_signup_and_login_selects_created_workspace(signup59)
