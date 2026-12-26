"""Explicit consultation outcomes; reopening retains history and requires new agreement."""

from uuid import uuid4

from fastapi import HTTPException

from src.core.database import audit
from src.services.command_replay import replay
from src.services.conversation_service import to_jsonb
from src.services.event_service import record_event
from src.services.inventory_readiness import effective_publication_status
from src.services.staff_access import sale_conversation


def change(c, cid, sale_id, body, reopen=False):
    sale_conversation(c, cid, sale_id)
    operation = 'CONSULTATION_REOPEN' if reopen else 'CONSULTATION_OUTCOME'
    request_hash, previous = replay(c, sale_id, operation, body.idempotency_key,
                                   {'conversation_id': cid, **body.model_dump(exclude={'idempotency_key'})})
    if previous is not None:
        return previous
    conv = c.execute('SELECT * FROM conversations WHERE id=%s FOR UPDATE', (cid,)).fetchone()
    ticket = c.execute('SELECT * FROM tickets WHERE id=%s FOR UPDATE', (conv['ticket_id'],)).fetchone()
    if ticket['assigned_sale'] != sale_id:
        raise HTTPException(403, 'Chỉ chuyên viên phụ trách được cập nhật tư vấn.')
    if conv['version'] != body.version:
        raise HTTPException(409, 'Tư vấn đã thay đổi. Tải lại trước khi tiếp tục.')
    if reopen:
        if conv['status'] != 'CLOSED':
            raise HTTPException(409, 'Tư vấn đang mở.')
        c.execute("UPDATE conversations SET status='OPEN',version=version+1,consultation_outcome_state=NULL WHERE id=%s", (cid,))
        # Keep immutable requirements/publications and old outcome evidence in history/audit.
        # Detach the active agreement: neither old consent nor availability is fresh evidence.
        c.execute("UPDATE tickets SET requirement_version=NULL,state='DRAFT',inventory_version=NULL,version=version+1 WHERE id=%s", (ticket['id'],))
        c.execute("UPDATE criteria_proposals SET status='SUPERSEDED' WHERE conversation_id=%s AND status='PENDING'", (cid,))
        historical = c.execute('SELECT profile FROM requirements WHERE session_id=%s ORDER BY version DESC LIMIT 1',
                               (conv['session_id'],)).fetchone()
        if historical:
            revision = c.execute('SELECT coalesce(max(version),0)+1 AS n FROM criteria_proposals WHERE conversation_id=%s', (cid,)).fetchone()['n']
            c.execute("INSERT INTO criteria_proposals(id,conversation_id,version,profile,source_message_seq,status,created_by_sale_id) "
                      "VALUES(%s,%s,%s,%s,%s,'PENDING',%s)",
                      (str(uuid4()),cid,revision,to_jsonb(historical['profile']),conv['last_message_seq'],sale_id))
        c.execute("UPDATE recommendation_drafts SET status='STALE' WHERE ticket_id=%s AND status='EDITABLE'", (ticket['id'],))
        c.execute("UPDATE recommendation_publications SET status='SUPERSEDED' WHERE conversation_id=%s AND status='CURRENT'", (cid,))
        c.execute('UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id=%s', (conv['session_id'],))
        result = {'status': 'OPEN', 'requires_confirmation': True, 'version': body.version + 1}
    else:
        if conv['status'] != 'OPEN':
            raise HTTPException(409, 'Tư vấn đã tạm dừng hoặc đóng.')
        if body.reason in ('USEFUL_SHORTLIST', 'NO_MATCH'):
            pub = c.execute("SELECT status,snapshot FROM recommendation_publications WHERE conversation_id=%s AND status='CURRENT'", (cid,)).fetchone()
            if effective_publication_status(pub) != 'CURRENT' or bool(pub['snapshot'].get('items')) != (body.reason == 'USEFUL_SHORTLIST'):
                raise HTTPException(409, 'Kết quả đóng cần phù hợp với bản tư vấn hiện tại đã duyệt.')
        c.execute("UPDATE conversations SET status='CLOSED',version=version+1,consultation_outcome_state=%s,"
                  'consultation_outcome_reason=%s,consultation_outcome_note=%s,consultation_outcome_at=now() WHERE id=%s',
                  (body.state, body.reason, body.note, cid))
        result = {'status': body.state, 'version': body.version + 1}
    record_event(c, cid, 'PUBLIC', 'conversation.updated', cid,
                 {'id': cid, 'status': 'OPEN' if reopen else 'CLOSED', 'version': body.version + 1})
    audit(c, ticket['id'], sale_id, operation, body.model_dump(exclude={'idempotency_key'}))
    c.execute('INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,%s,%s,%s,%s)',
              (sale_id, operation, body.idempotency_key, request_hash, to_jsonb(result)))
    return result
