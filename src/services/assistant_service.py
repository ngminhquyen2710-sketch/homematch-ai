import uuid
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from ai_ops import runtime
from src.agent.tools import (
    available_recommendations,
    evidence,
    finance,
    ranked,
    recommendation_assessment,
    recommendation_candidates,
)
from src.models.schemas import Profile
from src.services.command_replay import replay
from src.services.conversation_service import send_message
from src.services.event_service import record_event
from src.services.media_service import enrich_items
from src.services.staff_access import active_sale, sale_conversation


def to_jsonb(obj: Any) -> Jsonb:
    return Jsonb(jsonable_encoder(obj))


@runtime.traced('assistant.prepare',service='main-api',public=True)
def start_assistant_run(
    c,
    conversation_id: str,
    sale_id: str,
    ticket_version: int,
    requirement_version: int,
    idempotency_key: str,
) -> dict[str, Any]:
    sale_conversation(c, conversation_id, sale_id, write=True)
    # 1. Idempotency check
    request_hash, recovered = replay(c, sale_id, 'ASSISTANT_RUN', idempotency_key,
        {'conversation_id': conversation_id, 'ticket_version': ticket_version, 'requirement_version': requirement_version})
    if recovered is not None:
        return recovered

    # 2. Lock conversation and ticket
    conv = c.execute(
        """
        SELECT c.*, t.id as ticket_id, t.assigned_sale, t.version as ticket_version,
               t.requirement_version as ticket_req_version, c.last_message_seq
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
        raise HTTPException(403, "Chỉ chuyên viên phụ trách mới có quyền kích hoạt trợ lý.")
    if conv["ticket_version"] != ticket_version:
        raise HTTPException(409, "Yêu cầu đã thay đổi phiên bản. Vui lòng tải lại.")
    if not conv["ticket_req_version"]:
        raise HTTPException(409, "Khách hàng chưa xác nhận bộ tiêu chí nhu cầu.")
    if conv["ticket_req_version"] != requirement_version:
        raise HTTPException(409, "Phiên bản tiêu chí không khớp với bản xác nhận mới nhất.")

    # 3. Retrieve requirement profile
    req_row = c.execute(
        "SELECT * FROM requirements WHERE session_id = %s AND version = %s",
        (conv["session_id"], requirement_version),
    ).fetchone()
    if not req_row or (not req_row['customer_confirmed'] and not req_row['confirmed_by']):
        raise HTTPException(409, "Không tìm thấy hồ sơ tiêu chí đã xác nhận.")

    profile_data = req_row["profile"]
    profile = Profile.model_validate(profile_data)

    run_id = str(uuid.uuid4())
    draft_id = str(uuid.uuid4())

    # 4. Perform deterministic matching
    inventory_version = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
    properties = recommendation_candidates(c, profile)
    sorted_units = ranked(properties, profile)[:3]

    items = []
    for rank_idx, u in enumerate(sorted_units, start=1):
        ev = evidence(u, profile)
        fin = finance(u["price"], profile)
        items.append(
            {
                "unit_id": u["id"],
                "unit_version": u["version"],
                "title": u.get("title"),
                "project_name": u["project_name"],
                "district": u["district"],
                "price": u["price"],
                "bedrooms": u["bedrooms"],
                "area": float(u["area"]),
                "floor": u["floor"],
                "rank": rank_idx,
                "evidence": ev,
                "match_assessment": recommendation_assessment(u, profile, requirement_version),
                "finance": fin,
            }
        )

    items = enrich_items(c, items)

    intro_text = (
        f"Dựa trên nhu cầu đã xác nhận, đề xuất {len(items)} căn gần nhu cầu nhất trong kho của đơn vị. "
        "Các căn có thể chưa đáp ứng đầy đủ nhu cầu; vui lòng xem mức phù hợp, điểm khác biệt và thông tin cần kiểm tra bên dưới."
        if items
        else "Hiện tại kho của đơn vị chưa có căn đang mở bán để đề xuất."
    )

    # 5. Insert AssistantRun
    c.execute(
        """
        INSERT INTO assistant_runs (
            id, conversation_id, requested_by_sale_id, state, phase,
            requirement_version, inventory_version, input_message_seq, ticket_version,
            idempotency_key, started_at, finished_at
        ) VALUES (
            %s, %s, %s, 'SUCCEEDED', 'PREPARING',
            %s, %s, %s, %s,
            %s, now(), now()
        )
        """,
        (
            run_id,
            conversation_id,
            sale_id,
            requirement_version,
            inventory_version,
            conv["last_message_seq"],
            ticket_version,
            str(uuid.uuid5(uuid.NAMESPACE_URL, f'ASSISTANT_RUN:{sale_id}:{idempotency_key}')),
        ),
    )

    # 6. Insert RecommendationDraft
    c.execute(
        """
        INSERT INTO recommendation_drafts (
            id, run_id, ticket_id, version, status,
            requirement_version, inventory_version, items, introduction
        ) VALUES (
            %s, %s, %s, 1, 'EDITABLE',
            %s, %s, %s, %s
        )
        """,
        (
            draft_id,
            run_id,
            conv["ticket_id"],
            requirement_version,
            inventory_version,
            to_jsonb(items),
            intro_text,
        ),
    )

    c.execute('UPDATE recommendation_drafts SET ai_original_items=%s,ai_trace_id=%s WHERE id=%s',
              (to_jsonb(runtime.bounded(items)),runtime.current_trace(),draft_id))
    result = {
        "run_id": run_id,
        "state": "SUCCEEDED",
        "draft_id": draft_id,
        "items_count": len(items),
    }

    c.execute(
        """
        INSERT INTO idempotency_receipts (actor_scope, operation, key, request_hash, response)
        VALUES (%s, 'ASSISTANT_RUN', %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (
            sale_id,
            idempotency_key,
            request_hash,
            to_jsonb(result),
        ),
    )

    record_event(
        c,
        conversation_id=conversation_id,
        audience="SALE",
        event_type="assistant.run.updated",
        resource_id=run_id,
        payload=result,
    )
    return result


def send_units_directly(
    c,
    conversation_id: str,
    sale_id: str,
    unit_ids: list[str],
    introduction: str,
    idempotency_key: str,
    search_snapshot_id: str | None = None,
) -> dict[str, Any]:
    """Publish staff-reviewed search results; buyer confirmation is not required."""
    sale_conversation(c, conversation_id, sale_id, write=True)

    request_hash, recovered = replay(c, sale_id, 'SEND_UNITS_DIRECT', idempotency_key,
        {'conversation_id': conversation_id, 'unit_ids': unit_ids, 'introduction': introduction, 'search_snapshot_id': search_snapshot_id})
    if recovered is not None:
        return recovered

    conv = c.execute(
        """
        SELECT c.*, t.id as ticket_id, t.assigned_sale, t.version as ticket_version, t.requirement_version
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
        raise HTTPException(403, "Chỉ chuyên viên phụ trách mới có quyền gửi đề xuất.")
    if conv["status"] == "CLOSED":
        raise HTTPException(409, "Cuộc hội thoại đã đóng.")

    snapshot = conv.get('sale_search_snapshot') or {}
    if search_snapshot_id:
        from src.services.sales_match_snapshot import customer_revision
        snapshot = next((item for item in [snapshot, *snapshot.get('history', [])] if item.get('id') == search_snapshot_id), {})
        if snapshot.get('id') != search_snapshot_id or snapshot.get('sale_id') != sale_id or snapshot.get('input_revision') != customer_revision(c, conversation_id):
            raise HTTPException(409, 'Nhu cầu hoặc kết quả tìm đã thay đổi. Vui lòng tìm lại trước khi gửi.')
        from src.services.conversation_service import write_confirmed_revision
        from src.services.search_confirmation import profile_from_reviewed_search
        # Sending is the assigned Sale's explicit review of this server-owned search,
        # including refinements made after an earlier buyer confirmation.
        reviewed_profile = profile_from_reviewed_search(snapshot)
        requirement_version = write_confirmed_revision(c, conv, reviewed_profile,
            source='SALE_SEARCH_SEND', reviewed_by_sale_id=sale_id,
            search_criteria={**snapshot['original_criteria'],
                'semantic_query': snapshot.get('semantic_query') or snapshot['original_criteria'].get('semantic_query', '')},
            note='Chuyên viên duyệt nhu cầu từ kết quả tìm khi gửi nhà cho khách.')
        conv['ticket_version'] += 1
        profile = Profile.model_validate(reviewed_profile)
    else:
        # Keep the existing confirmed-profile contract for callers without a search.
        requirement_version = conv['requirement_version']
        if not requirement_version:
            raise HTTPException(409, 'Cần tìm căn theo nhu cầu trước khi gửi đề xuất.')
        req = c.execute('SELECT * FROM requirements WHERE session_id=%s AND version=%s',
                        (conv['session_id'], requirement_version)).fetchone()
        profile = Profile.model_validate(req['profile'])
    allowed = {row['id'] for row in available_recommendations(c)}
    if any(identifier not in allowed for identifier in unit_ids):
        raise HTTPException(422, 'Căn được chọn không còn khả dụng trong kho của đơn vị.')

    unit_rows = c.execute(
        "SELECT u.*, p.name as project_name FROM properties u LEFT JOIN projects p ON p.id = u.project_id "
        "WHERE u.id = ANY(%s) AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))",
        (unit_ids,),
    ).fetchall()
    unit_map = {u["id"]: u for u in unit_rows}

    items = []
    for rank_idx, uid in enumerate(unit_ids, start=1):
        u = unit_map.get(uid)
        if not u:
            raise HTTPException(422, f"Căn hộ {uid} không tồn tại hoặc chưa công khai.")
        if u["availability"] != "AVAILABLE":
            raise HTTPException(409, f"Căn hộ {uid} không còn khả dụng ({u['availability']}).")
        if search_snapshot_id and snapshot['unit_versions'].get(uid) != u['version']:
            raise HTTPException(409, 'Căn nhà đã thay đổi. Vui lòng tìm lại trước khi gửi.')
        items.append(
            {
                "unit_id": u["id"],
                "unit_version": u["version"],
                "title": u.get("title"),
                "project_name": u["project_name"],
                "district": u["district"],
                "price": u["price"],
                "bedrooms": u["bedrooms"],
                "area": float(u["area"]),
                "floor": u["floor"],
                "rank": rank_idx,
                "evidence": evidence(u, profile),
                "match_assessment": recommendation_assessment(u, profile, requirement_version),
            }
        )
    items = enrich_items(c, items)

    inventory_version = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
    run_id = str(uuid.uuid4())
    draft_id = str(uuid.uuid4())

    c.execute(
        """
        INSERT INTO assistant_runs (
            id, conversation_id, requested_by_sale_id, state, phase,
            requirement_version, inventory_version, input_message_seq, ticket_version,
            idempotency_key, started_at, finished_at
        ) VALUES (%s, %s, %s, 'SUCCEEDED', 'PREPARING', %s, %s, %s, %s, %s, now(), now())
        """,
        (
            run_id, conversation_id, sale_id, requirement_version, inventory_version,
            conv["last_message_seq"], conv["ticket_version"], str(uuid.uuid4()),
        ),
    )
    c.execute(
        """
        INSERT INTO recommendation_drafts (
            id, run_id, ticket_id, version, status, requirement_version, inventory_version, items, introduction
        ) VALUES (%s, %s, %s, 1, 'EDITABLE', %s, %s, %s, %s)
        """,
        (draft_id, run_id, conv["ticket_id"], requirement_version, inventory_version, to_jsonb(items), introduction),
    )

    result = approve_and_send(
        c,
        conversation_id=conversation_id,
        draft_id=draft_id,
        sale_id=sale_id,
        version=1,
        ticket_version=conv["ticket_version"],
        idempotency_key=f"direct:{idempotency_key}",
    )

    c.execute(
        """
        INSERT INTO idempotency_receipts (actor_scope, operation, key, request_hash, response)
        VALUES (%s, 'SEND_UNITS_DIRECT', %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (sale_id, idempotency_key, request_hash, to_jsonb(result)),
    )
    return result


def get_draft(c, draft_id: str, sale_id: str) -> dict[str, Any]:
    active_sale(c, sale_id)
    row = c.execute(
        """
        SELECT d.*, t.assigned_sale, t.version as ticket_version
        FROM recommendation_drafts d
        JOIN tickets t ON t.id = d.ticket_id
        WHERE d.id = %s
        """,
        (draft_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy bản nháp đề xuất.")
    if row["assigned_sale"] != sale_id:
        raise HTTPException(403, "Chỉ chuyên viên phụ trách mới có quyền truy cập bản nháp.")
    row["items"] = enrich_items(c, row["items"])
    return row


def update_draft(
    c,
    draft_id: str,
    sale_id: str,
    version: int,
    unit_ids: list[str],
    introduction: str,
    reason: str | None,
    idempotency_key: str,
) -> dict[str, Any]:
    draft = get_draft(c, draft_id, sale_id)
    request_hash, recovered = replay(c, sale_id, 'UPDATE_DRAFT', idempotency_key,
        {'draft_id': draft_id, 'version': version, 'unit_ids': unit_ids, 'introduction': introduction, 'reason': reason})
    if recovered is not None:
        return recovered
    c.execute('SELECT id FROM tickets WHERE id=%s FOR UPDATE', (draft['ticket_id'],))
    c.execute('SELECT id FROM recommendation_drafts WHERE id=%s FOR UPDATE', (draft_id,))
    draft = get_draft(c, draft_id, sale_id)
    if draft["status"] != "EDITABLE":
        raise HTTPException(409, "Bản nháp không còn ở trạng thái có thể chỉnh sửa.")
    conversation = c.execute('SELECT id FROM conversations WHERE ticket_id=%s', (draft['ticket_id'],)).fetchone()
    sale_conversation(c, conversation['id'], sale_id, write=True)
    if draft["version"] != version:
        raise HTTPException(409, "Phiên bản bản nháp đã thay đổi. Vui lòng tải lại.")

    # Retrieve requirement profile
    ticket = c.execute(
        "SELECT session_id, requirement_version FROM tickets WHERE id = %s", (draft["ticket_id"],)
    ).fetchone()
    if ticket['requirement_version'] != draft['requirement_version']:
        raise HTTPException(409, 'Nhu cầu đã thay đổi. Chuẩn bị lại bản nháp.')
    if not reason or not reason.strip():
        raise HTTPException(422, 'Ghi lý do chỉnh sửa bản nháp.')
    req_row = c.execute(
        "SELECT profile FROM requirements WHERE session_id = %s AND version = %s",
        (ticket["session_id"], ticket["requirement_version"]),
    ).fetchone()
    profile = Profile.model_validate(req_row["profile"])

    # Re-fetch properties
    unit_rows = c.execute(
        "SELECT u.*, p.name as project_name FROM properties u LEFT JOIN projects p ON p.id = u.project_id WHERE u.id = ANY(%s) AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))",
        (unit_ids,),
    ).fetchall()
    allowed = {u["id"] for u in available_recommendations(c)}
    if any(uid not in allowed for uid in unit_ids):
        raise HTTPException(422, "Căn được chọn không còn khả dụng trong kho của đơn vị.")
    unit_map = {u["id"]: u for u in unit_rows}

    items = []
    for rank_idx, uid in enumerate(unit_ids, start=1):
        u = unit_map.get(uid)
        if not u:
            raise HTTPException(422, f"Căn hộ {uid} không tồn tại.")
        if u["availability"] != "AVAILABLE":
            raise HTTPException(409, f"Căn hộ {uid} không còn khả dụng ({u['availability']}).")
        ev = evidence(u, profile)
        fin = finance(u["price"], profile)
        items.append(
            {
                "unit_id": u["id"],
                "unit_version": u["version"],
                "title": u.get("title"),
                "project_name": u["project_name"],
                "district": u["district"],
                "price": u["price"],
                "bedrooms": u["bedrooms"],
                "area": float(u["area"]),
                "floor": u["floor"],
                "rank": rank_idx,
                "evidence": ev,
                "match_assessment": recommendation_assessment(u, profile, ticket['requirement_version']),
                "finance": fin,
            }
        )

    items = enrich_items(c, items)
    new_version = version + 1
    c.execute(
        """
        UPDATE recommendation_drafts
        SET version = %s, items = %s, introduction = %s, edit_reason = %s
        WHERE id = %s
        """,
        (new_version, to_jsonb(items), introduction, reason, draft_id),
    )
    result = get_draft(c, draft_id, sale_id)
    c.execute("INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) "
              "VALUES(%s,'UPDATE_DRAFT',%s,%s,%s)", (sale_id,idempotency_key,request_hash,to_jsonb(result)))
    return result


def approve_and_send(
    c,
    conversation_id: str,
    draft_id: str,
    sale_id: str,
    version: int,
    ticket_version: int,
    idempotency_key: str,
) -> dict[str, Any]:
    sale_conversation(c, conversation_id, sale_id, write=True)
    # 1. Idempotency check
    request_hash, recovered = replay(c, sale_id, 'APPROVE_SEND', idempotency_key,
        {'conversation_id': conversation_id, 'draft_id': draft_id, 'version': version, 'ticket_version': ticket_version})
    if recovered is not None:
        return recovered

    # 2. Lock conversation, ticket, draft
    conv = c.execute(
        """
        SELECT c.*, t.assigned_sale, t.version as ticket_version, t.requirement_version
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
        raise HTTPException(403, "Chỉ chuyên viên phụ trách mới có quyền duyệt gửi đề xuất.")
    if conv["status"] == "CLOSED":
        raise HTTPException(409, "Cuộc hội thoại đã đóng.")
    if conv["ticket_version"] != ticket_version:
        raise HTTPException(409, "Yêu cầu đã thay đổi phiên bản. Vui lòng tải lại.")

    draft = c.execute(
        "SELECT * FROM recommendation_drafts WHERE id = %s FOR UPDATE",
        (draft_id,),
    ).fetchone()
    if not draft or draft["ticket_id"] != conv["ticket_id"]:
        raise HTTPException(404, "Không tìm thấy bản nháp đề xuất.")
    if draft["status"] != "EDITABLE":
        raise HTTPException(409, "Bản nháp đã được duyệt hoặc không còn hiệu lực.")
    if draft["version"] != version:
        raise HTTPException(409, "Phiên bản bản nháp đã thay đổi.")

    if not conv['requirement_version'] or draft['requirement_version'] != conv['requirement_version']:
        raise HTTPException(409, 'Bản nháp không thuộc nhu cầu đã xác nhận hiện tại.')
    req = c.execute('SELECT * FROM requirements WHERE session_id=%s AND version=%s',
                    (conv['session_id'], conv['requirement_version'])).fetchone()
    if not req or (not req['customer_confirmed'] and not req['confirmed_by']):
        raise HTTPException(409, 'Cần xác nhận nhu cầu trước khi phát hành.')
    profile = Profile.model_validate(req['profile'])
    selected_ids = [item['unit_id'] for item in draft['items']]
    c.execute('SELECT id FROM properties WHERE id=ANY(%s) FOR SHARE', (selected_ids,))
    allowed = {row['id']: row for row in available_recommendations(c)}
    if any(item['unit_id'] not in allowed or allowed[item['unit_id']]['version'] != item['unit_version'] for item in draft['items']):
        raise HTTPException(409, 'Căn được chọn đã thay đổi hoặc không còn khả dụng.')
    if not selected_ids and allowed:
        raise HTTPException(409, 'Có căn phù hợp; cần xem lại đánh giá không có kết quả.')

    # Verify unit availability
    items = enrich_items(c, draft["items"])
    for item in items:
        if req.get('search_criteria'):
            from src.models.search_contract import SearchCriteria
            from src.services.match_assessment import fit_reason, match_assessment
            assessment = match_assessment(allowed[item['unit_id']], SearchCriteria.model_validate(req['search_criteria']), conv['requirement_version'])
            assessment['relaxed'] = not assessment['mandatory_eligible']
            assessment['fit_reason'] = fit_reason(assessment)
            item['match_assessment'] = assessment
        else:
            item['match_assessment'] = recommendation_assessment(allowed[item['unit_id']], profile, conv['requirement_version'])
    unit_ids = [it["unit_id"] for it in items]
    if unit_ids:
        unavail = c.execute(
            "SELECT id FROM properties WHERE id = ANY(%s) AND availability != 'AVAILABLE'",
            (unit_ids,),
        ).fetchall()
        if unavail:
            raise HTTPException(409, f"Căn hộ {[u['id'] for u in unavail]} không còn khả dụng.")

    # Verify inventory has not changed since the draft was created
    current_inv = c.execute("SELECT version FROM inventory_state FOR SHARE").fetchone()["version"]
    # Selected versions and canonical eligibility were rechecked under the writer lock.
    # A global version increase alone does not invalidate unrelated selected facts.

    # 3. Mark draft as SENT
    c.execute("UPDATE recommendation_drafts SET status = 'SENT' WHERE id = %s", (draft_id,))

    # 4. Mark existing publications as SUPERSEDED
    c.execute(
        "UPDATE recommendation_publications SET status = 'SUPERSEDED' WHERE conversation_id = %s AND status = 'CURRENT'",
        (conversation_id,),
    )

    # 5. Insert new Publication
    pub_id = str(uuid.uuid4())
    snapshot = {
        "introduction": draft["introduction"],
        'conversation_id': conversation_id,
        "items": items,
        "requirement_version": draft["requirement_version"],
        "criteria": profile.model_dump(mode='json', exclude={'cash','annual_rate_pct','months'}),
        "reviewer_id": sale_id,
        "search_criteria": req.get("search_criteria"),
        'reviewer_name': c.execute('SELECT username FROM sales WHERE id=%s', (sale_id,)).fetchone()['username'],
        "reviewed_at": c.execute('SELECT now() AS reviewed_at').fetchone()['reviewed_at'].isoformat(),
        "confirmation_kind": req['confirmation_kind'],
    }
    from src.services.inventory_readiness import publication_deadline
    snapshot['source_fresh_until'] = publication_deadline(c, [allowed[identifier] for identifier in selected_ids])
    c.execute(
        """
        INSERT INTO recommendation_publications (
            id, conversation_id, draft_id, draft_version, approved_by_sale_id,
            requirement_version, inventory_version, snapshot, status
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, 'CURRENT'
        )
        """,
        (
            pub_id,
            conversation_id,
            draft_id,
            version,
            sale_id,
            draft["requirement_version"],
            current_inv,
            to_jsonb(snapshot),
        ),
    )

    # The private result capability reads the same approved snapshot as chat.
    # New approval revokes the old link; link issue and actual delivery are separate commands.
    c.execute("UPDATE tickets SET publication=%s,consultation_publication_id=%s,state='RELEASED',version=version+1,"
              "consultation_outdated_reason=NULL,consultation_delivered_at=NULL,consultation_delivery_channel=NULL,consultation_delivery_note=NULL,"
              "consultation_opened_at=NULL WHERE id=%s",
              (to_jsonb({**snapshot, 'publication_id': pub_id}), pub_id, conv['ticket_id']))
    c.execute('UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id=%s', (conv['session_id'],))

    # 6. Post public RECOMMENDATION message
    c.execute('INSERT INTO ai_release_lineage(publication_id,conversation_id,run_id,requirement_version,inventory_version,'
              'generated_items,approved_items) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
              (pub_id,conversation_id,draft.get('ai_trace_id') or draft['run_id'],draft['requirement_version'],current_inv,
               to_jsonb(draft.get('ai_original_items') or []),to_jsonb(runtime.bounded(items))))
    msg = send_message(
        c,
        conversation_id=conversation_id,
        sender_role="SALE",
        sender_sale_id=sale_id,
        text=draft["introduction"],
        client_message_id=str(uuid.uuid4()),
        kind="RECOMMENDATION",
        payload={
            **snapshot,
            "publication_id": pub_id,
            "draft_id": draft_id,
            "items": items,
            "status": "CURRENT",
        },
    )

    record_event(
        c,
        conversation_id=conversation_id,
        audience="PUBLIC",
        event_type="publication.updated",
        resource_id=pub_id,
        payload={"publication_id": pub_id, "status": "CURRENT", "message_id": msg["id"]},
    )

    result = {
        "publication_id": pub_id,
        "draft_id": draft_id,
        "message": msg,
        "status": "CURRENT",
    }

    c.execute(
        """
        INSERT INTO idempotency_receipts (actor_scope, operation, key, request_hash, response)
        VALUES (%s, 'APPROVE_SEND', %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (sale_id, idempotency_key, request_hash, to_jsonb(result)),
    )
    return result
