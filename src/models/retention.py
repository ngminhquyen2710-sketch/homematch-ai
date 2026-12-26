"""Closed operator request fields; no browser-selectable private SQL scope."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from src.models.search_contract import ContractModel

RetentionCommand = Literal['policy','hold','release_hold','prepare','registry','asset_complete','purge','view']


class RetentionRequest(ContractModel):
    tenant_id: UUID | None = None
    reason: str = Field(min_length=1, max_length=500)
    version: str | None = Field(default=None, min_length=1, max_length=100)
    approval_reference: str | None = Field(default=None, min_length=1, max_length=500)
    policy_version: str | None = Field(default=None, min_length=1, max_length=100)
    evidence_reference: str | None = Field(default=None, min_length=1, max_length=500)
    runtime_drain_reference: str | None = Field(default=None, min_length=1, max_length=500)
    id: UUID | None = None
    decision_id: UUID | None = None
    expires_at: datetime | None = None

    @model_validator(mode='after')
    def date_is_aware(self):
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError('Hold expiry requires a timezone')
        return self

    def for_command(self, name):
        required = {
            'policy': ('version','approval_reference'), 'hold': ('tenant_id','expires_at','evidence_reference'),
            'release_hold': ('tenant_id','id'), 'prepare': ('tenant_id','policy_version'),
            'registry': ('tenant_id','evidence_reference'), 'asset_complete': ('tenant_id','id','evidence_reference'),
            'purge': ('tenant_id','runtime_drain_reference'), 'view': ('tenant_id',),
        }[name]
        if any(getattr(self, field) is None for field in required):
            from fastapi import HTTPException
            raise HTTPException(422, 'RETENTION_COMMAND_FIELDS_REQUIRED')
        return self.model_dump(mode='json', exclude_none=True)
