"""Explicit one-off cleanup of the previously archived demo catalog."""

from src.core.database import audit
from src.services.inventory_service import invalidate_inventory

MOCK_IDS = [f"APT{i:03d}" for i in range(1, 61)]
MOCK_PROJECTS = {
    "CPR-NB": "Celesta Park Residence", "CPR-Q7": "Celesta Park Residence",
    "MGC-BT": "Metropole Garden City", "MGC-Q2": "Metropole Garden City",
    "SRH-Q9": "Saigon Riverside Heights", "SRH-TD": "Saigon Riverside Heights",
}


def purge_mock_catalog(c, apply=False):
    """Caller owns a locked transaction. Default is inspection without changes."""
    projects = c.execute("SELECT * FROM projects WHERE id=ANY(%s) FOR UPDATE", (list(MOCK_PROJECTS),)).fetchall()
    properties = c.execute("SELECT * FROM properties WHERE id=ANY(%s) FOR UPDATE", (MOCK_IDS,)).fetchall()
    for row in projects:
        if row["name"] != MOCK_PROJECTS[row["id"]] or not row["archived"] or row["published"] or row["cover"]:
            raise ValueError(f"Project {row['id']} no longer matches an archived, media-free mock")
    for row in properties:
        expected = MOCK_PROJECTS.get(row["project_id"])
        title_ok = row["title"] in ({expected, f"{expected} · {row['id']}"} if expected else set(MOCK_PROJECTS.values()))
        if (not row["archived"] or row["published"] or row["property_type"] != "APARTMENT"
                or row["source_provider"] or row["source_listing_id"] or row["source_payload"]
                or row["media"] or not title_ok):
            raise ValueError(f"Property {row['id']} no longer matches an archived, media-free mock")
    ids = [r["id"] for r in properties]
    project_ids = [r["id"] for r in projects]
    extra = c.execute("SELECT id FROM properties WHERE project_id=ANY(%s) AND NOT (id=ANY(%s))", (project_ids, ids)).fetchall()
    if extra:
        raise ValueError("A mock project has other properties; cleanup refused")
    report = {"apply": apply, "property_ids": ids, "project_ids": project_ids}
    if not apply or not (ids or project_ids):
        return report
    # Preserve conversations, feedback text, accounts and audit history. Remove
    # only FK links/derived recommendation rows that cannot outlive a property.
    invalidate_inventory(c, "operator", "mock_catalog", "known-demo-catalog")
    c.execute("UPDATE conversations SET entry_unit_id=NULL WHERE entry_unit_id=ANY(%s)", (ids,))
    c.execute("UPDATE feedback SET unit_id=NULL WHERE unit_id=ANY(%s)", (ids,))
    c.execute("DELETE FROM recommendation_items WHERE unit_id=ANY(%s)", (ids,))
    # Financial rows cascade from recommendation_items; embeddings from properties.
    # Any unexpected foreign key aborts the entire transaction.
    c.execute("DELETE FROM properties WHERE id=ANY(%s)", (ids,))
    c.execute("DELETE FROM projects WHERE id=ANY(%s)", (project_ids,))
    audit(c, None, "operator", "MOCK_CATALOG_PURGED", report)
    return report
