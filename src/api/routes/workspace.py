from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field, StrictBool, StrictInt

from src.api.deps import admin, staff
from src.core.config import settings
from src.core.database import db
from src.models.search_contract import ContractModel
from src.services import workspace_service as workspace

router = APIRouter(prefix="/workspace", tags=["workspace"])


class TourWrite(ContractModel):
    tour_version: StrictInt = Field(ge=1)
    revision: StrictInt = Field(ge=0)
    step: StrictInt = Field(ge=0, le=3)
    dismissed: StrictBool = False
    completed: StrictBool = False


class OwnerProof(ContractModel):
    password: str = Field(min_length=1, max_length=200)
    scope: Literal["agency_data"] = "agency_data"


class ClosureProof(ContractModel):
    password: str = Field(min_length=1, max_length=200)
    version: StrictInt = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)


class MemberWrite(ContractModel):
    version: StrictInt = Field(ge=1)
    role: Literal["ADMIN", "SALE"]
    state: Literal["ACTIVE", "REVOKED"]
    billing_manage: StrictBool
    key_manage: StrictBool
    sales_capability: StrictBool
    personal_action_cap: StrictInt | None = Field(default=None, ge=0)


def available():
    if not settings.tenant_enforcement:
        from fastapi import HTTPException

        raise HTTPException(404, "Workspace is not enabled")


@router.get("")
def overview(actor=Depends(staff)):
    available()
    with db() as c:
        return workspace.overview(c)


@router.get("/usage")
def usage(actor=Depends(staff)):
    available()
    with db() as c:
        return workspace.usage_view(c)


@router.get("/team")
def team(actor=Depends(staff)):
    available()
    with db() as c:
        return workspace.team(c)


@router.patch("/team/{identifier}")
def update_member(identifier: UUID, body: MemberWrite, actor=Depends(staff)):
    available()
    with db(write=True) as c:
        return workspace.update_member(c, identifier, body)


@router.get("/ai-bounds")
def ai_bounds(actor=Depends(admin)):
    available()
    with db() as c:
        return workspace.ai_bounds(c)


@router.get('/ai-dashboard')
def ai_dashboard(days: int = Query(default=30, ge=1, le=90), actor=Depends(admin)):
    available()
    from src.services import agency_ai_dashboard
    with db() as c:
        return agency_ai_dashboard.overview(c, days)


@router.get('/ai-activity')
def ai_activity(days: int = Query(default=30, ge=1, le=90),
                state: Literal['RESERVED', 'UNKNOWN', 'COMMITTED', 'RELEASED'] | None = None,
                feature: Literal['LIVE', 'MANUAL', 'ANALYSIS', 'CHATBOT'] | None = None,
                before: UUID | None = Query(default=None), actor=Depends(admin)):
    available()
    from src.services import agency_ai_dashboard
    with db() as c:
        return agency_ai_dashboard.activity(c, days, state, feature, before)


@router.get('/ai-activity/{identifier}')
def ai_activity_detail(identifier: UUID, actor=Depends(admin)):
    available()
    from src.services import agency_ai_dashboard
    with db(write=True) as c:
        return agency_ai_dashboard.detail(c, identifier)


@router.get("/onboarding")
def onboarding(actor=Depends(staff)):
    available()
    from src.services import onboarding_service

    with db() as c:
        return onboarding_service.view(c)


@router.patch("/onboarding/{tour}")
def save_tour(tour: Literal["admin", "developer", "sales"], body: TourWrite, actor=Depends(staff)):
    available()
    from src.services import onboarding_service

    with db(write=True) as c:
        return onboarding_service.save(c, tour, body)


@router.post("/exports", status_code=202)
def export(body: OwnerProof, actor=Depends(staff)):
    available()
    from src.services import offboarding_service

    with db(write=True) as c:
        return offboarding_service.export(c, body.password)


@router.get("/exports/{identifier}")
def download(identifier: UUID, actor=Depends(staff)):
    available()
    from src.services import offboarding_service

    with db() as c:
        payload = offboarding_service.download(c, identifier)
    return Response(payload, media_type="application/json", headers={
        "Content-Disposition": 'attachment; filename="agency-data.json"', "Cache-Control": "no-store"
    })


@router.post("/closure")
def closure(body: ClosureProof, actor=Depends(staff)):
    available()
    from src.services import offboarding_service

    with db(write=True) as c:
        return offboarding_service.close(c, body.password, body.version, body.reason)
