from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import Field

from src.core.database import db
from src.models.search_contract import ContractModel
from src.services.billing_service import operator_scope

router = APIRouter(prefix="/platform/maintenance", tags=["platform-lifecycle"])


class Review(ContractModel):
    id: UUID
    evidence_reference: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=500)


class MailReview(Review):
    outcome: Literal["SENT", "NOT_DELIVERED"]


def command(c, request, name, body=None):
    with operator_scope(c, request):
        try:
            return c.execute(
                "SELECT lifecycle_operator_command(%s,%s) AS result",
                (name, Jsonb(body.model_dump(mode="json") if body else {})),
            ).fetchone()["result"]
        except psycopg.errors.InsufficientPrivilege:
            raise HTTPException(403, "OPERATOR_MFA_REQUIRED") from None
        except psycopg.errors.CheckViolation:
            raise HTTPException(409, "LIFECYCLE_STATE_CONFLICT") from None


@router.get("")
def view(request: Request):
    with db() as c:
        return command(c, request, "view")


@router.post("/complete")
def complete(body: Review, request: Request):
    with db(write=True) as c:
        return command(c, request, "complete", body)


@router.post("/mail-review")
def mail_review(body: MailReview, request: Request):
    with db(write=True) as c:
        return command(c, request, "mail_review", body)
