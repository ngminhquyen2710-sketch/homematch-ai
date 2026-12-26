"""Sale-assisted workflow over the existing session/ticket/conversation identifiers."""

from uuid import uuid4

from fastapi import HTTPException

from src.core.config import settings
from src.core.database import audit
from src.core.tenant_context import current_tenant
from src.services.command_replay import replay
from src.services.consultation_contract import material_change, patch_profile, project_status
from src.services.conversation_service import get_conversation, propose_criteria, send_message, to_jsonb
from src.services.staff_access import active_sale, sale_conversation


def duplicates(c, sale_id, reference):
    active_sale(c, sale_id)
    return c.execute(
        "SELECT cv.id,cv.status,t.assigned_sale FROM customer_sessions s "
        "JOIN tickets t ON t.session_id=s.id JOIN conversations cv ON cv.ticket_id=t.id "
        "WHERE s.enquiry_reference=%s AND (t.assigned_sale=%s OR t.assigned_sale IS NULL)",
        (reference, sale_id),
    ).fetchall()


def intake(c, sale_id, body):
    active_sale(c, sale_id)
    request_hash, recovered = replay(
        c, sale_id, "SALE_INTAKE", body.idempotency_key, body.model_dump(exclude={"idempotency_key"})
    )
    if recovered is not None:
        return recovered
    if body.enquiry_reference:
        tenant = current_tenant()
        scope = str(tenant.tenant_id) if tenant else 'legacy'
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                  (f'consultation-enquiry:{scope}:{body.enquiry_reference}',))
    matches = duplicates(c, sale_id, body.enquiry_reference) if body.enquiry_reference else []
    if matches and not body.create_separate:
        raise HTTPException(409, "Đã có tư vấn cùng mã yêu cầu. Mở tư vấn hiện có hoặc chọn tạo riêng.")
    sid, tid, cid = (str(uuid4()) for _ in range(3))
    c.execute(
        "INSERT INTO customer_sessions(id,origin,intake,enquiry_reference) VALUES(%s,'SALE',%s,%s)",
        (sid, body.text, body.enquiry_reference),
    )
    c.execute("INSERT INTO tickets(id,session_id,assigned_sale) VALUES(%s,%s,%s)", (tid, sid, sale_id))
    c.execute("INSERT INTO conversations(id,session_id,ticket_id,consultation_workflow) VALUES(%s,%s,%s,true)", (cid, sid, tid))
    # The summary is explicitly Sale interpretation until buyer agreement is recorded.
    audit(
        c,
        tid,
        sale_id,
        "SALE_INTAKE",
        {"enquiry_reference": body.enquiry_reference, "create_separate": body.create_separate},
    )
    result = get_conversation(c, cid)
    c.execute(
        "INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'SALE_INTAKE',%s,%s,%s)",
        (sale_id, body.idempotency_key, request_hash, to_jsonb(result)),
    )
    return result


def propose_patch(c, cid, sale_id, body):
    conv = sale_conversation(c, cid, sale_id, write=True)
    c.execute('SELECT id FROM conversations WHERE id=%s FOR UPDATE', (cid,))
    ticket = c.execute("SELECT * FROM tickets WHERE id=%s FOR UPDATE", (conv["ticket_id"],)).fetchone()
    current = c.execute(
        "SELECT profile FROM requirements WHERE session_id=%s AND version=%s",
        (conv["session_id"], ticket["requirement_version"]),
    ).fetchone()
    # Bind replay to the patch and its base before resolving that mutable base.
    request_hash, recovered = replay(
        c,
        sale_id,
        "REQUIREMENT_PATCH",
        body.idempotency_key,
        {"conversation_id": cid, **body.model_dump(exclude={"idempotency_key", *({'proposal_id', 'proposal_version'} - body.model_fields_set)})},
    )
    if recovered is not None:
        return recovered
    if ticket["version"] != body.ticket_version or ticket["requirement_version"] != body.requirement_version:
        raise HTTPException(409, "Nhu cầu đã thay đổi. Tải lại trước khi sửa.")
    pending = c.execute("SELECT id,version,profile FROM criteria_proposals WHERE conversation_id=%s AND status='PENDING' ORDER BY version DESC LIMIT 1", (cid,)).fetchone()
    if {'proposal_id', 'proposal_version'} & body.model_fields_set:
        if (pending['id'] if pending else None, pending['version'] if pending else None) != (body.proposal_id, body.proposal_version):
            raise HTTPException(409, 'Bản nhu cầu đang chờ đã thay đổi. Kiểm tra bản mới trước khi sửa.')
    baseline = pending or current
    profile = patch_profile(baseline["profile"] if baseline else {'budget_basis': 'UNKNOWN', 'budget_limit': 'UNKNOWN'}, body.patch)
    result = propose_criteria(c, cid, sale_id, body.ticket_version, profile, body.source_message_seq, str(uuid4()))
    c.execute(
        "INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'REQUIREMENT_PATCH',%s,%s,%s)",
        (sale_id, body.idempotency_key, request_hash, to_jsonb(result)),
    )
    return result


def external_confirmation(c, cid, sale_id, body):
    conv = sale_conversation(c, cid, sale_id, write=True)
    request_hash, recovered = replay(
        c,
        sale_id,
        "EXTERNAL_CONFIRM",
        body.idempotency_key,
        {"conversation_id": cid, **body.model_dump(mode="json", exclude={"idempotency_key"})},
    )
    if recovered is not None:
        return recovered
    c.execute("SELECT id FROM conversations WHERE id=%s FOR UPDATE", (cid,))
    ticket = c.execute("SELECT * FROM tickets WHERE id=%s FOR UPDATE", (conv["ticket_id"],)).fetchone()
    prop = c.execute(
        "SELECT * FROM criteria_proposals WHERE id=%s AND conversation_id=%s FOR UPDATE", (body.proposal_id, cid)
    ).fetchone()
    if (
        ticket["version"] != body.ticket_version
        or not prop
        or prop["version"] != body.proposal_version
        or prop["status"] != "PENDING"
    ):
        raise HTTPException(409, "Phiếu nhu cầu đã thay đổi. Tải lại trước khi xác nhận.")
    current = c.execute(
        "SELECT * FROM requirements WHERE session_id=%s AND version=%s",
        (conv["session_id"], ticket["requirement_version"]),
    ).fetchone()
    revision = ticket["requirement_version"]
    if material_change(current["profile"] if current else None, prop["profile"]):
        revision = c.execute(
            "SELECT coalesce(max(version),0)+1 AS n FROM requirements WHERE session_id=%s", (conv["session_id"],)
        ).fetchone()["n"]
        c.execute(
            "INSERT INTO requirements(session_id,version,profile,confirmed_by,confirmation_note,confirmation_kind,confirmation_source,agreement_at) "
            "VALUES(%s,%s,%s,%s,%s,'SALE_EXTERNAL',%s,%s)",
            (
                conv["session_id"],
                revision,
                to_jsonb(prop["profile"]),
                sale_id,
                body.note,
                body.source,
                body.agreement_at,
            ),
        )
        c.execute(
            "UPDATE tickets SET requirement_version=%s,version=version+1,state='DRAFT',inventory_version=NULL WHERE id=%s",
            (revision, conv["ticket_id"]),
        )
        c.execute(
            "UPDATE customer_sessions SET revision=%s,pending=%s WHERE id=%s",
            (revision, to_jsonb(prop["profile"]), conv["session_id"]),
        )
        c.execute(
            "UPDATE recommendation_drafts SET status='STALE' WHERE ticket_id=%s AND status='EDITABLE'",
            (conv["ticket_id"],),
        )
        c.execute(
            "UPDATE recommendation_publications SET status='SUPERSEDED' WHERE conversation_id=%s AND status='CURRENT'",
            (cid,),
        )
    c.execute("UPDATE criteria_proposals SET status='CONFIRMED' WHERE id=%s", (body.proposal_id,))
    audit(
        c,
        conv["ticket_id"],
        sale_id,
        "EXTERNAL_AGREEMENT",
        {
            "source": body.source,
            "agreement_at": body.agreement_at.isoformat(),
            "note": body.note,
            "requirement_version": revision,
        },
    )
    send_message(
        c,
        cid,
        "SALE",
        sale_id,
        "Đã ghi nhận khách đồng ý nhu cầu qua kênh bên ngoài.",
        str(uuid4()),
        "CRITERIA_CONFIRMED",
        {
            "proposal_id": body.proposal_id,
            "requirement_version": revision,
            "profile": prop["profile"],
            "confirmation_kind": "SALE_EXTERNAL",
        },
    )
    result = {"status": "CONFIRMED", "requirement_version": revision}
    c.execute(
        "INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'EXTERNAL_CONFIRM',%s,%s,%s)",
        (sale_id, body.idempotency_key, request_hash, to_jsonb(result)),
    )
    return result


def workflow(c, cid, sale_id):
    conv = sale_conversation(c, cid, sale_id)
    ticket = c.execute("SELECT * FROM tickets WHERE id=%s", (conv["ticket_id"],)).fetchone()
    req = c.execute(
        "SELECT * FROM requirements WHERE session_id=%s AND version=%s",
        (conv["session_id"], ticket["requirement_version"]),
    ).fetchone()
    proposal = c.execute(
        "SELECT * FROM criteria_proposals WHERE conversation_id=%s AND status='PENDING' ORDER BY version DESC LIMIT 1",
        (cid,),
    ).fetchone()
    # UUID order is not chronology: use the newest run's completion time.
    draft = c.execute(
        "SELECT d.* FROM recommendation_drafts d JOIN assistant_runs r ON r.id=d.run_id "
        "WHERE d.ticket_id=%s ORDER BY r.started_at DESC,d.id DESC LIMIT 1",
        (conv["ticket_id"],),
    ).fetchone()
    pub = c.execute(
        "SELECT * FROM recommendation_publications WHERE conversation_id=%s AND id=%s AND status IN ('CURRENT','WITHDRAWN')",
        (cid,ticket['consultation_publication_id']),
    ).fetchone()
    follows = c.execute(
        "SELECT id,kind,unit_id,publication_id,message,phone,consent_at,consent_purpose,next_action,created_at FROM feedback "
        "WHERE conversation_id=%s AND completed_at IS NULL ORDER BY created_at",
        (cid,),
    ).fetchall()
    intake_row = c.execute(
        "SELECT intake,enquiry_reference,public_expires FROM customer_sessions WHERE id=%s", (conv["session_id"],)
    ).fetchone()
    from src.services.inventory_readiness import effective_publication_status
    if pub:
        pub = {**pub, 'status': effective_publication_status(pub)}
    if pub and pub['status'] == 'EXPIRED':
        ticket['consultation_outdated_reason'] = ticket['consultation_outdated_reason'] or 'Dữ kiện nguồn đã hết thời hạn kiểm tra; cần kiểm tra và duyệt lại.'
    return {
        "conversation": get_conversation(c, cid),
        "intake": intake_row,
        "requirement": req,
        "proposal": proposal,
        "draft": draft,
        "publication": pub,
        "follow_ups": follows,
        'outcome': {'state': conv['consultation_outcome_state'], 'reason': conv['consultation_outcome_reason'],
                    'note': conv['consultation_outcome_note'], 'at': conv['consultation_outcome_at']},
        'outdated_reason': ticket['consultation_outdated_reason'],
        'sharing': {'link_max_days': settings.consultation_link_max_days, 'expires_at': intake_row['public_expires'],
                    'delivered_at': ticket['consultation_delivered_at'], 'channel': ticket['consultation_delivery_channel'],
                    'opened_at': ticket['consultation_opened_at']},
        "business_status": project_status(
            closed=conv["status"] == "CLOSED",
            paused=conv['consultation_outcome_state'] == 'PAUSED',
            confirmed=req["profile"] if req else None,
            pending=proposal is not None,
            outdated=bool(req and (ticket['consultation_outdated_reason'] or (draft and (draft["status"] == "STALE" or draft['requirement_version'] != ticket['requirement_version'])))),
            draft=bool(draft and draft["status"] == "EDITABLE"),
            approved=bool(pub and pub['status']=='CURRENT'),
            delivered=ticket['consultation_delivered_at'] is not None,
            follow_up=bool(follows),
            owner=ticket["assigned_sale"],
            requirement_version=ticket["requirement_version"],
        ),
    }
