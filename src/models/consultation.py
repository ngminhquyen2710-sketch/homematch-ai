from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator

from src.models.schemas import Model


class SaleIntake(Model):
    text: str = Field(min_length=1, max_length=12000)
    enquiry_reference: str | None = Field(default=None, min_length=1, max_length=160)
    create_separate: bool = False
    idempotency_key: str = Field(min_length=1, max_length=64)


class RequirementPatch(Model):
    ticket_version: int = Field(ge=1)
    requirement_version: int | None = Field(default=None, ge=1)
    proposal_id: str | None = None
    proposal_version: int | None = Field(default=None, ge=1)
    patch: dict[str, Any]
    source_message_seq: int = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1, max_length=64)


class ExternalConfirmation(Model):
    ticket_version: int = Field(ge=1)
    proposal_id: str
    proposal_version: int = Field(ge=1)
    source: Literal["PHONE", "IN_PERSON", "CUSTOMER_MESSAGE", "OTHER"]
    note: str = Field(min_length=10, max_length=1000)
    agreement_at: datetime
    idempotency_key: str = Field(min_length=1, max_length=64)

    @field_validator("agreement_at")
    @classmethod
    def recorded_agreement(cls, value):
        if value.tzinfo is None or value > datetime.now(UTC):
            raise ValueError("Use the actual past agreement time with a timezone.")
        return value


class SharePublication(Model):
    ticket_version: int = Field(ge=1)
    expires_at: datetime
    idempotency_key: str = Field(min_length=1, max_length=64)

    @field_validator('expires_at')
    @classmethod
    def zoned_expiry(cls, value):
        if value.tzinfo is None:
            raise ValueError('Link expiry requires a timezone.')
        return value


class PublicationAction(Model):
    ticket_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=64)


class ConfirmDelivery(PublicationAction):
    channel: Literal['PHONE', 'IN_PERSON', 'MANUAL_MESSAGE']
    note: str = Field(min_length=10, max_length=1000)
    delivered_at: datetime

    @field_validator('delivered_at')
    @classmethod
    def actual_delivery(cls, value):
        if value.tzinfo is None or value > datetime.now(UTC):
            raise ValueError('Use actual past delivery time with a timezone.')
        return value


class CompleteFollowUp(Model):
    note: str = Field(min_length=10, max_length=1000)
    idempotency_key: str = Field(min_length=1, max_length=64)


class ConsultationOutcome(Model):
    version: int = Field(ge=1)
    state: Literal['PAUSED', 'CLOSED']
    reason: Literal['USEFUL_SHORTLIST', 'NO_MATCH', 'WITHDRAWN', 'UNREACHABLE', 'MANUAL_CONTINUATION']
    note: str = Field(min_length=10, max_length=1000)
    idempotency_key: str = Field(min_length=1, max_length=64)


class ReopenConsultation(Model):
    version: int = Field(ge=1)
    reviewed_current_needs_and_inventory: Literal[True]
    note: str = Field(min_length=10, max_length=1000)
    idempotency_key: str = Field(min_length=1, max_length=64)


class InventorySourcePolicy(Model):
    version: int = Field(ge=1)
    source_owner: str = Field(min_length=1, max_length=128)
    freshness_hours: int = Field(ge=1, le=8760)


class VerifyInventorySource(Model):
    version: int = Field(ge=1)
    verified_at: datetime
    note: str = Field(min_length=10, max_length=1000)

    @field_validator('verified_at')
    @classmethod
    def actual_source_check(cls, value):
        if value.tzinfo is None or value > datetime.now(UTC):
            raise ValueError('Use the actual past source check time with a timezone.')
        return value


class InventoryImport(Model):
    source_name: str = Field(min_length=1, max_length=100)
    rights_declaration: str = Field(min_length=20, max_length=1000)
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=25)


class CommitInventoryImport(InventoryImport):
    batch_id: UUID | None = None
    inventory_version: int = Field(ge=1)
    reviewed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=64)
