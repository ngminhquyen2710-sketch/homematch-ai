"""Canonical catalog, legacy migration, and cross-service visibility regressions."""
import dataclasses
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from src.core import database
from tests.integration.test_staff_dashboard import env  # noqa: F401


def test_house_without_project_and_unknown_details(env):  # noqa: F811 -- imported pytest fixture
    body = {"id": "NHATOT-1", "property_type": "HOUSE", "title": "Nhà Cầu Giấy", "city": "Hà Nội", "district": "Quận Cầu Giấy", "price": 5_000_000_000, "area": 60, "storeys": 4, "published": True}
    response = env["admin"].post("/api/hm/staff/properties", json=body)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["project_id"] is None and created["floor"] is None
    assert created["bedrooms"] is None and created["availability"] == "UNKNOWN"
    public = env["anonymous"].get("/api/hm/catalog/properties/NHATOT-1").json()
    assert public["city"] == "Hà Nội" and public["storeys"] == 4
    assert env["anonymous"].get("/api/hm/catalog/properties?property_type=APARTMENT").json()["total"] == 0
    from src.agent.tools import eligible
    from src.models.schemas import Profile
    with database.db() as c:
        assert eligible(c, Profile(property_type="HOUSE")) == []  # unknown availability
    created["availability"] = "AVAILABLE"
    from src.models.staff import PropertyWrite
    payload = {k: created[k] for k in PropertyWrite.model_fields}
    updated = env["admin"].put("/api/hm/staff/properties/NHATOT-1", json=payload)
    assert updated.status_code == 200, updated.text
    with database.db() as c:
        assert len(eligible(c, Profile(property_type="HOUSE"))) == 1
        assert eligible(c, Profile(property_type="APARTMENT")) == []
        assert eligible(c, Profile(bedrooms=2)) == []
        assert eligible(c, Profile(min_floor=1)) == []
        assert len(eligible(c, Profile(min_storeys=3))) == 1
    for mutation in ({"property_type": "LAND"}, {"property_type": "OFFICE"}, {"floor": 2}, {"availability": "RENT"}):
        assert env["admin"].post("/api/hm/staff/properties", json={**body, "id": uuid4().hex, **mutation}).status_code == 422


def test_catalog_filters_follow_public_visibility_and_ignore_page_limit(env):  # noqa: F811
    with database.db(write=True) as c:
        c.execute("INSERT INTO projects(id,name,district,developer,legal_status,description,published,archived) VALUES ('PRIVATE','Private','Hidden','','','',false,false), ('ARCHIVED','Archived','Hidden','','','',true,true)")
        for i, district, project_id, published, archived in [
            ("A", "Quận Cầu Giấy", None, True, False),
            ("B", "Quận Cầu Giấy", None, True, False),
            ("C", "Huyện Bình Chánh", None, True, False),
            ("D", "Draft", None, False, False),
            ("E", "Archived", None, False, True),
            ("F", "Private project", "PRIVATE", True, False),
            ("G", "Archived project", "ARCHIVED", True, False),
            ("H", "   ", None, True, False),
        ]:
            c.execute("INSERT INTO properties(id,district,project_id,price,area,published,archived) VALUES (%s,%s,%s,1000000000,45,%s,%s)", (i, district, project_id, published, archived))
    assert env["anonymous"].get("/api/hm/catalog/properties?limit=1").json()["next_offset"] == 1
    response = env["anonymous"].get("/api/hm/catalog/filters")
    assert response.status_code == 200
    assert set(response.json()["districts"]) == {"Quận Cầu Giấy", "Huyện Bình Chánh"}


def test_migrate_legacy_catalog_and_run_twice(monkeypatch):
    original = database.settings
    assert conninfo_to_dict(original.database_url)["dbname"].endswith("_test")
    schema = "merge_" + uuid4().hex
    with psycopg.connect(original.database_url, autocommit=True) as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    scoped = make_conninfo(original.database_url, options="-c search_path=" + schema)
    monkeypatch.setattr(database, "settings", dataclasses.replace(original, database_url=scoped))
    try:
        root = Path("src/core")
        with database.db(write=True) as c:
            c.execute((root / "schema.sql").read_text(encoding="utf-8"), prepare=False)
            for path in sorted((root / "migrations").glob("00[2-5]_*.sql")):
                c.execute(path.read_text(encoding="utf-8"), prepare=False)
            c.execute("INSERT INTO projects(id,name,district,developer,legal_status,description) VALUES ('P','Project','District','Developer','Unknown','Description')")
            c.execute("INSERT INTO units(id,project_id,price,bedrooms,area,floor,availability,published,archived,media) VALUES ('SAME','P',9000000000,2,70,4,'SOLD',false,true,'[]')")
            c.execute("CREATE TABLE apartments(id text PRIMARY KEY,project text,district text,price bigint,bedrooms integer,area_m2 float,floor integer,description text,status text,verified_info json,unverified_info json)")
            c.execute("INSERT INTO apartments VALUES ('SAME','Project','District',3000000000,2,70,4,'Legacy description','available','[]','[]'),('ONLY','Old','District',2000000000,1,40,2,'Only in Sale AI','available','[]','[]')")
            c.execute("ALTER TABLE apartments ADD COLUMN direction text; ALTER TABLE apartments ADD COLUMN amenities json", prepare=False)
            c.execute("UPDATE apartments SET direction='Đông Nam', amenities='[\"hồ bơi\",\"chỗ đậu xe\"]' WHERE id='ONLY'")
            c.execute("CREATE TABLE apartment_embeddings(apartment_id text,model text,text_hash text,vector json,PRIMARY KEY(apartment_id,model))")
            c.execute("INSERT INTO apartment_embeddings VALUES ('SAME','m','hash','[1,2]'),('GONE','m','old','[0]')")
            oid = c.execute("SELECT 'units'::regclass::oid AS oid").fetchone()["oid"]
        database.run_migrations()
        database.run_migrations()
        with database.db() as c:
            assert c.execute("SELECT 'properties'::regclass::oid AS oid").fetchone()["oid"] == oid
            assert c.execute("SELECT to_regclass('units') AS name").fetchone()["name"] is None
            assert c.execute("SELECT to_regclass('apartments') AS name").fetchone()["name"] is None
            same = c.execute("SELECT * FROM properties WHERE id='SAME'").fetchone()
            assert same["price"] == 9_000_000_000 and same["archived"] and not same["published"]
            assert same["description"] == 'Legacy description'
            only = c.execute("SELECT * FROM properties WHERE id='ONLY'").fetchone()
            assert only["archived"] and not only["published"] and only["project_id"] is None
            assert only["balcony"] == "SE" and set(only["amenities"]) == {"pool", "parking"}
            assert c.execute("SELECT count(*) AS n FROM property_embeddings").fetchone()["n"] == 1
            references = {r['name'] for r in c.execute("SELECT conrelid::regclass::text AS name FROM pg_constraint WHERE confrelid='properties'::regclass").fetchall()}
            assert {'recommendation_items', 'feedback', 'conversations', 'property_embeddings'} <= references
    finally:
        with psycopg.connect(original.database_url, autocommit=True) as c:
            c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
