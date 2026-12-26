from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from src.models.contact import normalize_phone

SenderRole = Literal["CUSTOMER", "SALE", "ASSISTANT", "SYSTEM"]
MessageKind = Literal[
    "TEXT",
    "CRITERIA_PROPOSAL",
    "CRITERIA_CONFIRMED",
    "RECOMMENDATION",
    "INTEREST",
    "CALLBACK_REQUEST",
    "SYSTEM",
]
ConversationStatus = Literal["OPEN", "CLOSED"]
ResponderMode = Literal["HUMAN", "AI"]
EventAudience = Literal["PUBLIC", "SALE"]


class ConversationDTO(BaseModel):
    id: str
    session_id: str
    ticket_id: str
    status: ConversationStatus = "OPEN"
    responder_mode: ResponderMode = "HUMAN"
    responder_version: int = 1
    version: int = 1
    last_message_seq: int = 0
    entry_unit_id: str | None = None
    assigned_sale_id: str | None = None
    assigned_sale_name: str | None = None
    created_at: datetime


class SendMessageRequest(BaseModel):
    client_message_id: str = Field(..., min_length=1, max_length=64)
    text: str = Field(..., min_length=1, max_length=5000)


class MessageDTO(BaseModel):
    id: str
    conversation_id: str
    seq: int
    sender_role: SenderRole
    sender_name: str | None = None
    kind: MessageKind = "TEXT"
    text: str
    payload: dict[str, Any] = Field(default_factory=dict)
    client_message_id: str
    created_at: datetime


class ProposeCriteriaRequest(BaseModel):
    ticket_version: int
    profile: dict[str, Any] | None = None
    source_message_seq: int = 0
    idempotency_key: str
    search_snapshot_id: str | None = Field(default=None, max_length=64)


class ConfirmCriteriaRequest(BaseModel):
    proposal_id: str
    proposal_version: int
    client_message_id: str


class ReaffirmCriteriaRequest(BaseModel):
    requirement_version: int
    reviewed_message_seq: int
    ticket_version: int
    idempotency_key: str


class StartAssistantRunRequest(BaseModel):
    ticket_version: int
    requirement_version: int
    idempotency_key: str


class UpdateDraftRequest(BaseModel):
    version: int
    unit_ids: list[str] = Field(..., max_length=3)
    introduction: str = Field(..., max_length=1000)
    reason: str | None = None
    idempotency_key: str

    @field_validator("unit_ids")
    @classmethod
    def unique_units(cls, v):
        if len(v) != len(set(v)):
            raise ValueError("Mỗi căn hộ chỉ được chọn một lần.")
        return v


class ApproveDraftRequest(BaseModel):
    version: int
    ticket_version: int
    idempotency_key: str


class SendUnitsRequest(BaseModel):
    """Explicitly review selected matches against current confirmed requirements."""
    unit_ids: list[str] = Field(..., min_length=1, max_length=3)
    introduction: str = Field(..., min_length=1, max_length=1000)
    idempotency_key: str
    search_snapshot_id: str | None = Field(default=None, max_length=64)

    @field_validator("unit_ids")
    @classmethod
    def unique_units(cls, v):
        if len(v) != len(set(v)):
            raise ValueError("Mỗi căn hộ chỉ được chọn một lần.")
        return v


class InterestRequest(BaseModel):
    publication_id: str
    unit_id: str
    client_message_id: str


class CallbackRequest(BaseModel):
    phone: str
    _normalize_phone = field_validator('phone', mode='before')(normalize_phone)
    consent: bool
    client_message_id: str

    @field_validator("consent")
    @classmethod
    def require_consent(cls, v):
        if not v:
            raise ValueError("Khách hàng cần đồng ý điều khoản liên hệ.")
        return v


class ClaimConversationRequest(BaseModel):
    version: int
    idempotency_key: str


class CloseConversationRequest(BaseModel):
    version: int
    idempotency_key: str


class CreateSessionRequest(BaseModel):
    client_request_id: str
    entry_unit_id: str | None = None
