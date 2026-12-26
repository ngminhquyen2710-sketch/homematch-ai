from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from psycopg import sql

from src.api.deps import admin, staff
from src.core.database import db
from src.models.consultation import CommitInventoryImport, InventoryImport, InventorySourcePolicy, VerifyInventorySource
from src.models.staff import Assignment, Close, PasswordReset, ProjectWrite, PropertyWrite, StaffCreate, StaffEdit
from src.services import (
    conversation_service,
    inventory_readiness,
    inventory_service,
    staff_import_service,
    staff_service,
)
from src.services.media_service import resolve_media
from src.services.property_index import refresh_property_index
from src.services.staff_access import require_role

router = APIRouter(prefix="/staff", tags=["staff"])


@router.post('/inventory-import/preview')
def preview_inventory_import(body: InventoryImport, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c,request,'ADMIN')
        return staff_import_service.stage(c,actor['id'],body,request.headers.get('Idempotency-Key') or str(uuid4()))


@router.get('/inventory-import/{identifier}')
def inventory_import_status(identifier: UUID, request: Request, actor=Depends(admin)):
    with db() as c:
        require_role(c,request,'ADMIN')
        return staff_import_service.status(c,identifier)


@router.post('/inventory-import/commit')
def commit_inventory_import(body: CommitInventoryImport, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c,request,'ADMIN')
        return staff_import_service.commit(c,actor['id'],body)


@router.get('/inventory-readiness')
def inventory_status(actor=Depends(staff)):
    with db() as c:
        return inventory_readiness.readiness(c)


@router.put('/inventory-source-policy')
def inventory_policy(body: InventorySourcePolicy, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, 'ADMIN')
        return inventory_readiness.save_policy(c, actor['id'], body)


@router.post('/properties/{identifier}/verify-source')
def inventory_source_check(identifier: str, body: VerifyInventorySource, actor=Depends(staff)):
    with db(write=True) as c:
        return inventory_readiness.verify(c, actor['id'], identifier, body)


@router.get("/overview")
def overview(actor=Depends(staff)):
    with db() as c:
        projects = c.execute("SELECT count(*) AS n FROM projects WHERE archived=false").fetchone()["n"]
        properties = c.execute("SELECT count(*) AS n FROM properties WHERE archived=false").fetchone()["n"]
        counts = c.execute(
            "SELECT count(*) FILTER (WHERE c.status='OPEN') AS open, "
            "count(*) FILTER (WHERE c.status='CLOSED') AS closed, "
            "count(*) FILTER (WHERE c.status='OPEN' AND t.assigned_sale IS NULL) AS unassigned "
            "FROM conversations c JOIN tickets t ON t.id=c.ticket_id "
            "WHERE %s OR t.assigned_sale=%s OR (t.assigned_sale IS NULL AND c.status='OPEN')",
            (actor["role"] == "ADMIN", actor["id"]),
        ).fetchone()
        return {"projects": projects, "properties": properties, **counts}


def catalog_list(kind, q, limit, offset):
    with db() as c:
        condition = sql.SQL("id ILIKE %s") if kind == "properties" else sql.SQL("(id ILIKE %s OR name ILIKE %s)")
        params = ["%" + q + "%"] * (1 if kind == "properties" else 2)
        table = sql.Identifier(kind)
        total = c.execute(sql.SQL("SELECT count(*) AS n FROM {} WHERE {}").format(table, condition), params).fetchone()[
            "n"
        ]
        items = c.execute(
            sql.SQL("SELECT * FROM {} WHERE {} ORDER BY id LIMIT %s OFFSET %s").format(table, condition),
            [*params, limit, offset],
        ).fetchall()
        galleries = (
            [r.get("media") for r in items]
            if kind == "properties"
            else [[r["cover"]] if r.get("cover") else [] for r in items]
        )
        for row, resolved in zip(items, resolve_media(c, galleries)):
            row["media_view"] = resolved
            if kind == "properties":
                row["media_migration_required"] = row.get("media") is None or any(
                    "asset_id" not in p for p in row.get("media", [])
                )
        return {"items": items, "total": total, "next_offset": offset + limit if offset + limit < total else None}


@router.get("/projects")
def projects(
    q: str = Query("", max_length=64),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor=Depends(staff),
):
    return catalog_list("projects", q, limit, offset)


@router.get("/properties")
def properties(
    q: str = Query("", max_length=64),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor=Depends(staff),
):
    return catalog_list("properties", q, limit, offset)


@router.post("/projects", status_code=201)
def create_project(body: ProjectWrite, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return inventory_service.save(c, "projects", body, actor["id"], True)


@router.put("/projects/{identifier}")
def update_project(identifier: str, body: ProjectWrite, request: Request, actor=Depends(admin)):
    if identifier != body.id:
        raise HTTPException(422, "Mã không được thay đổi.")
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return inventory_service.save(c, "projects", body, actor["id"])


@router.post("/properties", status_code=201)
def create_unit(body: PropertyWrite, request: Request, background_tasks: BackgroundTasks, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        result = inventory_service.save(c, "properties", body, actor["id"], True)
    background_tasks.add_task(refresh_property_index, body.id)
    return result


@router.put("/properties/{identifier}")
def update_unit(identifier: str, body: PropertyWrite, request: Request, background_tasks: BackgroundTasks, actor=Depends(admin)):
    if identifier != body.id:
        raise HTTPException(422, "Mã không được thay đổi.")
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        result = inventory_service.save(c, "properties", body, actor["id"])
    background_tasks.add_task(refresh_property_index, identifier)
    return result


@router.get("/accounts")
def accounts(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(admin)):
    with db() as c:
        return staff_service.list_accounts(c, limit, offset)


@router.post("/accounts", status_code=201)
def create_account(body: StaffCreate, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return staff_service.create_staff(c, body, actor["id"])


@router.patch("/accounts/{identifier}")
def update_account(identifier: str, body: StaffEdit, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return staff_service.edit_staff(c, identifier, body, actor["id"])


@router.post("/accounts/{identifier}/password")
def reset_password(identifier: str, body: PasswordReset, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return staff_service.edit_staff(c, identifier, body, actor["id"], True)


@router.get("/conversations")
def conversations(
    q: str = Query("", max_length=64),
    status: str = Query(""),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor=Depends(admin),
):
    if status not in ("", "OPEN", "CLOSED"):
        raise HTTPException(422, "Trạng thái không hợp lệ.")
    with db() as c:
        params = ("%" + q + "%", status, status)
        where = "WHERE c.id ILIKE %s AND (%s='' OR c.status=%s)"
        rows = c.execute(
            "SELECT c.*,t.assigned_sale,s.username AS assigned_sale_name FROM conversations c JOIN tickets t ON t.id=c.ticket_id LEFT JOIN sales s ON s.id=t.assigned_sale "
            + where
            + " ORDER BY c.created_at DESC,c.id LIMIT %s OFFSET %s",
            (*params, limit, offset),
        ).fetchall()
        total = c.execute("SELECT count(*) AS n FROM conversations c " + where, params).fetchone()["n"]
        return {"items": rows, "total": total, "next_offset": offset + limit if offset + limit < total else None}


@router.get("/conversations/{identifier}")
def conversation(identifier: str, before_seq: int | None = Query(None, ge=1), actor=Depends(admin)):
    with db() as c:
        conv = conversation_service.get_conversation(c, identifier)
        return {"conversation": conv, **conversation_service.get_messages(c, identifier, before_seq=before_seq)}


@router.post("/conversations/{identifier}/assignment")
def assignment(identifier: str, body: Assignment, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return staff_service.update_conversation(c, identifier, body, actor["id"])


@router.post("/conversations/{identifier}/close")
def close(identifier: str, body: Close, request: Request, actor=Depends(admin)):
    with db(write=True) as c:
        require_role(c, request, "ADMIN")
        return staff_service.update_conversation(c, identifier, body, actor["id"], True)


@router.get("/audit")
def audit_events(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(admin)):
    with db() as c:
        rows = c.execute(
            "SELECT id,ticket_id,actor,action,detail,created_at FROM audit_events ORDER BY id DESC LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()
        total = c.execute("SELECT count(*) AS n FROM audit_events").fetchone()["n"]
        return {"items": rows, "total": total, "next_offset": offset + limit if offset + limit < total else None}
