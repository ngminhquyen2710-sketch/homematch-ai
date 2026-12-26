"""Customer projections and membership controls over existing authority/ledgers."""

from fastapi import HTTPException

from src.core.database import audit
from src.core.tenant_context import current_tenant
from src.services import entitlement_service as entitlements
from src.services import usage_service as usage


def member(c):
    ctx = current_tenant()
    if (
        not ctx
        or ctx.kind != "MEMBER"
        or not c.execute("SELECT tenant_member_authority_valid() AS valid").fetchone()["valid"]
    ):
        raise HTTPException(403, "WORKSPACE_AUTHORITY_REQUIRED")
    return c.execute("SELECT * FROM memberships WHERE id=%s", (ctx.membership_id,)).fetchone()


def permissions(row):
    return {
        "team_read": row["role"] in ("OWNER", "ADMIN"),
        "team_write": row["role"] == "OWNER",
        "invite": row["role"] in ("OWNER", "ADMIN"),
        "key_manage": row["role"] == "OWNER" or row["role"] == "ADMIN" and row["key_manage"],
        "billing_manage": row["role"] == "OWNER" or row["role"] == "ADMIN" and row["billing_manage"],
        "ai_manage": row["role"] in ("OWNER", "ADMIN"),
        "sales": row["sales_capability"],
    }


def usage_view(c):
    row = member(c)
    try:
        shared = usage.summary(c)
    except entitlements.CapabilityDeniedError as exc:
        shared = None
        read_reason = exc.reason
    else:
        read_reason = None
    term = c.execute(
        "SELECT id,ends_at FROM tenant_entitlement_snapshots WHERE kind='TERM' AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() ORDER BY starts_at DESC LIMIT 1"
    ).fetchone()
    counts = c.execute(
        "SELECT count(*) FILTER(WHERE state='COMMITTED') AS used,count(*) FILTER(WHERE state IN ('RESERVED','UNKNOWN')) AS reserved FROM usage_operations WHERE entitlement_id=%s AND actor_scope=%s AND payer='TENANT'",
        (term["id"] if term else None, "member:" + str(row["id"])),
    ).fetchone()
    blocking, payer = None, None
    try:
        payer = entitlements.require(c, "ANALYSIS").mode
    except entitlements.CapabilityDeniedError as exc:
        blocking = exc.reason
    cap = row["personal_action_cap"]
    if not blocking and payer == "TENANT":
        if not shared or shared["available"] <= 0:
            blocking = "CUSTOMER_CREDITS_EXHAUSTED"
        elif cap is not None and counts["used"] + counts["reserved"] >= cap:
            blocking = "ACTOR_ACTION_CAP_EXHAUSTED"
    return {
        "shared": shared,
        "read_reason": read_reason,
        "personal": {
            **counts,
            "cap": cap,
            "available": None if cap is None else max(0, cap - counts["used"] - counts["reserved"]),
        },
        "term_id": term["id"] if term else None,
        "resets_at": term["ends_at"] if term else None,
        "compute_payer": payer,
        "blocking_reason": blocking,
        "server_time": c.execute("SELECT clock_timestamp() AS instant").fetchone()["instant"],
    }


def overview(c):
    row = member(c)
    ctx = current_tenant()
    tenant = c.execute(
        "SELECT id,name,slug,environment,state,inventory_version FROM tenants WHERE id=%s", (ctx.tenant_id,)
    ).fetchone()
    capacity = {
        name.lower(): c.execute("SELECT tenant_capacity(%s) AS capacity", (name,)).fetchone()["capacity"]
        for name in ("LISTINGS", "MEMBERSHIPS", "API_KEYS")
    }
    counts = c.execute(
        "SELECT (SELECT count(*) FROM properties WHERE NOT archived) AS listings, (SELECT count(*) FROM memberships WHERE state='ACTIVE') AS memberships, (SELECT count(DISTINCT family_id) FROM api_credentials WHERE state='ACTIVE' AND expires_at>clock_timestamp()) AS api_keys"
    ).fetchone()
    return {
        "tenant": tenant,
        "membership": {k: row[k] for k in ("id", "role", "version", "sales_capability")},
        "permissions": permissions(row),
        "capacity": capacity,
        "counts": counts,
        "usage": usage_view(c),
    }


def team(c):
    actor = member(c)
    if not permissions(actor)["team_read"]:
        raise HTTPException(403, "MEMBER_ADMINISTRATION_REQUIRED")
    # Global user identity is joined only through visible same-tenant membership.
    return {
        "items": c.execute(
            "SELECT m.id,m.role,m.state,m.version,m.billing_manage,m.key_manage,m.sales_capability,m.personal_action_cap,u.verified_email FROM memberships m JOIN users u ON u.id=m.user_id ORDER BY m.role,m.id"
        ).fetchall(),
        "invitations": c.execute(
            "SELECT id,email,intended_role,expires_at,accepted_at FROM invitations ORDER BY expires_at DESC LIMIT 100"
        ).fetchall(),
        "can_write": actor["role"] == "OWNER",
        "self_id": actor["id"],
    }


def update_member(c, identifier, body):
    actor = member(c)
    if actor["role"] != "OWNER":
        raise HTTPException(403, "OWNER_REQUIRED")
    old = c.execute("SELECT * FROM memberships WHERE id=%s FOR UPDATE", (identifier,)).fetchone()
    if not old:
        raise HTTPException(404, "Membership is unavailable")
    if old["role"] == "OWNER" or identifier == actor["id"]:
        raise HTTPException(409, "USE_VERIFIED_OWNERSHIP_TRANSFER")
    if old["version"] != body.version:
        raise HTTPException(409, "MEMBERSHIP_VERSION_CHANGED")
    from src.services.membership_policy import authorize_change
    authorize_change(c, actor, old, sales_capability=body.sales_capability, state=body.state)
    result = c.execute(
        "UPDATE memberships SET role=%s,state=%s,billing_manage=%s,key_manage=%s,sales_capability=%s,personal_action_cap=%s WHERE id=%s RETURNING id,version,state",
        (
            body.role,
            body.state,
            body.billing_manage,
            body.key_manage,
            body.sales_capability,
            body.personal_action_cap,
            identifier,
        ),
    ).fetchone()
    audit(
        c,
        None,
        current_tenant().actor_id,
        "MEMBERSHIP_CAPABILITIES_CHANGED",
        {"membership_id": str(identifier), "version": result["version"]},
    )
    return result


def ai_bounds(c):
    member(c)
    row = c.execute(
        "SELECT p.approved_presets,p.max_input_characters,p.automatic_allowed FROM platform_ai_policy_versions p JOIN platform_ai_policy_current x ON x.version=p.version"
    ).fetchone()
    return dict(row) if row else {"approved_presets": [], "max_input_characters": None}
