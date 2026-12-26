"""Bounded agency settings; platform approvals are a separate control plane."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from src.api.deps import admin
from src.core.database import db
from src.services.entitlement_service import agency_policy, save_agency_policy

router=APIRouter(prefix='/workspace',tags=['workspace-policy'])


class AgencyPolicyWrite(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    version: int=Field(ge=0)
    enabled: bool
    automatic_analysis: bool = False
    chatbot_enabled: bool = False
    preset_version: str=Field(min_length=1,max_length=100)
    language: Literal['vi','en']='vi'
    tone: Literal['PROFESSIONAL','FRIENDLY']='PROFESSIONAL'
    allowed_project_ids: list[Annotated[str,Field(min_length=1,max_length=64)]]=Field(default_factory=list,max_length=1000)
    input_character_limit: int=Field(ge=1,le=64000)


@router.get('/ai-policy')
def view_policy(actor=Depends(admin)):
    with db() as c:
        return agency_policy(c)


@router.patch('/ai-policy')
def update_policy(body: AgencyPolicyWrite,actor=Depends(admin)):
    with db(write=True) as c:
        return save_agency_policy(c,body)
