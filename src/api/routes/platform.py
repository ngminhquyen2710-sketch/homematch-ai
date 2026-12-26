from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, StrictBool

from src.api.deps import staff
from src.core.database import db
from src.models.billing import ActivationExtension, BusinessReadiness, ManualSettlement
from src.models.platform import (
    BillingAdjustment,
    ConsoleAction,
    ConsoleClaim,
    ConsoleIdentity,
    ConsoleMember,
    ConsolePrice,
    ConsoleRuntime,
    PlatformPause,
    PlatformPolicy,
    ProviderBudget,
    Reason,
    SupportApproval,
    TenantProvision,
    TenantState,
)
from src.models.retention import RetentionCommand, RetentionRequest
from src.services import billing_service as billing
from src.services import platform_service as platform

router = APIRouter(prefix="/platform", tags=["platform-operator"])
support_router = APIRouter(prefix="/workspace/support", tags=["owner-support-approval"])


class Settlement(ManualSettlement):
    tenant_id: UUID


class TenantReadiness(BusinessReadiness):
    tenant_id: UUID


class BrowserReadiness(ConsoleAction):
    tenant_id: UUID
    evidence_reference: str = Field(min_length=1, max_length=300)
    integration_owner: str = Field(min_length=1, max_length=150)
    terms_and_data_rights: StrictBool
    inventory_mapping: StrictBool
    safe_policy: StrictBool
    human_review: StrictBool


class Extension(ActivationExtension):
    tenant_id: UUID


@router.get("/tenants")
def tenants(request: Request, cursor: UUID | None = None):
    with db() as c:
        return platform.command(c, request, "roster", {"cursor": str(cursor) if cursor else None})


@router.get("/ai")
def ai_summary(request: Request):
    with db() as c:
        return platform.command(c, request, "ai_view")


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantProvision, request: Request):
    with db(write=True) as c:
        return platform.provision(c, request, body)


@router.get("/tenants/{tenant_id}")
def tenant_summary(tenant_id: UUID, request: Request):
    with db() as c:
        return platform.command(c, request, "summary", tenant_id=tenant_id)


@router.post("/tenants/{tenant_id}/suspension")
def change_state(tenant_id: UUID, body: TenantState, request: Request):
    with db(write=True) as c:
        return platform.command(c, request, "state", body, tenant_id=tenant_id)


@router.post("/tenants/{tenant_id}/provider-budgets", status_code=201)
def create_budget(tenant_id: UUID, body: ProviderBudget, request: Request):
    with db(write=True) as c:
        return platform.command(c, request, "budget", body, tenant_id=tenant_id)


@router.post("/billing/manual-settlements")
def manual_settlement(body: Settlement, request: Request):
    with db(write=True) as c:
        return billing.settle_manual(c, request, body.tenant_id, body)


@router.post("/billing/adjustments", status_code=201)
def adjust(body: BillingAdjustment, request: Request):
    with db(write=True) as c:
        return platform.command(c, request, "adjust", body)


@router.post("/readiness")
def attest_readiness(body: TenantReadiness, request: Request):
    with db(write=True) as c:
        return billing.attest_readiness(c, request, body.tenant_id, body)


@router.post("/billing/activation-extension")
def extend_activation(body: Extension, request: Request):
    with db(write=True) as c:
        return billing.extend_activation(c, request, body.tenant_id, body)


@router.patch("/ai-policy")
def update_policy(body: PlatformPolicy, request: Request):
    with db(write=True) as c:
        return platform.command(c, request, "policy", body)


@router.patch("/ai-pause")
def pause(body: PlatformPause, request: Request):
    with db(write=True) as c:
        return platform.command(c, request, "pause", body)


@router.post("/tenants/{tenant_id}/support/{grant_id}/revoke")
def revoke_support(tenant_id: UUID, grant_id: UUID, body: Reason, request: Request):
    with db(write=True) as c:
        return platform.command(
            c, request, "support_revoke", {**body.model_dump(), "grant_id": str(grant_id)}, tenant_id=tenant_id
        )


@support_router.post("/approve", status_code=201)
def approve_support(body: SupportApproval, actor=Depends(staff)):
    with db(write=True) as c:
        return platform.approve_support(c, body)


@router.post("/support/{grant_id}/exports", status_code=202)
def support_export(grant_id: UUID, request: Request):
    from src.services import offboarding_service

    with db(write=True) as c:
        return offboarding_service.support_export(c, request, grant_id)


@router.get("/support/{grant_id}/exports/{identifier}")
def support_download(grant_id: UUID, identifier: UUID, request: Request):
    from src.services import offboarding_service

    with db() as c:
        payload = offboarding_service.support_download(c, request, grant_id, identifier)
    return Response(
        payload,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="agency-data.json"', "Cache-Control": "no-store"},
    )


@router.post("/retention/{command}")
def retention_command(command: RetentionCommand, body: RetentionRequest, request: Request):
    from src.services import offboarding_service

    with db(write=True) as c:
        return offboarding_service.retention(c, request, command, body.for_command(command))


@router.get("/console/{kind}")
def console_report(
    kind: Literal["overview", "ai", "directory", "audit", "identities", "setup"],
    request: Request,
    response: Response,
    q: str = Query("", max_length=200),
    page: int = Query(0, ge=0, le=100000),
    days: int = Query(30, ge=1, le=90),
    period: Literal["day", "week", "month"] | None = None,
    tenant_id: UUID | None = None,
    state: str = Query("", max_length=20),
    environment: str = Query("", max_length=20),
):
    response.headers["Cache-Control"] = "no-store"
    with db() as c:
        return platform.console(
            c,
            request,
            kind,
            {
                "q": q,
                "page": page,
                "days": days,
                "period": period,
                "tenant_id": str(tenant_id) if tenant_id else None,
                "state": state,
                "environment": environment,
            },
        )


@router.post("/console/members/{identifier}")
def console_member(identifier: UUID, body: ConsoleMember, request: Request):
    with db(write=True) as c:
        return platform.console(c, request, "member", {**body.model_dump(), "id": str(identifier)})


@router.post("/console/identities/{identifier}")
def console_identity(identifier: UUID, body: ConsoleIdentity, request: Request):
    with db(write=True) as c:
        return platform.console(c, request, "identity", {**body.model_dump(), "id": str(identifier)})


@router.patch("/console/runtime")
def console_runtime(body: ConsoleRuntime, request: Request):
    with db(write=True) as c:
        return platform.console(c, request, "runtime", body)


@router.post("/console/prices", status_code=201)
def console_price(body: ConsolePrice, request: Request):
    with db(write=True) as c:
        return platform.console(c, request, "price", body)


@router.post("/console/tenants/{tenant_id}/owner-claim", status_code=202)
def console_claim(tenant_id: UUID, body: ConsoleClaim, request: Request):
    with db(write=True) as c:
        return platform.reissue_claim(c, request, tenant_id, body)


@router.post("/console/readiness")
def browser_readiness(body: BrowserReadiness, request: Request):
    with db(write=True) as c:
        return platform.console(c, request, "readiness", body)
