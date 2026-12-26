import uuid
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from src.core.security import digest
from src.core.tenant_context import guest_invalidation
from src.services.command_replay import replay
from src.services.consultation_contract import material_change, patch_profile
from src.services.event_service import record_event
from src.services.media_service import enrich_items
from src.services.staff_access import active_sale, sale_conversation


def to_jsonb(obj: Any) -> Jsonb:
    return Jsonb(jsonable_encoder(obj))


def get_conversation(c, conversation_id: str) -> dict[str, Any]:
    row = c.execute(
        """
        SELECT c.*, t.assigned_sale, s.username as assigned_sale_name,
               t.requirement_version, t.version as ticket_version,
               (c.consultation_workflow OR t.consultation_publication_id IS NOT NULL) AS consultation_workflow
        FROM conversations c
        JOIN tickets t ON t.id = c.ticket_id
        LEFT JOIN sales s ON s.id = t.assigned_sale
        WHERE c.id = %s
        """,
        (conversation_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy cuộc hội thoại.")
    # Never expose private read cursors or search snapshots to buyers.
    row.pop('sale_read_positions', None)
    row.pop('sale_search_snapshot', None)
    return row


def get_messages(
    c,
    conversation_id: str,
    before_seq: int | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    if before_seq is not None:
        rows = c.execute(
            """
            SELECT m.*, s.username as sender_name
            FROM messages m
            LEFT JOIN sales s ON s.id = m.sender_sale_id
            WHERE m.conversation_id = %s AND m.seq < %s
            ORDER BY m.seq DESC
            LIMIT %s
            """,
            (conversation_id, before_seq, limit),
        ).fetchall()
        rows.reverse()
    else:
        rows = c.execute(
            """
            SELECT m.*, s.username as sender_name
            FROM messages m
            LEFT JOIN sales s ON s.id = m.sender_sale_id
            WHERE m.conversation_id = %s
            ORDER BY m.seq DESC
            LIMIT %s
            """,
            (conversation_id, limit),
        ).fetchall()

        rows.reverse()

    for message in rows:
        if message["kind"] == "RECOMMENDATION" and message["payload"].get("publication_id"):
            publication = c.execute(
                "SELECT status,snapshot FROM recommendation_publications WHERE id=%s AND conversation_id=%s",
                (message["payload"]["publication_id"], conversation_id),
            ).fetchone()
            from src.services.inventory_readiness import effective_publication_status
            message["payload"] = {**message["payload"], "status": effective_publication_status(publication),
                                  "source_fresh_until": publication['snapshot'].get('source_fresh_until') if publication else None}
    recommendation_items = [
        item for message in rows if message["kind"] == "RECOMMENDATION" for item in message["payload"].get("items", [])
    ]
    enriched = iter(enrich_items(c, recommendation_items))
    for message in rows:
        if message["kind"] == "RECOMMENDATION":
            message["payload"] = {
                **message["payload"],
                "items": [next(enriched) for _ in message["payload"].get("items", [])],
            }
    next_before = rows[0]["seq"] if rows and len(rows) == limit else None
    return {
        "messages": rows,
        "next_before_seq": next_before,
    }


def send_message(
    c,
    conversation_id: str,
    sender_role: str,
    sender_sale_id: str | None,
    text: str,
    client_message_id: str,
    kind: str = "TEXT",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if sender_role == "SALE":
        sale_conversation(c, conversation_id, sender_sale_id, write=True)
    # Serialize message identity before checking replay (including closed-conversation retries).
    c.execute('SELECT id FROM conversations WHERE id=%s FOR UPDATE', (conversation_id,))
    existing = c.execute(
        """
        SELECT m.*, s.username as sender_name
        FROM messages m
        LEFT JOIN sales s ON s.id = m.sender_sale_id
        WHERE m.conversation_id = %s AND m.client_message_id = %s
        """,
        (conversation_id, client_message_id),
    ).fetchone()
    if existing:
        if (existing['sender_role'], existing['sender_sale_id'], existing['kind'], existing['text'], existing['payload']) != (sender_role, sender_sale_id, kind, text, payload or {}):
            raise HTTPException(409, 'Mã tin nhắn đã được dùng cho nội dung khác.')
        return existing

    # 2. Lock conversation row — FOR UPDATE serializes concurrent send_message
    # calls for the same conversation, preventing sequence gaps even under
    # PostgreSQL's default READ COMMITTED isolation.
    conv = c.execute(
        "SELECT id, status, version, last_message_seq, ticket_id FROM conversations WHERE id = %s FOR UPDATE",
        (conversation_id,),
    ).fetchone()
    if not conv:
        raise HTTPException(404, "Không tìm thấy cuộc hội thoại.")
    if conv["status"] == "CLOSED":
        raise HTTPException(409, "Cuộc hội thoại đã đóng, không thể gửi tin nhắn mới.")

    next_seq = conv["last_message_seq"] + 1
    msg_id = str(uuid.uuid4())
    payload_dict = payload or {}

    # 3. Insert durable message
    c.execute(
        """
        INSERT INTO messages (id, conversation_id, seq, sender_role, sender_sale_id, kind, text, payload, client_message_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            msg_id,
            conversation_id,
            next_seq,
            sender_role,
            sender_sale_id,
            kind,
            text,
            to_jsonb(payload_dict),
            client_message_id,
        ),
    )

    # 4. Advance sequence & version
    c.execute(
        "UPDATE conversations SET last_message_seq = %s, version = version + 1, last_activity_at=greatest(last_activity_at,now()) WHERE id = %s",
        (next_seq, conversation_id),
    )

    if sender_role == 'CUSTOMER' and kind in ('TEXT', 'INTEREST'):
        ticket = c.execute('SELECT consultation_publication_id,assigned_sale FROM tickets WHERE id=%s',
                           (conv['ticket_id'],)).fetchone()
        if ticket and ticket['consultation_publication_id']:
            # Atomic with the message: its identity also recovers this private task.
            c.execute("INSERT INTO feedback(id,ticket_id,conversation_id,message_id,publication_id,unit_id,"
                      "kind,message,assigned_sale,next_action) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'REPLY_TO_CUSTOMER')",
                      (str(uuid.uuid4()), conv['ticket_id'], conversation_id, msg_id,
                       payload_dict.get('publication_id') or ticket['consultation_publication_id'],
                       payload_dict.get('unit_id') if kind == 'INTEREST' else None,
                       'INTEREST' if kind == 'INTEREST' else 'QUESTION', text, ticket['assigned_sale']))

    # Discussion, interest and callback do not change confirmed requirements.
    # Only the explicit confirmation command invalidates materially older work.

    # Fetch inserted message with sender_name
    msg_row = c.execute(
        """
        SELECT m.*, s.username as sender_name
        FROM messages m
        LEFT JOIN sales s ON s.id = m.sender_sale_id
        WHERE m.id = %s
        """,
        (msg_id,),
    ).fetchone()

    # 6. Emit SSE event with full PublicMessage projection
    record_event(
        c,
        conversation_id=conversation_id,
        audience="PUBLIC",
        event_type="message.created",
        resource_id=msg_id,
        payload=dict(msg_row),
    )

    return msg_row


def claim_conversation(
    c,
    conversation_id: str,
    sale_id: str,
    version: int,
    idempotency_key: str,
) -> dict[str, Any]:
    active_sale(c, sale_id)
    request_hash, recovered = replay(c, sale_id, 'CLAIM', idempotency_key,
                                     {'conversation_id': conversation_id, 'version': version})
    if recovered is not None:
        return recovered

    conv = c.execute(
        """
        SELECT c.id, c.version, c.ticket_id, t.assigned_sale, t.version as ticket_version
        FROM conversations c
        JOIN tickets t ON t.id = c.ticket_id
        WHERE c.id = %s
        FOR UPDATE
        """,
        (conversation_id,),
    ).fetchone()
    if not conv:
        raise HTTPException(404, "Không tìm thấy cuộc hội thoại.")
    if conv["version"] != version or conv["assigned_sale"] is not None:
        raise HTTPException(409, "Yêu cầu đã được nhận hoặc thông tin đã thay đổi.")

    sale_user = c.execute("SELECT username FROM sales WHERE id = %s", (sale_id,)).fetchone()
    username = sale_user["username"] if sale_user else "Chuyên viên"

    c.execute(
        "UPDATE tickets SET assigned_sale = %s, version = version + 1 WHERE id = %s", (sale_id, conv["ticket_id"])
    )
    c.execute("UPDATE conversations SET version = version + 1 WHERE id = %s", (conversation_id,))
    c.execute('UPDATE feedback SET assigned_sale=%s WHERE conversation_id=%s AND completed_at IS NULL',
              (sale_id, conversation_id))

    # Append system message
    send_message(
        c,
        conversation_id=conversation_id,
        sender_role="SYSTEM",
        sender_sale_id=None,
        text=f"Chuyên viên {username} đã tiếp nhận phiên tư vấn.",
        client_message_id=str(uuid.uuid4()),
        kind="SYSTEM",
    )

    from src.services.ai_chat_agreement import recover
    recover(c, conversation_id)
    res = get_conversation(c, conversation_id)
    record_event(
        c,
        conversation_id=conversation_id,
        audience="PUBLIC",
        event_type="conversation.updated",
        resource_id=conversation_id,
        payload=dict(res),
    )
    c.execute(
        """
        INSERT INTO idempotency_receipts (actor_scope, operation, key, request_hash, response)
        VALUES (%s, 'CLAIM', %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (sale_id, idempotency_key, request_hash, to_jsonb(dict(res))),
    )
    return res


def close_conversation(c, conversation_id, sale_id, version, idempotency_key, reason=None, note=None):
    # Serialize retries with the close transaction, while retaining current ownership checks.
    c.execute("SELECT id FROM conversations WHERE id=%s FOR UPDATE", (conversation_id,))
    sale_conversation(c, conversation_id, sale_id)
    if get_conversation(c, conversation_id)['consultation_workflow']:
        if not reason or not note:
            raise HTTPException(422, 'Đóng tư vấn cần lý do và ghi chú. Dùng hồ sơ tư vấn để ghi nhận kết quả.')
        from src.models.consultation import ConsultationOutcome
        from src.services.consultation_outcomes import change
        change(c, conversation_id, sale_id, ConsultationOutcome(version=version,state='CLOSED',reason=reason,
               note=note,idempotency_key=idempotency_key))
        return get_conversation(c, conversation_id)
    request_hash = digest(f"{conversation_id}:{version}")
    receipt = c.execute(
        "SELECT request_hash,response FROM idempotency_receipts "
        "WHERE actor_scope=%s AND operation='CLOSE' AND key=%s",
        (sale_id, idempotency_key),
    ).fetchone()
    if receipt:
        if receipt['request_hash'] != request_hash:
            raise HTTPException(409, "Mã thao tác đã được dùng cho yêu cầu khác.")
        return receipt['response']
    sale_conversation(c, conversation_id, sale_id, write=True)
    from src.models.staff import Close
    from src.services.staff_service import update_conversation

    result = update_conversation(c, conversation_id, Close(version=version), sale_id, close=True)
    c.execute(
        "INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) "
        "VALUES(%s,'CLOSE',%s,%s,%s)",
        (sale_id, idempotency_key, request_hash, to_jsonb(dict(result))),
    )
    return result


def propose_criteria(
    c,
    conversation_id: str,
    sale_id: str,
    ticket_version: int,
    profile_dict: dict[str, Any] | None,
    source_message_seq: int,
    idempotency_key: str,
    search_snapshot_id: str | None = None,
) -> dict[str, Any]:
    sale_conversation(c, conversation_id, sale_id, write=True)
    if (profile_dict is None) == (search_snapshot_id is None):
        raise HTTPException(422, 'Chọn hồ sơ nhu cầu hoặc kết quả tìm để lập phiếu xác nhận.')
    request = {'conversation_id': conversation_id, 'ticket_version': ticket_version,
               'profile': profile_dict, 'source_message_seq': source_message_seq}
    if search_snapshot_id is not None:
        request['search_snapshot_id'] = search_snapshot_id
    request_hash, recovered = replay(c, sale_id, 'PROPOSE_CRITERIA', idempotency_key,
                                    request)
    if recovered is not None:
        return recovered

    # Validate profile with strict pydantic model
    validated_profile = patch_profile({}, profile_dict) if profile_dict is not None else None

    conv = c.execute(
        """
        SELECT c.*, t.assigned_sale, t.version as ticket_version
        FROM conversations c
        JOIN tickets t ON t.id = c.ticket_id
        WHERE c.id = %s
        FOR UPDATE
        """,
        (conversation_id,),
    ).fetchone()
    if not conv:
        raise HTTPException(404, "Không tìm thấy cuộc hội thoại.")
    if conv["assigned_sale"] != sale_id:
        raise HTTPException(403, "Chỉ chuyên viên phụ trách mới được đề xuất tiêu chí.")
    if conv["ticket_version"] != ticket_version:
        raise HTTPException(409, "Yêu cầu đã thay đổi phiên bản. Vui lòng tải lại.")

    if search_snapshot_id is not None:
        from src.services.sales_match_snapshot import customer_revision
        from src.services.search_confirmation import profile_from_search

        latest = conv.get('sale_search_snapshot') or {}
        snapshot = next((item for item in [latest, *latest.get('history', [])]
                         if item.get('id') == search_snapshot_id), {})
        if (not snapshot or snapshot.get('sale_id') != sale_id
                or snapshot.get('input_revision') != customer_revision(c, conversation_id)):
            raise HTTPException(409, 'Nhu cầu hoặc kết quả tìm đã thay đổi. Vui lòng tìm lại trước khi xác nhận.')
        validated_profile = profile_from_search(snapshot)
        source_message_seq = snapshot['input_revision']

    # Supersede previous pending proposals
    c.execute(
        "UPDATE criteria_proposals SET status = 'SUPERSEDED' WHERE conversation_id = %s AND status = 'PENDING'",
        (conversation_id,),
    )

    ver_row = c.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 AS next_ver FROM criteria_proposals WHERE conversation_id = %s",
        (conversation_id,),
    ).fetchone()
    prop_version = ver_row["next_ver"]
    prop_id = str(uuid.uuid4())

    c.execute(
        """
        INSERT INTO criteria_proposals (id, conversation_id, version, profile, source_message_seq, status, created_by_sale_id)
        VALUES (%s, %s, %s, %s, %s, 'PENDING', %s)
        """,
        (prop_id, conversation_id, prop_version, to_jsonb(validated_profile), source_message_seq, sale_id),
    )

    # Post public criteria proposal message
    msg = send_message(
        c,
        conversation_id=conversation_id,
        sender_role="SALE",
        sender_sale_id=sale_id,
        text="Tôi đã tổng hợp các tiêu chí tìm nhà phù hợp. Bạn vui lòng kiểm tra và bấm 'Xác nhận nhu cầu' bên dưới nhé!",
        client_message_id=str(uuid.uuid4()),
        kind="CRITERIA_PROPOSAL",
        payload={
            "proposal_id": prop_id,
            "version": prop_version,
            "profile": validated_profile,
            "status": "PENDING",
        },
    )

    record_event(
        c,
        conversation_id=conversation_id,
        audience="PUBLIC",
        event_type="criteria.updated",
        resource_id=prop_id,
        payload={"proposal_id": prop_id, "version": prop_version, "profile": validated_profile, "status": "PENDING"},
    )

    result = {
        "proposal_id": prop_id,
        "version": prop_version,
        "profile": validated_profile,
        "message_id": msg["id"],
    }
    c.execute(
        """
        INSERT INTO idempotency_receipts (actor_scope, operation, key, request_hash, response)
        VALUES (%s, 'PROPOSE_CRITERIA', %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (sale_id, idempotency_key, request_hash, to_jsonb(result)),
    )
    return result


def confirm_criteria(
    c,
    conversation_id: str,
    session_id: str,
    proposal_id: str,
    proposal_version: int,
    client_message_id: str,
) -> dict[str, Any]:
    conv = c.execute("SELECT * FROM conversations WHERE id = %s FOR UPDATE", (conversation_id,)).fetchone()
    if not conv or conv["session_id"] != session_id:
        raise HTTPException(403, "Không có quyền xác nhận tiêu chí của cuộc hội thoại này.")

    existing = c.execute('SELECT * FROM messages WHERE conversation_id=%s AND client_message_id=%s',
                         (conversation_id, client_message_id)).fetchone()
    if existing:
        if existing['kind'] != 'CRITERIA_CONFIRMED' or existing['sender_role'] != 'CUSTOMER' or existing['payload'].get('proposal_id') != proposal_id or existing['payload'].get('proposal_version') != proposal_version:
            raise HTTPException(409, 'Mã xác nhận đã được dùng cho yêu cầu khác.')
        return {'status': 'CONFIRMED', 'requirement_version': existing['payload']['requirement_version'], 'message_id': existing['id']}
    if conv['status'] != 'OPEN':
        raise HTTPException(409, 'Cuộc hội thoại đã đóng.')

    prop = c.execute(
        "SELECT * FROM criteria_proposals WHERE id = %s AND conversation_id = %s FOR UPDATE",
        (proposal_id, conversation_id),
    ).fetchone()
    if not prop or prop["version"] != proposal_version or prop["status"] != "PENDING":
        raise HTTPException(409, "Phiếu tiêu chí không còn hợp lệ hoặc đã được cập nhật.")

    # Mark proposal confirmed
    c.execute("UPDATE criteria_proposals SET status = 'CONFIRMED' WHERE id = %s", (proposal_id,))

    current = c.execute('SELECT r.* FROM requirements r JOIN tickets t ON t.session_id=r.session_id '
                        'AND t.requirement_version=r.version WHERE t.id=%s FOR UPDATE OF t', (conv['ticket_id'],)).fetchone()
    changed = material_change(current['profile'] if current else None, prop['profile'])
    if not changed:
        req_version = current['version']
    else:
        req_version = write_confirmed_revision(c, conv, prop['profile'])

    # Post public confirmation message
    msg = send_message(
        c, conversation_id=conversation_id, sender_role='CUSTOMER', sender_sale_id=None,
        text='Tôi đã xác nhận bộ tiêu chí tìm kiếm này. Nhờ chuyên viên tìm giúp các căn phù hợp!',
        client_message_id=client_message_id, kind='CRITERIA_CONFIRMED',
        payload={'proposal_id': proposal_id, 'proposal_version': proposal_version,
                 'requirement_version': req_version, 'profile': prop['profile']})
    record_event(c, conversation_id=conversation_id, audience='PUBLIC', event_type='criteria.updated',
                 resource_id=proposal_id, payload={'proposal_id': proposal_id, 'status': 'CONFIRMED', 'requirement_version': req_version})
    return {'status': 'CONFIRMED', 'requirement_version': req_version, 'message_id': msg['id']}


def write_confirmed_revision(c, conv, profile, *, source='IN_APP', agreement_at=None,
                             note='Khách hàng xác nhận trực tiếp qua hội thoại', reviewed_by_sale_id=None, search_criteria=None):
    """Persist buyer agreement or explicit staff review, under conversation/ticket locks."""
    req_row = c.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 AS next_ver FROM requirements WHERE session_id = %s",
        (conv['session_id'],),
    ).fetchone()
    req_version = req_row["next_ver"]

    c.execute(
        """
        INSERT INTO requirements (session_id, version, profile, customer_confirmed, confirmed_by, confirmation_note,
                                  confirmation_kind,confirmation_source,agreement_at,search_criteria)
        VALUES (%s, %s, %s, %s, %s, %s, %s,%s,coalesce(%s,now()),%s)
        """,
        (conv['session_id'], req_version, to_jsonb(profile), reviewed_by_sale_id is None, reviewed_by_sale_id,
         note, 'SALE_REVIEW' if reviewed_by_sale_id else 'BUYER_IN_APP', source, agreement_at,
         to_jsonb(search_criteria) if search_criteria is not None else None),
    )

    # Update tickets
    c.execute(
        "UPDATE tickets SET requirement_version = %s, version = version + 1, state='DRAFT', inventory_version=NULL WHERE id = %s",
        (req_version, conv["ticket_id"]),
    )
    c.execute('UPDATE customer_sessions SET revision=%s,pending=%s WHERE id=%s',
              (req_version, to_jsonb(profile), conv['session_id']))
    with guest_invalidation(c):
        c.execute("UPDATE recommendation_drafts SET status='STALE' WHERE ticket_id=%s AND status='EDITABLE'", (conv['ticket_id'],))
        c.execute("UPDATE recommendation_publications SET status='SUPERSEDED' WHERE conversation_id=%s AND status='CURRENT'", (conv['id'],))
    return req_version


def record_callback(c, conversation_id, session_id, phone, consent, client_message_id):
    from src.services.command_replay import fingerprint
    conv = c.execute('SELECT cv.*,t.assigned_sale,t.consultation_publication_id FROM conversations cv JOIN tickets t ON t.id=cv.ticket_id '
                     'WHERE cv.id=%s FOR UPDATE', (conversation_id,)).fetchone()
    if not conv or conv['session_id'] != session_id:
        raise HTTPException(403, 'Không có quyền truy cập hội thoại.')
    if not consent:
        raise HTTPException(422, 'Cần đồng ý để chuyên viên liên hệ.')
    request_hash = fingerprint({'phone': phone, 'consent': consent, 'purpose': 'CONSULTATION_CALLBACK'})
    existing = c.execute('SELECT f.* FROM feedback f JOIN messages m ON m.id=f.message_id '
                         'WHERE f.conversation_id=%s AND m.client_message_id=%s',
                         (conversation_id, client_message_id)).fetchone()
    if existing and existing['request_hash'] != request_hash:
        raise HTTPException(409, 'Mã yêu cầu đã được dùng cho thông tin khác.')
    # The public acknowledgement contains no contact value or contact fingerprint.
    msg = send_message(c, conversation_id, 'CUSTOMER', None,
        'Tôi đã để lại số điện thoại yêu cầu chuyên viên liên hệ trực tiếp.',
        client_message_id, kind='CALLBACK_REQUEST', payload={'consent': True})
    if not existing:
        c.execute("INSERT INTO feedback(id,ticket_id,kind,message,phone,conversation_id,message_id,"
                  "consent_at,consent_purpose,assigned_sale,request_hash,publication_id,next_action) "
                  "VALUES(%s,%s,'CALLBACK','Yêu cầu gọi lại',%s,%s,%s,now(),'CONSULTATION_CALLBACK',%s,%s,%s,'CALL_CUSTOMER')",
                  (str(uuid.uuid4()),conv['ticket_id'],phone,conversation_id,msg['id'],conv['assigned_sale'],request_hash,
                   conv['consultation_publication_id']))
    return msg
