"""Staged structured imports preserve provenance and reject invalid review."""

import psycopg

from tests.integration.test_commercial_api import (  # noqa: F401
    PROPERTY,
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    key,
    lifecycle,
    machine,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
)


def test_import_dry_run_errors_replay_and_review(commercial_env):  # noqa: F811
    env = commercial_env
    with machine(key(env)["key"]) as client:
        body = {
            "source_name": "Synthetic source",
            "rights_declaration": "Fixture only, no actual customer data",
            "rows": [
                {"external_id": "IMPORT-1", **PROPERTY},
                {"external_id": "IMPORT-1", **PROPERTY},
                {"external_id": "INVALID", "price_vnd": -1},
            ],
        }
        first = client.post("/api/public/v1/imports", json=body, headers={"Idempotency-Key": "dry-run"})
        assert first.status_code == 201, first.text
        batch = first.json()
        assert batch["valid_rows"] == 1 and len(batch["errors"]) == 2 and batch["dry_run"]
        assert client.post("/api/public/v1/imports", json=body, headers={"Idempotency-Key": "dry-run"}).json() == batch
        assert (
            client.post(
                "/api/public/v1/imports/" + batch["id"] + "/commit", json={"reviewed_version": batch["version"]}
            ).status_code
            == 409
        )
    with psycopg.connect(env.admin_url) as c:
        assert c.execute("SELECT count(*) FROM property_external_refs WHERE external_id='IMPORT-1'").fetchone()[0] == 0


def test_valid_import_commits_through_durable_worker_and_stays_unpublished(commercial_env):  # noqa: F811
    from src import worker

    env = commercial_env
    with machine(key(env)["key"]) as client:
        body = {
            "source_name": "Synthetic feed",
            "rights_declaration": "Synthetic fixture rights only",
            "rows": [{"external_id": "IMPORT-VALID", **PROPERTY}],
        }
        batch = client.post("/api/public/v1/imports", json=body, headers={"Idempotency-Key": "valid-import"}).json()
        response = client.post(
            "/api/public/v1/imports/" + batch["id"] + "/commit", json={"reviewed_version": batch["version"]}
        )
        assert response.status_code == 202, response.text
        accepted = response.json()
        assert accepted["job"]["state"] == "QUEUED"
        from src.core.tenant_context import tenant_scope
        from src.services import job_service as jobs

        lease = jobs.claim()
        assert lease and jobs.ready(lease)
        with tenant_scope(jobs.actor_context(lease)):
            imported = worker.execute(lease)
        assert jobs.finish(lease, result=imported)["state"] == "SUCCEEDED"
        status = client.get("/api/public/v1/imports/" + batch["id"])
        assert status.status_code == 200, status.text
        assert status.json()["state"] == "COMMITTED"
        assert client.get("/api/public/v1/properties").json()["items"][0]["property"]["published"] is False
        replay = client.post(
            "/api/public/v1/imports/" + batch["id"] + "/commit", json={"reviewed_version": batch["version"]}
        )
        assert replay.status_code == 202 and replay.json()["job"]["id"] == accepted["job"]["id"]
    with psycopg.connect(env.admin_url) as c:
        assert (
            c.execute("SELECT count(*) FROM property_external_refs WHERE external_id='IMPORT-VALID'").fetchone()[0] == 1
        )
        assert c.execute("SELECT count(*) FROM usage_credit_entries").fetchone()[0] == 0


def test_changed_inventory_invalidates_import_review(commercial_env):  # noqa: F811
    with machine(key(commercial_env)["key"]) as client:
        batch = client.post(
            "/api/public/v1/imports",
            json={
                "source_name": "Synthetic",
                "rights_declaration": "Fixture only",
                "rows": [{"external_id": "IMPORT-STALE", **PROPERTY}],
            },
            headers={"Idempotency-Key": "stale-import"},
        ).json()
        assert client.put("/api/public/v1/properties/UNRELATED", json=PROPERTY).status_code == 200
        assert (
            client.post(
                "/api/public/v1/imports/" + batch["id"] + "/commit", json={"reviewed_version": batch["version"]}
            ).status_code
            == 409
        )


def test_reviewed_source_cannot_be_rewritten_or_committed_without_worker_lease(commercial_env):  # noqa: F811
    import pytest

    from src.core import database
    from src.core.tenant_context import tenant_scope
    from src.services import api_credential_service as keys

    with machine(key(commercial_env)["key"]) as client:
        batch = client.post(
            "/api/public/v1/imports",
            json={
                "source_name": "Immutable synthetic source",
                "rights_declaration": "Fixture only",
                "rows": [{"external_id": "IMMUTABLE", **PROPERTY}],
            },
            headers={"Idempotency-Key": "immutable"},
        ).json()
        with database.db() as c:
            ctx = keys.authenticate(c, client, "inventory:write")
    with tenant_scope(ctx), database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE import_batches SET rows='[]' WHERE id=%s", (batch["id"],))
    with tenant_scope(ctx), database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(
                "UPDATE import_batches SET state='COMMITTED',committed_at=clock_timestamp() WHERE id=%s", (batch["id"],)
            )
