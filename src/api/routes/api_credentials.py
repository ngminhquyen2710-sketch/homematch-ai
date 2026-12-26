from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from src.api.deps import staff
from src.core.database import db
from src.core.tenant_context import tenant_scope
from src.models.search_contract import ContractModel
from src.services import api_credential_service as keys
from src.services.identity_service import reauthenticate

router = APIRouter(tags=["api-credentials"])
machine_router = APIRouter(tags=["machine-service"])


def step_up(c, password):
    if not c.execute("SELECT to_regclass('import_batches') AS present").fetchone()["present"]:
        return
    keys.key_manager(c)
    reauthenticate(c, password)


class KeyRequest(ContractModel):
    password: str | None = Field(default=None, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    scopes: list[str] = Field(min_length=1, max_length=9)
    expires_at: datetime
    action_cap_per_term: int | None = Field(default=None, ge=0)


class RotationRequest(ContractModel):
    password: str | None = Field(default=None, max_length=200)
    overlap_seconds: int = Field(default=3600, ge=0, le=86400)


@router.get("/workspace/api-keys")
def list_credentials(actor=Depends(staff)):
    with db() as c:
        return keys.list_keys(c)


@router.post("/workspace/api-keys", status_code=201)
def create_credential(body: KeyRequest, actor=Depends(staff)):
    with db(write=True) as c:
        step_up(c, body.password)
        return keys.issue(c, body.name, body.scopes, body.expires_at, body.action_cap_per_term)


@router.post("/workspace/api-keys/{identifier}/rotate", status_code=201)
def rotate_credential(identifier: UUID, body: RotationRequest, actor=Depends(staff)):
    with db(write=True) as c:
        step_up(c, body.password)
        return keys.rotate(c, identifier, body.overlap_seconds)


@router.delete("/workspace/api-keys/{identifier}")
def revoke_credential(identifier: UUID, actor=Depends(staff)):
    with db(write=True) as c:
        return keys.revoke(c, identifier)


def machine_context(request, scope=None):
    with db() as c:
        ctx = keys.authenticate(c, request, scope)
    from src.services.offboarding_service import require_request_access

    with tenant_scope(ctx), db() as c:
        require_request_access(c, request)
    return ctx


@machine_router.get("/health")
def machine_health(request: Request):
    ctx = machine_context(request)
    with tenant_scope(ctx), db() as c:
        if not c.execute("SELECT tenant_api_authority_valid() AS valid").fetchone()["valid"]:
            from fastapi import HTTPException

            raise HTTPException(401, "Machine credential authority changed")
        environment = c.execute("SELECT environment FROM tenants WHERE id=%s", (ctx.tenant_id,)).fetchone()[
            "environment"
        ]
    return {"tenant_id": str(ctx.tenant_id), "environment": environment, "status": "authenticated"}
