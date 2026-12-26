"""Versioned customer contracts over the canonical tenant catalog."""

from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core.tenant_context import current_tenant
from src.models.public_api import Candidate, PropertyInput, SearchResult
from src.models.search_contract import assess, facts
from src.services import entitlement_service as entitlements
from src.services import job_service as jobs


def require(c, capability):
    try:
        return entitlements.require(c, capability)
    except entitlements.CapabilityDeniedError as exc:
        raise HTTPException(403, exc.reason) from None


def authority(c):
    ctx = current_tenant()
    if ctx.job_id:
        if not c.execute("SELECT tenant_job_write_fence() AS valid").fetchone()["valid"]:
            raise HTTPException(403, "WORKER_LEASE_EXPIRED")
        if not jobs.fresh_authority(c, ctx):
            raise HTTPException(403, "AUTHORITY_CHANGED")
        return
    c.execute("SELECT id FROM tenants WHERE id=%s FOR SHARE", (ctx.tenant_id,))
    if ctx.kind == "API":
        c.execute("SELECT id FROM api_credentials WHERE id=%s FOR SHARE", (ctx.api_credential_id,))
    if not jobs.fresh_authority(c, ctx):
        raise HTTPException(403, "AUTHORITY_CHANGED")


def queue_room(c, additional=1):
    n = c.execute("SELECT commercial_queue_size() AS n").fetchone()["n"]
    if n + additional > 100:
        raise HTTPException(429, "TENANT_QUEUE_FULL", headers={"Retry-After": "5"})


def inventory_version(c):
    return c.execute("SELECT inventory_version FROM tenants WHERE id=%s", (current_tenant().tenant_id,)).fetchone()[
        "inventory_version"
    ]


def projection(row, version):
    media = (row.get("source_payload") or {}).get("customer_media_urls", [])
    data = PropertyInput(
        property_type=row["property_type"],
        title=row["title"],
        city=row["city"],
        district=row["district"],
        price_vnd=row["price"],
        area_m2=float(row["area"]),
        bedrooms=row["bedrooms"],
        floor=row["floor"],
        storeys=row["storeys"],
        direction=row["entrance_direction"] if row["property_type"] == "HOUSE" else row["balcony"],
        amenities=row["amenities"],
        description=row["description"] or "",
        available=row["availability"] == "AVAILABLE" and not row["archived"],
        published=row["published"],
        customer_media_urls=media,
    )
    return {
        "external_id": row["external_id"],
        "version": row["version"],
        "inventory_version": version,
        "property": data.model_dump(mode="json"),
    }


def upsert(c, external_id, body, *, imported=False):
    authority(c)
    require(c, "LISTINGS")
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-catalog:'||%s,0))", (str(current_tenant().tenant_id),))
    old = c.execute(
        "SELECT p.*,r.external_id FROM property_external_refs r JOIN properties p ON p.id=r.property_id WHERE r.external_id=%s FOR UPDATE OF p",
        (external_id,),
    ).fetchone()
    if (
        old
        and not old["archived"]
        and projection(old, inventory_version(c))["property"]
        == body.model_copy(update={"expected_version": None}).model_dump(mode="json")
    ):
        return projection(old, inventory_version(c))
    if old and body.expected_version != old["version"]:
        raise HTTPException(409, "PROPERTY_VERSION_CONFLICT")
    if not old and body.expected_version is not None:
        raise HTTPException(409, "PROPERTY_CREATE_VERSION_CONFLICT")
    queue_room(c)
    identifier = old["id"] if old else "api_" + uuid4().hex
    values = (
        body.property_type,
        body.title,
        body.city,
        body.district,
        body.price_vnd,
        body.area_m2,
        body.bedrooms,
        body.floor,
        body.storeys,
        body.direction if body.property_type == "HOUSE" else None,
        body.direction if body.property_type == "APARTMENT" else None,
        Jsonb(body.amenities) if body.amenities is not None else None,
        body.description,
        "AVAILABLE" if body.available else "UNKNOWN",
        False if imported else body.published,
        False,
        Jsonb({"customer_media_urls": [str(u) for u in body.customer_media_urls]}),
    )
    columns = "property_type,title,city,district,price,area,bedrooms,floor,storeys,entrance_direction,balcony,amenities,description,availability,published,archived,source_payload"
    if old:
        c.execute(
            "UPDATE properties SET "
            + ",".join(name + "=%s" for name in columns.split(","))
            + ",version=version+1 WHERE id=%s",
            (*values, identifier),
        )
    else:
        c.execute(
            "INSERT INTO properties(id," + columns + ",media) VALUES (%s," + ",".join(["%s"] * len(values)) + ",'[]')",
            (identifier, *values),
        )
        c.execute(
            "INSERT INTO property_external_refs VALUES (%s,%s,%s)",
            (current_tenant().tenant_id, external_id, identifier),
        )
    c.execute("SELECT commercial_inventory_changed(%s)", (identifier,))
    row = c.execute(
        "SELECT p.*,r.external_id FROM properties p JOIN property_external_refs r ON r.property_id=p.id WHERE p.id=%s",
        (identifier,),
    ).fetchone()
    jobs.enqueue(
        c,
        "INDEX",
        {"property_id": identifier, "version": row["version"]},
        f"index:{identifier}:{row['version']}:{inventory_version(c)}",
    )
    return projection(row, inventory_version(c))


def disable(c, external_id):
    authority(c)
    require(c, "LISTINGS")
    row = c.execute(
        "SELECT p.* FROM properties p JOIN property_external_refs r ON r.property_id=p.id WHERE r.external_id=%s FOR UPDATE OF p",
        (external_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "PROPERTY_NOT_FOUND")
    if not row["archived"]:
        c.execute(
            "UPDATE properties SET archived=true,published=false,availability='UNKNOWN',version=version+1 WHERE id=%s",
            (row["id"],),
        )
        c.execute("SELECT commercial_inventory_changed(%s)", (row["id"],))
    return {"external_id": external_id, "disabled": True, "inventory_version": inventory_version(c)}


def listing(c, cursor="", limit=25):
    require(c, "READ")
    rows = c.execute(
        "SELECT p.*,r.external_id FROM properties p JOIN property_external_refs r ON r.property_id=p.id WHERE r.external_id>%s ORDER BY r.external_id LIMIT %s",
        (cursor, limit + 1),
    ).fetchall()
    version = inventory_version(c)
    return {
        "items": [projection(r, version) for r in rows[:limit]],
        "next_cursor": rows[limit - 1]["external_id"] if len(rows) > limit else None,
        "inventory_version": version,
    }


def search(c, criteria, limit=3, *, include_legacy=False):
    require(c, "READ")
    query = ("SELECT p.*,coalesce(r.external_id,p.id) AS external_id FROM properties p LEFT JOIN property_external_refs r ON r.property_id=p.id "
             if include_legacy else "SELECT p.*,r.external_id FROM properties p JOIN property_external_refs r ON r.property_id=p.id ")
    rows = c.execute(query + "WHERE p.published AND NOT p.archived AND p.availability='AVAILABLE' ORDER BY external_id LIMIT 1000").fetchall()
    candidates = []
    for row in rows:
        result = assess(row, criteria)
        if not result["eligible"]:
            continue
        values = facts(row)
        public_facts = {
            key: values[key]
            for key in (
                "price",
                "area",
                "bedrooms",
                "floor",
                "storeys",
                "district",
                "city",
                "property_type",
                "direction",
                "amenities",
            )
        }
        candidates.append(
            Candidate(
                external_id=row["external_id"],
                property_version=row["version"],
                facts=public_facts,
                hard_evidence=result["hard"],
                soft_evidence=result["soft"],
                soft_score=result["soft_score"],
            )
        )
    candidates.sort(key=lambda item: (-item.soft_score, item.external_id))
    return SearchResult(
        inventory_version=inventory_version(c),
        criteria=criteria,
        no_match=not candidates,
        candidates=candidates[:limit],
        unresolved_hard=criteria.unresolved_hard,
    ).model_dump(mode="json")
