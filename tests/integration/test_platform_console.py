"""Console reporting and writes with disposable PostgreSQL/non-owner credentials."""

import json
import re
from datetime import datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from src.core import database
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_billing_lifecycle import (  # noqa: F401
    activate,
    billing_env,
    order,
    readiness,
    settlement,
)
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_platform_access import platform_env  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def console_env(platform_env):  # noqa: F811
    env = platform_env
    database.run_migrations(tenant_upgrade=True, target_version=56)
    with psycopg.connect(env.db.admin_url) as c:
        env.pre_console_policies = c.execute("SELECT tablename,policyname,qual,with_check FROM pg_policies WHERE (tablename='tickets' AND policyname='active_authority') OR (tablename='tenant_ai_policy_versions' AND policyname='policy_reader') OR (tablename='memberships' AND policyname='membership_authority_update') ORDER BY tablename").fetchall()
    database.run_migrations(tenant_upgrade=True, target_version=62)
    with psycopg.connect(env.db.admin_url) as c:
        # Match production's existing function-owner topology without changing
        # ordinary runtime privileges or installing shared console policies.
        c.execute("ALTER FUNCTION platform_console(text,jsonb) OWNER TO pilot_cluster_admin")
        c.execute("GRANT EXECUTE ON FUNCTION platform_console(text,jsonb) TO pilot_runtime")
        c.execute("GRANT EXECUTE ON FUNCTION record_website_visit(text) TO pilot_runtime")
    return env


def test_report_authority_projection_and_marker_cleanup(console_env):
    env = console_env
    for kind in ("overview", "ai", "directory", "audit", "identities", "setup"):
        path = f"/api/hm/platform/console/{kind}?tenant_id={AGENCY_A.tenant_id}"
        r = env.client.get(path)
        assert r.status_code == 200, r.text
        assert env.clients["owner-a"].get(path).status_code == 403
        assert env.clients["sale-a"].get(path).status_code == 403
        for field in ("password_hash", "token_digest", "encrypted_payload", "encrypted_result", "recovery_digests"):
            assert field not in r.text
        assert AGENCY_A.confidential_marker not in r.text
    with database.db() as c:
        c.execute(
            "SELECT set_config('app.console_internal','verified',true),set_config('app.platform_internal','verified',true)"
        )
        assert c.execute("SELECT to_regprocedure('console_internal()') AS fn").fetchone()["fn"] is None
        assert c.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"] == 0
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE auth_sessions SET mfa_verified_until=clock_timestamp()-interval '1 second' WHERE sale_id='operator'"
        )
    assert env.client.get("/api/hm/platform/console/overview").status_code == 403


def test_complete_dataset_directory_and_audit(console_env):
    env = console_env
    with psycopg.connect(env.db.admin_url) as c:
        for n in range(55):
            c.execute(
                "INSERT INTO tenants(id,name,slug,environment) VALUES(%s,%s,%s,'PRODUCTION')",
                (uuid4(), f"Directory fixture {n:02}", f"console-fixture-{n:02}"),
            )
    base = "/api/hm/platform/console/directory?q=Directory%20fixture"
    first = env.client.get(base).json()
    second = env.client.get(base + "&page=1").json()
    assert first["total"] == second["total"] == 55
    assert len(first["items"]) == 50 and len(second["items"]) == 5
    assert len({t["id"] for t in first["items"] + second["items"]}) == 55
    assert env.client.get(base + "&q=console-fixture-54").json()["total"] == 1
    assert env.client.get(base + "&state=SUSPENDED").json()["total"] == 0
    assert env.client.get("/api/hm/platform/console/ai?days=91").status_code == 422
    assert env.client.get("/api/hm/platform/console/audit?days=0").status_code == 422


def test_calendar_customer_activity_is_aggregate_and_excludes_staff(console_env):
    env = console_env
    baseline = env.client.get('/api/hm/platform/console/overview?period=day').json()
    start = datetime.fromisoformat(baseline['from_time'])
    instant = datetime.fromisoformat(baseline['server_time'])
    with psycopg.connect(env.db.admin_url) as c:
        for tenant, suffix, staff_created, at in (
            (AGENCY_A.tenant_id, 'guest-a', False, instant),
            (AGENCY_B.tenant_id, 'guest-b', False, instant),
            (AGENCY_A.tenant_id, 'staff', True, instant),
            (AGENCY_A.tenant_id, 'past', False, start - timedelta(seconds=1)),
        ):
            identifier = str(uuid4())
            c.execute('INSERT INTO customer_sessions(id,tenant_id,intake,created_at) VALUES(%s,%s,%s,%s)',
                      (identifier, tenant, 'PRIVATE_ACTIVITY_FIXTURE_' + suffix, at))
            c.execute("INSERT INTO tickets(id,session_id,tenant_id,state) VALUES(%s,%s,%s,'DRAFT')",
                      (identifier, identifier, tenant))
            c.execute('INSERT INTO conversations(id,session_id,ticket_id,tenant_id,consultation_workflow,created_at) VALUES(%s,%s,%s,%s,%s,%s)',
                      (identifier, identifier, identifier, tenant, staff_created, at))
    response = env.client.get('/api/hm/platform/console/overview?period=day')
    assert response.status_code == 200, response.text
    data = response.json()
    activity = data['customer_activity']
    assert activity['total'] == baseline['customer_activity']['total'] + 3
    assert activity['in_period'] == baseline['customer_activity']['in_period'] + 2
    assert sum(row['visits'] for row in activity['trend']) == activity['in_period']
    assert datetime.fromisoformat(data['from_time']).hour == 0
    assert 'PRIVATE_ACTIVITY_FIXTURE' not in response.text
    assert all(set(row) == {'bucket', 'visits'} for row in activity['trend'])
    for period in ('week', 'month'):
        report = env.client.get('/api/hm/platform/console/overview?period=' + period).json()
        from_time = datetime.fromisoformat(report['from_time'])
        assert from_time.hour == 0 and from_time.utcoffset() == timedelta(hours=7)
        assert from_time.weekday() == 0 if period == 'week' else from_time.day == 1
        assert sum(row['visits'] for row in report['customer_activity']['trend']) == report['customer_activity']['in_period']
    assert env.client.get('/api/hm/platform/console/overview?period=year').status_code == 422
    assert env.clients['owner-a'].get('/api/hm/platform/console/overview?period=day').status_code == 403
    with database.db() as c:
        assert c.execute('SELECT count(*) AS n FROM conversations').fetchone()['n'] == 0


def test_platform_logout_revokes_whole_session_and_replayed_cookie(console_env):
    env = console_env
    token = env.client.cookies.get('hm_sale')
    assert env.client.get('/api/hm/platform/console/overview').status_code == 200
    response = env.client.post('/api/hm/auth/logout')
    assert response.status_code == 200, response.text
    assert 'hm_sale=' in response.headers['set-cookie'] and 'Max-Age=0' in response.headers['set-cookie']
    with psycopg.connect(env.db.admin_url) as c:
        assert c.execute("SELECT count(*) FROM auth_sessions WHERE sale_id='operator'").fetchone()[0] == 0
    env.client.cookies.set('hm_sale', token)
    assert env.client.get('/api/hm/auth/me').status_code == 401
    assert env.client.get('/api/hm/platform/console/overview').status_code in (401, 403)


def test_website_visits_are_idempotent_scoped_and_separate_from_consultations(console_env, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from src.api import main
    from src.api.main import app
    from src.services import public_tenant_service

    env = console_env
    public_settings = replace(database.settings, public_host_routing=True, public_default_agency_slug='visits-' + AGENCY_A.slug)
    monkeypatch.setattr(public_tenant_service, 'settings', public_settings)
    monkeypatch.setattr(main, 'settings', public_settings)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute('GRANT SELECT ON tenant_public_routes TO pilot_runtime')
        for agency in (AGENCY_A, AGENCY_B):
            c.execute("UPDATE tenants SET state='ACTIVE' WHERE id=%s", (agency.tenant_id,))
            c.execute("INSERT INTO tenant_public_routes(id,tenant_id,host,slug,approved,catalog_enabled,intake_enabled) VALUES(%s,%s,'localhost',%s,true,true,false)",
                      (uuid4(), agency.tenant_id, 'visits-' + agency.slug))
    baseline = env.client.get('/api/hm/platform/console/overview?period=day').json()
    identifier = str(uuid4())
    headers = {'Origin': 'http://localhost:3000', 'X-HomeMatch': '1', 'X-HomeMatch-Role': 'CUSTOMER'}
    with TestClient(app, base_url='http://localhost:3000', headers=headers) as buyer:
        path = '/api/hm/agencies/visits-' + AGENCY_A.slug + '/customer/visit'
        for _ in range(2):
            response = buyer.post(path, json={'visit_id': identifier})
            assert response.status_code == 200, response.text
            assert response.json() == {'ok': True}
        assert buyer.post('/api/hm/customer/visit', json={'visit_id': identifier}).status_code == 200
        assert buyer.post(path, json={'visit_id': 'invalid'}).status_code == 422
        other = '/api/hm/agencies/visits-' + AGENCY_B.slug + '/customer/visit'
        assert buyer.post(other, json={'visit_id': identifier}).status_code == 200
        assert buyer.post('/api/hm/agencies/unknown-route/customer/visit', json={'visit_id': identifier}).status_code == 404
        with psycopg.connect(env.db.admin_url) as c:
            c.execute("UPDATE tenants SET state='SUSPENDED' WHERE id=%s", (AGENCY_B.tenant_id,))
        assert buyer.post(other, json={'visit_id': str(uuid4())}).status_code == 404
    response = env.client.get('/api/hm/platform/console/overview?period=day')
    report = response.json()
    assert report['website_activity']['total'] == baseline['website_activity']['total'] + 2
    assert report['website_activity']['in_period'] == baseline['website_activity']['in_period'] + 2
    assert sum(row['visits'] for row in report['website_activity']['trend']) == report['website_activity']['in_period']
    assert report['customer_activity']['total'] == baseline['customer_activity']['total']
    assert report['customer_activity']['in_period'] == baseline['customer_activity']['in_period']
    assert identifier not in response.text and 'visit_digest' not in response.text
    assert report['website_activity']['tracking_started_at'] is not None
    with database.db() as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute('SELECT * FROM website_visits')


def test_owner_account_can_be_managed_without_console_protection(console_env):
    env = console_env
    r = env.client.get(f"/api/hm/platform/console/identities?tenant_id={AGENCY_A.tenant_id}")
    assert all(m["tenant_id"] == str(AGENCY_A.tenant_id) for u in r.json()["items"] for m in u["memberships"])
    owner = next(u for u in r.json()["items"] if any(m["role"] == "OWNER" for m in u["memberships"]))
    response = env.client.post(f"/api/hm/platform/console/identities/{owner['id']}", json={"state": "DISABLED"})
    assert response.status_code == 200, response.text
    with psycopg.connect(env.db.admin_url) as c:
        assert c.execute("SELECT state FROM users WHERE id=%s", (owner['id'],)).fetchone()[0] == 'DISABLED'


def test_member_updates_ignore_stale_version_and_open_work(console_env):
    env = console_env
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        m = c.execute("SELECT * FROM memberships WHERE tenant_id=%s AND role='SALE'", (AGENCY_B.tenant_id,)).fetchone()
    body = {
        "version": m["version"],
        "role": "SALE",
        "state": "REVOKED",
        "sales_capability": False,
        "reason": "Synthetic revoke",
    }
    path = f"/api/hm/platform/console/members/{m['id']}"
    r = env.client.post(path, json=body)
    assert r.status_code == 200, r.text
    assert env.client.post(path, json=body).status_code == 200
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT version,state FROM memberships WHERE id=%s", (m["id"],)).fetchone() == {
            "version": m["version"] + 1,
            "state": "REVOKED",
        }
    assert env.client.get("/api/hm/platform/console/audit?q=CONSOLE_MEMBER").json()["total"] == 2


def test_identity_disabled_session_is_invalidated(console_env):
    env = console_env
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        u = c.execute(
            "SELECT u.* FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.tenant_id=%s AND m.role='SALE'",
            (AGENCY_B.tenant_id,),
        ).fetchone()
    r = env.client.post(
        f"/api/hm/platform/console/identities/{u['id']}",
        json={"version": u["session_version"], "state": "DISABLED", "reason": "Synthetic disable"},
    )
    assert r.status_code == 200, r.text
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT state,session_version FROM users WHERE id=%s", (u["id"],)).fetchone() == {
            "state": "DISABLED",
            "session_version": u["session_version"] + 1,
        }
        assert (
            c.execute("SELECT count(*) AS n FROM auth_sessions WHERE sale_id=%s", (u["legacy_sale_id"],)).fetchone()[
                "n"
            ]
            == 0
        )


def test_browser_readiness_activation_preserves_api_evidence(console_env):
    env = console_env
    invoice = order(env)
    settlement(env, invoice)
    readiness(env, sandbox_contract=False)
    # Invoke the shared domain too, avoiding reliance on an unrelated auth route.
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        activate(env, invoice)
    body = {
        "tenant_id": str(AGENCY_A.tenant_id),
        "integration_owner": "Website administrator",
        "evidence_reference": "Verified browser workflow",
        "terms_and_data_rights": True,
        "inventory_mapping": True,
        "safe_policy": True,
        "human_review": True,
        "reason": "Browser-only agency",
    }
    response = env.client.post("/api/hm/platform/console/readiness", json=body)
    assert response.status_code == 200, response.text
    assert activate(env, invoice)["fulfillment"] == "FULFILLED"
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        rows = c.execute(
            "SELECT channel,sandbox_contract FROM billing_readiness WHERE tenant_id=%s ORDER BY attestation_sequence",
            (AGENCY_A.tenant_id,),
        ).fetchall()
        assert rows == [
            {"channel": "API", "sandbox_contract": False},
            {"channel": "BROWSER", "sandbox_contract": False},
        ]
    assert env.client.get("/api/hm/platform/console/audit?q=CONSOLE_READINESS").json()["total"] == 1


def test_runtime_no_version_gate_and_existing_price_integrity(console_env):
    env = console_env
    runtime = env.client.get("/api/hm/platform/ai").json()["runtime"]
    body = {"version": runtime["version"], "daily_call_limit": 321, "reason": "Synthetic limit approval"}
    assert env.client.patch("/api/hm/platform/console/runtime", json=body).status_code == 200
    assert env.client.patch("/api/hm/platform/console/runtime", json=body).status_code == 200
    assert env.client.get("/api/hm/platform/ai").json()["runtime"]["daily_call_limit"] == 321
    price = {
        "provider": "synthetic",
        "model": "synthetic-model",
        "currency": "USD",
        "starts_at": "2026-01-01T00:00:00Z",
        "ends_at": "2027-01-01T00:00:00Z",
        "input_microunits_per_million": 1,
        "output_microunits_per_million": 2,
        "cached_microunits_per_million": 0,
        "approval_reference": "SYNTHETIC",
        "reason": "Fixture-only approval",
    }
    r = env.client.post("/api/hm/platform/console/prices", json=price)
    assert r.status_code == 201, r.text
    with psycopg.connect(env.db.admin_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE provider_price_versions SET model='changed' WHERE id=%s", (r.json()["id"],))
    price["ends_at"] = price["starts_at"]
    assert env.client.post("/api/hm/platform/console/prices", json=price).status_code == 409


def test_claim_reissue_has_no_token_leak(console_env):
    env = console_env
    created = env.client.post(
        "/api/hm/platform/tenants",
        json={
            "name": "Claim test",
            "slug": "claim-test",
            "owner_email": "claim@synthetic.invalid",
            "reason": "Synthetic fixture",
        },
    ).json()
    r = env.client.post(
        f"/api/hm/platform/console/tenants/{created['id']}/owner-claim",
        json={"owner_email": "replacement@synthetic.invalid", "reason": "Verified correction"},
    )
    assert r.status_code == 202, r.text
    assert "token" not in r.text and "digest" not in r.text
    setup = env.client.get(f"/api/hm/platform/console/setup?tenant_id={created['id']}").json()
    assert (
        len(setup["claims"]) == 1 and setup["claims"][0]["expected_verified_email"] == "replacement@synthetic.invalid"
    )
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute("SELECT count(*) AS n FROM identity_mail_outbox WHERE tenant_id=%s", (created["id"],)).fetchone()[
                "n"
            ]
            == 2
        )


def test_unknown_costs_are_not_zero(console_env):
    r = console_env.client.get("/api/hm/platform/console/ai").json()
    assert r["costs"] == [] and r["trend"] == [] and r["credits_committed"] == 0
    assert r["timezone"] == "Asia/Ho_Chi_Minh"
    assert "encrypted" not in json.dumps(r)


def test_report_reconciles_currencies_unknowns_and_agency_scope(console_env):
    env = console_env
    instant = env.instant
    with psycopg.connect(env.db.admin_url) as c:
        for agency, currency, actual in ((AGENCY_A, "USD", 2500), (AGENCY_A, "VND", None), (AGENCY_B, "USD", 7000)):
            snapshot, price = uuid4(), uuid4()
            attempt = str(uuid4())
            c.execute("SELECT set_config('app.tenant_id',%s,true)", (str(agency.tenant_id),))
            c.execute(
                "INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) VALUES(%s,%s,'SANDBOX','SYNTHETIC',%s,%s,%s,%s,1,1,0,0,1000)",
                (
                    snapshot,
                    agency.tenant_id,
                    attempt,
                    instant - timedelta(days=1),
                    instant + timedelta(days=1),
                    instant + timedelta(days=1),
                ),
            )
            c.execute(
                "INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) VALUES(%s,'synthetic','fixture',%s,%s,%s,1,1,0,'SYNTHETIC','fixture-only')",
                (price, currency, instant - timedelta(days=1), instant + timedelta(days=1)),
            )
            c.execute(
                "INSERT INTO ai_quota_attempts(id,tenant_id,day,service,model,settings_version,state) VALUES(%s,%s,%s,'fixture','fixture',1,'DISPATCHED')",
                (attempt, agency.tenant_id, instant.date()),
            )
            c.execute(
                "INSERT INTO provider_cost_attempts(id,tenant_id,actor_id,actor_kind,authority_version,identity_version,payer,entitlement_id,price_id,currency,ceiling_microunits,state,input_tokens,output_tokens,cached_tokens,actual_cost_microunits,cost_coverage,dispatched_at,finished_at) VALUES(%s,%s,'fixture','MEMBER',1,1,'TENANT',%s,%s,%s,10000,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    attempt,
                    agency.tenant_id,
                    snapshot,
                    price,
                    currency,
                    "SUCCEEDED" if actual is not None else "DISPATCHED",
                    10 if actual is not None else None,
                    2 if actual is not None else None,
                    0 if actual is not None else None,
                    actual,
                    "KNOWN" if actual is not None else "UNKNOWN",
                    instant - timedelta(minutes=1),
                    instant if actual is not None else None,
                ),
            )
    global_report = env.client.get("/api/hm/platform/console/ai").json()
    groups = {x["currency"]: x for x in global_report["costs"]}
    assert groups["USD"]["measured_microunits"] == 9500
    assert groups["USD"]["attempts"] == 2
    assert groups["VND"]["measured_microunits"] is None
    assert groups["VND"]["unknown_attempts"] == 1
    scoped = env.client.get(f"/api/hm/platform/console/ai?tenant_id={AGENCY_A.tenant_id}").json()
    assert next(x for x in scoped["costs"] if x["currency"] == "USD")["measured_microunits"] == 2500
    assert {x["tenant_id"] for x in scoped["agencies"]} == {str(AGENCY_A.tenant_id)}
    assert sum(x["attempts"] for x in scoped["trend"]) == 2
    for period in ('day', 'week', 'month'):
        response = env.client.get('/api/hm/platform/console/ai?period=' + period)
        assert response.status_code == 200, response.text
        report = response.json()
        assert sum(row['attempts'] for row in report['trend']) == sum(row['attempts'] for row in report['costs'])
        for row in report['trend']:
            bucket = datetime.fromisoformat(row['day'])
            assert bucket.minute == bucket.second == 0
            assert period == 'day' or bucket.hour == 0
            assert bucket.utcoffset() == timedelta(hours=7)


def test_console_upgrade_preserves_buyer_chat_and_ai_delegation(console_env, monkeypatch):
    from fastapi.testclient import TestClient

    from src.api.main import app
    from src.services import public_tenant_service

    monkeypatch.setattr(public_tenant_service, "settings", database.settings)

    env = console_env
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime")
        c.execute("GRANT EXECUTE ON FUNCTION customer_chatbot_delegate(text) TO pilot_runtime")
        c.execute("UPDATE tenants SET state='ACTIVE' WHERE id=%s", (AGENCY_A.tenant_id,))
        c.execute(
            "INSERT INTO tenant_public_routes(id,tenant_id,host,slug,approved,catalog_enabled,intake_enabled) VALUES(%s,%s,'localhost','console-buyer',true,true,true)",
            (uuid4(), AGENCY_A.tenant_id),
        )
        c.execute(
            "INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,chatbot_enabled,changed_by) SELECT %s,coalesce((SELECT max(version) FROM tenant_ai_policy_versions WHERE tenant_id=%s),0)+1,p.approved_presets[1],least(p.max_input_characters,1000),true,(SELECT user_id FROM memberships WHERE tenant_id=%s AND sales_capability AND state='ACTIVE' LIMIT 1) FROM platform_ai_policy_versions p JOIN platform_ai_policy_current pc ON pc.version=p.version",
            (AGENCY_A.tenant_id, AGENCY_A.tenant_id, AGENCY_A.tenant_id),
        )
    database.run_migrations(tenant_upgrade=True, target_version=62)
    prefix = "/api/hm/agencies/console-buyer"
    headers = {"Origin": "http://localhost:3000", "X-HomeMatch": "1", "X-HomeMatch-Role": "CUSTOMER"}
    with (
        TestClient(app, base_url="http://localhost:3000", headers=headers) as first,
        TestClient(app, base_url="http://localhost:3000", headers=headers) as second,
    ):
        a = first.post(prefix + "/customer/session", json={})
        b = second.post(prefix + "/customer/session", json={})
        assert a.status_code == b.status_code == 201, (a.text, b.text)
        conversation = a.json()["conversation_id"]
        assert first.get(prefix + "/conversations/" + conversation).status_code == 200
        assert first.get(prefix + "/customer/assistant-settings").json()["enabled"] is True
        sent = first.post(
            prefix + "/conversations/" + conversation + "/messages",
            json={"text": "Synthetic policy repair check", "client_message_id": str(uuid4())},
        )
        assert sent.status_code == 201, sent.text
        assert first.get(prefix + "/conversations/" + conversation + "/messages").status_code == 200
        assert second.get(prefix + "/conversations/" + conversation).status_code in (401, 404)
    assert env.client.get("/api/hm/platform/console/overview").status_code == 200
    with database.db() as c:
        c.execute("SELECT set_config('app.console_internal','verified',true)")
        assert c.execute("SELECT to_regprocedure('console_internal()') AS fn").fetchone()["fn"] is None
        assert c.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"] == 0


def test_shared_access_policies_match_pre_console_schema(console_env):
    with psycopg.connect(console_env.db.admin_url) as c:
        actual = c.execute("SELECT tablename,policyname,qual,with_check FROM pg_policies WHERE (tablename='tickets' AND policyname='active_authority') OR (tablename='tenant_ai_policy_versions' AND policyname='policy_reader') OR (tablename='memberships' AND policyname='membership_authority_update') ORDER BY tablename").fetchall()
        assert c.execute("SELECT count(*) FROM pg_policies WHERE policyname LIKE 'console_%'").fetchone()[0] == 0
    def normalize(rows):
        return [tuple(re.sub(r'[\s()]', '', value) if isinstance(value, str) else value for value in row) for row in rows]
    assert normalize(actual) == normalize(console_env.pre_console_policies)
