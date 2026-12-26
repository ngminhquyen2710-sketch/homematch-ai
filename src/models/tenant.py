"""Identity and tenant contracts; legacy IDs remain explicit mappings."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Tenant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1, max_length=200)
    environment: Literal["PRODUCTION", "SANDBOX"]
    state: Literal["PROVISIONING", "ACTIVE", "SUSPENDED", "CLOSING", "DELETED"]
    timezone: Literal["Asia/Ho_Chi_Minh"] = "Asia/Ho_Chi_Minh"
    inventory_version: int = Field(ge=1)
    parent_production_tenant_id: UUID | None = None
    created_at: datetime


class Membership(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    tenant_id: UUID
    user_id: UUID
    legacy_sale_id: str | None = None
    role: Literal["OWNER", "ADMIN", "SALE"]
    state: Literal["ACTIVE", "REVOKED"]
    billing_manage: bool = False
    key_manage: bool = False
    sales_capability: bool = False
    personal_action_cap: int | None = Field(default=None, ge=0)
    version: int = Field(ge=1)
