from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from src.api.deps import admin
from src.core.database import db
from src.services import identity_service as identity

router = APIRouter(tags=['identity'])


class InvitationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: str = 'SALE'


class TransferRequest(BaseModel):
    successor_membership_id: UUID
    password: str = Field(min_length=1, max_length=200)


class OwnerClaimRequest(BaseModel):
    tenant_id: UUID
    email: str = Field(min_length=3, max_length=254)


@router.post('/workspace/invitations', status_code=202)
def invite(body: InvitationRequest, actor=Depends(admin)):
    with db(write=True) as c:
        return identity.issue_invitation(c, body.email, body.role)


@router.post('/workspace/ownership/transfer')
def transfer(body: TransferRequest, actor=Depends(admin)):
    with db(write=True) as c:
        return identity.transfer_owner(c, body.successor_membership_id, body.password)


@router.post('/platform/owner-claims', status_code=202)
def owner_claim(body: OwnerClaimRequest, request: Request):
    with db(write=True) as c:
        operator = identity.require_platform(c, request, 'OPERATOR')
        return identity.provision_owner_claim(c, operator['id'], body.tenant_id, body.email)
