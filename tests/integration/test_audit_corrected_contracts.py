"""Exact regressions for the four independently rechecked Phase 1 contracts."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from src.core import database
from src.models.consultation import RequirementPatch, SaleIntake
from src.services import consultation_service as work
from src.services import consultation_sharing
from tests.fixtures.tenants import AGENCY_A
from tests.integration.test_consultation_sharing import (  # noqa: F401
    approved,
    business_api,
    isolation_database,
    pilot_cluster,
    pilot_database,
    public_api,
    workflow_api,
)
from tests.integration.test_consultation_sharing import (
    lifecycle as lifecycle,
)
from tests.integration.test_consultation_sharing import (
    share_api as share_api,
)
from tests.integration.test_consultation_workflow import sales_db as sales_db  # noqa: F401
from tests.integration.test_identity_lifecycle import PASSWORD


def test_intake_has_no_proposal_and_duplicate_scope_is_assignee_or_unassigned(sales_db):
    reference = "audit-reference"

    def intake(actor, key, separate=False):
        with database.db(write=True) as c:
            return work.intake(
                c,
                actor,
                SaleIntake(
                    text="Synthetic intake only",
                    enquiry_reference=reference,
                    idempotency_key=key,
                    create_separate=separate,
                ),
            )

    first = intake("s1", "audit-s1")
    with database.db() as c:
        state = work.workflow(c, first["id"], "s1")
        assert state["proposal"] is None and state["requirement"] is None
        assert (
            c.execute(
                "SELECT count(*) AS n FROM criteria_proposals WHERE conversation_id=%s", (first["id"],)
            ).fetchone()["n"]
            == 0
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM audit_events WHERE ticket_id=%s AND action='SALE_INTAKE'",
                (first["ticket_id"],),
            ).fetchone()["n"]
            == 1
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM idempotency_receipts WHERE operation='SALE_INTAKE' AND key='audit-s1'"
            ).fetchone()["n"]
            == 1
        )
        assert work.duplicates(c, "s1", reference)
        assert not work.duplicates(c, "s2", reference)
    # Same agency/legacy scope, another assignee is intentionally outside duplicate visibility.
    second = intake("s2", "audit-s2")
    assert second["id"] != first["id"]
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as conflict:
        intake("s1", "audit-s1-new")
    assert conflict.value.status_code == 409
    assert intake("s1", "audit-separate", True)["id"] != first["id"]
    with database.db(write=True) as c:
        c.execute("UPDATE tickets SET assigned_sale=NULL WHERE id=%s", (second["ticket_id"],))
        assert second["id"] in {r["id"] for r in work.duplicates(c, "s1", reference)}
        meta = work.workflow(c, first["id"], "s1")["conversation"]
        work.propose_patch(
            c,
            first["id"],
            "s1",
            RequirementPatch(
                ticket_version=meta["ticket_version"], patch={"budget": 3_000_000_000}, idempotency_key="audit-propose"
            ),
        )
        assert work.workflow(c, first["id"], "s1")["proposal"] is not None


def test_owner_transfer_without_platform_grants_or_mfa_is_atomic(lifecycle):
    clients, env, _ = lifecycle
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        members = c.execute(
            "SELECT id,user_id,legacy_sale_id FROM memberships WHERE tenant_id=%s", (AGENCY_A.tenant_id,)
        ).fetchall()
        old = next(r for r in members if r["legacy_sale_id"] == "owner-a")
        successor = next(r for r in members if r["legacy_sale_id"] == "sale-a")
        assert (
            c.execute(
                "SELECT count(*) AS n FROM platform_grants WHERE user_id=ANY(%s)",
                ([old["user_id"], successor["user_id"]],),
            ).fetchone()["n"]
            == 0
        )
        assert (
            c.execute("SELECT count(*) AS n FROM identity_mfa WHERE user_id=%s", (old["user_id"],)).fetchone()["n"] == 0
        )
    response = clients["owner-a"].post(
        "/api/hm/workspace/ownership/transfer",
        json={"successor_membership_id": str(successor["id"]), "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        assert c.execute(
            "SELECT role,billing_manage,key_manage FROM memberships WHERE id=%s", (old["id"],)
        ).fetchone() == {"role": "ADMIN", "billing_manage": False, "key_manage": False}
        assert c.execute("SELECT role FROM memberships WHERE id=%s", (successor["id"],)).fetchone()["role"] == "OWNER"
        assert (
            c.execute("SELECT count(*) AS n FROM audit_events WHERE action='OWNERSHIP_TRANSFERRED'").fetchone()["n"]
            == 1
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM platform_grants WHERE user_id=ANY(%s)",
                ([old["user_id"], successor["user_id"]],),
            ).fetchone()["n"]
            == 0
        )
    assert clients["owner-a"].get("/api/hm/staff/accounts").status_code == 401


@pytest.mark.parametrize("stored_status,expiry", [("CURRENT", "source"), ("WITHDRAWN", "source"), ("CURRENT", "token")])
def test_revoke_expired_current_pointer_without_issue_policy_or_open_conversation(
    share_api, monkeypatch, stored_status, expiry
):
    clients, env = share_api
    sale = clients["sale-a"]
    path, publication = approved(sale)
    meta = sale.get(path).json()
    command_path = path + "/publications/" + publication
    link = sale.post(
        command_path + "/share",
        json={
            "ticket_version": meta["ticket_version"],
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "idempotency_key": str(uuid4()),
        },
    )
    assert link.status_code == 200, link.text
    meta = sale.get(path).json()
    with psycopg.connect(env.admin_url) as c:
        if expiry == "source":
            c.execute(
                "UPDATE recommendation_publications SET status=%s,snapshot=jsonb_set(snapshot,'{source_fresh_until}',to_jsonb(%s::text)) WHERE id=%s",
                (stored_status, (datetime.now(UTC) - timedelta(seconds=1)).isoformat(), publication),
            )
        else:
            c.execute(
                "UPDATE customer_sessions SET public_expires=now()-interval '1 second' WHERE id=%s",
                (meta["session_id"],),
            )
        c.execute("UPDATE conversations SET status='CLOSED' WHERE id=%s", (meta["id"],))
        c.execute("DELETE FROM tenant_public_routes WHERE tenant_id=%s", (AGENCY_A.tenant_id,))
    monkeypatch.setattr(
        consultation_sharing, "settings", replace(consultation_sharing.settings, consultation_link_max_days=0)
    )
    command = {"ticket_version": meta["ticket_version"], "idempotency_key": str(uuid4())}
    response = sale.post(command_path + "/revoke-link", json=command)
    assert response.status_code == 200, response.text
    with psycopg.connect(env.admin_url, row_factory=dict_row) as c:
        row = c.execute(
            "SELECT public_hash,public_expires FROM customer_sessions WHERE id=%s", (meta["session_id"],)
        ).fetchone()
        assert row == {"public_hash": None, "public_expires": None}
        assert (
            c.execute(
                "SELECT count(*) AS n FROM audit_events WHERE ticket_id=%s AND action='CONSULTATION_LINK_REVOKED'",
                (meta["ticket_id"],),
            ).fetchone()["n"]
            == 1
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM idempotency_receipts WHERE operation='CONSULTATION_REVOKE' AND key=%s",
                (command["idempotency_key"],),
            ).fetchone()["n"]
            == 1
        )


@pytest.mark.parametrize("change", ["superseded", "not-current-pointer", "stale-version"])
def test_revoke_rejects_arbitrary_history_and_stale_ticket(share_api, change):
    clients, env = share_api
    sale = clients["sale-a"]
    path, publication = approved(sale)
    meta = sale.get(path).json()
    with psycopg.connect(env.admin_url) as c:
        if change == "superseded":
            c.execute("UPDATE recommendation_publications SET status='SUPERSEDED' WHERE id=%s", (publication,))
        if change == "not-current-pointer":
            c.execute("UPDATE tickets SET consultation_publication_id=NULL WHERE id=%s", (meta["ticket_id"],))
    response = sale.post(
        path + "/publications/" + publication + "/revoke-link",
        json={
            "ticket_version": meta["ticket_version"] + (1 if change == "stale-version" else 0),
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.status_code == 409, response.text
