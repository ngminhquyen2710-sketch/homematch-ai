"""Bounded staged import: review precedes a durable, fenced commit job."""

from uuid import uuid4

from fastapi import HTTPException
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from src.core.tenant_context import current_tenant
from src.models.public_api import PropertyInput, PropertyResult
from src.services import commercial_service as catalog
from src.services import job_service as jobs
from src.services.usage_service import digest


def stage(c, body, request_key):
    catalog.authority(c)
    catalog.require(c, "LISTINGS")
    fingerprint = digest(body.model_dump(mode="json"))
    existing = c.execute("SELECT * FROM import_batches WHERE request_key=%s", (request_key,)).fetchone()
    if existing:
        if existing["payload_digest"] != fingerprint:
            raise HTTPException(409, "IDEMPOTENCY_CONFLICT")
        return projection(existing)
    valid = []
    errors = []
    seen = set()
    for index, row in enumerate(body.rows):
        try:
            external = row.get("external_id")
            # Reuse the closed public identifier and property validation.
            data = PropertyInput.model_validate({k: v for k, v in row.items() if k != "external_id"})
            PropertyResult(external_id=external, version=1, inventory_version=1, property=data)
            if external in seen:
                errors.append({"row": index + 1, "code": "DUPLICATE_EXTERNAL_ID"})
                continue
            seen.add(external)
            valid.append(
                {
                    "external_id": external,
                    "property": data.model_copy(update={"published": False}).model_dump(mode="json"),
                }
            )
        except (ValidationError, TypeError, AttributeError):
            errors.append({"row": index + 1, "code": "INVALID_PROPERTY"})
    return get(c,persist(c,body,request_key,fingerprint,valid,errors,catalog.inventory_version(c)))


def persist(c, body, request_key, fingerprint, rows, errors, version, *, staff_actor=None):
    existing = c.execute('SELECT * FROM import_batches WHERE request_key=%s',(request_key,)).fetchone()
    if existing:
        if existing['payload_digest'] != fingerprint:
            raise HTTPException(409,'IDEMPOTENCY_CONFLICT')
        return existing['id']
    identifier = uuid4()
    columns=['id','tenant_id','source_name','rights_declaration','request_key','payload_digest','rows','errors','inventory_version']
    values=[
            identifier,
            current_tenant().tenant_id,
            body.source_name,
            body.rights_declaration,
            request_key,
            fingerprint,
            Jsonb(rows),
            Jsonb(errors),
            version,
        ]
    if staff_actor:
        columns.extend(['origin','staff_actor'])
        values.extend(['STAFF',staff_actor])
    c.execute(sql.SQL('INSERT INTO import_batches ({}) VALUES ({})').format(
        sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder() for _ in values)),values)
    return identifier


def projection(row):
    return {
        key: row[key]
        for key in (
            "id",
            "source_name",
            "rights_declaration",
            "errors",
            "inventory_version",
            "version",
            "state",
            "job_id",
            "created_at",
            "committed_at",
        )
    } | {"valid_rows": len(row["rows"]), "dry_run": row["state"] == "STAGED"}


def get(c, identifier):
    catalog.authority(c)
    row = c.execute("SELECT * FROM import_batches WHERE id=%s", (identifier,)).fetchone()
    if not row:
        raise HTTPException(404, "IMPORT_NOT_FOUND")
    if row.get('origin')=='STAFF' and current_tenant().kind=='API':
        raise HTTPException(404,'IMPORT_NOT_FOUND')
    return projection(row)


def commit(c, identifier, version):
    catalog.authority(c)
    catalog.require(c, "LISTINGS")
    row = c.execute("SELECT * FROM import_batches WHERE id=%s FOR UPDATE", (identifier,)).fetchone()
    if not row:
        raise HTTPException(404, "IMPORT_NOT_FOUND")
    if row.get('origin')=='STAFF':
        raise HTTPException(404,'IMPORT_NOT_FOUND')
    if row["job_id"]:
        return {"batch": projection(row), "job": jobs.get(c, row["job_id"])}
    if row["version"] != version or row["inventory_version"] != catalog.inventory_version(c):
        raise HTTPException(409, "IMPORT_REVIEW_STALE")
    if row["errors"]:
        raise HTTPException(409, "IMPORT_HAS_ERRORS")
    catalog.queue_room(c, len(row["rows"]) + 1)
    job = jobs.enqueue(
        c, "IMPORT", {"batch_id": str(identifier), "reviewed_version": version}, "import:" + str(identifier)
    )
    c.execute("UPDATE import_batches SET job_id=%s WHERE id=%s", (job["id"], identifier))
    return {"batch": get(c, identifier), "job": job}


def execute(c, identifier, version):
    c.execute("SELECT pg_advisory_xact_lock(108)")
    row = c.execute("SELECT * FROM import_batches WHERE id=%s FOR UPDATE", (identifier,)).fetchone()
    if not row or row["version"] != version:
        raise HTTPException(409, "IMPORT_REVIEW_STALE")
    if row["state"] == "COMMITTED":
        if row.get('origin')=='STAFF':
            from src.services.staff_import_service import reviewed_result
            return {**projection(row),**reviewed_result(row)}
        return projection(row)
    if row.get('origin')=='STAFF':
        from src.services.staff_import_service import execute_reviewed
        result=execute_reviewed(c,row)
        c.execute("UPDATE import_batches SET state='COMMITTED',committed_at=clock_timestamp() WHERE id=%s",(identifier,))
        committed=c.execute('SELECT * FROM import_batches WHERE id=%s',(identifier,)).fetchone()
        return {**projection(committed),**result}
    if row["inventory_version"] != catalog.inventory_version(c) or row["errors"]:
        raise HTTPException(409, "IMPORT_REVIEW_STALE")
    for item in row["rows"]:
        catalog.upsert(c, item["external_id"], PropertyInput.model_validate(item["property"]), imported=True)
    c.execute("UPDATE import_batches SET state='COMMITTED',committed_at=clock_timestamp() WHERE id=%s", (identifier,))
    return get(c, identifier)
