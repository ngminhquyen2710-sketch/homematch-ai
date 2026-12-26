from contextlib import contextmanager
from datetime import datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ai_ops import runtime
from src.api.deps import admin, conversation_actor, developer
from src.core.database import db
from src.services import ai_diagnostics as diagnostics
from src.services import ai_log_management as logs
from src.services.diagnostic_scope import connection as diagnostic_connection

router = APIRouter(tags=["ai-operations"])


class LogPolicyWrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    version: int = Field(ge=1)
    collection_enabled: bool
    retention_days: int = Field(ge=1, le=90)
    payload_days: int = Field(ge=0, le=14)
    reason: str = Field(min_length=1, max_length=500)


@contextmanager
def log_connection(request):
    if '/platform/' in request.url.path:
        from src.services.billing_service import operator_scope
        with diagnostic_connection(request, role='OPERATOR') as c, operator_scope(c, request):
            yield c
    else:
        from src.api.deps import staff
        staff(request)
        with db(write=True) as c:
            logs.agency_admin(c)
            yield c


def log_access(c, request, action, target=''):
    from src.core.tenant_context import current_tenant
    from src.services.identity_service import require_platform
    ctx = current_tenant()
    actor = {'id': ctx.actor_id} if ctx else {'id': str(require_platform(c, request, 'OPERATOR')['id'])}
    diagnostics.access(c, actor, action, target)


@router.get('/workspace/ai-logs')
@router.get('/platform/ai-logs')
def ai_logs(request: Request, response: Response, from_time: datetime | None = None, to_time: datetime | None = None,
            service: str = Query('', max_length=64), outcome: str = Query('', max_length=32),
            model: str = Query('', max_length=200), trace_id: str = Query('', max_length=64),
            cursor: str | None = Query(None, max_length=128)):
    response.headers['Cache-Control'] = 'no-store'
    start, end = diagnostics.interval(from_time, to_time)
    with log_connection(request) as c:
        log_access(c, request, 'LOG_LIST')
        result = diagnostics.traces(c, start, end, service=service, outcome=outcome, model=model, trace_id=trace_id, cursor=cursor)
        result['overview'] = diagnostics.overview(c, start, end, service=service, outcome=outcome, model=model, trace_id=trace_id)
        result['settings'] = logs.command(c, 'read')['policy']
        result['history'] = logs.history(c)
        return result


@router.get('/workspace/ai-logs/traces/{identifier}')
@router.get('/platform/ai-logs/traces/{identifier}')
def ai_log_trace(identifier: str, request: Request, response: Response, span_offset: int = Query(0,ge=0,le=100000)):
    response.headers['Cache-Control'] = 'no-store'
    with log_connection(request) as c:
        result = diagnostics.trace_detail(c, identifier, span_offset)
        log_access(c, request, 'LOG_TRACE_VIEW', identifier)
        return result


@router.patch('/workspace/ai-logs/settings')
@router.patch('/platform/ai-logs/settings')
def ai_log_settings(body: LogPolicyWrite, request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    if body.payload_days > body.retention_days:
        raise HTTPException(422, 'Payload retention cannot exceed trace retention')
    with log_connection(request) as c:
        return logs.command(c, 'settings', body.model_dump(), request.query_params.get('tenant_id'))


@router.post('/workspace/ai-logs/expire')
@router.post('/platform/ai-logs/expire')
def ai_log_expire(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with log_connection(request) as c:
        return logs.command(c, 'sweep', tenant_id=request.query_params.get('tenant_id'))


def legacy_ai_only():
    from src.core.tenant_context import current_tenant
    if current_tenant() is not None:
        raise HTTPException(403, 'Use agency AI policy or the platform control plane')


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SettingsWrite(Model):
    version: int = Field(ge=1)
    assistance_enabled: bool
    daily_call_limit: int = Field(ge=0)


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["traces", "events", "feedback"]
    format: Literal["csv", "jsonl"] = "jsonl"
    from_time: datetime | None = None
    to_time: datetime | None = None


class Interaction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: Literal[
        "recommendation_impression", "recommendation_clicked", "recommendation_detail_viewed", "ai_result_rendered"
    ]
    conversation_id: str = Field(min_length=1, max_length=64)
    publication_id: str | None = Field(default=None, max_length=64)
    trace_id: str | None = Field(default=None, max_length=64)
    unit_id: str | None = Field(default=None, max_length=64)
    page_view_id: str = Field(min_length=1, max_length=64)
    occurred_at: datetime | None = None


class EventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[Interaction] = Field(min_length=1, max_length=50)


class FeedbackWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=64)
    target_type: Literal["TRACE", "PUBLICATION"]
    target_id: str = Field(min_length=1, max_length=64)
    helpful: bool
    reason: Literal[
        "",
        "incorrect_criteria",
        "irrelevant_results",
        "missing_property",
        "unclear_explanation",
        "slow_response",
        "other",
    ] = ""
    comment: str = Field(default="", max_length=1000)


@router.get("/staff/ai/settings")
def read_settings(actor=Depends(admin)):
    legacy_ai_only()
    with db() as c:
        return diagnostics.settings_view(c)


@router.patch("/staff/ai/settings")
def write_settings(body: SettingsWrite, actor=Depends(admin)):
    with db(write=True) as c:
        return diagnostics.save_settings(c, body, actor)


@router.get("/staff/ai/settings/history")
def settings_history(actor=Depends(admin)):
    legacy_ai_only()
    with db() as c:
        return diagnostics.history(c)


@router.get("/staff/ai/summary")
def summary(actor=Depends(admin)):
    legacy_ai_only()
    with db() as c:
        return diagnostics.owner_summary(c)


@router.get('/dev/ai/scopes')
def diagnostic_scopes(request: Request, actor=Depends(developer)):
    from src.core.config import settings
    from src.services.identity_service import require_platform
    with db() as c:
        if not settings.tenant_enforcement:
            return {'tenant_mode': False, 'items': []}
        require_platform(c, request, 'DEV')
        diagnostics.access(c, actor, 'DIAGNOSTIC_SCOPES')
        return {'tenant_mode': True, 'items': c.execute('SELECT id,name,environment,state FROM tenants ORDER BY name,id').fetchall()}


@router.get("/dev/ai/traces")
def list_traces(
    request: Request,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    service: str = Query("", max_length=64),
    outcome: str = Query("", max_length=32),
    model: str = Query("", max_length=100),
    trace_id: str = Query("", max_length=64),
    cursor: str | None = Query(None, max_length=128),
    limit: int = Query(50, ge=1, le=100),
    actor=Depends(developer),
):
    start, end = diagnostics.interval(from_time, to_time)
    with diagnostic_connection(request) as c:
        diagnostics.access(c, actor, "TRACE_LIST")
        return diagnostics.traces(
            c, start, end, service=service, outcome=outcome, model=model, trace_id=trace_id, cursor=cursor, limit=limit
        )


@router.get("/dev/ai/traces/{trace_id}")
def get_trace(trace_id: str, request: Request, actor=Depends(developer)):
    with diagnostic_connection(request) as c:
        result = diagnostics.trace_detail(c, trace_id)
        diagnostics.access(c, actor, "TRACE_VIEW", trace_id)
        return result


@router.get("/dev/ai/overview")
def overview(
    request: Request,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    service: str = Query("", max_length=64),
    outcome: str = Query("", max_length=32),
    model: str = Query("", max_length=100),
    actor=Depends(developer),
):
    start, end = diagnostics.interval(from_time, to_time)
    with diagnostic_connection(request) as c:
        diagnostics.access(c, actor, "OVERVIEW")
        return diagnostics.overview(c, start, end, service=service, outcome=outcome, model=model)


@router.get("/dev/ai/events")
def list_events(
    request: Request,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10000),
    actor=Depends(developer),
):
    start, end = diagnostics.interval(from_time, to_time)
    with diagnostic_connection(request) as c:
        diagnostics.access(c, actor, "EVENT_LIST")
        return diagnostics.events(c, start, end, limit, offset)


@router.get("/dev/ai/feedback")
def list_feedback(
    request: Request,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10000),
    actor=Depends(developer),
):
    start, end = diagnostics.interval(from_time, to_time)
    with diagnostic_connection(request) as c:
        diagnostics.access(c, actor, "FEEDBACK_LIST")
        return diagnostics.feedback(c, start, end, limit, offset)


@router.get("/dev/ai/errors")
def list_errors(request: Request, from_time: datetime | None = None, to_time: datetime | None = None, actor=Depends(developer)):
    start, end = diagnostics.interval(from_time, to_time)
    with diagnostic_connection(request) as c:
        diagnostics.access(c, actor, "ERROR_LIST")
        return diagnostics.errors(c, start, end)


@router.post("/dev/ai/export")
def export(body: ExportRequest, request: Request, actor=Depends(developer)):
    with diagnostic_connection(request) as c:
        content, mime = diagnostics.export_data(c, body)
        diagnostics.access(c, actor, "EXPORT", body.dataset)
    return Response(
        content,
        media_type=mime,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="ai-{body.dataset}.{body.format}"',
            "X-Export-Row-Limit": "10000",
        },
    )


def visible_target(c, actor, conversation_id, target_type, target_id, unit_id=None):
    if target_type == "TRACE":
        if actor["role"] != "SALE":
            raise HTTPException(403, "Only Sale can rate an internal AI output.")
        row = c.execute(
            "SELECT id FROM ai_traces WHERE id=%s AND conversation_id=%s", (target_id, conversation_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "AI output unavailable")
        return None
    pub = c.execute(
        "SELECT * FROM recommendation_publications WHERE id=%s AND conversation_id=%s AND status='CURRENT'",
        (target_id, conversation_id),
    ).fetchone()
    if not pub:
        raise HTTPException(404, "Recommendation unavailable")
    rank = None
    if unit_id:
        rank = next((i + 1 for i, it in enumerate(pub["snapshot"]["items"]) if it["unit_id"] == unit_id), None)
        if rank is None:
            raise HTTPException(422, "Unit is outside this recommendation")
    return rank


@router.post("/analytics/events")
def interactions(body: EventBatch, request: Request):
    # Validate the entire batch before writes; never trust a client-supplied actor or rank.
    validated = []
    for event in body.events:
        actor = conversation_actor(request, event.conversation_id)
        with db() as c:
            target_type = "PUBLICATION" if event.publication_id else "TRACE"
            if not (event.publication_id or event.trace_id):
                raise HTTPException(422, "An output target is required")
            if event.name.startswith("recommendation_") and (not event.publication_id or not event.unit_id):
                raise HTTPException(422, "Recommendation events require a publication and unit")
            if event.publication_id and event.trace_id:
                raise HTTPException(422, "Use one target per event")
            rank = visible_target(
                c, actor, event.conversation_id, target_type, event.publication_id or event.trace_id, event.unit_id
            )
        if event.occurred_at and event.occurred_at.tzinfo is None:
            raise HTTPException(422, "Timestamp must have a timezone")
        validated.append((event, actor, rank))
    with db() as c:
        for event, actor, rank in validated:
            diagnostics.record_product(
                c,
                event.name,
                actor,
                event.conversation_id,
                event.trace_id,
                event.publication_id,
                event.unit_id,
                event.page_view_id,
                rank,
                event.id,
                source="CLIENT",
                occurred_at=event.occurred_at,
            )
    return {"accepted": len(validated)}


@router.post("/ai/output-feedback")
def write_feedback(body: FeedbackWrite, request: Request):
    actor = conversation_actor(request, body.conversation_id)
    key = runtime.actor_key(actor.get("id") or actor.get("sale_id") or actor.get("session_id"))
    with db(write=True) as c:
        visible_target(c, actor, body.conversation_id, body.target_type, body.target_id)
        row = c.execute(
            "INSERT INTO ai_output_feedback(id,target_type,target_id,actor_key,actor_role,helpful,reason,comment) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(target_type,target_id,actor_key) DO UPDATE "
            "SET helpful=excluded.helpful,reason=excluded.reason,comment=excluded.comment,version=ai_output_feedback.version+1,updated_at=now() RETURNING *",
            (
                uuid4().hex,
                body.target_type,
                body.target_id,
                key,
                actor["role"],
                body.helpful,
                body.reason,
                "[FREE_TEXT_OMITTED]" if body.comment else "",
            ),
        ).fetchone()
        c.execute(
            "INSERT INTO ai_feedback_history(feedback_id,version,helpful,reason,comment) VALUES (%s,%s,%s,%s,%s)",
            (row["id"], row["version"], row["helpful"], row["reason"], row["comment"]),
        )
        diagnostics.record_product(
            c,
            "ai_helpfulness_rated",
            {"id": key, "role": actor["role"]},
            body.conversation_id,
            body.target_id if body.target_type == "TRACE" else None,
            body.target_id if body.target_type == "PUBLICATION" else None,
            properties={"value": body.helpful},
        )
        return {"id": row["id"], "version": row["version"]}
