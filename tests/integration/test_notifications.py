"""Separate non-owner scheduler, encrypted mail, fake transport and clock."""

from dataclasses import replace
from datetime import timedelta

import psycopg
import pytest
from psycopg.rows import dict_row

from src.core import database
from src.services import job_service as jobs
from src.services import notification_service as notices
from tests.fixtures.tenants import AGENCY_A
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_billing_lifecycle import active, billing_env, clock, order, settlement  # noqa: F401
from tests.integration.test_identity_lifecycle import invitation, lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, isolation_database  # noqa: F401


@pytest.fixture
def notice_env(billing_env, monkeypatch):  # noqa: F811
    env = billing_env
    database.run_migrations(tenant_upgrade=True, target_version=24)
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "DO $$ BEGIN IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='pilot_scheduler') THEN CREATE ROLE pilot_scheduler LOGIN NOSUPERUSER NOBYPASSRLS; END IF; END $$"
        )
        c.execute(
            "GRANT EXECUTE ON FUNCTION pilot_maintenance_tick(),notification_pending(),notification_materialize(uuid,text),notification_mail_claim(text),notification_mail_finish(uuid,text,text),notification_mail_authorized(uuid,text,text) TO pilot_scheduler"
        )
        c.execute("GRANT SELECT ON usage_grant_revocations TO pilot_runtime")
    selected = replace(
        database.settings, worker_database_url=env.db.runtime_url.replace("pilot_runtime@", "pilot_scheduler@")
    )
    monkeypatch.setattr(jobs, "settings", selected)
    return env


class RecordingSMTP:
    def __init__(self):
        self.messages = []

    def send(self, row, subject, text):
        self.messages.append((row["id"], row["recipient"], subject, text))


def events(env):
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        return c.execute("SELECT * FROM notification_events ORDER BY created_at,id").fetchall()


def mail(env):
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        return c.execute("SELECT * FROM identity_mail_outbox ORDER BY created_at,id").fetchall()


def test_payment_awaiting_and_activation_are_distinct_and_retries_deduplicate(notice_env):
    from tests.integration.test_billing_lifecycle import activate, readiness

    env = notice_env
    invoice = order(env)
    settlement(env, invoice, reference="synthetic-repeat")
    settlement(env, invoice, reference="synthetic-repeat")
    assert [x["purpose"] for x in events(env)] == ["PAYMENT_AWAITING_ACTIVATION"]
    notices.maintain()
    notices.maintain()
    transport = RecordingSMTP()
    assert notices.deliver_one(transport)["outcome"] == "SENT"
    assert notices.deliver_one(transport) is None
    assert "Chưa bắt đầu kỳ trả phí" in transport.messages[0][3]
    readiness(env)
    activate(env, invoice)
    activate(env, invoice)
    assert sorted(x["purpose"] for x in events(env)) == ["PAYMENT_AWAITING_ACTIVATION", "TERM_ACTIVATED"]
    notices.maintain()
    assert notices.deliver_one(transport)["outcome"] == "SENT"
    assert len(transport.messages) == 2 and str(AGENCY_A.tenant_id) in transport.messages[1][3]


def test_reminders_absolute_cutoffs_and_cancelled_renewal(notice_env):
    from tests.integration.test_billing_lifecycle import owner

    env = notice_env
    active(env)
    for days in (23, 27, 29):
        clock(env, env.instant + timedelta(days=days))
        notices.maintain()
        notices.maintain()
    assert sorted(x["purpose"] for x in events(env) if x["purpose"].startswith("RENEWAL")) == [
        "RENEWAL_1",
        "RENEWAL_3",
        "RENEWAL_7",
    ]
    owner(env, "cancel")
    for days in (30, 37, 60, 90):
        clock(env, env.instant + timedelta(days=days))
        notices.maintain()
        notices.maintain()
    kinds = [x["purpose"] for x in events(env)]
    for purpose in ("TERM_ENDED", "MANUAL_CUTOFF", "SELF_SERVICE_CUTOFF", "DELETE_ELIGIBLE"):
        assert kinds.count(purpose) == 1
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute("SELECT count(*) AS n FROM lifecycle_work_items WHERE kind='RETENTION_ELIGIBLE'").fetchone()["n"]
            == 1
        )
        assert c.execute("SELECT state FROM tenants WHERE id=%s", (AGENCY_A.tenant_id,)).fetchone()["state"] == "ACTIVE"


def test_cancel_before_reminder_suppresses_reminders_but_not_paid_rights(notice_env):
    from tests.integration.test_billing_lifecycle import owner

    env = notice_env
    active(env)
    owner(env, "cancel")
    clock(env, env.instant + timedelta(days=29))
    notices.maintain()
    assert not any(x["purpose"].startswith("RENEWAL") for x in events(env))
    assert len(owner(env)["terms"]) == 1


def test_scheduler_missed_boundary_fulfills_once_without_mail_dependency(notice_env):
    from tests.integration.test_billing_lifecycle import counts, owner

    env = notice_env
    active(env)
    renewal = order(env)
    settlement(env, renewal)
    assert counts(env) == (1, 1, 2)
    clock(env, env.instant + timedelta(days=32))
    notices.maintain()
    notices.maintain()
    assert counts(env) == (2, 2, 2)
    assert owner(env)["terms"][0]["starts_at"] == owner(env)["terms"][1]["ends_at"]
    assert [x["purpose"] for x in events(env)].count("TERM_ACTIVATED") == 2


def test_known_delivery_rejection_retries_without_losing_payment(notice_env):
    env = notice_env
    active(env)
    notices.maintain()

    class Reject:
        def send(self, *args):
            raise notices.DeliveryRejectedError("synthetic rejection")

    result = notices.deliver_one(Reject())
    row = next(x for x in mail(env) if x["id"] == result["id"])
    assert row["delivery_state"] == "QUEUED" and row["attempts"] == 1 and row["error_code"] == "DELIVERY_REJECTED"
    with psycopg.connect(env.db.admin_url) as c:
        c.execute("UPDATE identity_mail_outbox SET next_attempt_at=clock_timestamp() WHERE id=%s", (row["id"],))
    assert notices.deliver_one(RecordingSMTP())["outcome"] == "SENT"
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM billing_terms").fetchone()["n"] == 1
        assert c.execute("SELECT count(*) AS n FROM usage_grants").fetchone()["n"] == 1


def test_unknown_delivery_and_worker_crash_never_automatically_resend(notice_env):
    env = notice_env
    active(env)
    notices.maintain()

    class Unknown:
        def send(self, *args):
            raise notices.DeliveryUnknownError("synthetic ambiguous response")

    first = notices.deliver_one(Unknown())
    assert first["outcome"] == "UNKNOWN"
    with jobs.worker_db() as c:
        claimed = c.execute("SELECT * FROM notification_mail_claim('synthetic-lease-hash')").fetchone()
    assert claimed
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE identity_mail_outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
            (claimed["id"],),
        )
    notices.maintain()
    assert notices.deliver_one(RecordingSMTP()) is None
    assert all(x["delivery_state"] == "UNKNOWN" for x in mail(env))


def test_normal_runtime_cannot_run_global_maintenance_or_claim_mail(notice_env):
    with database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT pilot_maintenance_tick()")
    with database.db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT notification_mail_claim('forged')")


def test_identity_invitation_uses_fragment_secret_and_expired_authority_cancels(notice_env, lifecycle):  # noqa: F811
    env = notice_env
    token = invitation(lifecycle, "mail-new@synthetic.invalid")
    transport = RecordingSMTP()
    assert notices.deliver_one(transport)["outcome"] == "SENT"
    assert "#token=" + token in transport.messages[0][3]
    assert "?token=" not in transport.messages[0][3]
    invitation(lifecycle, "mail-expired@synthetic.invalid")
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE invitations SET expires_at=clock_timestamp()-interval '1 second' WHERE email='mail-expired@synthetic.invalid'"
        )
    assert notices.deliver_one(transport)["outcome"] == "CANCELLED"
    assert len(transport.messages) == 1


def test_old_owner_does_not_receive_queued_financial_notices(notice_env):
    env = notice_env
    active(env)
    notices.maintain()
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE users SET verified_email=%s WHERE id=%s", ("changed-owner@synthetic.invalid", AGENCY_A.owner_id)
        )
    assert notices.deliver_one(RecordingSMTP())["outcome"] == "CANCELLED"


def test_manual_bank_work_item_and_delivery_disabled_by_default(notice_env):
    env = notice_env
    assert notices.maintain()["gateway_reconciliation_enabled"] is False
    notices.maintain()
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute("SELECT count(*) AS n FROM lifecycle_work_items WHERE kind='BANK_RECONCILIATION'").fetchone()["n"]
            == 1
        )
    assert notices.deliver_one() is None


def test_usage_and_key_budget_warnings_derive_from_real_pending_reservations(notice_env, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from uuid import uuid4

    from src.core.tenant_context import tenant_scope
    from src.models.billing import BillingOrder
    from src.models.public_api import AnalysisRequest
    from src.services import api_credential_service as keys
    from src.services import usage_service as usage
    from tests.integration.test_billing_lifecycle import activate, owner, readiness
    from tests.integration.test_tenant_isolation import context

    env = notice_env
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "INSERT INTO billing_plan_versions VALUES('synthetic-warning-plan',100,100,30,10,1000,10,5,2000,'SYNTHETIC-NOT-LIVE-OFFER',clock_timestamp())"
        )
        c.execute(
            "GRANT SELECT ON jobs,job_outbox,usage_input_revisions,usage_operations,usage_request_keys,usage_credit_entries,usage_outputs,platform_ai_policy_versions,platform_ai_policy_current,tenant_ai_policy_versions,tenant_provider_budgets,api_credentials,api_key_events TO pilot_runtime"
        )
        c.execute(
            "GRANT INSERT ON jobs,job_outbox,usage_input_revisions,usage_operations,usage_request_keys,api_credentials,api_key_events TO pilot_runtime"
        )
        c.execute("GRANT UPDATE ON usage_input_revisions,api_credentials TO pilot_runtime")
        c.execute("GRANT UPDATE(id) ON usage_grants TO pilot_runtime")
        c.execute("GRANT SELECT ON ai_runtime_settings TO pilot_runtime")
        c.execute("UPDATE ai_runtime_settings SET assistance_enabled=true")
        c.execute(
            "INSERT INTO platform_ai_policy_versions VALUES(1,ARRAY['synthetic-model'],ARRAY['synthetic-v1'],2000,false,'APPROVED','FIXTURE-ONLY-NOT-LIVE-APPROVAL',clock_timestamp())"
        )
        c.execute("INSERT INTO platform_ai_policy_current VALUES(1,1)")
        c.execute(
            "INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,changed_by) VALUES(%s,1,'synthetic-v1',1000,%s)",
            (AGENCY_A.tenant_id, AGENCY_A.owner_id),
        )
        c.execute(
            "INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference) VALUES(%s,%s,'TENANT',clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 hour','USD',10,1,10,'SYNTHETIC-COST-CEILING')",
            (uuid4(), AGENCY_A.tenant_id),
        )
    invoice = owner(
        env, "order", BillingOrder(kind="BASE_TERM", version_id="synthetic-warning-plan", request_key="warnings")
    )
    settlement(env, invoice)
    readiness(env)
    activate(env, invoice)
    monkeypatch.setattr(
        keys, "settings", replace(database.settings, api_key_secret="synthetic-warning-secret-at-least-32-characters")
    )
    with tenant_scope(context(AGENCY_A)), database.db() as c:
        issued = keys.issue(
            c, "Synthetic warning key", ["analysis:write", "jobs:read"], datetime.now(UTC) + timedelta(hours=1), 10
        )
    with database.db() as c:
        ctx = keys.authenticate(
            c, SimpleNamespace(headers={"authorization": "Bearer " + issued["key"]}), "analysis:write"
        )
    with tenant_scope(ctx), database.db() as c:
        inventory = c.execute("SELECT inventory_version FROM tenants WHERE id=%s", (AGENCY_A.tenant_id,)).fetchone()[
            "inventory_version"
        ]
        for index in range(9):
            usage.analyze(
                c,
                AnalysisRequest(
                    inquiry_external_id=f"synthetic-warning-{index}",
                    input_revision=1,
                    text="Synthetic buyer criteria",
                    inventory_version=inventory,
                    policy_version=1,
                ),
                f"warning-request-{index}",
                model_version="synthetic-model",
            )
    notices.maintain()
    notices.maintain()
    purposes = [x["purpose"] for x in events(env)]
    for purpose in ("USAGE_70", "USAGE_90", "KEY_BUDGET_70", "KEY_BUDGET_90"):
        assert purposes.count(purpose) == 1
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM usage_operations WHERE state='RESERVED'").fetchone()["n"] == 9
        assert c.execute("SELECT count(*) AS n FROM provider_cost_attempts").fetchone()["n"] == 0


def test_operator_work_review_is_audited_and_does_not_settle_money_or_grants(notice_env):
    from src.api.routes.lifecycle import Review, command

    env = notice_env
    notices.maintain()
    with database.db() as c:
        before = command(c, env.request, "view")
    assert len(before["work_items"]) == 1
    item = before["work_items"][0]
    body = Review(
        id=item["id"],
        evidence_reference="SYNTHETIC-BANK-REVIEW-NO-REAL-STATEMENT",
        reason="Synthetic reconciliation checked",
    )
    with database.db() as c:
        assert command(c, env.request, "complete", body)["financial_fulfillment_changed"] is False
    with database.db() as c:
        command(c, env.request, "complete", body)
    with psycopg.connect(env.db.admin_url, row_factory=dict_row) as c:
        assert (
            c.execute(
                "SELECT count(*) AS n FROM platform_audit_events WHERE action='LIFECYCLE_WORK_REVIEWED'"
            ).fetchone()["n"]
            == 1
        )
        assert c.execute("SELECT count(*) AS n FROM billing_receipts").fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM usage_grants").fetchone()["n"] == 0


def test_only_operator_mfa_can_review_unknown_mail_and_retry_count_never_resets(notice_env):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from src.api.routes.lifecycle import MailReview, command

    env = notice_env
    active(env)
    notices.maintain()

    class Unknown:
        def send(self, *args):
            raise notices.DeliveryUnknownError("synthetic accepted-or-not")

    sent = notices.deliver_one(Unknown())
    body = MailReview(
        id=sent["id"],
        outcome="NOT_DELIVERED",
        evidence_reference="SYNTHETIC-CONFIRMED-NOT-DELIVERED",
        reason="Synthetic provider reconciliation",
    )
    with pytest.raises(HTTPException), database.db() as c:
        command(c, SimpleNamespace(cookies={}), "mail_review", body)
    with database.db() as c:
        command(c, env.request, "mail_review", body)
    row = next(x for x in mail(env) if x["id"] == sent["id"])
    assert row["attempts"] == 1 and row["delivery_state"] == "QUEUED"
    assert notices.deliver_one(RecordingSMTP())["outcome"] == "SENT"


def test_expired_or_replaced_mail_lease_cannot_authorize_late_sender(notice_env):
    env = notice_env
    active(env)
    notices.maintain()
    with jobs.worker_db() as c:
        claimed = c.execute("SELECT * FROM notification_mail_claim('old-lease')").fetchone()
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(
            "UPDATE identity_mail_outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
            (claimed["id"],),
        )
    with jobs.worker_db() as c:
        assert not c.execute(
            "SELECT notification_mail_authorized(%s,'','old-lease') AS valid", (claimed["id"],)
        ).fetchone()["valid"]
    notices.maintain()
    with jobs.worker_db() as c:
        assert not c.execute(
            "SELECT notification_mail_authorized(%s,'','replacement-lease') AS valid", (claimed["id"],)
        ).fetchone()["valid"]
    assert next(x for x in mail(env) if x["id"] == claimed["id"])["delivery_state"] == "UNKNOWN"


def test_outbox_lock_prevents_replacing_sender_during_smtp(notice_env):
    env = notice_env
    active(env)
    notices.maintain()

    class CompetingReviewer:
        def send(self, row, subject, text):
            with psycopg.connect(env.db.admin_url) as other:
                other.execute("SET LOCAL lock_timeout='100ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    other.execute("UPDATE identity_mail_outbox SET delivery_state='QUEUED' WHERE id=%s", (row["id"],))

    result = notices.deliver_one(CompetingReviewer())
    assert result["outcome"] == "SENT"
    assert next(x for x in mail(env) if x["id"] == result["id"])["delivery_state"] == "SENT"
