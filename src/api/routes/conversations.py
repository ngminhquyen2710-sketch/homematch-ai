import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from src.api.deps import conversation_actor, customer_session, sale
from src.core.config import settings
from src.core.database import db
from src.core.security import digest, limit_customer_messages
from src.models.consultation import (
    CompleteFollowUp,
    ConfirmDelivery,
    ConsultationOutcome,
    ExternalConfirmation,
    PublicationAction,
    ReopenConsultation,
    RequirementPatch,
    SaleIntake,
    SharePublication,
)
from src.models.conversation import (
    ApproveDraftRequest,
    CallbackRequest,
    ConfirmCriteriaRequest,
    InterestRequest,
    ProposeCriteriaRequest,
    SendMessageRequest,
    SendUnitsRequest,
    StartAssistantRunRequest,
    UpdateDraftRequest,
)
from src.services import (
    assistant_service,
    consultation_feedback,
    consultation_outcomes,
    consultation_service,
    consultation_sharing,
    conversation_service,
    event_service,
)
from src.services.public_tenant_service import guest_token
from src.services.staff_access import require_role, sale_conversation

router = APIRouter(tags=["conversations"])

# Limits concurrent SSE connections to prevent resource exhaustion (DoS).
# Configurable via HM_MAX_SSE_CONNECTIONS env var.
_sse_semaphore = asyncio.Semaphore(settings.max_sse_connections)


class ClaimRequest(BaseModel):
    version: int
    idempotency_key: str


class CloseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    version: int
    idempotency_key: str
    reason: Literal['USEFUL_SHORTLIST','NO_MATCH','WITHDRAWN','UNREACHABLE','MANUAL_CONTINUATION'] | None = None
    note: str | None = Field(default=None,min_length=10,max_length=1000)


def require_workflow():
    if not settings.consultation_workflow_enabled:
        raise HTTPException(404, 'Sale consultation workflow is not enabled')


@router.get('/sale/consultation-workflow')
def workflow_capability(actor=Depends(sale)):
    return {'enabled': settings.consultation_workflow_enabled}


@router.get('/sale/consultation-duplicates')
def consultation_duplicates(reference: str = Query(min_length=1, max_length=160), actor=Depends(sale)):
    require_workflow()
    with db() as c:
        return {'consultations': consultation_service.duplicates(c,actor['id'],reference)}


@router.post('/sale/consultations', status_code=201)
def sale_intake(body: SaleIntake, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_service.intake(c,actor['id'],body)


@router.get('/conversations/{id}/workflow')
def consultation_workflow(id: str, actor=Depends(sale)):
    require_workflow()
    with db() as c:
        return consultation_service.workflow(c,id,actor['id'])


@router.post('/conversations/{id}/criteria/patch')
def propose_requirement_patch(id: str, body: RequirementPatch, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_service.propose_patch(c,id,actor['id'],body)


@router.post('/conversations/{id}/criteria/external-confirm')
def confirm_external_agreement(id: str, body: ExternalConfirmation, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_service.external_confirmation(c,id,actor['id'],body)


@router.post('/conversations/{id}/publications/{publication_id}/share')
def issue_consultation_link(id: str, publication_id: str, body: SharePublication, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_sharing.issue(c,id,publication_id,actor['id'],body)


@router.post('/conversations/{id}/publications/{publication_id}/revoke-link')
def revoke_consultation_link(id: str, publication_id: str, body: PublicationAction, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_sharing.revoke(c,id,publication_id,actor['id'],body)


@router.post('/conversations/{id}/publications/{publication_id}/delivery')
def confirm_consultation_delivery(id: str, publication_id: str, body: ConfirmDelivery, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_sharing.delivered(c,id,publication_id,actor['id'],body)


@router.post('/conversations/{id}/follow-ups/{feedback_id}/complete')
def complete_consultation_follow_up(id: str, feedback_id: str, body: CompleteFollowUp, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_feedback.complete(c,id,feedback_id,actor['id'],body)


@router.get('/conversations/{id}/manual-candidates')
def manual_candidates(id: str, actor=Depends(sale)):
    require_workflow()
    from src.agent.tools import ranked, recommendation_assessment, recommendation_candidates
    from src.models.schemas import Profile
    with db() as c:
        conv = sale_conversation(c,id,actor['id'])
        req = c.execute('SELECT r.profile FROM requirements r JOIN tickets t '
                        'ON t.session_id=r.session_id AND t.requirement_version=r.version WHERE t.id=%s',
                        (conv['ticket_id'],)).fetchone()
        if not req:
            raise HTTPException(409,'Cần xác nhận nhu cầu trước khi tìm căn.')
        profile = Profile.model_validate(req['profile'])
        rows = ranked(recommendation_candidates(c,profile),profile)
        return {'properties': [{**row, 'match_assessment': recommendation_assessment(row, profile)} for row in rows]}


@router.post('/conversations/{id}/outcome')
def record_consultation_outcome(id: str, body: ConsultationOutcome, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_outcomes.change(c,id,actor['id'],body)


@router.post('/conversations/{id}/reopen')
def reopen_consultation(id: str, body: ReopenConsultation, actor=Depends(sale)):
    require_workflow()
    with db(write=True) as c:
        return consultation_outcomes.change(c,id,actor['id'],body,reopen=True)


@router.get("/sale/conversations")
def sale_conversations(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), queue: str = Query('all', pattern='^(all|assigned|unassigned)$'), actor=Depends(sale)):
    with db() as c:
        rows = c.execute(
            """
            SELECT c.id, c.status, c.version, c.last_message_seq, c.entry_unit_id,
                   t.assigned_sale, t.id as ticket_id, t.version as ticket_version,
                   t.requirement_version,
                   s.username as assigned_sale_name,
                   c.created_at, c.last_activity_at,
                   (SELECT count(*) FROM messages incoming WHERE incoming.conversation_id=c.id
                    AND incoming.sender_role='CUSTOMER' AND incoming.seq>coalesce((c.sale_read_positions->>%s)::int,0)) AS unread_count,
                   (
                       SELECT json_build_object('text', m.text, 'created_at', m.created_at, 'sender_role', m.sender_role, 'kind', m.kind)
                       FROM messages m
                       WHERE m.conversation_id = c.id
                       ORDER BY m.seq DESC
                       LIMIT 1
                   ) as latest_message
            FROM conversations c
            JOIN tickets t ON t.id = c.ticket_id
            LEFT JOIN sales s ON s.id = t.assigned_sale
            WHERE (t.assigned_sale = %s OR (t.assigned_sale IS NULL AND c.status='OPEN'))
              AND (%s='all' OR (%s='assigned' AND t.assigned_sale IS NOT NULL) OR (%s='unassigned' AND t.assigned_sale IS NULL))
            ORDER BY c.last_activity_at DESC, c.id
            LIMIT %s OFFSET %s
            """,
            (actor["id"], actor["id"], queue, queue, queue, limit, offset),
        ).fetchall()

        total = c.execute(
            "SELECT count(*) AS n FROM conversations c JOIN tickets t ON t.id=c.ticket_id "
            "WHERE (t.assigned_sale=%s OR (t.assigned_sale IS NULL AND c.status='OPEN')) "
            "AND (%s='all' OR (%s='assigned' AND t.assigned_sale IS NOT NULL) OR (%s='unassigned' AND t.assigned_sale IS NULL))",
            (actor["id"], queue, queue, queue),
        ).fetchone()["n"]
        result = []
        for r in rows:
            is_owned = r["assigned_sale"] == actor["id"]
            latest = r["latest_message"] or {}
            result.append(
                {
                    "id": r["id"],
                    "status": r["status"],
                    "version": r["version"],
                    "ticket_id": r["ticket_id"],
                    "ticket_version": r["ticket_version"],
                    "requirement_version": r["requirement_version"],
                    "assigned_sale": r["assigned_sale"],
                    "assigned_sale_name": r["assigned_sale_name"],
                    "entry_unit_id": r["entry_unit_id"],
                    "created_at": r["created_at"],
                    "is_owned": is_owned,
                    "latest_text": latest.get("text") if is_owned else None,
                    "latest_time": latest.get("created_at") or r["created_at"],
                    "latest_sender_role": latest.get('sender_role') if is_owned else None,
                    "unread_count": r['unread_count'] if is_owned else 0,
                }
            )
    return {"conversations": result, "total": total, "next_offset": offset + limit if offset + limit < total else None}


@router.get('/sale/conversations/unread')
def unread_summary(actor=Depends(sale)):
    with db() as c:
        return c.execute("""SELECT count(DISTINCT cv.id) AS conversations, count(m.id) AS messages
            FROM conversations cv JOIN tickets t ON t.id=cv.ticket_id
            JOIN messages m ON m.conversation_id=cv.id AND m.sender_role='CUSTOMER'
              AND m.seq>coalesce((cv.sale_read_positions->>%s)::int,0)
            WHERE t.assigned_sale=%s""", (actor['id'], actor['id'])).fetchone()


class ReadPosition(BaseModel):
    through_seq: int = Field(ge=0)


@router.post('/conversations/{id}/read')
def mark_conversation_read(id: str, body: ReadPosition, actor=Depends(sale)):
    with db(write=True) as c:
        conv = sale_conversation(c, id, actor['id'])
        if body.through_seq < 0 or body.through_seq > conv['last_message_seq']:
            raise HTTPException(422, 'Read position is beyond the conversation')
        row = c.execute("""UPDATE conversations SET sale_read_positions=jsonb_set(sale_read_positions,
            ARRAY[%s]::text[],to_jsonb(greatest(coalesce((sale_read_positions->>%s)::int,0),%s)))
            WHERE id=%s RETURNING (sale_read_positions->>%s)::int AS last_read_seq""",
            (actor['id'], actor['id'], body.through_seq, id, actor['id'])).fetchone()
        return row


@router.get("/conversations/{id}")
def get_conversation(id: str, request: Request):
    if request.cookies.get("hm_sale") and request.headers.get("x-homematch-role", "").upper() in ("", "SALE"):
        sale(request)
        with db() as c:
            metadata = conversation_service.get_conversation(c, id)
            if metadata["assigned_sale"] is None and metadata["status"] == "OPEN":
                return {
                    k: metadata[k]
                    for k in (
                        "id",
                        "status",
                        "version",
                        "ticket_id",
                        "ticket_version",
                        "assigned_sale",
                        "entry_unit_id",
                        "created_at",
                    )
                }
    conversation_actor(request, id)
    with db() as c:
        conv = conversation_service.get_conversation(c, id)
        # Fetch confirmed criteria if any
        criteria = None
        if conv["requirement_version"]:
            req_row = c.execute(
                "SELECT profile FROM requirements WHERE session_id = %s AND version = %s",
                (conv["session_id"], conv["requirement_version"]),
            ).fetchone()
            if req_row:
                criteria = req_row["profile"]
        return {**conv, "confirmed_criteria": criteria}


@router.get("/conversations/{id}/messages")
def get_messages(id: str, request: Request, before_seq: int | None = Query(None)):
    conversation_actor(request, id)
    with db() as c:
        return conversation_service.get_messages(c, id, before_seq=before_seq)


@router.post("/conversations/{id}/messages", status_code=201)
def post_message(id: str, body: SendMessageRequest, request: Request):
    actor = conversation_actor(request, id)
    if actor["role"] == "CUSTOMER":
        limit_customer_messages(actor["session_id"])
    with db(write=True) as c:
        sender_role = actor["role"]
        sender_sale_id = actor.get("sale_id") if sender_role == "SALE" else None
        return conversation_service.send_message(
            c,
            conversation_id=id,
            sender_role=sender_role,
            sender_sale_id=sender_sale_id,
            text=body.text,
            client_message_id=body.client_message_id,
        )


_credential_streams: dict[str, int] = {}


@router.get("/conversations/{id}/events")
async def conversation_events(id: str, request: Request, last_event_id: int | None = Query(None, ge=0)):
    actor = conversation_actor(request, id)
    audience = "SALE" if actor["role"] == "SALE" else "PUBLIC"
    actor_key = actor.get("sale_id") or actor.get("session_id")
    if _sse_semaphore.locked():
        raise HTTPException(503, "Quá nhiều kết nối SSE.")
    if _credential_streams.get(actor_key, 0) >= 3:
        raise HTTPException(429, "Quá số lượng kết nối SSE tối đa (3 kết nối/phiên).")
    raw = request.headers.get("last-event-id", "0")
    cursor = last_event_id if last_event_id is not None else int(raw) if raw.isdigit() else 0

    def read_batch(after):
        # Same writer lock as assignment/reset: read only committed authorized events.
        with db(write=True) as c:
            if audience == "SALE":
                current = require_role(c, request, "SALE")
                sale_conversation(c, id, current["id"])
            else:
                valid = c.execute(
                    "SELECT cc.session_id FROM customer_credentials cc JOIN conversations cv ON cv.session_id=cc.session_id "
                    "WHERE cc.token_hash=%s AND cc.expires_at>now() AND cv.id=%s",
                    (digest(guest_token(request)), id),
                ).fetchone()
                if not valid:
                    raise HTTPException(401, "Phiên làm việc đã hết hạn.")
            expired = event_service.is_cursor_expired(c, id, after)
            return expired, event_service.get_events(c, id, audience, after, 50)

    async def generate():
        _credential_streams[actor_key] = _credential_streams.get(actor_key, 0) + 1
        try:
            async with _sse_semaphore:
                current = cursor
                loop = asyncio.get_running_loop()
                started = loop.time()
                heartbeat = started
                while loop.time() - started < 300 and not await request.is_disconnected():
                    try:
                        expired, batch = await asyncio.to_thread(read_batch, current)
                    except HTTPException:
                        yield "event: access.revoked\ndata: {}\n\n"
                        return
                    if expired:
                        yield 'id: 0\nevent: reset_required\ndata: {"reason":"cursor_expired"}\n\n'
                        return
                    for ev in batch:
                        current = ev["id"]
                        data = json.dumps(ev["payload"], ensure_ascii=False, default=str)
                        yield f"id: {current}\nevent: {ev['type']}\ndata: {data}\n\n"
                    if loop.time() - heartbeat >= 15:
                        yield ": heartbeat\n\n"
                        heartbeat = loop.time()
                    if len(batch) < 50:
                        await asyncio.sleep(1)
        finally:
            _credential_streams[actor_key] = max(0, _credential_streams.get(actor_key, 1) - 1)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",
        },
    )


@router.post("/conversations/{id}/claim")
def claim_conversation(id: str, body: ClaimRequest, actor=Depends(sale)):
    with db(write=True) as c:
        return conversation_service.claim_conversation(
            c,
            conversation_id=id,
            sale_id=actor["id"],
            version=body.version,
            idempotency_key=body.idempotency_key,
        )


@router.post("/conversations/{id}/close")
def close_conversation(id: str, body: CloseRequest, actor=Depends(sale)):
    with db(write=True) as c:
        return conversation_service.close_conversation(
            c,
            conversation_id=id,
            sale_id=actor["id"],
            version=body.version,
            idempotency_key=body.idempotency_key,
            reason=body.reason,
            note=body.note,
        )


@router.post("/conversations/{id}/criteria/proposals", status_code=201)
def propose_criteria(id: str, body: ProposeCriteriaRequest, actor=Depends(sale)):
    with db(write=True) as c:
        return conversation_service.propose_criteria(
            c,
            conversation_id=id,
            sale_id=actor["id"],
            ticket_version=body.ticket_version,
            profile_dict=body.profile,
            source_message_seq=body.source_message_seq,
            idempotency_key=body.idempotency_key,
            search_snapshot_id=body.search_snapshot_id,
        )


@router.post("/conversations/{id}/criteria/confirm")
def confirm_criteria(id: str, body: ConfirmCriteriaRequest, cust=Depends(customer_session)):
    if cust["conversation_id"] != id:
        raise HTTPException(403, "Không có quyền truy cập hội thoại.")
    limit_customer_messages(cust["session_id"])
    with db(write=True) as c:
        return conversation_service.confirm_criteria(
            c,
            conversation_id=id,
            session_id=cust["session_id"],
            proposal_id=body.proposal_id,
            proposal_version=body.proposal_version,
            client_message_id=body.client_message_id,
        )


@router.post("/conversations/{id}/assistant-runs", status_code=202)
def start_assistant_run(id: str, body: StartAssistantRunRequest, actor=Depends(sale)):
    with db(write=True) as c:
        return assistant_service.start_assistant_run(
            c,
            conversation_id=id,
            sale_id=actor["id"],
            ticket_version=body.ticket_version,
            requirement_version=body.requirement_version,
            idempotency_key=body.idempotency_key,
        )


@router.get("/conversations/{id}/drafts/{draft_id}")
def get_draft(id: str, draft_id: str, actor=Depends(sale)):
    with db() as c:
        conv = sale_conversation(c, id, actor["id"])
        draft = assistant_service.get_draft(c, draft_id, actor["id"])
        if draft["ticket_id"] != conv["ticket_id"]:
            raise HTTPException(404, "Không tìm thấy bản nháp đề xuất.")
        return draft


@router.put("/conversations/{id}/drafts/{draft_id}")
def update_draft(id: str, draft_id: str, body: UpdateDraftRequest, actor=Depends(sale)):
    with db(write=True) as c:
        conv = sale_conversation(c, id, actor["id"], write=True)
        draft = assistant_service.get_draft(c, draft_id, actor["id"])
        if draft["ticket_id"] != conv["ticket_id"]:
            raise HTTPException(404, "Không tìm thấy bản nháp đề xuất.")
        return assistant_service.update_draft(
            c,
            draft_id=draft_id,
            sale_id=actor["id"],
            version=body.version,
            unit_ids=body.unit_ids,
            introduction=body.introduction,
            reason=body.reason,
            idempotency_key=body.idempotency_key,
        )


@router.post("/conversations/{id}/drafts/{draft_id}/approve-send", status_code=201)
def approve_and_send(id: str, draft_id: str, body: ApproveDraftRequest, actor=Depends(sale)):
    with db(write=True) as c:
        return assistant_service.approve_and_send(
            c,
            conversation_id=id,
            draft_id=draft_id,
            sale_id=actor["id"],
            version=body.version,
            ticket_version=body.ticket_version,
            idempotency_key=body.idempotency_key,
        )


@router.post("/conversations/{id}/send-properties", status_code=201)
def send_units(id: str, body: SendUnitsRequest, actor=Depends(sale)):
    """Publish selected matches through assigned staff review and canonical inventory checks."""
    with db(write=True) as c:
        return assistant_service.send_units_directly(
            c,
            conversation_id=id,
            sale_id=actor["id"],
            unit_ids=body.unit_ids,
            introduction=body.introduction,
            idempotency_key=body.idempotency_key,
            search_snapshot_id=body.search_snapshot_id,
        )


@router.post("/conversations/{id}/interest")
def record_interest(id: str, body: InterestRequest, cust=Depends(customer_session)):
    if cust["conversation_id"] != id:
        raise HTTPException(403, "Không có quyền truy cập hội thoại.")
    limit_customer_messages(cust["session_id"])
    with db(write=True) as c:
        c.execute('SELECT id FROM conversations WHERE id=%s FOR UPDATE', (id,))
        existing = c.execute('SELECT id FROM messages WHERE conversation_id=%s AND client_message_id=%s',
                              (id, body.client_message_id)).fetchone()
        # Check publication is current
        pub = c.execute(
            "SELECT * FROM recommendation_publications WHERE id = %s AND status = 'CURRENT' AND conversation_id=%s",
            (body.publication_id, id),
        ).fetchone()
        from src.services.inventory_readiness import effective_publication_status
        if not existing and (effective_publication_status(pub) != 'CURRENT' or body.unit_id not in {u["unit_id"] for u in pub["snapshot"].get("items", [])}):
            raise HTTPException(409, "Đề xuất đã cũ, vui lòng trao đổi với chuyên viên để nhận đề xuất mới.")

        return conversation_service.send_message(
            c,
            conversation_id=id,
            sender_role="CUSTOMER",
            sender_sale_id=None,
            text=f"Tôi quan tâm đến căn hộ {body.unit_id}. Nhờ chuyên viên tư vấn chi tiết hơn!",
            client_message_id=body.client_message_id,
            kind="INTEREST",
            payload={"publication_id": body.publication_id, "unit_id": body.unit_id},
        )


@router.post("/conversations/{id}/callback")
def record_callback(id: str, body: CallbackRequest, cust=Depends(customer_session)):
    if cust["conversation_id"] != id:
        raise HTTPException(403, "Không có quyền truy cập hội thoại.")
    limit_customer_messages(cust["session_id"])
    with db(write=True) as c:
        return conversation_service.record_callback(c, id, cust['session_id'], body.phone,
                                                    body.consent, body.client_message_id)


@router.get('/conversations/{id}/follow-ups')
def follow_ups(id: str, actor=Depends(sale)):
    with db() as c:
        sale_conversation(c, id, actor['id'])
        return {'follow_ups': c.execute('SELECT id,kind,message,unit_id,publication_id,phone,consent_at,consent_purpose,next_action,created_at,completed_at '
            'FROM feedback WHERE conversation_id=%s ORDER BY created_at', (id,)).fetchall()}
