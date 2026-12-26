from uuid import UUID

from fastapi import HTTPException, Request

from src.core.database import db
from src.core.security import digest
from src.services.public_tenant_service import guest_token
from src.services.staff_access import require_role, sale_conversation
from src.services.tenant_service import resolve_membership


def tenant_member(request: Request):
    """Staged dependency; T04 binds business routes to the verified scope."""
    try:
        selected = UUID(request.headers.get("x-homematch-workspace", ""))
    except ValueError:
        raise HTTPException(400, "Select a valid workspace") from None
    with db() as c:
        actor = require_role(c, request)
        user = c.execute("SELECT id FROM users WHERE legacy_sale_id=%s AND state='ACTIVE'", (actor["id"],)).fetchone()
        if not user:
            raise HTTPException(401, "Identity is unavailable")
        return resolve_membership(c, user["id"], selected)


def get_db_session():
    with db() as conn:
        yield conn


def staff(request: Request):
    with db() as c:
        actor = require_role(c, request)
        if actor['role'] not in ('ADMIN', 'SALE'):
            raise HTTPException(403, 'Tài khoản không có quyền truy cập dữ liệu kinh doanh.')
        return actor


def authenticated_staff(request: Request):
    with db() as c:
        return require_role(c, request)


def developer(request: Request):
    with db() as c:
        from src.core.config import settings
        if settings.tenant_enforcement and c.execute("SELECT to_regclass('identity_tokens') AS name").fetchone()['name']:
            from src.services.identity_service import require_platform
            require_platform(c, request, 'DEV')
        return require_role(c, request, 'DEV')


def sale(request: Request):
    with db() as c:
        return require_role(c, request, "SALE")


def admin(request: Request):
    with db() as c:
        return require_role(c, request, "ADMIN")


def bearer(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer ") or len(authorization) > 200:
        raise HTTPException(404, "Kết quả không khả dụng.")
    return digest(authorization[7:])


def customer_session(request: Request):
    token = guest_token(request)
    if not token:
        raise HTTPException(401, "Phiên làm việc chưa được thiết lập.")
    with db() as c:
        row = c.execute(
            """
            SELECT cc.session_id, cc.expires_at, conv.id as conversation_id, conv.ticket_id
            FROM customer_credentials cc
            JOIN customer_sessions s ON s.id = cc.session_id
            LEFT JOIN conversations conv ON conv.session_id = s.id
            WHERE cc.token_hash = %s AND cc.expires_at > now()
            """,
            (digest(token),),
        ).fetchone()
    if not row:
        raise HTTPException(401, "Phiên làm việc đã hết hạn hoặc không tồn tại.")
    return row


def conversation_actor(request: Request, conversation_id: str):
    role_hint = (request.headers.get("x-homematch-role", "") or request.query_params.get("role", "")).strip().upper()

    def try_sale():
        if not request.cookies.get("hm_sale"):
            return None
        with db() as c:
            try:
                actor = require_role(c, request, "SALE")
            except HTTPException as exc:
                if exc.status_code == 401:
                    return None
                raise
            conv = sale_conversation(c, conversation_id, actor["id"])
            return {"role": "SALE", "sale_id": actor["id"], "username": actor["username"], "conversation": conv}

    def try_customer():
        cust_token = guest_token(request)
        if cust_token:
            with db() as c:
                cust_row = c.execute(
                    "SELECT cc.session_id, conv.id as conversation_id "
                    "FROM customer_credentials cc "
                    "JOIN conversations conv ON conv.session_id = cc.session_id "
                    "WHERE cc.token_hash = %s AND cc.expires_at > now() AND conv.id = %s",
                    (digest(cust_token), conversation_id),
                ).fetchone()
                if cust_row:
                    conv = c.execute("SELECT * FROM conversations WHERE id = %s", (conversation_id,)).fetchone()
                    return {
                        "role": "CUSTOMER",
                        "session_id": cust_row["session_id"],
                        "conversation": conv,
                    }
        return None

    if role_hint == "CUSTOMER":
        actor = try_customer()
    elif role_hint == "SALE":
        actor = try_sale()
    else:
        actor = try_sale() or try_customer()

    if actor:
        return actor

    raise HTTPException(401, "Cần xác thực để truy cập cuộc hội thoại.")


get_current_sale = sale
verify_customer_token = bearer
