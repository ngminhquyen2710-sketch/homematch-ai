from fastapi import APIRouter, HTTPException, Query, Request

from src.core.database import db
from src.services.media_service import enrich_items, resolve_media

router = APIRouter(tags=["catalog"])


@router.get("/catalog/media")
def unit_photos(ids: str = Query(..., min_length=1, max_length=6500)):
    identifiers = list(dict.fromkeys(ids.split(",")))
    if len(identifiers) > 100 or any(len(uid) > 64 for uid in identifiers):
        raise HTTPException(422, "Tối đa 100 mã căn hộ mỗi yêu cầu.")
    with db() as c:
        return {"items": enrich_items(c, [{"unit_id": uid} for uid in identifiers])}


def _to_public_unit(row: dict, media: list) -> dict:
    return {
        "id": row["id"],
        "property_type": row.get("property_type", "APARTMENT"),
        "title": row.get("title") or row.get("project_name") or row["id"],
        "city": row.get("city", ""),
        "address": row.get("address"),
        "storeys": row.get("storeys"),
        "entrance_direction": row.get("entrance_direction"),
        "description": row.get("description"),
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
        "project_id": row["project_id"],
        "project_name": row["project_name"],
        "district": row["district"],
        "price": row["price"],
        "bedrooms": row["bedrooms"],
        "area": float(row["area"]),
        "floor": row["floor"],
        "balcony": row["balcony"],
        "view": row["view"],
        "amenities": row["amenities"] or [],
        "availability": row["availability"],
        "developer": row.get("developer", ""),
        "legal_status": row.get("legal_status", ""),
        "media": media,
        "is_illustration": any(p["is_illustration"] for p in media),
    }


@router.get("/capabilities")
def capabilities(request: Request):
    route = getattr(request.state, 'public_route', None)
    agency = None
    if route:
        with db() as c:
            row = c.execute('SELECT name FROM tenants WHERE id=%s', (route['tenant_id'],)).fetchone()
        agency = {'name': row['name'], 'slug': route['slug']}
    return {
        'agency': agency,
        "customer_ai_enabled": False,
        "consultation_mode": "HUMAN",
        "sales_phone": None,
        "app_name": "HomeMatch",
        "demo_disclaimer": "Thông tin bất động sản cần xác minh trước khi giao dịch",
    }


@router.get("/projects")
@router.get("/catalog/projects")
def list_projects():
    with db() as c:
        rows = c.execute(
            "SELECT p.*, (SELECT count(*) FROM properties u WHERE u.project_id=p.id AND u.published AND NOT u.archived) AS unit_count FROM projects p WHERE p.published AND NOT p.archived ORDER BY p.id"
        ).fetchall()
        covers = resolve_media(c, [[r["cover"]] if r.get("cover") else [] for r in rows])
        return {"projects": [{**r, "cover": cover[0] if cover else None} for r, cover in zip(rows, covers)]}


@router.get("/catalog/filters")
def catalog_filters():
    """Facets from the entire visible inventory, independent of pagination."""
    with db() as c:
        rows = c.execute("""
            SELECT DISTINCT btrim(u.district) AS district
            FROM properties u LEFT JOIN projects p ON p.id=u.project_id
            WHERE u.published AND NOT u.archived
              AND (u.project_id IS NULL OR (p.published AND NOT p.archived))
              AND btrim(u.district) <> ''
            ORDER BY district
        """).fetchall()
        return {"districts": [r["district"] for r in rows]}


@router.get("/properties")
@router.get("/catalog/properties")
def list_units(
    property_type: str | None = Query(None, pattern="^(APARTMENT|HOUSE)$"),
    project_id: str | None = Query(None),
    budget_max: int | None = Query(None),
    bedrooms: int | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    query = """
        SELECT u.*, p.name AS project_name, p.developer
        FROM properties u
        LEFT JOIN projects p ON u.project_id = p.id
        WHERE u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))
    """
    params = []
    if property_type:
        query += " AND u.property_type = %s"
        params.append(property_type)
    if project_id:
        query += " AND u.project_id = %s"
        params.append(project_id)
    if budget_max is not None:
        query += " AND u.price <= %s"
        params.append(budget_max)
    if bedrooms is not None:
        query += " AND u.bedrooms = %s"
        params.append(bedrooms)

    query += " ORDER BY u.id LIMIT %s OFFSET %s"
    params.extend([limit, offset])

    with db() as c:
        rows = c.execute(query, tuple(params)).fetchall()
        count_query = "SELECT count(*) AS total FROM properties u LEFT JOIN projects p ON p.id=u.project_id WHERE u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))"
        count_params = []
        if property_type:
            count_query += " AND u.property_type = %s"
            count_params.append(property_type)
        if project_id:
            count_query += " AND u.project_id = %s"
            count_params.append(project_id)
        if budget_max is not None:
            count_query += " AND u.price <= %s"
            count_params.append(budget_max)
        if bedrooms is not None:
            count_query += " AND u.bedrooms = %s"
            count_params.append(bedrooms)

        total_row = c.execute(count_query, tuple(count_params)).fetchone()
        total = total_row["total"] if total_row else len(rows)

        galleries = resolve_media(c, [r["media"] for r in rows])
        items = [_to_public_unit(r, gallery) for r, gallery in zip(rows, galleries)]
        return {
            "properties": items,
            "items": items,
            "total": total,
            "next_offset": offset + limit if offset + limit < total else None,
        }


@router.get("/catalog/properties/{unit_id}")
@router.get("/properties/{unit_id}")
def get_unit(unit_id: str):
    query = """
        SELECT u.*, p.name AS project_name, p.developer, p.description AS project_description
        FROM properties u
        LEFT JOIN projects p ON u.project_id = p.id
        WHERE u.id = %s AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))
    """
    with db() as c:
        row = c.execute(query, (unit_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy căn hộ yêu cầu.")
        unit = _to_public_unit(row, resolve_media(c, [row["media"]])[0])
        unit["project_description"] = row.get("project_description", "")
        return unit
