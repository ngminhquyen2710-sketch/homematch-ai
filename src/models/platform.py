from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt

from src.models.search_contract import ContractModel


class TenantProvision(ContractModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    owner_email: str = Field(min_length=3, max_length=254)
    plan_version_id: str = "pilot-v1-2026-10-04"
    reason: str = Field(min_length=1, max_length=500)


class TenantState(ContractModel):
    version: StrictInt = Field(ge=1)
    state: Literal["ACTIVE", "SUSPENDED"]
    reason: str = Field(min_length=1, max_length=500)


class ProviderBudget(ContractModel):
    payer: Literal["TENANT", "PLATFORM"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    hours: StrictInt = Field(ge=1, le=744)
    max_provider_attempts: StrictInt = Field(ge=1, le=10000)
    per_attempt_ceiling_microunits: StrictInt = Field(gt=0, le=1_000_000_000)
    cost_ceiling_microunits: StrictInt = Field(gt=0, le=100_000_000_000)
    approval_reference: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=500)


class PlatformPause(ContractModel):
    version: StrictInt = Field(ge=1)
    enabled: StrictBool
    reason: str = Field(min_length=1, max_length=500)


class PlatformPolicy(ContractModel):
    automatic_allowed: StrictBool = False
    version: StrictInt = Field(ge=0)
    approved_models: list[str] = Field(min_length=1, max_length=10)
    approved_presets: list[str] = Field(min_length=1, max_length=10)
    max_input_characters: StrictInt = Field(ge=1, le=64000)
    approval_reference: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=500)


class BillingAdjustment(ContractModel):
    tenant_id: UUID
    invoice_id: UUID
    kind: Literal["REFUND", "CREDIT_NOTE", "MANUAL_GRANT", "REVERSAL"]
    amount_vnd: StrictInt = Field(ge=0, le=100_000_000_000)
    action_delta: StrictInt = Field(ge=-1000, le=1000)
    grant_id: UUID | None = None
    reason: str = Field(min_length=1, max_length=500)
    external_reference: str = Field(min_length=1, max_length=300)
    request_key: str = Field(min_length=1, max_length=200)


class SupportApproval(ContractModel):
    operator_id: UUID
    scope: Literal["PRIVATE_READ", "SUPPORT_EXPORT"]
    minutes: StrictInt = Field(ge=1, le=15)
    reason: str = Field(min_length=1, max_length=500)
    password: str = Field(min_length=1, max_length=200)


class Reason(ContractModel):
    reason: str = Field(min_length=1, max_length=500)


class ConsoleAction(ContractModel):
    reason: str = Field(default="Console update", max_length=500)


class ConsoleMember(ConsoleAction):
    version: StrictInt | None = None
    role: Literal["OWNER", "ADMIN", "SALE"]
    state: Literal["ACTIVE", "REVOKED"]
    sales_capability: StrictBool


class ConsoleIdentity(ConsoleAction):
    version: StrictInt | None = None
    state: Literal["ACTIVE", "DISABLED"]


class ConsoleRuntime(ConsoleAction):
    version: StrictInt | None = None
    daily_call_limit: StrictInt = Field(ge=1)


class ConsoleClaim(ConsoleAction):
    owner_email: str = Field(min_length=3, max_length=254)


class ConsolePrice(ConsoleAction):
    provider: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    starts_at: datetime
    ends_at: datetime
    input_microunits_per_million: StrictInt = Field(ge=0)
    output_microunits_per_million: StrictInt = Field(ge=0)
    cached_microunits_per_million: StrictInt = Field(ge=0)
    approval_reference: str = Field(min_length=1, max_length=300)
