"""Customer-style backend contracts in an isolated, least-privilege database."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import api_credential_service as keys
from src.services import commercial_service as catalog
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_api_credentials import machine
from tests.integration.test_billing_lifecycle import billing_env  # noqa: F401
from tests.integration.test_tenant_isolation import context
from tests.integration.test_usage_ledger import (  # noqa: F401
    business_api,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
)

SCOPES = [
    "inventory:read",
    "inventory:write",
    "search:read",
    "analysis:write",
    "analysis:read",
    "jobs:read",
    "usage:read",
]
PROPERTY = {
    "property_type": "APARTMENT",
    "title": "Synthetic listing",
    "city": "Synthetic city",
    "district": "Synthetic district",
    "price_vnd": 1000000000,
    "area_m2": 60,
    "bedrooms": 2,
    "floor": 5,
    "amenities": ["park"],
    "available": True,
    "published": True,
}


@pytest.fixture
def commercial_env(usage_env, monkeypatch):  # noqa: F811
    env = usage_env
    database.run_migrations(tenant_upgrade=True, target_version=25)
    with psycopg.connect(env.migration_url) as c:
        from pathlib import Path
        migration = Path(database.__file__).parent / 'migrations' / '049_commercial_consultation_dependencies.sql'
        if not c.execute('SELECT version FROM schema_version WHERE version=49').fetchone():
            c.execute(migration.read_text(encoding='utf-8'), prepare=False)
    with psycopg.connect(env.admin_url) as c:
        c.execute("GRANT SELECT,INSERT,UPDATE ON import_batches TO pilot_runtime,pilot_worker")
        c.execute("GRANT INSERT ON jobs,job_outbox TO pilot_worker")
        c.execute("GRANT SELECT,INSERT,UPDATE,DELETE ON api_rate_limits TO pilot_runtime")
        c.execute("GRANT SELECT ON usage_grant_revocations TO pilot_runtime,pilot_worker")
        c.execute("GRANT SELECT,INSERT,UPDATE ON properties,property_external_refs TO pilot_runtime,pilot_worker")
        c.execute("GRANT SELECT ON projects TO pilot_runtime,pilot_worker")
    import src.api.main as main
    import src.core.config as config

    monkeypatch.setattr(config, "settings", replace(config.settings, commercial_model="synthetic-model"))
    # Enable the normal database-backed commercial limiter even in fixtures.
    monkeypatch.setattr(config, "settings", replace(config.settings, app_env="development"))
    monkeypatch.setattr(main, "limit", lambda *a: None)  # unrelated shared test-peer IP
    return env


def key(env, agency=AGENCY_A, scopes=None):
    with tenant_scope(context(agency)), database.db(write=True) as c:
        return keys.issue(c, "Synthetic customer backend", scopes or SCOPES, datetime.now(UTC) + timedelta(days=1))


def test_catalog_write_uses_runtime_role(commercial_env):
    from src.models.public_api import PropertyInput

    env = commercial_env
    token = key(env)["key"]
    with machine(token) as client, database.db() as c:
        ctx = keys.authenticate(c, client, "inventory:write")
    with tenant_scope(ctx), database.db(write=True) as c:
        result = catalog.upsert(c, "DIRECT-001", PropertyInput.model_validate(PROPERTY))
    assert result["external_id"] == "DIRECT-001"


def test_closed_inventory_command_preserves_unrelated_review_and_retains_affected_history(commercial_env):
    env = commercial_env
    token = key(env)['key']
    with machine(token) as client:
        selected = client.put('/api/public/v1/properties/SELECTED-REVIEW', json=PROPERTY)
        assert selected.status_code == 200, selected.text
        with psycopg.connect(env.admin_url) as c:
            identifier = c.execute("SELECT property_id FROM property_external_refs WHERE tenant_id=%s AND external_id='SELECTED-REVIEW'", (AGENCY_A.tenant_id,)).fetchone()[0]
        from psycopg.types.json import Jsonb

        from src.core.security import digest
        snapshot = {'items': [{'unit_id': identifier, 'price': PROPERTY['price_vnd']}]}
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE recommendation_publications SET snapshot=%s,status='CURRENT' WHERE id='publication-a'", (Jsonb(snapshot),))
            c.execute("UPDATE recommendation_drafts SET items=%s,status='EDITABLE' WHERE id='draft-a'", (Jsonb(snapshot['items']),))
            c.execute("UPDATE tickets SET consultation_publication_id='publication-a',publication=%s,state='RELEASED' WHERE id='ticket-a'", (Jsonb(snapshot),))
            c.execute("UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '1 day' WHERE id='session-a'", (digest('synthetic-retained-link'),))
            c.execute('INSERT INTO property_external_refs VALUES(%s,%s,%s)', (AGENCY_A.tenant_id,'UNRELATED-REVIEW',AGENCY_A.property_id))
            unrelated_version = c.execute('SELECT version FROM properties WHERE id=%s', (AGENCY_A.property_id,)).fetchone()[0]
        # Initialize the old isolation row through authorized staff context.
        with tenant_scope(context(AGENCY_A)), database.db(write=True) as c:
            c.execute("UPDATE properties SET property_type='APARTMENT',title='Existing synthetic listing',city='Synthetic city',district='Synthetic district' WHERE id=%s", (AGENCY_A.property_id,))
        unrelated = client.put('/api/public/v1/properties/UNRELATED-REVIEW', json={**PROPERTY,'expected_version':unrelated_version})
        assert unrelated.status_code == 200, unrelated.text
        with psycopg.connect(env.admin_url) as c:
            assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-a'").fetchone()[0] == 'CURRENT'
            assert c.execute("SELECT status FROM recommendation_drafts WHERE id='draft-a'").fetchone()[0] == 'EDITABLE'
        changed = client.put('/api/public/v1/properties/SELECTED-REVIEW', json={**PROPERTY,
            'price_vnd': 1_100_000_000, 'expected_version': selected.json()['version']})
        assert changed.status_code == 200, changed.text
        with psycopg.connect(env.admin_url) as c:
            assert c.execute("SELECT status FROM recommendation_publications WHERE id='publication-a'").fetchone()[0] == 'WITHDRAWN'
            assert c.execute("SELECT status FROM recommendation_drafts WHERE id='draft-a'").fetchone()[0] == 'STALE'
            assert c.execute("SELECT publication,consultation_outdated_reason FROM tickets WHERE id='ticket-a'").fetchone()[0] == snapshot
            assert c.execute("SELECT public_hash IS NOT NULL FROM customer_sessions WHERE id='session-a'").fetchone()[0]
def test_inventory_upsert_search_is_free_and_external_ids_are_tenant_local(commercial_env):
    env = commercial_env
    for agency in (AGENCY_A, AGENCY_B):
        token = key(env, agency)["key"]
        with machine(token) as client:
            response = client.put("/api/public/v1/properties/SAME-001", json=PROPERTY)
            assert response.status_code == 200, response.text
            first = response.json()
            assert client.put("/api/public/v1/properties/SAME-001", json=PROPERTY).json() == first
            search = client.post(
                "/api/public/v1/search",
                json={"criteria": {"hard": [{"field": "price", "operator": "LTE", "value": 1100000000}]}},
            )
            assert search.status_code == 200, search.text
            assert [x["external_id"] for x in search.json()["candidates"]] == ["SAME-001"]
            assert client.get("/api/public/v1/properties").json()["items"][0]["external_id"] == "SAME-001"
    with psycopg.connect(env.admin_url) as c:
        assert (
            c.execute(
                "SELECT count(DISTINCT property_id) FROM property_external_refs WHERE external_id='SAME-001'"
            ).fetchone()[0]
            == 2
        )
        assert c.execute("SELECT count(*) FROM usage_operations").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM provider_cost_attempts").fetchone()[0] == 0


def test_scope_browser_and_stale_property_version_denials(commercial_env):
    env = commercial_env
    with machine(key(env, scopes=["inventory:read"])["key"]) as client:
        assert client.put("/api/public/v1/properties/SCOPE", json=PROPERTY).status_code == 403
        assert client.post("/api/public/v1/search", json={"criteria": {}}).status_code == 403
        client.headers["Origin"] = "http://localhost:3000"
        assert client.get("/api/public/v1/properties").status_code == 403
    with machine(key(env)["key"]) as client:
        first = client.put("/api/public/v1/properties/VERSION", json=PROPERTY).json()
        assert (
            client.put("/api/public/v1/properties/VERSION", json={**PROPERTY, "price_vnd": 2000000000}).status_code
            == 409
        )
        assert (
            client.put(
                "/api/public/v1/properties/VERSION",
                json={**PROPERTY, "price_vnd": 2000000000, "expected_version": first["version"]},
            ).status_code
            == 200
        )
        assert client.delete("/api/public/v1/properties/VERSION").json()["disabled"]
        assert client.delete("/api/public/v1/properties/VERSION").json()["disabled"]
        assert client.post("/api/public/v1/search", json={"criteria": {}}).json()["no_match"]


@pytest.fixture
def customer_worker(commercial_env, entitlement_env, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from ai_ops import runtime
    from src import worker as runner
    from src.core.tenant_context import current_tenant
    from tests.integration.test_tenant_ai import call

    _, env, private, bridge, *_ = entitlement_env
    monkeypatch.setattr(bridge, "get_settings", lambda: SimpleNamespace(model_name="synthetic-model"))

    def extract(messages):
        runtime.provider_call(
            lambda: SimpleNamespace(usage_metadata={"input_tokens": 10, "output_tokens": 2}),
            provider="fake",
            model="synthetic-model",
        )
        return {
            "mode": "llm",
            "criteria": {"budget_max": 1100000000},
            "note": "Synthetic draft: verify source facts before customer communication.",
        }

    monkeypatch.setattr(bridge, "analyze_conversation", extract)

    def private_call(operation, payload):
        if operation == "index_property":
            return {"indexed": True}
        response = call(private, current_tenant(), operation, payload)
        assert response.status_code == 200, response.text
        return response.json()

    monkeypatch.setattr(runner, "call_index_worker", private_call)
    return runner, bridge


def analysis_body(client, external="INQUIRY-001"):
    inventory = client.get("/api/public/v1/properties").json()["inventory_version"]
    return {
        "inquiry_external_id": external,
        "input_revision": 1,
        "text": "Synthetic requirements: budget one billion VND",
        "inventory_version": inventory,
        "policy_version": 1,
    }


def test_customer_backend_analysis_poll_usage_and_fresh_key_replay(commercial_env, customer_worker):  # noqa: F811
    env = commercial_env
    runner, _ = customer_worker
    credential = key(env)
    with machine(credential["key"]) as client:
        assert client.put("/api/public/v1/properties/JOURNEY", json=PROPERTY).status_code == 200
        runner.run_once()  # derived index only, no provider call
        body = analysis_body(client)
        response = client.post("/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "customer-request"})
        assert response.status_code == 202, response.text
        op = response.json()
        assert op["job"]["state"] == "QUEUED"
        assert client.get("/api/public/v1/usage").json()["reserved"] == 1
        runner.run_once()
        result = client.get("/api/public/v1/analyses/" + op["id"])
        assert result.status_code == 200, result.text
        assert result.json()["state"] == "COMMITTED" and result.json()["job"]["state"] == "SUCCEEDED"
        assert result.json()["result"]["human_review_required"] is True
        assert result.json()["result"]["search"]["candidates"][0]["external_id"] == "JOURNEY"
        assert client.get("/api/public/v1/usage").json()["used"] == 1
        replay = client.post("/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "fresh-request"})
        assert replay.status_code == 202 and replay.json()["id"] == op["id"]
        conflict = client.post(
            "/api/public/v1/analyses", json={**body, "text": "changed"}, headers={"Idempotency-Key": "customer-request"}
        )
        assert conflict.status_code == 409
        assert client.get("/api/public/v1/jobs/" + op["job_id"]).json()["state"] == "SUCCEEDED"
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM provider_cost_attempts WHERE state='SUCCEEDED'").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='COMMIT'").fetchone()[0] == 1


def test_revocation_during_provider_and_manual_fallback_do_not_charge(commercial_env, customer_worker):  # noqa: F811
    from types import SimpleNamespace

    from ai_ops import runtime

    env = commercial_env
    runner, bridge = customer_worker
    credential = key(env)
    with machine(credential["key"]) as client:
        body = analysis_body(client)
        op = client.post("/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "revoked"}).json()

        def revoke_after_dispatch(messages):
            runtime.provider_call(
                lambda: SimpleNamespace(usage_metadata={"input_tokens": 10, "output_tokens": 2}),
                provider="fake",
                model="synthetic-model",
            )
            with psycopg.connect(env.admin_url) as c:
                c.execute(
                    "UPDATE api_credentials SET state='REVOKED',version=version+1 WHERE id=%s",
                    (credential["credential"]["id"],),
                )
            return {"mode": "llm", "criteria": {}, "note": "Synthetic response"}

        original = bridge.analyze_conversation
        bridge.analyze_conversation = revoke_after_dispatch
        try:
            runner.run_once()
        finally:
            bridge.analyze_conversation = original
        assert client.get("/api/public/v1/analyses/" + op["id"]).status_code == 401
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT state FROM usage_operations WHERE id=%s", (op["id"],)).fetchone()[0] in (
            "UNKNOWN",
            "RELEASED",
        )
        assert c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='COMMIT'").fetchone()[0] == 0


def test_rate_limit_is_database_backed_and_survives_new_client(commercial_env, monkeypatch):
    import time
    from types import SimpleNamespace

    from src.core import security

    instant = time.time()
    monkeypatch.setattr(security, "time", SimpleNamespace(time=lambda: instant))
    credential = key(commercial_env, scopes=["inventory:read"])
    token = credential["key"]
    bucket = security.digest("60:commercial:key:" + str(credential["credential"]["id"]))
    with psycopg.connect(commercial_env.admin_url) as c:
        c.execute("INSERT INTO api_rate_limits(key_hash,minute,calls) VALUES(%s,%s,119)", (bucket, int(instant // 60)))
    with machine(token) as client:
        assert client.get("/api/public/v1/properties").status_code == 200
    with machine(token) as client:
        response = client.get("/api/public/v1/properties")
        assert response.status_code == 429 and int(response.headers["retry-after"]) >= 1
    monkeypatch.setattr(security, "time", SimpleNamespace(time=lambda: instant + 60))
    with machine(token) as client:
        assert client.get("/api/public/v1/properties").status_code == 200


def test_explicit_tenant_selector_and_closed_analysis_payload(commercial_env):
    with machine(key(commercial_env)["key"]) as client:
        assert client.get("/api/public/v1/properties?tenant_id=" + str(AGENCY_B.tenant_id)).status_code == 422
        body = analysis_body(client)
        assert (
            client.post(
                "/api/public/v1/analyses", json={**body, "payer": "PLATFORM"}, headers={"Idempotency-Key": "forged"}
            ).status_code
            == 422
        )


def test_manual_analysis_fallback_releases_reserved_action(commercial_env, customer_worker, monkeypatch):  # noqa: F811
    runner, bridge = customer_worker
    monkeypatch.setattr(
        bridge, "analyze_conversation", lambda messages: {"mode": "rule", "criteria": {}, "note": "Manual guidance"}
    )
    with machine(key(commercial_env)["key"]) as client:
        op = client.post(
            "/api/public/v1/analyses", json=analysis_body(client), headers={"Idempotency-Key": "manual-fallback"}
        ).json()
        runner.run_once()
        result = client.get("/api/public/v1/analyses/" + op["id"]).json()
        assert result["state"] == "RELEASED" and result["result"]["mode"] == "MANUAL"
        assert client.get("/api/public/v1/usage").json()["used"] == 0
        assert client.get("/api/public/v1/usage").json()["reserved"] == 0


def test_queue_is_tenant_wide_and_free_replay_survives_full_queue(commercial_env):
    from src.services import job_service as jobs

    credential = key(commercial_env)
    with machine(credential["key"]) as client:
        body = analysis_body(client)
        first = client.post(
            "/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "first-at-capacity"}
        ).json()
        with database.db() as c:
            ctx = keys.authenticate(c, client, "inventory:write")
        with tenant_scope(ctx), database.db(write=True) as c:
            for index in range(99):
                jobs.enqueue(c, "INDEX", {"property_id": AGENCY_A.property_id}, "capacity-fixture-" + str(index))
        replay = client.post("/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "fresh-key-at-capacity"})
        assert replay.status_code == 202 and replay.json()["id"] == first["id"]
        blocked = client.post(
            "/api/public/v1/analyses",
            json={**body, "inquiry_external_id": "NEW-INQUIRY"},
            headers={"Idempotency-Key": "new-at-capacity"},
        )
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == "5"
        assert client.get("/api/public/v1/usage").json()["reserved"] == 1


@pytest.mark.parametrize("usage_env", [{"credits": 1}], indirect=True)
def test_http_last_credit_race_reserves_once(commercial_env):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    credential = key(commercial_env)
    with machine(credential["key"]) as client:
        body = analysis_body(client)
    barrier = threading.Barrier(2)

    def reserve(index):
        with machine(credential["key"]) as client:
            barrier.wait()
            return client.post(
                "/api/public/v1/analyses",
                json={**body, "inquiry_external_id": "RACE-" + str(index)},
                headers={"Idempotency-Key": "race-" + str(index)},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, range(2))) == [202, 403]
    with psycopg.connect(commercial_env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM usage_credit_entries WHERE type='RESERVE'").fetchone()[0] == 1


def test_migration_requires_password_step_up_for_key_creation(commercial_env, lifecycle):  # noqa: F811
    from tests.integration.test_identity_lifecycle import PASSWORD

    clients, *_ = lifecycle
    body = {
        "name": "Step up",
        "scopes": ["inventory:read"],
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }
    client = clients["owner-a"]
    assert client.post("/api/hm/workspace/api-keys", json=body).status_code == 403
    assert client.post("/api/hm/workspace/api-keys", json={**body, "password": "incorrect"}).status_code == 403
    response = client.post("/api/hm/workspace/api-keys", json={**body, "password": PASSWORD})
    assert response.status_code == 201, response.text
    assert PASSWORD not in response.text


def test_result_read_scope_is_distinct_and_cross_tenant_ids_are_denied(commercial_env, customer_worker):  # noqa: F811
    runner, _ = customer_worker
    with machine(key(commercial_env)["key"]) as client:
        op = client.post(
            "/api/public/v1/analyses", json=analysis_body(client), headers={"Idempotency-Key": "scoped-result"}
        ).json()
        runner.run_once()
    with machine(key(commercial_env, scopes=["analysis:read"])["key"]) as reader:
        assert reader.get("/api/public/v1/analyses/" + op["id"]).status_code == 200
        assert reader.post("/api/public/v1/analyses", json={"text": "forged"}).status_code in (403, 422)
    with machine(key(commercial_env, AGENCY_B)["key"]) as other:
        assert other.get("/api/public/v1/analyses/" + op["id"]).status_code == 404
        assert other.get("/api/public/v1/jobs/" + op["job_id"]).status_code == 404


def test_paid_setup_allows_bounded_catalog_but_no_ai_or_term_grant(billing_env, monkeypatch):  # noqa: F811
    from tests.integration.test_billing_lifecycle import order, settlement

    env = billing_env
    database.run_migrations(tenant_upgrade=True, target_version=25)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "GRANT SELECT,INSERT,UPDATE ON api_credentials,property_external_refs,import_batches TO pilot_runtime"
        )
        c.execute("GRANT SELECT,INSERT ON api_key_events,jobs,job_outbox TO pilot_runtime")
        c.execute(
            "GRANT SELECT ON usage_operations,usage_input_revisions,usage_request_keys,platform_ai_policy_current,platform_ai_policy_versions,tenant_ai_policy_versions TO pilot_runtime"
        )
        c.execute("UPDATE tenants SET state='PROVISIONING' WHERE id=%s", (AGENCY_A.tenant_id,))
    monkeypatch.setattr(
        keys, "settings", replace(database.settings, api_key_secret="synthetic-setup-key-secret-only-000000")
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        with pytest.raises(Exception) as exc:
            keys.issue(c, "Before payment", SCOPES, datetime.now(UTC) + timedelta(days=1))
        assert getattr(exc.value, "status_code", None) == 409
    from src.services import job_service as jobs

    monkeypatch.setattr(jobs, "settings", database.settings)
    invoice = order(env)
    settlement(env, invoice)
    token = key(env.db)["key"]
    with machine(token) as client:
        response = client.put("/api/public/v1/properties/SETUP-LISTING", json=PROPERTY)
        assert response.status_code == 200, response.text
        assert client.get("/api/public/v1/properties").status_code == 200
        body = analysis_body(client)
        response = client.post("/api/public/v1/analyses", json=body, headers={"Idempotency-Key": "no-paid-ai-yet"})
        assert response.status_code == 403, response.text
    with psycopg.connect(env.db.admin_url) as c:
        assert c.execute("SELECT count(*) FROM billing_terms").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM usage_grants").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM usage_operations").fetchone()[0] == 0


def test_runtime_marker_cannot_elevate_inventory_authority(commercial_env):
    credential = key(commercial_env, scopes=["usage:read"])
    with machine(credential["key"]) as client, database.db() as c:
        ctx = keys.authenticate(c, client, "usage:read")
    with tenant_scope(ctx), database.db() as c:
        c.execute("SELECT set_config('app.commercial_inventory_internal','verified',true)")
        assert c.execute("SELECT commercial_inventory_internal() AS allowed").fetchone()["allowed"] is False
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM conversations").fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT commercial_inventory_changed('forged')")
