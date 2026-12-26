import datetime
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from src.api.deps import bearer, customer_session
from src.core.config import settings
from src.core.database import db
from src.core.security import client_ip, digest, limit, new_token
from src.core.tenant_context import current_tenant
from src.models.schemas import Feedback
from src.services import ticket_service as work
from src.services.public_tenant_service import guest_cookie_name, guest_token

router = APIRouter(tags=["customer"])


class CreateSessionRequest(BaseModel):
    client_request_id: str | None = None
    entry_unit_id: str | None = None


class WebsiteVisit(BaseModel):
    visit_id: UUID


@router.post('/customer/visit')
def record_visit(body: WebsiteVisit):
    context = current_tenant()
    if not context or context.kind != 'PUBLIC':
        raise HTTPException(404, 'Agency route is unavailable')
    with db(write=True) as c:
        c.execute('SELECT record_website_visit(%s)', (digest(str(body.visit_id)),))
    return {'ok': True}


@router.get("/capabilities")
def capabilities():
    return {
        "customer_ai_enabled": settings.customer_ai_enabled,
        "consultation_mode": "HUMAN",
        "sales_phone": settings.sales_phone,
    }


@router.post("/customer/session", status_code=201)
@router.post("/customer/session/new", status_code=201)
def create_customer_session(body: CreateSessionRequest, request: Request, response: Response):
    # Check if existing session in cookie is valid
    token = guest_token(request)
    if token:
        with db() as c:
            existing = c.execute(
                """
                SELECT cc.session_id, conv.id as conversation_id, conv.status
                FROM customer_credentials cc
                JOIN customer_sessions s ON s.id = cc.session_id
                JOIN conversations conv ON conv.session_id = s.id
                WHERE cc.token_hash = %s AND cc.expires_at > now()
                """,
                (digest(token),),
            ).fetchone()
            # Ordinary visits retain closed history. Only an explicit new-chat
            # command rotates a closed session; retrying with the new cookie
            # reuses its open conversation.
            if existing and not (request.url.path.endswith('/customer/session/new') and existing['status'] == 'CLOSED'):
                return {
                    "session_id": existing["session_id"],
                    "conversation_id": existing["conversation_id"],
                }

    ip = client_ip(request)
    limit(f"guest-create:{ip}", 5)
    limit(f"guest-create:{ip}", 30, 3600)

    if body.entry_unit_id:
        with db() as c:
            visible = c.execute(
                "SELECT u.id FROM properties u LEFT JOIN projects p ON p.id=u.project_id WHERE u.id=%s AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))",
                (body.entry_unit_id,),
            ).fetchone()
            if not visible:
                raise HTTPException(404, "Không tìm thấy căn hộ yêu cầu.")
    # Create new session, ticket, conversation, credentials
    context = current_tenant()
    session_id = context.guest_session_id if context and context.kind=='INTAKE' else str(uuid.uuid4())
    ticket_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    raw_token = getattr(request.state, 'new_guest_token', None) or new_token()
    token_hash = digest(raw_token)
    expires_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=7)

    with db(write=True) as c:
        c.execute(
            "INSERT INTO customer_sessions(id, intake) VALUES (%s, %s)",
            (session_id, "Tư vấn trực tiếp với chuyên viên qua kênh trao đổi"),
        )
        c.execute(
            "INSERT INTO tickets(id, session_id, state) VALUES (%s, %s, 'DRAFT')",
            (ticket_id, session_id),
        )
        c.execute(
            """
            INSERT INTO conversations(id, session_id, ticket_id, status, responder_mode, entry_unit_id)
            VALUES (%s, %s, %s, 'OPEN', 'HUMAN', %s)
            """,
            (conv_id, session_id, ticket_id, body.entry_unit_id),
        )
        c.execute(
            "INSERT INTO customer_credentials(token_hash, session_id, expires_at) VALUES (%s, %s, %s)",
            (token_hash, session_id, expires_at),
        )

    route = getattr(request.state, 'public_route', None)
    response.set_cookie(
        key=guest_cookie_name(route['tenant_id']) if route else "hm_cust",
        value=raw_token,
        max_age=7 * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.secure,
        path=request.url.path.rsplit('/customer/session', 1)[0] if route else '/',
    )

    return {
        "session_id": session_id,
        "conversation_id": conv_id,
    }


@router.get("/customer/session")
def get_session(session_info: dict = Depends(customer_session)):
    return {
        "session_id": session_info["session_id"],
        "conversation_id": session_info["conversation_id"],
    }


@router.get("/result")
def result(request: Request):
    with db(write=True) as c:
        ticket = work.public_ticket(c, bearer(request))
        if ticket['consultation_publication_id']:
            c.execute('UPDATE tickets SET consultation_opened_at=coalesce(consultation_opened_at,now()) WHERE id=%s', (ticket['id'],))
        return ticket['publication']


@router.post("/feedback", status_code=201)
def feedback(body: Feedback, request: Request):
    return work.feedback(bearer(request), body)
