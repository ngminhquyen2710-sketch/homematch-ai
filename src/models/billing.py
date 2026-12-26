"""Closed customer requests: prices, dates, quotas and receipt authority are server-owned."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt

from src.models.search_contract import ContractModel


class BillingOrder(ContractModel):
    kind: Literal["BASE_TERM", "TOP_UP"]
    version_id: str = Field(default="pilot-v1-2026-10-04", min_length=1, max_length=100)
    request_key: str = Field(min_length=1, max_length=200)


class BillingActivation(ContractModel):
    invoice_id: UUID
    password: str | None = Field(default=None, max_length=200)


class ManualSettlement(ContractModel):
    invoice_id: UUID
    receiving_account_reference: str = Field(min_length=1, max_length=128)
    transaction_reference: str = Field(min_length=1, max_length=128)
    amount_vnd: StrictInt = Field(gt=0, le=100_000_000_000)
    currency: Literal["VND"] = "VND"
    evidence_reference: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=500)


class BusinessReadiness(ContractModel):
    evidence_reference: str = Field(min_length=1, max_length=300)
    integration_owner: str = Field(min_length=1, max_length=150)
    terms_and_data_rights: StrictBool
    inventory_mapping: StrictBool
    safe_policy: StrictBool
    sandbox_contract: StrictBool
    human_review: StrictBool


class ActivationExtension(ContractModel):
    invoice_id: UUID
    days: StrictInt = Field(ge=1, le=7)
    reason: str = Field(min_length=1, max_length=500)
