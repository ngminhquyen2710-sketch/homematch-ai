"""Authenticated boundary for the separately deployed Sale AI worker."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest
from urllib.request import urlopen

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ai_ops import runtime
from src.agent.nodes import INJECTION_REGEX_PATTERNS, normalize_security_text
from src.api.deps import sale
from src.core.config import settings
from src.core.database import db
from src.core.pii import mask_pii, unit_code_candidates
from src.core.security import limit
from src.core.worker_context import sign_worker_context
from src.models.public_api import AnalysisRequest, RerunConsent
from src.models.search_contract import ContractModel
from src.services import job_service
from src.services.staff_access import sale_conversation

router = APIRouter(prefix="/sale-ai", tags=["sale-ai"])


class BridgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=64)


class RelaxedRequest(BridgeRequest):
    criteria: dict
    semantic_query: str = Field(default="", max_length=2000)
    label: str = Field(default="", max_length=300)
    original_snapshot_id: str | None = Field(default=None, max_length=64)


class ConfirmedAnalysis(ContractModel):
    conversation_id: str = Field(min_length=1, max_length=64)
    input_revision: int = Field(ge=1)
    inventory_version: int = Field(ge=1)
    policy_version: int = Field(ge=1)
    confirmed: bool
    rerun_consent: RerunConsent | None = None


@router.get("/analysis-preview/{conversation_id}")
def preview_analysis(conversation_id: str, actor=Depends(sale)):
    if not settings.tenant_enforcement:
        raise HTTPException(404, "Tenant analysis is not enabled")
    with db() as c:
        sale_conversation(c, conversation_id, actor["id"], write=True)
        from src.core.tenant_context import current_tenant
        from src.services.workspace_service import usage_view

        versions = c.execute(
            "SELECT inventory_version FROM tenants WHERE id=%s", (current_tenant().tenant_id,)
        ).fetchone()
        policy = c.execute("SELECT version FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1").fetchone()
        seq = c.execute(
            "SELECT coalesce(max(seq),0) AS seq FROM messages WHERE conversation_id=%s", (conversation_id,)
        ).fetchone()["seq"]
        return {
            "input_revision": seq,
            "inventory_version": versions["inventory_version"],
            "policy_version": policy["version"] if policy else None,
            "action_cost": 1,
            "human_review_required": True,
            "usage": usage_view(c),
        }


@router.post("/analyses", status_code=202)
def confirmed_analysis(
    body: ConfirmedAnalysis, idempotency_key: str = Header(min_length=1, max_length=200), actor=Depends(sale)
):
    if not settings.tenant_enforcement:
        raise HTTPException(404, "Tenant analysis is not enabled")
    if body.confirmed is not True:
        raise HTTPException(422, "EXPLICIT_ANALYSIS_CONFIRMATION_REQUIRED")
    messages = authorized_snapshot(body.conversation_id, actor)
    text = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
    if len(text) > 12000 or not messages:
        raise HTTPException(422, "INPUT_LIMIT_EXCEEDED_OR_EMPTY")
    with db(write=True) as c:
        sale_conversation(c, body.conversation_id, actor["id"], write=True)
        seq = c.execute(
            "SELECT coalesce(max(seq),0) AS seq FROM messages WHERE conversation_id=%s", (body.conversation_id,)
        ).fetchone()["seq"]
        if seq != body.input_revision:
            raise HTTPException(409, "CONVERSATION_REVISION_CHANGED")
        from src.services import usage_service as usage

        request = AnalysisRequest(
            inquiry_external_id="reference-client",
            input_revision=body.input_revision,
            text=text,
            inventory_version=body.inventory_version,
            policy_version=body.policy_version,
            rerun_consent=body.rerun_consent,
        )
        return usage.analyze(
            c, request, idempotency_key, model_version=settings.commercial_model, conversation_id=body.conversation_id
        )


@router.get("/analyses/{identifier}")
def analysis_status(identifier: str, actor=Depends(sale)):
    from uuid import UUID

    from src.services import usage_service as usage

    try:
        identifier = UUID(identifier)
    except ValueError:
        raise HTTPException(404, "Operation is unavailable") from None
    with db() as c:
        result = usage.get(c, identifier)
        job = job_service.get(c, result["job_id"])
        if job["error_code"] == "STALE_INVENTORY":
            result["result"] = None
        return {**result, "job": job}


@router.post("/jobs", status_code=202)
def enqueue_analysis(
    body: BridgeRequest, idempotency_key: str = Header(min_length=1, max_length=200), actor=Depends(sale)
):
    if not settings.tenant_enforcement:
        raise HTTPException(404, "Durable tenant execution is unavailable")
    from src.services import usage_service as usage

    with db() as c:
        if usage.enabled(c):
            raise HTTPException(409, "USE_CONFIRMED_LEDGER_ANALYSIS_OR_MANUAL_SEARCH")
    messages = authorized_snapshot(body.conversation_id, actor)
    with db(write=True) as c:
        sale_conversation(c, body.conversation_id, actor["id"], write=True)
        return job_service.enqueue(
            c,
            "ANALYSIS",
            {"operation": "find", "body": {"conversation_id": body.conversation_id, "messages": messages}},
            idempotency_key,
        )


@router.get("/jobs/{identifier}")
def read_job(identifier: str, actor=Depends(sale)):
    if not settings.tenant_enforcement:
        raise HTTPException(404, "Durable tenant execution is unavailable")
    from uuid import UUID

    try:
        identifier = UUID(identifier)
    except ValueError:
        raise HTTPException(404, "Job is unavailable") from None
    with db() as c:
        return job_service.get(c, identifier)


@router.delete("/jobs/{identifier}")
def cancel_job(identifier: str, actor=Depends(sale)):
    if not settings.tenant_enforcement:
        raise HTTPException(404, "Durable tenant execution is unavailable")
    from uuid import UUID

    try:
        identifier = UUID(identifier)
    except ValueError:
        raise HTTPException(404, "Job is unavailable") from None
    with db(write=True) as c:
        return job_service.cancel(c, identifier)


def existing_unit_codes(c, texts) -> set[str]:
    """So tran trong tin ("177707045 còn không ạ") chi duoc giu nguyen khi CO THAT trong kho — doi chieu
    o day, TRUOC khi che va chuyen sang Sale AI (neu che truoc, Sale AI khong bao gio thay ma can).
    Khop ca khi khach go thieu/thua tien to ("177707045" <-> "NHATOT-177707045")."""
    found = set()
    for token in {t for text in texts for t in unit_code_candidates(text)}:
        digits = re.sub(r"\D", "", token)
        hit = c.execute(
            "SELECT 1 FROM properties WHERE published AND NOT archived AND (upper(id)=%s OR id=%s OR id ~ %s) LIMIT 1",
            (token, digits, f"(^|[^0-9]){digits}$"),
        ).fetchone()
        if hit:
            found.add(token)
    return found


def authorized_snapshot(conversation_id, actor):
    with db() as c:
        sale_conversation(c, conversation_id, actor["id"], write=True)
        rows = c.execute(
            "SELECT seq,sender_role,text FROM messages WHERE conversation_id=%s "
            "AND kind='TEXT' AND sender_role IN ('CUSTOMER','SALE') ORDER BY seq DESC LIMIT 100",
            (conversation_id,),
        ).fetchall()
        keep = existing_unit_codes(c, [row["text"] for row in rows if row["sender_role"] == "CUSTOMER"])
    messages = [
        {"seq": row["seq"], "role": row["sender_role"].lower(), "text": mask_pii(row["text"], keep)}
        for row in reversed(rows)
    ]
    for message in messages:
        normalized = normalize_security_text(message["text"])
        if any(pattern.search(view) for pattern in INJECTION_REGEX_PATTERNS for view in normalized):
            raise HTTPException(422, "GUARDRAIL_REJECTED: Nội dung chứa chỉ thị can thiệp hệ thống.")
    return messages


def dispatch(operation, payload):
    if not settings.sale_ai_token:
        raise HTTPException(503, "Sale AI chưa được cấu hình an toàn.")
    authority_headers = {}
    if settings.tenant_enforcement:
        authority_headers["X-HomeMatch-Authority"] = sign_worker_context(settings.sale_ai_token, operation, payload)
    request = URLRequest(
        settings.sale_ai_url.rstrip("/") + "/api/ai/" + operation,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Sale-AI-Token": settings.sale_ai_token,
            "traceparent": runtime.traceparent(),
            **authority_headers,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=90) as response:
            result = json.loads(response.read(2_000_001))
        return redact_output(result)
    except HTTPError as exc:
        raise HTTPException(503 if exc.code >= 500 else exc.code, "Sale AI không thể xử lý yêu cầu.") from None
    except (URLError, TimeoutError, ValueError):
        raise HTTPException(503, "Sale AI tạm thời không khả dụng. Thử lại sau.") from None


def redact_output(value):
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, list):
        return [redact_output(item) for item in value]
    if isinstance(value, dict):
        identifiers = {
            "id",
            "unit_id",
            "property_id",
            "project_id",
            "source_listing_id",
            "asset_id",
            "publication_id",
            "conversation_id",
            "_ai_trace_id",
            "analysis_trace_id",
        }
        code_lists = {"missing_unit_refs"}  # ma can khach hoi nhung khong co trong kho — khong phai PII

        def is_code(item):
            return isinstance(item, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item)

        return {
            key: item
            if key in identifiers and is_code(item)
            else [x for x in item if is_code(x)]
            if key in code_lists and isinstance(item, list)
            else redact_output(item)
            for key, item in value.items()
            if key not in ("llm_error", "transcript")
        }
    return value


@router.post("/copilot")
def copilot(body: BridgeRequest, actor=Depends(sale)):
    if settings.tenant_enforcement:
        from src.services import sales_ai_workflow
        with db() as c:
            ledger = c.execute("SELECT to_regclass('usage_operations') AS present").fetchone()['present']
        if ledger:
            limit('sale-ai-poll:' + actor['id'], 60)
            state = sales_ai_workflow.availability()
            return sales_ai_workflow.copilot(body.conversation_id, actor, initiate=state['mode'] == 'LIVE')
        raise HTTPException(503, 'Apply durable AI usage migrations before enabling tenant assistance')
    from src.services import entitlement_service as entitlements

    with db() as c:
        if entitlements.enabled(c):
            try:
                entitlements.require(c, "ANALYSIS", automatic=True, check_budget=False)
            except entitlements.CapabilityDeniedError as exc:
                raise HTTPException(403, exc.reason) from None
    messages = authorized_snapshot(body.conversation_id, actor)
    limit("sale-ai-poll:" + actor["id"], 60)
    return dispatch("copilot", {"conversation_id": body.conversation_id, "messages": messages})


@router.get('/quota')
def sales_quota(actor=Depends(sale)):
    from src.services.sales_ai_workflow import quota
    with db() as c:
        return quota(c)


@router.get('/availability')
def sales_availability(actor=Depends(sale)):
    if not settings.tenant_enforcement:
        return {'mode': 'LIVE', 'available': True, 'blocking_reason': None}
    from src.services import sales_ai_workflow
    return sales_ai_workflow.availability()


@router.post('/assist')
def sales_assist(body: BridgeRequest, actor=Depends(sale)):
    if not settings.tenant_enforcement:
        return copilot(body, actor)
    from src.services import sales_ai_workflow
    limit('sale-ai-assist:' + actor['id'], 10)
    return sales_ai_workflow.copilot(body.conversation_id, actor, automatic=False)


@router.post("/find")
def find(body: BridgeRequest, actor=Depends(sale)):
    from src.services.sales_match_snapshot import attach_snapshot, customer_revision
    with db() as c:
        sale_conversation(c, body.conversation_id, actor['id'], write=True)
        revision = customer_revision(c, body.conversation_id)
    if settings.tenant_enforcement:
        from src.services import usage_service as usage

        with db() as c:
            if usage.enabled(c):
                from src.services import sales_ai_workflow
                state = sales_ai_workflow.availability()
                result = sales_ai_workflow.find(body.conversation_id, actor, automatic=state['mode'] == 'LIVE')
                return attach_snapshot(result, body.conversation_id, actor, revision)
        raise HTTPException(503, 'Apply durable AI usage migrations before enabling tenant assistance')
    messages = authorized_snapshot(body.conversation_id, actor)
    limit("sale-ai-find:" + actor["id"], 10)
    with runtime.span(
        "sale.find.request", service="main-api", conversation_id=body.conversation_id, actor_role="SALE"
    ) as detail:
        result = dispatch("find", {"messages": messages, "conversation_id": body.conversation_id})
        detail["output"] = result
        detail["outcome"] = (
            "MANUAL" if result.get("mode") == "rule" else "ERROR" if result.get("error") else "COMPLETED"
        )
    return attach_snapshot({**result, "_ai_trace_id": runtime.current_trace()}, body.conversation_id, actor, revision)


@router.post("/find_relaxed")
def find_relaxed(body: RelaxedRequest, actor=Depends(sale)):
    from src.services.sales_match_snapshot import attach_snapshot, customer_revision
    with db() as c:
        sale_conversation(c, body.conversation_id, actor['id'], write=True)
        revision = customer_revision(c, body.conversation_id)
    authorized_snapshot(body.conversation_id, actor)
    limit("sale-ai-find:" + actor["id"], 10)
    with runtime.span(
        "sale.relaxed.request", service="main-api", conversation_id=body.conversation_id, actor_role="SALE"
    ) as detail:
        result = dispatch(
            "find_relaxed",
            {
                "criteria": body.criteria,
                "semantic_query": mask_pii(body.semantic_query),
                "label": mask_pii(body.label),
                "conversation_id": body.conversation_id,
            },
        )
        detail["output"] = result
        if not body.original_snapshot_id:
            # Old clients cannot establish the original criteria; withhold a score.
            return {**result, "_ai_trace_id": runtime.current_trace()}
        return attach_snapshot({**result, "_ai_trace_id": runtime.current_trace()}, body.conversation_id, actor, revision, body.original_snapshot_id)
