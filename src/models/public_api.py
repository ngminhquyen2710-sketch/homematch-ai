"""Version-one customer backend DTOs; machine routes are implemented at T17."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, HttpUrl, model_validator

from src.models.search_contract import ContractModel, SearchCriteria

ExternalId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
Scope = Literal[
    "inventory:read", "inventory:write", "search:read", "analysis:write", "analysis:read", "jobs:read", "usage:read"
]


class PropertyInput(ContractModel):
    expected_version: int | None = Field(default=None, ge=1)
    property_type: Literal["APARTMENT", "HOUSE"]
    title: str = Field(min_length=1, max_length=300)
    city: str = Field(min_length=1, max_length=100)
    district: str = Field(min_length=1, max_length=300)
    price_vnd: int = Field(gt=0, le=100_000_000_000)
    area_m2: float = Field(gt=0, le=10000)
    bedrooms: int | None = Field(default=None, ge=0, le=30)
    floor: int | None = Field(default=None, ge=0, le=80)
    storeys: int | None = Field(default=None, ge=1, le=80)
    direction: Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"] | None = None
    amenities: list[Literal["pool", "park", "school", "gym", "supermarket", "parking", "playground"]] | None = Field(
        default=None, max_length=7
    )
    description: str = Field(default="", max_length=12000)
    available: bool = True
    published: bool = False
    customer_media_urls: list[HttpUrl] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def type_fields(self):
        if self.property_type == "HOUSE" and self.floor is not None:
            raise ValueError("House uses storeys, not floor")
        if self.property_type == "APARTMENT" and self.storeys is not None:
            raise ValueError("Apartment uses floor, not storeys")
        if self.amenities and len(self.amenities) != len(set(self.amenities)):
            raise ValueError("Duplicate amenities")
        return self


class PropertyResult(ContractModel):
    external_id: ExternalId
    version: int = Field(ge=1)
    inventory_version: int = Field(ge=1)
    property: PropertyInput


class SearchRequest(ContractModel):
    criteria: SearchCriteria
    limit: int = Field(default=3, ge=1, le=25)


class SourceEvidence(ContractModel):
    field: str
    operator: Literal["LTE", "GTE", "EQ", "ANY", "ALL"]
    required: Any
    actual: Any = None
    passed: bool | None = None
    source: str
    property_version: int = Field(ge=1)


class Candidate(ContractModel):
    external_id: ExternalId
    property_version: int = Field(ge=1)
    facts: dict[str, Any]
    hard_evidence: list[SourceEvidence]
    soft_evidence: list[SourceEvidence] = Field(default_factory=list)
    soft_score: float = 0

    @model_validator(mode="after")
    def verified_hard_facts(self):
        if any(item.passed is not True for item in self.hard_evidence):
            raise ValueError("A candidate cannot contain an unknown or failed mandatory fact")
        return self


class SearchResult(ContractModel):
    contract_version: Literal["1"] = "1"
    inventory_version: int = Field(ge=1)
    criteria: SearchCriteria
    no_match: bool
    candidates: list[Candidate] = Field(default_factory=list, max_length=25)
    unresolved_hard: list[str] = Field(default_factory=list)
    semantic_status: Literal["unused", "ready", "degraded"] = "unused"

    @model_validator(mode="after")
    def honest_match_state(self):
        if self.no_match != (not self.candidates):
            raise ValueError("No-match must reflect the actual candidate set")
        for candidate in self.candidates:
            if any(
                item.property_version != candidate.property_version
                for item in candidate.hard_evidence + candidate.soft_evidence
            ):
                raise ValueError("Evidence must reference the candidate version")
            for constraint in self.criteria.hard:
                if not any(
                    item.field == constraint.field
                    and item.operator == constraint.operator
                    and item.required == constraint.value
                    and item.passed is True
                    for item in candidate.hard_evidence
                ):
                    raise ValueError("Each mandatory constraint requires matching source evidence")
        if (self.unresolved_hard or self.criteria.unresolved_hard) and self.candidates:
            raise ValueError("Unsupported mandatory facts prevent a verified match")
        return self


class RerunConsent(ContractModel):
    inventory_version: int = Field(ge=1)
    policy_version: int = Field(ge=1)
    action_cost: Literal[1] = 1
    confirmed: Literal[True]


class AnalysisRequest(ContractModel):
    inquiry_external_id: ExternalId
    input_revision: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=12000)
    inventory_version: int = Field(ge=1)
    policy_version: int = Field(ge=1)
    external_actor_reference: str | None = Field(default=None, max_length=128)
    rerun_consent: RerunConsent | None = None


class JobResult(ContractModel):
    inventory_version: int | None = Field(default=None, ge=1)
    cancel_requested: bool = False
    id: UUID
    state: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
    attempt: int = Field(ge=0)
    result: dict[str, Any] | None = None
    error_code: str | None = None
    retry_after_seconds: int | None = Field(default=None, ge=1)


class AnalysisResult(ContractModel):
    id: UUID
    inquiry_external_id: ExternalId
    input_revision: int = Field(ge=1)
    job: JobResult
    inventory_version: int = Field(ge=1)
    policy_version: int = Field(ge=1)
    criteria: SearchCriteria | None = None
    candidates: list[Candidate] = Field(default_factory=list)
    draft: str | None = None
    human_review_required: Literal[True] = True


class UsageResult(ContractModel):
    compute_payer: Literal["TENANT", "SANDBOX", "PLATFORM", "INTERNAL"] | None = None
    policy_version: int | None = Field(default=None, ge=1)
    term_id: UUID | None = None
    expires_at: datetime | None = None
    granted: int = Field(ge=0)
    reserved: int = Field(ge=0)
    used: int = Field(ge=0)
    available: int = Field(ge=0)
    key_reserved: int = Field(default=0, ge=0)
    key_used: int = Field(ge=0)
    key_cap: int | None = Field(default=None, ge=0)
    blocking_reason: str | None = None

    @model_validator(mode="after")
    def conserve_grant(self):
        if self.granted != self.reserved + self.used + self.available:
            raise ValueError("Grant projection must conserve available, reserved and used actions")
        return self


class ImportRequest(ContractModel):
    source_name: str = Field(min_length=1, max_length=100)
    rights_declaration: str = Field(min_length=1, max_length=1000)
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=25)


class ImportCommit(ContractModel):
    reviewed_version: int = Field(ge=1)


class PropertyPage(ContractModel):
    items: list[PropertyResult]
    next_cursor: ExternalId | None = None
    inventory_version: int = Field(ge=1)


class OperationResult(ContractModel):
    id: UUID
    job_id: UUID
    state: Literal["RESERVED", "UNKNOWN", "COMMITTED", "RELEASED"]
    payer: Literal["TENANT", "SANDBOX", "PLATFORM", "INTERNAL"]
    actions: int = Field(ge=0, le=1)
    input_revision: int = Field(ge=1)
    inventory_version: int = Field(ge=1)
    policy_version: int = Field(ge=1)
    result: dict[str, Any] | None = None
    human_review_required: Literal[True] = True
    job: JobResult
