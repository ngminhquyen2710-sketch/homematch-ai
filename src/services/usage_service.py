"""One durable operation and concrete credit reservation per computation."""

import hashlib
import math
from datetime import timedelta
from uuid import uuid4

import psycopg
from fastapi import HTTPException

from src.core.tenant_context import current_tenant
from src.models.public_api import AnalysisRequest, SearchResult
from src.services import entitlement_service as entitlements
from src.services import job_service as jobs


def enabled(c):
    return bool(c.execute("SELECT to_regclass('usage_operations') AS name").fetchone()["name"])


def digest(value):
    return hashlib.sha256(jobs.encode(value).encode()).hexdigest()


def resource_authority(c, conversation_id):
    ctx = current_tenant()
    if ctx.chatbot_conversation_id:
        if conversation_id != ctx.chatbot_conversation_id or not jobs.fresh_authority(c, ctx):
            raise HTTPException(403, 'CHATBOT_AUTHORITY_CHANGED')
        return
    if ctx.kind == "MEMBER":
        if (
            not conversation_id
            or not c.execute(
                "SELECT c.id FROM conversations c JOIN tickets t ON t.id=c.ticket_id "
                "JOIN memberships m ON m.legacy_sale_id=t.assigned_sale WHERE c.id=%s AND m.id=%s AND m.sales_capability "
                "AND m.state='ACTIVE'",
                (conversation_id, ctx.membership_id),
            ).fetchone()
        ):
            raise HTTPException(403, "Assigned conversation capability is required")
    elif ctx.kind != "API" or conversation_id is not None:
        raise HTTPException(403, "Analysis resource authority is unavailable")


def get(c, identifier):
    try:
        entitlements.require(c, "READ")
    except entitlements.CapabilityDeniedError as exc:
        raise HTTPException(403, exc.reason) from None
    ctx = current_tenant()
    if (
        ctx.kind == "API"
        and not c.execute(
            "SELECT tenant_api_authority_valid('analysis:read') OR tenant_api_authority_valid('analysis:write') OR tenant_api_authority_valid('jobs:read') AS valid"
        ).fetchone()["valid"]
    ):
        raise HTTPException(403, "ANALYSIS_READ_SCOPE_REQUIRED")
    row = c.execute("SELECT * FROM usage_operations WHERE id=%s", (identifier,)).fetchone()
    if not row:
        raise HTTPException(404, "Operation is unavailable")
    resource_authority(c, row["conversation_id"])
    output = c.execute("SELECT encrypted_result FROM usage_outputs WHERE operation_id=%s", (identifier,)).fetchone()
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "state": row["state"],
        "payer": row["payer"],
        "actions": row["actions"],
        "input_revision": row["input_revision"],
        "inventory_version": row["inventory_version"],
        "policy_version": row["agency_policy_version"],
        "result": jobs.decrypt(output["encrypted_result"]) if output else None,
    }


def analyze(
    c, request: AnalysisRequest, request_key, *, model_version, prompt_version="analysis-v1", conversation_id=None,
    sales_workflow=False, automatic_sales=True, chatbot_messages=None
):
    """Request DTO is closed: callers cannot choose payer, grant or cap actor."""
    if not isinstance(request, AnalysisRequest) or not isinstance(request_key, str) or not 1 <= len(request_key) <= 200:
        raise HTTPException(422, "Invalid analysis request")
    ctx = current_tenant()
    if not ctx or not jobs.fresh_authority(c, ctx):
        raise HTTPException(403, "AUTHORITY_CHANGED")
    resource_authority(c, conversation_id)
    if (
        ctx.kind == "API"
        and not c.execute("SELECT tenant_api_authority_valid('analysis:write') AS valid").fetchone()["valid"]
    ):
        raise HTTPException(403, "ANALYSIS_SCOPE_REQUIRED")
    normalized = request.model_dump(mode="json")
    payload_digest = digest(
        {"request": normalized, "conversation": conversation_id, "model": model_version, "prompt": prompt_version}
    )
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-usage:'||%s,0))", (str(ctx.tenant_id),))
    replay = c.execute("SELECT * FROM usage_request_keys WHERE request_key=%s", (request_key,)).fetchone()
    if replay:
        if replay["payload_digest"] != payload_digest:
            raise HTTPException(409, "IDEMPOTENCY_CONFLICT")
        return get(c, replay["operation_id"])
    resource = ("chatbot:" if chatbot_messages is not None else "conversation:") + conversation_id if conversation_id else "inquiry:" + request.inquiry_external_id
    input_digest = digest(request.text)
    # Fresh-key replay uses recorded work and current data/read authority, even
    # when no fresh-compute credits or current provider budget remain.
    platform = c.execute("SELECT version FROM platform_ai_policy_current").fetchone()
    fingerprint = digest(
        {
            "tenant": str(ctx.tenant_id),
            "resource": resource,
            "input": input_digest,
            "inventory": request.inventory_version,
            "agency": request.policy_version,
            "platform": platform["version"] if platform else None,
            "model": model_version,
            "prompt": prompt_version,
            "repair": str(ctx.maintenance_id) if ctx.maintenance_id else None,
            **({'turn':request.input_revision} if chatbot_messages is not None else {}),
        }
    )
    existing = c.execute("SELECT id FROM usage_operations WHERE fingerprint=%s", (fingerprint,)).fetchone()
    if existing:
        result = get(c, existing["id"])
        c.execute(
            "INSERT INTO usage_request_keys VALUES (%s,%s,%s,%s)",
            (ctx.tenant_id, request_key, payload_digest, existing["id"]),
        )
        return result
    if c.execute("SELECT to_regclass('import_batches') AS present").fetchone()["present"]:
        from src.services.commercial_service import queue_room

        queue_room(c)
    try:
        decision = entitlements.require(c, "ANALYSIS", model=model_version, input_characters=len(request.text),
                                        automatic=sales_workflow and automatic_sales)
    except entitlements.CapabilityDeniedError as exc:
        raise HTTPException(403, exc.reason) from None
    c.execute("SELECT lock_effective_ai_policy()")
    current_inventory = c.execute(
        "SELECT inventory_version FROM tenants WHERE id=%s FOR SHARE", (ctx.tenant_id,)
    ).fetchone()["inventory_version"]
    if current_inventory != request.inventory_version or decision.agency_version != request.policy_version:
        raise HTTPException(409, "STALE_ANALYSIS_VERSIONS")
    revision = c.execute("SELECT * FROM usage_input_revisions WHERE resource_key=%s FOR UPDATE", (resource,)).fetchone()
    if revision and (
        request.input_revision < revision["revision"]
        or (request.input_revision == revision["revision"] and input_digest != revision["input_digest"])
    ):
        raise HTTPException(409, "INPUT_REVISION_CONFLICT")
    previous = c.execute(
        "SELECT * FROM usage_operations WHERE resource_key=%s AND input_revision=%s ORDER BY created_at DESC LIMIT 1",
        (resource, request.input_revision),
    ).fetchone()
    trigger = "REQUIREMENTS"
    if decision.mode in ("TENANT", "INTERNAL") and previous:
        if (
            previous["inventory_version"] == request.inventory_version
            and previous["agency_policy_version"] == request.policy_version
        ):
            raise HTTPException(409, "PLATFORM_CHANGE_REQUIRES_REPAIR")
        consent = request.rerun_consent
        if (
            not consent
            or consent.inventory_version != request.inventory_version
            or consent.policy_version != request.policy_version
        ):
            raise HTTPException(409, "VERSION_BOUND_RERUN_CONSENT_REQUIRED")
        trigger = "CONFIRMED_RERUN"
    elif decision.mode == "PLATFORM":
        trigger = "PLATFORM_REPAIR"
    elif decision.mode == "SANDBOX":
        trigger = "SANDBOX_ANALYSIS"
    if decision.mode == "INTERNAL":
        trigger = "INTERNAL_ANALYSIS"
    now = c.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
    snapshot = c.execute(
        "SELECT * FROM tenant_entitlement_snapshots WHERE id=%s", (decision.entitlement_id,)
    ).fetchone()
    deadline = min(now + timedelta(seconds=300), snapshot["access_until"])
    grant = None
    demo_grant = decision.mode == 'INTERNAL' and c.execute(
        "SELECT id FROM usage_grants WHERE kind='DEMO' AND entitlement_id=%s LIMIT 1", (decision.entitlement_id,)
    ).fetchone()
    actions = 1 if decision.mode == "TENANT" or demo_grant else 0
    if actions:
        deadline = min(deadline, snapshot["ends_at"] + timedelta(seconds=120))
        reversal_filter = (
            "AND NOT EXISTS(SELECT 1 FROM usage_grant_revocations r WHERE r.grant_id=g.id) "
            if c.execute("SELECT to_regclass('usage_grant_revocations') AS name").fetchone()["name"]
            else ""
        )
        grant = c.execute(
            "SELECT g.* FROM usage_grants g WHERE starts_at<=clock_timestamp() AND expires_at>clock_timestamp() "
            + reversal_filter
            + "AND (kind='TOP_UP' OR entitlement_id=%s) AND ((%s='INTERNAL' AND kind='DEMO') OR (%s<>'INTERNAL' AND kind<>'DEMO')) AND actions>(SELECT coalesce(sum(CASE type WHEN 'RESERVE' THEN e.actions "
            "WHEN 'RELEASE' THEN -e.actions ELSE 0 END),0) FROM usage_credit_entries e WHERE e.grant_id=g.id) "
            "ORDER BY expires_at,created_at,id FOR UPDATE OF g LIMIT 1",
            (decision.entitlement_id, decision.mode, decision.mode),
        ).fetchone()
        if not grant:
            raise HTTPException(403, "CUSTOMER_CREDITS_EXHAUSTED")
        deadline = min(deadline, grant["expires_at"] + timedelta(seconds=120))
    elif decision.mode == "PLATFORM":
        authority = c.execute(
            "SELECT expires_at FROM maintenance_authorizations WHERE id=%s", (ctx.maintenance_id,)
        ).fetchone()
        deadline = min(deadline, authority["expires_at"])
    else:
        deadline = min(deadline, snapshot["ends_at"])
    if ctx.kind == "MEMBER":
        actor_scope = "member:" + str(ctx.membership_id)
        cap = c.execute("SELECT personal_action_cap FROM memberships WHERE id=%s", (ctx.membership_id,)).fetchone()[
            "personal_action_cap"
        ]
    else:
        key = c.execute(
            "SELECT family_id,action_cap_per_term FROM api_credentials WHERE id=%s", (ctx.api_credential_id,)
        ).fetchone()
        actor_scope = "key:" + str(key["family_id"])
        cap = key["action_cap_per_term"]
    if (actions or decision.mode=='INTERNAL') and cap is not None:
        occupied = c.execute(
            "SELECT count(*) AS n FROM usage_operations WHERE entitlement_id=%s AND actor_scope=%s AND state IN ('RESERVED','UNKNOWN','COMMITTED')",
            (decision.entitlement_id, actor_scope),
        ).fetchone()["n"]
        if occupied >= cap:
            raise HTTPException(403, "ACTOR_ACTION_CAP_EXHAUSTED")
    identifier = uuid4()
    source_sequence = None
    if conversation_id:
        source_sequence = c.execute(
            "SELECT coalesce(max(seq),0) AS seq FROM messages WHERE conversation_id=%s" +
            (" AND sender_role='CUSTOMER'" if sales_workflow else ""), (conversation_id,)
        ).fetchone()["seq"]
    payload = {
        "operation": "commercial_analysis",
        "body": {"text": request.text, "conversation_id": conversation_id},
        "usage_operation_id": str(identifier),
    }
    if chatbot_messages is not None:
        if not ctx.chatbot_conversation_id or prompt_version != 'customer-chatbot-v1':
            raise HTTPException(403, 'CHATBOT_DELEGATION_REQUIRED')
        payload['operation'] = 'assistant'
        payload['body'] = {'messages': chatbot_messages, 'conversation_id': conversation_id}
    if sales_workflow:
        payload['body']['sales_workflow'] = True
        payload['body']['automatic_sales'] = automatic_sales
    if request.rerun_consent:
        payload["rerun_consent"] = request.rerun_consent.model_dump(mode="json")
    job = jobs.enqueue(
        c,
        "ANALYSIS",
        payload,
        "usage:" + str(identifier),
        max_attempts=2,
        deadline_seconds=max(1, math.floor((deadline - now).total_seconds())),
        deadline_at=deadline,
    )
    if not revision:
        c.execute(
            "INSERT INTO usage_input_revisions VALUES (%s,%s,%s,%s,clock_timestamp())",
            (ctx.tenant_id, resource, request.input_revision, input_digest),
        )
    elif request.input_revision > revision["revision"]:
        c.execute(
            "UPDATE usage_input_revisions SET revision=%s,input_digest=%s,updated_at=clock_timestamp() WHERE resource_key=%s",
            (request.input_revision, input_digest, resource),
        )
    columns = "id,tenant_id,job_id,resource_key,conversation_id,source_sequence,input_revision,input_digest,fingerprint,actor_id,actor_kind,actor_scope,authority_version,identity_version,external_actor_reference,payer,trigger_kind,maintenance_id,entitlement_id,grant_id,actions,inventory_version,agency_policy_version,platform_policy_version,model_version,prompt_version,execution_deadline,recovery_deadline"
    values = (
        identifier,
        ctx.tenant_id,
        job["id"],
        resource,
        conversation_id,
        source_sequence,
        request.input_revision,
        input_digest,
        fingerprint,
        ctx.actor_id,
        ctx.kind,
        actor_scope,
        ctx.authority_version,
        ctx.identity_version,
        request.external_actor_reference,
        decision.mode,
        trigger,
        ctx.maintenance_id,
        decision.entitlement_id,
        grant["id"] if grant else None,
        actions,
        request.inventory_version,
        decision.agency_version,
        decision.platform_version,
        model_version,
        prompt_version,
        deadline,
        deadline + timedelta(seconds=120),
    )
    try:
        c.execute(
            "INSERT INTO usage_operations(" + columns + ") VALUES (" + ",".join(["%s"] * len(values)) + ")", values
        )
    except psycopg.errors.CheckViolation:
        raise HTTPException(409, "USAGE_AUTHORIZATION_OR_CAP_CHANGED") from None
    c.execute(
        "INSERT INTO usage_request_keys VALUES (%s,%s,%s,%s)", (ctx.tenant_id, request_key, payload_digest, identifier)
    )
    return get(c, identifier)


def for_job(c, job_id):
    if not enabled(c):
        return None
    return c.execute("SELECT * FROM usage_operations WHERE job_id=%s", (job_id,)).fetchone()


def revision_valid(c, row, *, lock=False):
    revision = c.execute(
        "SELECT * FROM usage_input_revisions WHERE resource_key=%s" + (" FOR SHARE" if lock else ""),
        (row["resource_key"],),
    ).fetchone()
    if not revision or revision["revision"] != row["input_revision"] or revision["input_digest"] != row["input_digest"]:
        return False
    # An accepted buyer AI reply finishes even if a specialist claims, replies,
    # or adds a system message. A newer AI turn still invalidates its revision.
    if row["conversation_id"] and row["prompt_version"] != "customer-chatbot-v1":
        if lock:
            c.execute("SELECT id FROM conversations WHERE id=%s FOR SHARE", (row["conversation_id"],))
        current = c.execute(
            "SELECT coalesce(max(seq),0) AS seq FROM messages WHERE conversation_id=%s" +
            (" AND sender_role='CUSTOMER'" if row['prompt_version'] in ('sales-legacy-v1', 'sales-manual-v1') else ""),
            (row["conversation_id"],)
        ).fetchone()["seq"]
        if current != row["source_sequence"]:
            return False
    return row["state"] == "RESERVED"


def settle(c, job_id, state, result):
    row = for_job(c, job_id)
    if row is None or row["state"] in ("COMMITTED", "RELEASED") or state == "QUEUED":
        return None
    if state == "UNKNOWN":
        if row["state"] == "RESERVED":
            c.execute("UPDATE usage_operations SET state='UNKNOWN' WHERE id=%s", (row["id"],))
        return row["recovery_deadline"]
    # A trusted commercial adapter must explicitly declare usable AI output.
    # Rules/manual retrieval, missing provenance and failures release credit.
    usable = False
    if state == 'SUCCEEDED' and row['prompt_version'] == 'customer-chatbot-v1' and isinstance(result, dict):
        usable = (
            result.get('mode') == 'llm' and result.get('input_revision') == row['input_revision']
            and result.get('inventory_version') == row['inventory_version']
            and isinstance(result.get('reply'), str) and 1 <= len(result['reply']) <= 8000
            and bool(c.execute("SELECT id FROM provider_cost_attempts WHERE job_id=%s AND state='SUCCEEDED' AND payer=%s LIMIT 1",
                               (job_id, row['payer'])).fetchone())
        )
    if (
        state == "SUCCEEDED"
        and isinstance(result, dict)
        and result.get("mode") == "AI"
        and result.get("human_review_required") is True
    ):
        try:
            search = SearchResult.model_validate(result.get("search"))
            usable = (
                search.inventory_version == row["inventory_version"]
                and result.get("input_revision") == row["input_revision"]
                and isinstance(result.get("draft"), str)
                and 1 <= len(result["draft"]) <= 8000
                and bool(
                    c.execute(
                        "SELECT id FROM provider_cost_attempts WHERE job_id=%s AND state='SUCCEEDED' AND payer=%s LIMIT 1",
                        (job_id, row["payer"]),
                    ).fetchone()
                )
            )
        except (ValueError, TypeError):
            usable = False
    terminal = "COMMITTED" if usable else "RELEASED"
    if state == "SUCCEEDED" and result is not None:
        c.execute(
            "INSERT INTO usage_outputs(tenant_id,operation_id,job_id,encrypted_result) VALUES (%s,%s,%s,%s)",
            (row["tenant_id"], row["id"], job_id, jobs.encrypt(result)),
        )
    c.execute("UPDATE usage_operations SET state=%s,finished_at=clock_timestamp() WHERE id=%s", (terminal, row["id"]))
    return None


def summary(c):
    entitlements.require(c, "READ")
    if (
        current_tenant().kind == "API"
        and not c.execute("SELECT tenant_api_authority_valid('usage:read') AS valid").fetchone()["valid"]
    ):
        raise HTTPException(403, "USAGE_SCOPE_REQUIRED")
    revocation_filter = (
        "AND NOT EXISTS(SELECT 1 FROM usage_grant_revocations r WHERE r.grant_id=g.id) "
        if c.execute("SELECT to_regclass('usage_grant_revocations') AS present").fetchone()["present"]
        else ""
    )
    grants = c.execute(
        "SELECT g.*,coalesce(sum(CASE e.type WHEN 'RESERVE' THEN e.actions WHEN 'RELEASE' THEN -e.actions ELSE 0 END),0) AS occupied,"
        "coalesce(sum(CASE WHEN e.type='COMMIT' THEN e.actions ELSE 0 END),0) AS used FROM usage_grants g "
        "LEFT JOIN usage_credit_entries e ON e.grant_id=g.id WHERE g.starts_at<=clock_timestamp() AND g.expires_at>clock_timestamp() "
        + revocation_filter
        + "GROUP BY g.id ORDER BY g.expires_at"
    ).fetchall()
    return {
        "granted": sum(g["actions"] for g in grants),
        "used": sum(g["used"] for g in grants),
        "reserved": sum(g["occupied"] - g["used"] for g in grants),
        "available": sum(g["actions"] - g["occupied"] for g in grants),
    }


def commercial_summary(c):
    result = summary(c)
    ctx = current_tenant()
    snapshot = c.execute(
        "SELECT id,ends_at FROM tenant_entitlement_snapshots WHERE kind='TERM' AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() ORDER BY starts_at DESC LIMIT 1"
    ).fetchone()
    key = c.execute(
        "SELECT family_id,action_cap_per_term FROM api_credentials WHERE id=%s", (ctx.api_credential_id,)
    ).fetchone()
    counts = c.execute(
        "SELECT count(*) FILTER(WHERE state='COMMITTED') AS used,count(*) FILTER(WHERE state IN ('RESERVED','UNKNOWN')) AS reserved FROM usage_operations WHERE entitlement_id=%s AND actor_scope=%s AND payer='TENANT'",
        (snapshot["id"] if snapshot else None, "key:" + str(key["family_id"])),
    ).fetchone()
    blocking = None
    compute_payer = None
    try:
        compute_payer = entitlements.require(c, "ANALYSIS", check_budget=True).mode
    except entitlements.CapabilityDeniedError as exc:
        blocking = exc.reason
    if not blocking and compute_payer == "TENANT" and result["available"] == 0:
        blocking = "CUSTOMER_CREDITS_EXHAUSTED"
    if (
        not blocking
        and key["action_cap_per_term"] is not None
        and counts["used"] + counts["reserved"] >= key["action_cap_per_term"]
    ):
        blocking = "ACTOR_ACTION_CAP_EXHAUSTED"
    policy = c.execute("SELECT version FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1").fetchone()
    return {
        **result,
        "policy_version": policy["version"] if policy else None,
        "compute_payer": compute_payer,
        "term_id": snapshot["id"] if snapshot else None,
        "expires_at": snapshot["ends_at"] if snapshot else None,
        "key_used": counts["used"],
        "key_reserved": counts["reserved"],
        "key_cap": key["action_cap_per_term"],
        "blocking_reason": blocking,
    }
