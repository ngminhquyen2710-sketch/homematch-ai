"""Synthetic agencies with deliberately colliding external identifiers."""
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class AgencyFixture:
    tenant_id: UUID
    slug: str
    owner_id: UUID
    sale_id: str
    property_id: str
    source_listing_id: str
    confidential_marker: str


AGENCY_A = AgencyFixture(
    UUID("11111111-1111-4111-8111-111111111111"), "synthetic-agency-a",
    UUID("11111111-1111-4111-8111-111111111112"), "synthetic-sale-a",
    "synthetic-property-a", "LISTING-001", "CONFIDENTIAL_SYNTHETIC_A_ONLY",
)
AGENCY_B = AgencyFixture(
    UUID("22222222-2222-4222-8222-222222222222"), "synthetic-agency-b",
    UUID("22222222-2222-4222-8222-222222222223"), "synthetic-sale-b",
    "synthetic-property-b", "LISTING-001", "CONFIDENTIAL_SYNTHETIC_B_ONLY",
)
AGENCIES = (AGENCY_A, AGENCY_B)
