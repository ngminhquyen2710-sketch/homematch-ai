"""Recoverable private result feedback, plus assigned Sale follow-up completion."""

from uuid import uuid4

from fastapi import HTTPException

from src.core.database import audit
from src.services.command_replay import fingerprint, replay
from src.services.conversation_service import to_jsonb
from src.services.inventory_readiness import effective_publication_status
from src.services.staff_access import sale_conversation


def record_result(c, ticket, body):
    if not body.idempotency_key:
        raise HTTPException(422, 'Cần mã thao tác để khôi phục phản hồi khi kết nối gián đoạn.')
    if body.kind == 'CALLBACK' and body.consent is not True:
        raise HTTPException(422, 'Cần đồng ý rõ ràng để chuyên viên gọi lại về nhu cầu này.')
    c.execute('SELECT id FROM tickets WHERE id=%s FOR UPDATE', (ticket['id'],))
    payload = {**body.model_dump(mode='json', exclude={'idempotency_key'}), 'publication_id': ticket['consultation_publication_id']}
    request_hash = fingerprint(payload)
    previous = c.execute('SELECT id,request_hash FROM feedback WHERE ticket_id=%s AND client_key=%s',
                         (ticket['id'], body.idempotency_key)).fetchone()
    if previous:
        if previous['request_hash'] != request_hash:
            raise HTTPException(409, 'Mã phản hồi đã được dùng cho nội dung khác.')
        return {'id': previous['id']}
    if body.kind == 'INTEREST':
        publication = c.execute('SELECT status FROM recommendation_publications WHERE id=%s',
                                (ticket['consultation_publication_id'],)).fetchone()
        status = effective_publication_status({**publication, 'snapshot': ticket['publication']} if publication else None)
        if ticket.get('consultation_outdated_reason') or status != 'CURRENT':
            raise HTTPException(409, 'Bản tư vấn đã cũ. Hãy hỏi chuyên viên để kiểm tra lại trước khi chọn căn.')
    identifier = str(uuid4())
    phone = body.phone
    c.execute('INSERT INTO feedback(id,ticket_id,conversation_id,publication_id,unit_id,kind,message,phone,client_key,request_hash,'
              'assigned_sale,consent_at,consent_purpose,next_action) '
              'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN now() ELSE NULL END,%s,%s)',
              (identifier, ticket['id'], ticket['publication']['conversation_id'], ticket['consultation_publication_id'],
               body.unit_id, body.kind, body.message, phone, body.idempotency_key, request_hash, ticket['assigned_sale'],
               body.kind == 'CALLBACK', 'CONSULTATION_CALLBACK' if body.kind == 'CALLBACK' else None,
               'CALL_CUSTOMER' if body.kind == 'CALLBACK' else 'REPLY_TO_CUSTOMER'))
    c.execute("UPDATE tickets SET state='FOLLOW_UP_REQUESTED',version=version+1 WHERE id=%s", (ticket['id'],))
    audit(c, ticket['id'], 'customer', 'FEEDBACK_RECEIVED', {'kind': body.kind})
    return {'id': identifier}


def complete(c, cid, identifier, sale_id, body):
    sale_conversation(c, cid, sale_id)
    request_hash, previous = replay(c, sale_id, 'FOLLOW_UP_COMPLETE', body.idempotency_key,
                                   {'conversation_id': cid, 'feedback_id': identifier, 'note': body.note})
    if previous:
        return previous
    row = c.execute('SELECT * FROM feedback WHERE id=%s AND conversation_id=%s FOR UPDATE', (identifier, cid)).fetchone()
    if not row:
        raise HTTPException(404, 'Không tìm thấy việc cần xử lý.')
    if row['completed_at']:
        raise HTTPException(409, 'Việc này đã được xử lý. Tải lại trước khi tiếp tục.')
    c.execute('UPDATE feedback SET completed_at=now(),completed_by=%s,completed_note=%s WHERE id=%s', (sale_id, body.note, identifier))
    result = {'id': identifier, 'status': 'COMPLETED'}
    c.execute("INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'FOLLOW_UP_COMPLETE',%s,%s,%s)",
              (sale_id, body.idempotency_key, request_hash, to_jsonb(result)))
    audit(c, row['ticket_id'], sale_id, 'CONSULTATION_FOLLOW_UP_COMPLETED', {'feedback_id': identifier})
    return result
