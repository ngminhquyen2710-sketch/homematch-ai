from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.agent.graph import extractor
from src.agent.tools import (
    available_recommendations,
    blockers,
    evidence,
    finance,
    ranked,
    recommendation_assessment,
    recommendation_candidates,
    semantic_scores,
)
from src.core.database import audit, db
from src.core.security import digest, new_token
from src.models.schemas import Profile
from src.services.media_service import enrich_items


def fail(code: int, message: str):
    raise HTTPException(code, message)


def owned(c, ticket_id: str, actor: str, version: int | None = None):
    ticket = c.execute("SELECT * FROM tickets WHERE id=%s", (ticket_id,)).fetchone()
    if not ticket or ticket["assigned_sale"] != actor:
        fail(404, "Không tìm thấy yêu cầu.")
    if version is not None and ticket["version"] != version:
        fail(409, "Dữ liệu đã thay đổi. Tải lại yêu cầu.")
    return ticket


def session(c, ticket):
    return c.execute("SELECT * FROM customer_sessions WHERE id=%s", (ticket["session_id"],)).fetchone()


def profile(c, ticket):
    if ticket["requirement_version"] is None:
        fail(409, "Cần xác nhận nhu cầu trước.")
    row = c.execute(
        "SELECT profile FROM requirements WHERE session_id=%s AND version=%s",
        (ticket["session_id"], ticket["requirement_version"]),
    ).fetchone()
    return Profile.model_validate(row["profile"])


def invalidate(c, ticket, state="DRAFT", clear_profile=False):
    c.execute("DELETE FROM recommendation_items WHERE ticket_id=%s", (ticket["id"],))
    c.execute("UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id=%s", (ticket["session_id"],))
    c.execute(
        "UPDATE tickets SET state=%s,version=version+1,publication=NULL,inventory_version=NULL,"
        "requirement_version=CASE WHEN %s THEN NULL ELSE requirement_version END WHERE id=%s",
        (state, clear_profile, ticket["id"]),
    )


def detail(c, ticket):
    s = session(c, ticket)
    items = c.execute(
        "SELECT r.*,f.result AS finance FROM recommendation_items r LEFT JOIN financial_scenarios f "
        "ON f.ticket_id=r.ticket_id AND f.unit_id=r.unit_id WHERE r.ticket_id=%s ORDER BY sale_rank",
        (ticket["id"],),
    ).fetchall()
    feedback = c.execute("SELECT * FROM feedback WHERE ticket_id=%s ORDER BY created_at", (ticket["id"],)).fetchall()
    events = c.execute(
        "SELECT actor,action,detail,created_at FROM audit_events WHERE ticket_id=%s ORDER BY id", (ticket["id"],)
    ).fetchall()
    return {
        "ticket": ticket,
        "intake": s["intake"],
        "pending": s["pending"],
        "revision": s["revision"],
        "items": enrich_items(c, items),
        "feedback": feedback,
        "audit": events,
    }


def create(actor: str, text: str):
    sid, tid = str(uuid4()), str(uuid4())
    with db(write=True) as c:
        c.execute("INSERT INTO customer_sessions(id,intake) VALUES (%s,%s)", (sid, text))
        c.execute("INSERT INTO tickets(id,session_id) VALUES (%s,%s)", (tid, sid))
        audit(c, tid, actor, "CREATED")
    return {"id": tid, "version": 1}


def claim(actor: str, tid: str, version: int):
    with db(write=True) as c:
        t = c.execute("SELECT * FROM tickets WHERE id=%s", (tid,)).fetchone()
        if not t:
            fail(404, "Không tìm thấy yêu cầu.")
        if t["assigned_sale"] is not None or t["version"] != version:
            fail(409, "Yêu cầu đã được nhận hoặc thay đổi.")
        c.execute("UPDATE tickets SET assigned_sale=%s,version=version+1 WHERE id=%s", (actor, tid))
        audit(c, tid, actor, "CLAIMED")
        return detail(c, owned(c, tid, actor))


def extract(actor: str, tid: str, body):
    from src.core.tenant_context import current_tenant
    if current_tenant() is not None:
        fail(409, 'Use conversation AI assistance; legacy extraction has no credit reservation.')
    with db(write=True) as c:
        t = owned(c, tid, actor, body.version)
        s = session(c, t)
        if t["state"] == "CLOSED":
            fail(409, "Yêu cầu đã đóng.")
        if s["extraction_rounds"] >= 3:
            fail(429, "Đã dùng ba lượt trích xuất. Hãy nhập nhu cầu thủ công.")
        c.execute(
            "UPDATE customer_sessions SET intake=%s,extraction_rounds=extraction_rounds+1 WHERE id=%s",
            (body.text, s["id"]),
        )
        invalidate(c, t, clear_profile=True)
        expected = t["version"] + 1
        previous = s["pending"]
    result = extractor.invoke({"text": body.text, "previous": previous})
    with db(write=True) as c:
        t = owned(c, tid, actor, expected)
        if result.get("profile") is not None:
            c.execute(
                "UPDATE customer_sessions SET pending=%s WHERE id=%s", (Jsonb(result["profile"]), t["session_id"])
            )
        c.execute("UPDATE tickets SET version=version+1 WHERE id=%s", (tid,))
        audit(c, tid, actor, "EXTRACTED", {"mode": result["mode"]})
        return {**detail(c, owned(c, tid, actor)), "mode": result["mode"]}


def confirm(actor: str, tid: str, body):
    p = body.profile
    with db(write=True) as c:
        t = owned(c, tid, actor, body.version)
        if t["state"] == "CLOSED":
            fail(409, "Yêu cầu đã đóng.")
        s = session(c, t)
        if s["pending"].get("loan_requested") != p.loan_requested and p.loan_requested and len(body.note) < 10:
            fail(422, "Ghi lại việc khách đồng ý xem minh họa vay.")
        if body.text is not None:
            c.execute("UPDATE customer_sessions SET intake=%s WHERE id=%s", (body.text, s["id"]))
        next_version = s["revision"] + 1
        c.execute(
            "INSERT INTO requirements(session_id,version,profile,confirmed_by,confirmation_note) VALUES (%s,%s,%s,%s,%s)",
            (s["id"], next_version, Jsonb(p.model_dump()), actor, body.note),
        )
        invalidate(c, t)
        c.execute(
            "UPDATE customer_sessions SET revision=%s,pending=%s WHERE id=%s",
            (next_version, Jsonb(p.model_dump()), s["id"]),
        )
        c.execute("UPDATE tickets SET requirement_version=%s,question=NULL WHERE id=%s", (next_version, tid))
        audit(c, tid, actor, "CONFIRMED", {"requirement_version": next_version, "note": body.note})
        return detail(c, owned(c, tid, actor))


def write_items(c, t, p, properties, originals):
    c.execute("DELETE FROM recommendation_items WHERE ticket_id=%s", (t["id"],))
    for rank, u in enumerate(properties, 1):
        ev = evidence(u, p)
        ev['match_assessment'] = recommendation_assessment(u, p, t['requirement_version'])
        ev["unit"] = {k: (float(v) if k == "area" else v) for k, v in u.items()}
        c.execute(
            "INSERT INTO recommendation_items(ticket_id,unit_id,unit_version,original_rank,sale_rank,evidence) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (t["id"], u["id"], u["version"], originals.get(u["id"]), rank, Jsonb(ev)),
        )
        calculated = finance(u["price"], p)
        if calculated:
            c.execute("INSERT INTO financial_scenarios VALUES (%s,%s,%s)", (t["id"], u["id"], Jsonb(calculated)))


def match(actor: str, tid: str, version: int):
    with db(write=True) as c:
        t = owned(c, tid, actor, version)
        if t["state"] not in ("DRAFT", "AWAITING_REVIEW"):
            fail(409, "Xác nhận lại nhu cầu trước khi tìm căn.")
        p = profile(c, t)
        properties = recommendation_candidates(c, p)
        inventory = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
    semantic, mode = semantic_scores(properties, p.preferences)
    chosen = ranked(properties, p, semantic)[:3]
    with db(write=True) as c:
        t = owned(c, tid, actor, version)
        current_inventory = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
        if current_inventory != inventory:
            fail(409, "Kho căn đã thay đổi. Tìm lại.")
        invalidate(c, t, "AWAITING_REVIEW")
        write_items(c, t, p, chosen, {u["id"]: i for i, u in enumerate(chosen, 1)})
        c.execute("UPDATE tickets SET inventory_version=%s WHERE id=%s", (inventory, tid))
        audit(c, tid, actor, "MATCHED", {"mode": mode, "eligible": len(properties)})
        result = detail(c, owned(c, tid, actor))
        result["blockers"] = blockers(c, p) if not properties else []
        return result


def candidates(actor: str, tid: str):
    with db() as c:
        t = owned(c, tid, actor)
        p = profile(c, t)
        return {"properties": ranked(recommendation_candidates(c, p), p)}


def select(actor: str, tid: str, body):
    with db(write=True) as c:
        t = owned(c, tid, actor, body.version)
        if t["state"] != "AWAITING_REVIEW":
            fail(409, "Cần tìm căn trước khi chỉnh danh sách.")
        p = profile(c, t)
        allowed = {u["id"]: u for u in available_recommendations(c)}
        if len(body.unit_ids) != len(set(body.unit_ids)) or any(i not in allowed for i in body.unit_ids):
            fail(422, "Căn được chọn bị trùng hoặc không còn khả dụng trong kho của đơn vị.")
        if not body.unit_ids and allowed:
            fail(422, "Có căn hợp lệ; hãy chọn ít nhất một căn hoặc yêu cầu làm rõ.")
        original = {
            r["unit_id"]: r["original_rank"]
            for r in c.execute(
                "SELECT unit_id,original_rank FROM recommendation_items WHERE ticket_id=%s", (tid,)
            ).fetchall()
        }
        write_items(c, t, p, [allowed[i] for i in body.unit_ids], original)
        inventory = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
        c.execute("UPDATE tickets SET version=version+1,inventory_version=%s WHERE id=%s", (inventory, tid))
        audit(c, tid, actor, "SELECTION_CHANGED", {"reason": body.reason, "unit_ids": body.unit_ids})
        return detail(c, owned(c, tid, actor))


def clarify(actor: str, tid: str, body):
    with db(write=True) as c:
        t = owned(c, tid, actor, body.version)
        if t["state"] == "CLOSED":
            fail(409, "Yêu cầu đã đóng.")
        invalidate(c, t, "NEEDS_CLARIFICATION", clear_profile=True)
        c.execute("UPDATE tickets SET question=%s WHERE id=%s", (body.question, tid))
        audit(c, tid, actor, "CLARIFICATION_REQUESTED", {"question": body.question})
        return detail(c, owned(c, tid, actor))


def release(actor: str, tid: str, version: int):
    token = new_token()
    with db(write=True) as c:
        t = owned(c, tid, actor, version)
        if t["state"] != "AWAITING_REVIEW":
            fail(409, "Chỉ phát hành danh sách đang chờ duyệt.")
        inventory = c.execute("SELECT version FROM inventory_state").fetchone()["version"]
        if t["inventory_version"] != inventory:
            fail(409, "Kho căn đã thay đổi. Tìm lại và kiểm tra danh sách.")
        p = profile(c, t)
        allowed = {u["id"]: u for u in available_recommendations(c)}
        items = c.execute(
            "SELECT r.*,f.result AS finance FROM recommendation_items r LEFT JOIN financial_scenarios f "
            "ON f.ticket_id=r.ticket_id AND f.unit_id=r.unit_id WHERE r.ticket_id=%s ORDER BY sale_rank",
            (tid,),
        ).fetchall()
        if any(i["unit_id"] not in allowed or allowed[i["unit_id"]]["version"] != i["unit_version"] for i in items):
            fail(409, "Căn hộ đã thay đổi. Tìm lại.")
        if not items and allowed:
            fail(409, "Có căn hợp lệ; không thể phát hành kết quả không có căn.")
        public = {
            "ticket_id": tid,
            "requirement_version": t["requirement_version"],
            "status": "MATCH" if items else "NO_MATCH",
            "message": "Danh sách đã được chuyên viên kiểm tra."
            if items
            else "Hiện tại kho của đơn vị chưa có căn đang mở bán để đề xuất.",
            "criteria": p.model_dump(exclude={"cash", "annual_rate_pct", "months"}),
            "items": [{"unit_id": i["unit_id"], "evidence": i["evidence"], "finance": i["finance"],
                       "match_assessment": recommendation_assessment(allowed[i['unit_id']], p, t['requirement_version'])} for i in items],
            "blockers": blockers(c, p) if not items else [],
        }
        public["items"] = enrich_items(c, public["items"])
        c.execute(
            "UPDATE tickets SET publication=%s,state='RELEASED',version=version+1 WHERE id=%s", (Jsonb(public), tid)
        )
        c.execute(
            "UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '7 days' WHERE id=%s",
            (digest(token), t["session_id"]),
        )
        audit(c, tid, actor, "RELEASED", {"snapshot": public})
        return {"version": version + 1, "token": token, "publication": public}


def public_ticket(c, token_hash: str):
    row = c.execute(
        "SELECT t.* FROM tickets t JOIN customer_sessions s ON s.id=t.session_id "
        "WHERE s.public_hash=%s AND s.public_expires>now() "
        "AND t.state IN ('RELEASED','FOLLOW_UP_REQUESTED') AND t.publication IS NOT NULL",
        (token_hash,),
    ).fetchone()
    if not row:
        fail(404, "Kết quả không khả dụng hoặc cần được kiểm tra lại.")
    row["publication"] = {**row["publication"], "items": enrich_items(c, row["publication"]["items"])}
    if row['consultation_publication_id']:
        from src.services.inventory_readiness import snapshot_expired
        if snapshot_expired(row['publication']):
            row['consultation_outdated_reason'] = row['consultation_outdated_reason'] or 'Dữ kiện nguồn đã hết thời hạn kiểm tra; chuyên viên cần kiểm tra và duyệt lại.'
        row['publication'] = {**row['publication'], 'outdated_reason': row['consultation_outdated_reason']}
    return row


def feedback(token_hash: str, body):
    with db(write=True) as c:
        t = public_ticket(c, token_hash)
        ids = {i["unit_id"] for i in t["publication"]["items"]}
        if body.unit_id and body.unit_id not in ids:
            fail(422, "Căn hộ không thuộc kết quả được duyệt.")
        if t['consultation_publication_id']:
            from src.services.consultation_feedback import record_result
            return record_result(c, t, body)
        fid = str(uuid4())
        c.execute(
            "INSERT INTO feedback(id,ticket_id,unit_id,kind,message,phone) VALUES (%s,%s,%s,%s,%s,%s)",
            (fid, t["id"], body.unit_id, body.kind, body.message, body.phone),
        )
        c.execute("UPDATE tickets SET state='FOLLOW_UP_REQUESTED',version=version+1 WHERE id=%s", (t["id"],))
        audit(c, t["id"], "customer", "FEEDBACK_RECEIVED", {"kind": body.kind})
        return {"id": fid}


def close(actor: str, tid: str, version: int):
    with db(write=True) as c:
        t = owned(c, tid, actor, version)
        invalidate(c, t, "CLOSED")
        audit(c, tid, actor, "CLOSED")
        return {"version": version + 1}
