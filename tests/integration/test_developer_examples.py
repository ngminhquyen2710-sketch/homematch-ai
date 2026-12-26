"""The downloadable example exercises the actual supported routes/ledger."""

import psycopg

from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_api_credentials import machine
from tests.integration.test_commercial_api import (  # noqa: F401
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    customer_worker,
    entitlement_env,
    isolation_database,
    key,
    lifecycle,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
)
from web.public.examples.pilot_client import BackendClient, journey


def transport(client, runner=None):
    def request(method, url, headers, body):
        if runner and method == "GET" and "/analyses/" in url:
            runner.run_once()
        path = url.split("/api/public/v1", 1)[1]
        response = (
            client.request(method, "/api/public/v1" + path, headers=headers, json=body)
            if body is not None
            else client.request(method, "/api/public/v1" + path, headers=headers)
        )
        return response.status_code, dict(response.headers), response.json()

    return request


def test_example_structured_flow_is_unbilled_and_tenant_scoped(commercial_env):  # noqa: F811
    for agency in (AGENCY_A, AGENCY_B):
        credential = key(commercial_env, agency)
        with machine(credential["key"]) as client:
            value = journey(BackendClient("http://localhost:3000", credential["key"], transport=transport(client)))
            assert value["analysis"] == "NOT_REQUESTED"
            assert [row["external_id"] for row in value["search"]["candidates"]] == ["EXAMPLE-001"]
    with psycopg.connect(commercial_env.admin_url) as c:
        assert (
            c.execute(
                "SELECT count(DISTINCT property_id) FROM property_external_refs WHERE external_id='EXAMPLE-001'"
            ).fetchone()[0]
            == 2
        )
        assert c.execute("SELECT count(*) FROM provider_cost_attempts").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM usage_operations").fetchone()[0] == 0


def test_example_explicit_ai_polls_and_replays_one_charge(commercial_env, customer_worker):  # noqa: F811
    runner, _ = customer_worker
    credential = key(commercial_env)
    with machine(credential["key"]) as client:
        backend = BackendClient("http://localhost:3000", credential["key"], transport=transport(client, runner))
        first = journey(backend, confirm_ai=True, wait_seconds=0)
        assert first["analysis"]["state"] == "COMMITTED" and first["analysis"]["human_review_required"]
        assert first["analysis"]["result"]["draft"]
        assert first["usage"]["used"] == 1 and first["usage"]["reserved"] == 0
        second = journey(backend, confirm_ai=True, wait_seconds=0)
        assert first["analysis"]["id"] == second["analysis"]["id"] and second["usage"]["used"] == 1
    with psycopg.connect(commercial_env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM provider_cost_attempts").fetchone()[0] == 1
