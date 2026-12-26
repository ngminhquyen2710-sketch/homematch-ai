from fastapi import HTTPException

from src.core.security import digest
from src.core.tenant_context import current_tenant


def session_actor(c, request):
    row = c.execute(
        "SELECT s.id,s.username,s.role,s.active,s.version,a.show_first_login_guide FROM sales s "
        "JOIN auth_sessions a ON a.sale_id=s.id "
        "WHERE a.token_hash=%s AND a.expires_at>now() AND s.active=true",
        (digest(request.cookies.get("hm_sale", "")),),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Vui lòng đăng nhập.")
    context = current_tenant()
    if context is not None and context.kind == 'MEMBER':
        membership = c.execute(
            "SELECT m.role,m.state,m.version,m.sales_capability,u.state AS user_state,u.id AS user_id,u.session_version "
            "FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.id=%s AND m.legacy_sale_id=%s",
            (context.membership_id, row['id']),
        ).fetchone()
        if not membership or membership['state'] != 'ACTIVE' or membership['user_state'] != 'ACTIVE' or str(membership['user_id']) != context.actor_id or membership['version'] != context.authority_version or membership['session_version'] != context.identity_version:
            raise HTTPException(401, 'Workspace authority changed')
        row['role'] = 'ADMIN' if membership['role'] in ('OWNER', 'ADMIN') else 'SALE'
        row['membership_role'] = membership['role']
        row['sales_capability'] = membership['sales_capability']
        row['tenant_id'] = context.tenant_id
        row['membership_id'] = context.membership_id
    return row


def require_role(c, request, role=None):
    actor = session_actor(c, request)
    if role == 'SALE' and current_tenant() is not None:
        if not actor.get('sales_capability'):
            raise HTTPException(403, 'Sales capability is required in this workspace')
        return actor
    if role and actor["role"] != role and not (role == 'SALE' and actor.get('sales_capability')):
        raise HTTPException(403, "Tài khoản không có quyền thực hiện thao tác này.")
    return actor


def active_sale(c, sale_id):
    if current_tenant() is not None:
        if not c.execute("SELECT m.id FROM memberships m JOIN sales s ON s.id=m.legacy_sale_id "
                         "JOIN users u ON u.id=m.user_id WHERE m.legacy_sale_id=%s AND m.state='ACTIVE' "
                         "AND m.sales_capability AND s.active AND u.state='ACTIVE'", (sale_id,)).fetchone():
            raise HTTPException(403, "Sale is unavailable in this workspace")
        return
    if not c.execute("SELECT id FROM sales WHERE id=%s AND active=true AND role='SALE'", (sale_id,)).fetchone():
        raise HTTPException(403, "Tài khoản Sale không còn hoạt động.")


def sale_conversation(c, conversation_id, sale_id, write=False):
    active_sale(c, sale_id)
    row = c.execute(
        "SELECT c.*,t.assigned_sale FROM conversations c JOIN tickets t ON t.id=c.ticket_id WHERE c.id=%s",
        (conversation_id,),
    ).fetchone()
    if not row and current_tenant() is not None:
        raise HTTPException(404, 'Conversation is unavailable')
    if not row or row["assigned_sale"] != sale_id:
        raise HTTPException(403, "Chỉ chuyên viên phụ trách được truy cập hội thoại.")
    if write and row["status"] != "OPEN":
        raise HTTPException(409, "Cuộc hội thoại đã đóng.")
    return row
