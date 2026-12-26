from fastapi import HTTPException
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from src.core.database import audit
from src.core.tenant_context import current_tenant
from src.services.event_service import record_event
from src.services.media_service import validate_references


def invalidate_inventory(c, actor, kind, identifier, reason=None):
    c.execute("UPDATE inventory_state SET version=version+1")
    context = current_tenant()
    if context is not None:
        c.execute("UPDATE tenants SET inventory_version=inventory_version+1 WHERE id=%s", (context.tenant_id,))
    affected = [identifier] if kind == 'properties' else (
        [row['id'] for row in c.execute('SELECT id FROM properties WHERE project_id=%s', (identifier,))]
        if kind == 'projects' else None)
    predicate = "(jsonb_array_length(items)=0 OR EXISTS(SELECT 1 FROM jsonb_array_elements(items) item WHERE item->>'unit_id'=ANY(%s)))"
    if affected is None:
        c.execute("UPDATE recommendation_drafts SET status='STALE' WHERE status='EDITABLE'")
    else:
        c.execute("UPDATE recommendation_drafts SET status='STALE' WHERE status='EDITABLE' AND " + predicate, (affected,))
    pubs = c.execute(
        "UPDATE recommendation_publications p SET status='WITHDRAWN' FROM conversations cv WHERE cv.id=p.conversation_id AND p.status='CURRENT' AND "
        "(%s OR EXISTS(SELECT 1 FROM tickets t WHERE t.id=cv.ticket_id AND t.consultation_publication_id IS NULL) "
        "OR jsonb_array_length(snapshot->'items')=0 OR EXISTS(SELECT 1 FROM jsonb_array_elements(snapshot->'items') item "
        "WHERE item->>'unit_id'=ANY(%s))) RETURNING p.id,p.conversation_id,cv.ticket_id",
        (affected is None, affected or []),
    ).fetchall()
    for pub in pubs:
        record_event(
            c,
            pub["conversation_id"],
            "PUBLIC",
            "publication.updated",
            pub["id"],
            {"publication_id": pub["id"], "status": "WITHDRAWN", 'reason': reason or 'Thông tin kho nhà đã thay đổi; chuyên viên cần kiểm tra lại.'},
        )
        c.execute('UPDATE tickets SET consultation_outdated_reason=%s,inventory_version=NULL,version=version+1 '
                  'WHERE id=%s AND consultation_publication_id=%s',
                  (reason or f'Thông tin kho nhà thay đổi ({kind}: {identifier}); cần chuyên viên kiểm tra lại.', pub['ticket_id'], pub['id']))
    # Preserve new reviewed-history capabilities; retain legacy withdrawal semantics.
    c.execute("UPDATE customer_sessions s SET public_hash=NULL,public_expires=NULL WHERE public_hash IS NOT NULL "
              "AND EXISTS(SELECT 1 FROM tickets t WHERE t.session_id=s.id AND t.consultation_publication_id IS NULL)")
    c.execute(
        "UPDATE tickets SET publication=NULL,inventory_version=NULL,version=version+1, "
        "state=CASE WHEN state='CLOSED' THEN 'CLOSED' ELSE 'DRAFT' END "
        "WHERE consultation_publication_id IS NULL AND (publication IS NOT NULL OR inventory_version IS NOT NULL)"
    )
    audit(c, None, actor, "INVENTORY_CHANGED", {"kind": kind, "id": identifier})
    if context is not None and c.execute("SELECT to_regclass('jobs') AS name").fetchone()['name']:
        from src.services.job_service import enqueue
        version = c.execute('SELECT inventory_version FROM tenants WHERE id=%s', (context.tenant_id,)).fetchone()['inventory_version']
        rows = c.execute('SELECT id,version FROM properties WHERE ' + ('id=%s' if kind == 'properties' else 'project_id=%s'), (identifier,)).fetchall()
        for row in rows:
            enqueue(c, 'INDEX', {'property_id': row['id'], 'version': row['version']}, f"index:{row['id']}:{row['version']}:{version}")


def save(c, kind, body, actor, create=False):
    if kind not in ("projects", "properties"):
        raise HTTPException(404, "Không tìm thấy loại dữ liệu.")
    data = body.model_dump()
    identifier = data.pop("id")
    expected = data.pop("version")
    current = c.execute(
        sql.SQL("SELECT * FROM {} WHERE id=%s FOR UPDATE").format(sql.Identifier(kind)), (identifier,)
    ).fetchone()
    if kind == "properties" and current:
        # Omitted fields from older clients must not erase canonical facts.
        for field in list(data):
            if field not in body.model_fields_set:
                data.pop(field)
    if create:
        if current or expected != 0:
            raise HTTPException(409, "Mã đã tồn tại hoặc phiên bản tạo không hợp lệ.")
    elif not current:
        raise HTTPException(404, "Không tìm thấy dữ liệu.")
    elif current["version"] != expected:
        raise HTTPException(409, "Dữ liệu đã thay đổi. Tải lại trước khi lưu.")
    if kind == "properties":
        if current and (current["media"] is None or any("asset_id" not in p for p in current["media"])):
            raise HTTPException(409, "Ảnh cũ chưa được chuyển đổi. Liên hệ quản trị hệ thống trước khi sửa căn hộ.")
        merged = {**(current or {}), **data, "id": identifier}
        project_id = merged.get("project_id")
        project = c.execute("SELECT * FROM projects WHERE id=%s", (project_id,)).fetchone() if project_id else None
        if project_id and (not project or (project["archived"] and (create or merged["published"]))):
            raise HTTPException(422, "Chọn một dự án chưa lưu trữ.")
        property_model = type(body)
        try:
            property_model.model_validate({k: merged[k] for k in property_model.model_fields if k in merged})
        except ValidationError:
            raise HTTPException(422, "Các trường không phù hợp với loại bất động sản.") from None
        if create and project:
            data["title"] = data["title"] or f"{project['name']} · {identifier}"
            data["district"] = data["district"] or project["district"]
        if merged["published"] and not (data.get("title", merged.get("title")) and data.get("district", merged.get("district"))):
            raise HTTPException(422, "Cần tiêu đề và khu vực trước khi đăng bất động sản.")
        if "area" in data:
            data["area"] = round(data["area"], 2)
        if data.get("area", merged["area"]) <= 0:
            raise HTTPException(422, "Diện tích tối thiểu là 0,01 m².")
        if merged.get("source_provider"):
            duplicate = c.execute("SELECT id FROM properties WHERE source_provider=%s AND source_listing_id=%s AND id<>%s", (merged["source_provider"], merged["source_listing_id"], identifier)).fetchone()
            if duplicate:
                raise HTTPException(409, "Tin nguồn này đã được nhập.")
    validate_references(c, data.get("media", current.get("media", []) if current else []) if kind == "properties" else ([data["cover"]] if data.get("cover") else []))
    values = [Jsonb(v) if k in ("amenities", "media", "cover", "source_payload", "verified_info", "unverified_info") and v is not None else v for k, v in data.items()]
    table = sql.Identifier(kind)
    if create:
        columns = sql.SQL(",").join(map(sql.Identifier, ["id", *data]))
        marks = sql.SQL(",").join(sql.Placeholder() for _ in range(len(values) + 1))
        c.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(table, columns, marks), [identifier, *values])
    else:
        assignments = sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in data)
        c.execute(
            sql.SQL("UPDATE {} SET {},version=version+1 WHERE id=%s").format(table, assignments), [*values, identifier]
        )
    if kind == "projects":
        c.execute("UPDATE properties SET version=version+1 WHERE project_id=%s", (identifier,))
    changed = [key for key, value in data.items() if not current or current.get(key) != value]
    fact_names = {'price':'giá', 'availability':'tình trạng còn bán', 'bedrooms':'phòng ngủ', 'area':'diện tích',
                  'floor':'tầng', 'published':'trạng thái công khai', 'archived':'trạng thái lưu trữ',
                  'amenities':'tiện ích', 'balcony':'hướng ban công', 'property_type':'loại nhà', 'storeys':'số tầng'}
    facts = ', '.join(fact_names[key] for key in changed if key in fact_names) or 'thông tin nguồn'
    invalidate_inventory(c, actor, kind, identifier, f'{identifier}: {facts} đã thay đổi; cần chuyên viên kiểm tra lại.')
    result = c.execute(sql.SQL("SELECT * FROM {} WHERE id=%s").format(table), (identifier,)).fetchone()
    # Keep write responses round-trippable through the established write model.
    # Source verification has its own owner-only command; it cannot be forged by save.
    for field in ('source_verified_at', 'source_verified_by', 'source_verified_version', 'source_verification_note'):
        result.pop(field, None)
    return result
