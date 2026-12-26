"""Exercise facet visibility SQL without requiring a running PostgreSQL service."""
import sqlite3
from contextlib import contextmanager

from src.api.routes import catalog


def test_filters_use_all_visible_properties(monkeypatch):
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.create_function("btrim", 1, lambda value: value.strip() if value else value)
    connection.executescript("""
        CREATE TABLE projects(id TEXT, published BOOLEAN, archived BOOLEAN);
        CREATE TABLE properties(id TEXT, district TEXT, project_id TEXT, published BOOLEAN, archived BOOLEAN);
        INSERT INTO projects VALUES ('live',1,0),('draft',0,0),('archived',1,1);
        INSERT INTO properties VALUES
          ('a','Quận Cầu Giấy',NULL,1,0),('b','Quận Cầu Giấy',NULL,1,0),
          ('c','Huyện Bình Chánh','live',1,0),('d','Hidden draft',NULL,0,0),
          ('e','Hidden archived',NULL,1,1),('f','Private project','draft',1,0),
          ('g','Archived project','archived',1,0),('h','   ',NULL,1,0),
          ('i','Dangling project','missing',1,0);
    """)

    @contextmanager
    def database():
        yield connection

    monkeypatch.setattr(catalog, "db", database)
    try:
        assert catalog.catalog_filters() == {"districts": ["Huyện Bình Chánh", "Quận Cầu Giấy"]}
    finally:
        connection.close()
