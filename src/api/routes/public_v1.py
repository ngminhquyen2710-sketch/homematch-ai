"""Supported server-to-server pilot API. Tenant comes only from its key."""

from contextlib import contextmanager
from uuid import UUID

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request

from src.api.routes.api_credentials import machine_context
from src.core.database import db
from src.core.security import limit as rate_limit
from src.core.tenant_context import tenant_scope
from src.models.public_api import (
    AnalysisRequest,
    ExternalId,
    ImportCommit,
    ImportRequest,
    JobResult,
    OperationResult,
    PropertyInput,
    PropertyPage,
    PropertyResult,
    SearchRequest,
    SearchResult,
    UsageResult,
)
from src.services import commercial_service as catalog
from src.services import import_service as imports
from src.services import job_service as jobs
from src.services import usage_service as usage

router = APIRouter(tags=["commercial-v1"])


@contextmanager
def mutation_db():
    try:
        with db(write=True) as c:
            yield c
    except (psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation, psycopg.errors.SerializationFailure):
        raise HTTPException(409, "CAPACITY_OR_VERSION_CHANGED") from None


def authenticated(request, scope):
    if request.headers.get("x-homematch-workspace") or any(
        name in request.query_params for name in ("tenant_id", "tenant", "workspace_id")
    ):
        raise HTTPException(422, "TENANT_IS_DERIVED_FROM_KEY")
    ctx = machine_context(request, scope)
    rate_limit("commercial:key:" + str(ctx.api_credential_id), 120)
    rate_limit("commercial:tenant:" + str(ctx.tenant_id), 600)
    return ctx


def request_key(request):
    value = request.headers.get("idempotency-key", "")
    if not 1 <= len(value) <= 200:
        raise HTTPException(422, "IDEMPOTENCY_KEY_REQUIRED")
    return value


@router.put("/properties/{external_id}", response_model=PropertyResult)
def upsert(external_id: ExternalId, body: PropertyInput, request: Request):
    ctx = authenticated(request, "inventory:write")
    with tenant_scope(ctx), mutation_db() as c:
        return catalog.upsert(c, external_id, body)


@router.delete("/properties/{external_id}")
def disable(external_id: ExternalId, request: Request):
    ctx = authenticated(request, "inventory:write")
    with tenant_scope(ctx), mutation_db() as c:
        return catalog.disable(c, external_id)


@router.get("/properties", response_model=PropertyPage)
def properties(
    request: Request, cursor: str = Query(default="", max_length=128), limit: int = Query(default=25, ge=1, le=100)
):
    ctx = authenticated(request, "inventory:read")
    with tenant_scope(ctx), db() as c:
        catalog.authority(c)
        return catalog.listing(c, cursor, limit)


@router.post("/search", response_model=SearchResult)
def search(body: SearchRequest, request: Request):
    ctx = authenticated(request, "search:read")
    with tenant_scope(ctx), db() as c:
        catalog.authority(c)
        return catalog.search(c, body.criteria, body.limit)


@router.post("/analyses", status_code=202, response_model=OperationResult)
def analysis(body: AnalysisRequest, request: Request):
    ctx = authenticated(request, "analysis:write")
    with tenant_scope(ctx), mutation_db() as c:
        catalog.authority(c)
        # The model is deployment configuration checked against approved policy;
        # caller-supplied payer, model or quota fields are forbidden by the DTO.
        from src.core.config import settings

        result = usage.analyze(c, body, request_key(request), model_version=settings.commercial_model)
        return {**result, "job": jobs.get(c, result["job_id"])}


@router.get("/analyses/{identifier}", response_model=OperationResult)
def analysis_result(identifier: UUID, request: Request):
    ctx = authenticated(request, "analysis:read")
    with tenant_scope(ctx), db() as c:
        catalog.authority(c)
        result = usage.get(c, identifier)
        job = jobs.get(c, result["job_id"])
        if job["error_code"] == "STALE_INVENTORY":
            result["result"] = None
        return {**result, "human_review_required": True, "job": job}


@router.get("/jobs/{identifier}", response_model=JobResult)
def job(identifier: UUID, request: Request):
    ctx = authenticated(request, "jobs:read")
    with tenant_scope(ctx), db() as c:
        catalog.authority(c)
        return jobs.get(c, identifier)


@router.get("/usage", response_model=UsageResult)
def summary(request: Request):
    ctx = authenticated(request, "usage:read")
    with tenant_scope(ctx), db() as c:
        catalog.authority(c)
        return usage.commercial_summary(c)


@router.post("/imports", status_code=201)
def stage_import(body: ImportRequest, request: Request):
    ctx = authenticated(request, "inventory:write")
    with tenant_scope(ctx), mutation_db() as c:
        return imports.stage(c, body, request_key(request))


@router.get("/imports/{identifier}")
def get_import(identifier: UUID, request: Request):
    ctx = authenticated(request, "inventory:write")
    with tenant_scope(ctx), db() as c:
        return imports.get(c, identifier)


@router.post("/imports/{identifier}/commit", status_code=202)
def commit_import(identifier: UUID, body: ImportCommit, request: Request):
    ctx = authenticated(request, "inventory:write")
    with tenant_scope(ctx), mutation_db() as c:
        return imports.commit(c, identifier, body.reviewed_version)
