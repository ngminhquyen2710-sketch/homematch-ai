from uuid import uuid4

from fastapi import HTTPException

from src.core.database import audit
from src.core.security import hasher
from src.core.tenant_context import current_tenant
from src.services.conversation_service import get_conversation, send_message
from src.services.event_service import record_event
from src.services.staff_access import active_sale


def list_accounts(c, limit, offset):
    if current_tenant() is not None:
        rows = c.execute(
            "SELECT s.id,s.username,CASE WHEN m.role='OWNER' THEN 'ADMIN' ELSE m.role END AS role,"
            "m.state='ACTIVE' AND u.state='ACTIVE' AND s.active AS active,m.version "
            "FROM memberships m JOIN sales s ON s.id=m.legacy_sale_id JOIN users u ON u.id=m.user_id "
            "ORDER BY s.username LIMIT %s OFFSET %s", (limit, offset),
        ).fetchall()
        total = c.execute("SELECT count(*) AS n FROM memberships WHERE legacy_sale_id IS NOT NULL").fetchone()['n']
    else:
        rows = c.execute("SELECT id,username,role,active,version FROM sales WHERE role<>'DEV' ORDER BY username LIMIT %s OFFSET %s", (limit, offset)).fetchall()
        total = c.execute("SELECT count(*) AS n FROM sales WHERE role<>'DEV'").fetchone()['n']
    return {'items': rows, 'total': total, 'next_offset': offset + limit if offset + limit < total else None}


def safe_staff(row):
    return {k: row[k] for k in ("id", "username", "role", "active", "version")}


def create_staff(c, body, actor):
    if current_tenant() is not None and c.execute("SELECT to_regclass('identity_tokens') AS name").fetchone()['name']:
        raise HTTPException(409, 'Use a verified email invitation to add workspace members')
    if body.role not in ('ADMIN', 'SALE'):
        raise HTTPException(403, 'Developer accounts are managed only by operator commands.')
    if c.execute("SELECT id FROM sales WHERE username=%s", (body.username,)).fetchone():
        raise HTTPException(409, "Tên đăng nhập đã tồn tại.")
    row = c.execute(
        "INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,%s) RETURNING *",
        (str(uuid4()), body.username, hasher.hash(body.password), body.role),
    ).fetchone()
    context = current_tenant()
    if context is not None:
        user_id = uuid4()
        c.execute("INSERT INTO users(id,legacy_sale_id,password_hash,state) VALUES (%s,%s,%s,'ACTIVE')",
                  (user_id, row['id'], row['password_hash']))
        c.execute("INSERT INTO memberships(id,user_id,legacy_sale_id,role,state,sales_capability) "
                  "VALUES (%s,%s,%s,%s,'ACTIVE',%s)", (uuid4(), user_id, row['id'], body.role, body.role == 'SALE'))
    audit(c, None, actor, "STAFF_CREATED", {"id": row["id"], "role": row["role"]})
    return safe_staff(row)


def edit_staff(c, staff_id, body, actor, password=False):
    if current_tenant() is not None:
        return edit_membership(c, staff_id, body, actor, password)
    row = c.execute("SELECT * FROM sales WHERE id=%s FOR UPDATE", (staff_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy nhân viên.")
    if row['role'] == 'DEV':
        raise HTTPException(403, 'Developer accounts are managed only by operator commands.')
    if row["version"] != body.version:
        raise HTTPException(409, "Tài khoản đã thay đổi. Tải lại danh sách.")
    if password:
        c.execute(
            "UPDATE sales SET password_hash=%s,version=version+1 WHERE id=%s", (hasher.hash(body.password), staff_id)
        )
        action = "STAFF_PASSWORD_RESET"
    else:
        if row["role"] == "ADMIN" and row["active"] and (body.role != "ADMIN" or not body.active):
            count = c.execute("SELECT count(*) AS n FROM sales WHERE role='ADMIN' AND active=true").fetchone()["n"]
            if count <= 1:
                raise HTTPException(409, "Phải giữ ít nhất một Admin đang hoạt động.")
        if not body.active or body.role != "SALE":
            assigned = c.execute(
                "SELECT id FROM tickets WHERE assigned_sale=%s AND state<>'CLOSED' LIMIT 1", (staff_id,)
            ).fetchone()
            if assigned:
                raise HTTPException(409, "Hãy phân công lại hoặc đóng các tư vấn đang mở trước.")
        c.execute(
            "UPDATE sales SET role=%s,active=%s,version=version+1 WHERE id=%s", (body.role, body.active, staff_id)
        )
        action = "STAFF_UPDATED"
    c.execute("DELETE FROM auth_sessions WHERE sale_id=%s", (staff_id,))
    audit(c, None, actor, action, {"id": staff_id})
    return safe_staff(c.execute("SELECT * FROM sales WHERE id=%s", (staff_id,)).fetchone())


def edit_membership(c, staff_id, body, actor, password):
    row = c.execute("SELECT m.*,s.username,s.active AS identity_active FROM memberships m "
                    "JOIN sales s ON s.id=m.legacy_sale_id WHERE m.legacy_sale_id=%s FOR UPDATE OF m",
                    (staff_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Staff member is unavailable')
    if row['version'] != body.version:
        raise HTTPException(409, 'Membership changed; reload')
    if password:
        raise HTTPException(409, 'Use verified identity recovery for a global password')
    actor_membership = c.execute("SELECT * FROM memberships WHERE id=%s", (current_tenant().membership_id,)).fetchone()
    from src.services.membership_policy import authorize_change
    authorize_change(c, actor_membership, row, sales_capability=body.role == 'SALE',
                     state='ACTIVE' if body.active else 'REVOKED')
    role = 'OWNER' if row['role'] == 'OWNER' and body.role == 'ADMIN' else body.role
    try:
        with c.transaction():
            changed = c.execute("UPDATE memberships SET role=%s,state=%s,sales_capability=%s WHERE id=%s RETURNING version",
                                (role, 'ACTIVE' if body.active else 'REVOKED', role == 'SALE', row['id'])).fetchone()
    except Exception as exc:
        from psycopg.errors import CheckViolation
        if isinstance(exc, CheckViolation):
            raise HTTPException(409, 'Keep an active owner in this workspace') from None
        raise
    audit(c, None, actor, 'MEMBERSHIP_UPDATED', {'id': str(row['id'])})
    return {'id': staff_id, 'username': row['username'], 'role': body.role,
            'active': body.active and row['identity_active'], 'version': changed['version']}


def update_conversation(c, conversation_id, body, actor, close=False):
    conv = get_conversation(c, conversation_id)
    if close and conv.get('consultation_workflow'):
        raise HTTPException(409, 'Chuyên viên phụ trách cần đóng tư vấn với lý do và ghi chú trong hồ sơ tư vấn.')
    if conv["version"] != body.version or conv["status"] != "OPEN":
        raise HTTPException(409, "Hội thoại đã thay đổi hoặc đã đóng. Tải lại.")
    if not close and body.sale_id is not None:
        if current_tenant() is not None:
            active_sale(c, body.sale_id)
        elif not c.execute(
            "SELECT id FROM sales WHERE id=%s AND active=true AND role='SALE'", (body.sale_id,)
        ).fetchone():
            raise HTTPException(422, "Người phụ trách phải là Sale đang hoạt động.")
    if not close:
        c.execute(
            "UPDATE tickets SET assigned_sale=%s,version=version+1 WHERE id=%s", (body.sale_id, conv["ticket_id"])
        )
        c.execute('UPDATE feedback SET assigned_sale=%s WHERE conversation_id=%s AND completed_at IS NULL',
                  (body.sale_id, conversation_id))
    send_message(
        c,
        conversation_id,
        "SYSTEM",
        None,
        "Phiên tư vấn đã được đóng." if close else "Người phụ trách phiên tư vấn đã thay đổi.",
        str(uuid4()),
        kind="SYSTEM",
    )
    if close:
        c.execute("UPDATE conversations SET status='CLOSED',version=version+1 WHERE id=%s", (conversation_id,))
        c.execute("UPDATE tickets SET state='CLOSED',version=version+1 WHERE id=%s", (conv["ticket_id"],))
    consultation = c.execute('SELECT consultation_publication_id FROM tickets WHERE id=%s', (conv['ticket_id'],)).fetchone()
    if not close and consultation['consultation_publication_id']:
        result = get_conversation(c, conversation_id)
        record_event(c, conversation_id, 'PUBLIC', 'conversation.updated', conversation_id, dict(result))
        audit(c, conv['ticket_id'], actor, 'CONVERSATION_ASSIGNED',
              {'conversation_id': conversation_id, 'from': conv['assigned_sale'], 'to': body.sale_id})
        return result
    c.execute(
        "UPDATE recommendation_drafts SET status='STALE' WHERE ticket_id=%s AND status='EDITABLE'", (conv["ticket_id"],)
    )
    c.execute(
        "UPDATE criteria_proposals SET status='SUPERSEDED' WHERE conversation_id=%s AND status='PENDING'",
        (conversation_id,),
    )
    pubs = c.execute(
        "UPDATE recommendation_publications SET status='WITHDRAWN' WHERE conversation_id=%s AND status='CURRENT' RETURNING id",
        (conversation_id,),
    ).fetchall()
    for pub in pubs:
        record_event(
            c,
            conversation_id,
            "PUBLIC",
            "publication.updated",
            pub["id"],
            {"publication_id": pub["id"], "status": "WITHDRAWN"},
        )
    c.execute("UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id=%s", (conv["session_id"],))
    c.execute("UPDATE tickets SET publication=NULL,inventory_version=NULL WHERE id=%s", (conv["ticket_id"],))
    result = get_conversation(c, conversation_id)
    record_event(c, conversation_id, "PUBLIC", "conversation.updated", conversation_id, dict(result))
    audit(
        c,
        conv["ticket_id"],
        actor,
        "CONVERSATION_CLOSED" if close else "CONVERSATION_ASSIGNED",
        {"conversation_id": conversation_id, "from": conv["assigned_sale"], "to": None if close else body.sale_id},
    )
    return result
