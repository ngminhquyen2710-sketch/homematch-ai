"""Optional training progress cannot attest business readiness or mint capacity."""

import psycopg
from fastapi import HTTPException

from src.core.tenant_context import current_tenant
from src.services import billing_service as billing
from src.services import workspace_service as workspace

TOUR_VERSION = 1


def tours(row):
    permissions = workspace.permissions(row)
    return (
        (["admin"] if permissions["ai_manage"] else [])
        + (["developer"] if permissions["key_manage"] else [])
        + (["sales"] if permissions["sales"] else [])
    )


def checklist(c, row):
    verified_owner = c.execute(
        "SELECT EXISTS(SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.role='OWNER' AND m.state='ACTIVE' AND u.state='ACTIVE' AND u.verified_email IS NOT NULL) AS verified"
    ).fetchone()["verified"]
    can_finance = workspace.permissions(row)["billing_manage"]
    view = billing.view(c) if can_finance else None
    readiness = view["readiness"] if view else None
    return {
        "verified_owner": verified_owner,
        "finance_visible": can_finance,
        "payment_received": bool(
            view
            and any(
                invoice["purpose"] == "FIRST_TERM"
                and invoice["status"] == "PAID"
                and invoice["fulfillment"] in ("AWAITING_ACTIVATION", "FULFILLED")
                for invoice in view["invoices"]
            )
        ),
        "readiness": readiness,
        "subscription": view["subscription"] if view else None,
        "optional_training_only": True,
    }


def view(c):
    row = workspace.member(c)
    if not c.execute("SELECT to_regclass('onboarding_progress') AS name").fetchone()["name"]:
        raise HTTPException(503, "ONBOARDING_MIGRATION_REQUIRED")
    return {
        "tour_version": TOUR_VERSION,
        "applicable_tours": tours(row),
        "progress": c.execute(
            "SELECT tour,tour_version,step,dismissed,completed,revision FROM onboarding_progress ORDER BY tour"
        ).fetchall(),
        "checklist": checklist(c, row),
    }


def save(c, tour, body):
    row = workspace.member(c)
    if tour not in tours(row):
        raise HTTPException(403, "TOUR_ROLE_UNAVAILABLE")
    if body.tour_version != TOUR_VERSION or (body.completed and body.step != 3):
        raise HTTPException(409, "TOUR_VERSION_OR_COMPLETION_CONFLICT")
    ctx = current_tenant()
    old = c.execute(
        "SELECT revision FROM onboarding_progress WHERE tour=%s AND tour_version=%s FOR UPDATE", (tour, TOUR_VERSION)
    ).fetchone()
    if body.revision != (old["revision"] if old else 0):
        raise HTTPException(409, "TOUR_PROGRESS_CHANGED")
    try:
        if old:
            result = c.execute(
                "UPDATE onboarding_progress SET step=%s,dismissed=%s,completed=%s,revision=revision+1,updated_at=clock_timestamp() WHERE tour=%s AND tour_version=%s RETURNING tour,tour_version,step,dismissed,completed,revision",
                (body.step, body.dismissed, body.completed, tour, TOUR_VERSION),
            ).fetchone()
        else:
            result = c.execute(
                "INSERT INTO onboarding_progress(tenant_id,membership_id,tour,tour_version,step,dismissed,completed) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING tour,tour_version,step,dismissed,completed,revision",
                (ctx.tenant_id, ctx.membership_id, tour, TOUR_VERSION, body.step, body.dismissed, body.completed),
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "TOUR_PROGRESS_CHANGED") from None
    return result
