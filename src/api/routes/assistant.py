"""Tro ly AI tu van cho khach tren trang /chat — goi Sale AI (POST /api/ai/assistant).

Cua chan phia API chinh: phien khach hop le, chan prompt injection / cau hoi ngoai pham vi bat dong san
TRUOC khi goi LLM (khong ton token), che SDT/CCCD (giu ma can co that trong kho), chi tra cac truong
cong khai Sale AI da loc.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ai_ops import runtime
from src.agent.nodes import (
    INJECTION_REGEX_PATTERNS,
    OFF_TOPIC_REGEX_PATTERNS,
    check_housing_intent,
    normalize_security_text,
)
from src.api.deps import customer_session
from src.api.routes.sale_ai import dispatch, existing_unit_codes
from src.core.config import settings
from src.core.database import db
from src.core.pii import mask_pii
from src.core.security import limit

router = APIRouter(tags=["customer-assistant"])

OFF_TOPIC_REPLY = (
    "Dạ em là trợ lý tư vấn nhà ở của HomeMatch nên chỉ hỗ trợ được các câu hỏi về căn hộ, nhà ở đang mở bán "
    "trên HomeMatch thôi ạ. Anh/chị đang tìm căn như thế nào để em hỗ trợ ạ?"
)
REJECTED_REPLY = "Dạ em chưa hỗ trợ được yêu cầu này ạ. Anh/chị cần tìm căn như thế nào để em tư vấn ạ?"


class AssistantMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["customer", "assistant"]
    text: str = Field(min_length=1, max_length=2000)


class AssistantChat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[AssistantMessage] = Field(min_length=1, max_length=30)
    client_message_id: str | None = Field(default=None, min_length=1, max_length=120)


def _matches(patterns, text: str) -> bool:
    views = normalize_security_text(text)
    return any(pattern.search(view) for pattern in patterns for view in views)


def _guard_reply(text: str) -> str | None:
    """Cau tra loi co dinh khi tin moi nhat bi chan, None neu duoc goi AI."""
    if _matches(INJECTION_REGEX_PATTERNS, text):
        return REJECTED_REPLY
    if _matches(OFF_TOPIC_REGEX_PATTERNS, text) and not check_housing_intent(normalize_security_text(text)[0]):
        return OFF_TOPIC_REPLY
    return None


def _canned(reply: str, reason: str) -> dict:
    return {"reply": reply, "mode": "guardrail", "guardrail": reason, "kind": "ask", "relaxed_label": "",
            "units": [], "referenced_units": [], "missing_unit_refs": []}


@router.post("/customer/assistant")
def customer_assistant(body: AssistantChat, cust=Depends(customer_session)):
    if body.messages[-1].role != "customer":
        raise HTTPException(422, "Tin nhắn cuối phải là của khách.")
    # chong spam theo phien (khong phai han muc API key)
    limit(f"customer-assistant:{cust['session_id']}", 10)

    if settings.tenant_enforcement:
        if not body.client_message_id:
            raise HTTPException(422, 'CLIENT_MESSAGE_ID_REQUIRED')
        from src.services import customer_chatbot
        return customer_chatbot.submit(cust, body.messages[-1].text, body.client_message_id)

    latest = body.messages[-1].text
    canned = _guard_reply(latest)
    if canned:
        return _canned(canned, "off_topic" if canned == OFF_TOPIC_REPLY else "rejected")
    # lich su do trinh duyet gui len: tin cu chua chi thi chen vao cung khong duoc dua cho LLM
    if any(_matches(INJECTION_REGEX_PATTERNS, m.text) for m in body.messages):
        return _canned(REJECTED_REPLY, "rejected")

    customer_texts = [m.text for m in body.messages if m.role == "customer"]
    with db() as c:
        keep = existing_unit_codes(c, customer_texts)
    messages = [{"role": m.role, "text": mask_pii(m.text, keep)} for m in body.messages]
    with runtime.span("customer.assistant.request", service="main-api", actor_role="CUSTOMER") as detail:
        result = dispatch("assistant", {"messages": messages})
        detail["output"] = result
        detail["outcome"] = "MANUAL" if result.get("mode") == "rule" else "COMPLETED"
    # ly do cau LLM bi chan chi de log, khong tra cho khach
    result.pop("blocked", None)
    return result


@router.get('/customer/assistant/{identifier}')
def assistant_status(identifier: str, cust=Depends(customer_session)):
    from uuid import UUID

    from src.services import customer_chatbot
    try:
        return customer_chatbot.status(cust, UUID(identifier))
    except ValueError:
        raise HTTPException(404, 'Chatbot turn is unavailable') from None


@router.post('/customer/assistant-handoff')
def assistant_handoff(cust=Depends(customer_session)):
    from src.services.customer_chatbot import handoff
    with db(write=True) as c:
        if settings.tenant_enforcement:
            handoff(c, cust['conversation_id'])
        else:
            c.execute("UPDATE conversations SET responder_mode='HUMAN' WHERE id=%s", (cust['conversation_id'],))
    return {'responder_mode':'HUMAN'}


@router.get('/customer/assistant-settings')
def assistant_settings(cust=Depends(customer_session)):
    if not settings.tenant_enforcement:
        return {'enabled':True, 'handoff':False}
    import psycopg

    from src.services.customer_chatbot import sponsor
    with db() as c:
        conv = c.execute('SELECT c.responder_mode,t.assigned_sale FROM conversations c JOIN tickets t ON t.id=c.ticket_id WHERE c.id=%s', (cust['conversation_id'],)).fetchone()
        try:
            with c.transaction():
                sponsor(c, cust['conversation_id'])
        except (HTTPException, psycopg.Error):
            enabled = False
        else:
            enabled = conv['assigned_sale'] is None
    return {'enabled':enabled, 'handoff':conv['assigned_sale'] is not None, 'responder_mode':conv['responder_mode']}
