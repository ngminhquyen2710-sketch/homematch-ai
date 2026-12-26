import dataclasses

import cloudinary.api
import pytest
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src import media_manage
from src.core import database
from src.services import media_service as media
from tests.integration import test_staff_dashboard as staff_tests

env = staff_tests.env
project = staff_tests.project
unit = staff_tests.unit


@pytest.fixture
def provider(monkeypatch):
    config = dataclasses.replace(
        media.settings,
        cloudinary_cloud_name="test-cloud",
        cloudinary_api_key="test-key",
        cloudinary_api_secret="test-secret",
        cloudinary_prefix="test-media",
    )
    monkeypatch.setattr(media, "settings", config)
    monkeypatch.setattr(media_manage, "settings", config)
    assets = {}

    def get(public_id, **kwargs):
        if public_id not in assets:
            raise cloudinary.api.NotFound("not found")
        return assets[public_id]

    def upload(file, public_id, **kwargs):
        assets[public_id] = {
            "public_id": public_id,
            "asset_id": "provider-" + public_id,
            "version": 123,
            "resource_type": "image",
            "type": "upload",
            "format": "jpg",
            "width": 1200,
            "height": 800,
            "bytes": 1000,
        }
        return assets[public_id]

    def destroy(public_id, **kwargs):
        assets.pop(public_id, None)
        return {"result": "ok"}

    monkeypatch.setattr(
        cloudinary.api,
        "upload_preset",
        lambda *a, **k: {"unsigned": False, "settings": {"allowed_formats": ["jpg", "png", "webp"]}},
    )
    monkeypatch.setattr(cloudinary.api, "resource", get)
    monkeypatch.setattr(cloudinary.uploader, "upload", upload)
    monkeypatch.setattr(cloudinary.uploader, "destroy", destroy)
    return assets, upload


def upload(env, provider):
    result = env["admin"].post("/api/hm/staff/media/uploads", json={})
    assert result.status_code == 201, result.text
    intent = result.json()
    provider[1]("fake.jpg", intent["params"]["public_id"])
    response = env["admin"].post(f"/api/hm/staff/media/uploads/{intent['id']}/complete", json={})
    assert response.status_code == 200, response.text
    return response.json(), intent


def photo(asset):
    return {"asset_id": asset["asset_id"], "alt": "Living room", "caption": "Sunlit", "is_illustration": False}


def test_upload_permissions_idempotency_and_gallery(env, provider):
    root = "/api/hm/staff/media"
    assert env["anonymous"].post(root + "/uploads", json={}).status_code == 401
    assert env["sale_a"].post(root + "/uploads", json={}).status_code == 403
    assert env["sale_a"].get(root).status_code == 403
    asset, intent = upload(env, provider)
    assert "test-secret" not in str(intent)
    assert intent["params"]["overwrite"] == "false"
    repeat = env["admin"].post(f"{root}/uploads/{intent['id']}/complete", json={})
    assert repeat.json() == asset
    assert len(env["admin"].get(root).json()["items"]) == 1
    a = env["admin"]
    assert a.post("/api/hm/staff/projects", json={**project(), "cover": photo(asset)}).status_code == 201
    response = a.post("/api/hm/staff/properties", json={**unit(), "media": [photo(asset)]})
    assert response.status_code == 201, response.text
    saved = response.json()
    shown = env["anonymous"].get("/api/hm/catalog/properties/PX-01").json()
    assert shown["media"][0]["path"].startswith("https://res.cloudinary.com/test-cloud/")
    assert shown["media"][0]["caption"] == "Sunlit" and shown["is_illustration"] is False
    assert (
        env["anonymous"].get("/api/hm/catalog/projects").json()["projects"][0]["cover"]["asset_id"] == asset["asset_id"]
    )
    stale = a.put("/api/hm/staff/properties/PX-01", json={**saved, "version": 0})
    assert stale.status_code == 409
    bad = a.put("/api/hm/staff/properties/PX-01", json={**saved, "media": [{**photo(asset), "asset_id": "forged"}]})
    assert bad.status_code == 422
    assert env["anonymous"].get("/api/hm/catalog/properties/PX-01").json()["media"] == shown["media"]
    assert a.put("/api/hm/staff/properties/PX-01", json={**saved, "media": []}).status_code == 200
    assert env["anonymous"].get("/api/hm/catalog/properties/PX-01").json()["media"] == []


def test_completion_rejects_invalid_upload_and_recovers(env, provider):
    a = env["admin"]
    intent = a.post("/api/hm/staff/media/uploads", json={}).json()
    path = f"/api/hm/staff/media/uploads/{intent['id']}/complete"
    assert a.post(path, json={"secure_url": "https://example.com/fake.jpg"}).status_code == 404
    data = provider[1]("fake", intent["params"]["public_id"])
    data["bytes"] = media.MAX_BYTES + 1
    assert a.post(path, json={}).status_code == 422
    assert a.get("/api/hm/staff/media").json()["items"] == []
    data["bytes"] = 1000
    assert a.post(path, json={}).status_code == 200


def test_media_batch_hides_unpublished_and_archived_units(env, provider):
    asset, _ = upload(env, provider)
    a = env["admin"]
    a.post("/api/hm/staff/projects", json=project())
    saved = a.post("/api/hm/staff/properties", json={**unit(), "media": [photo(asset)]}).json()
    path = "/api/hm/catalog/media?ids=PX-01,missing"
    shown = env["anonymous"].get(path).json()["items"]
    assert shown[0]["media"][0]["asset_id"] == asset["asset_id"] and shown[1]["media"] == []
    a.put("/api/hm/staff/properties/PX-01", json={**saved, "published": False})
    assert env["anonymous"].get(path).json()["items"][0]["media"] == []


def age_uploads():
    with database.db(write=True) as c:
        c.execute("UPDATE media_uploads SET created_at=now()-interval '10 days',expires_at=now()-interval '9 days'")
        c.execute("UPDATE media_assets SET last_used_at=now()-interval '10 days'")


def test_cleanup_preserves_shared_and_snapshot_references_and_retries(env, provider, monkeypatch):
    shared, _ = upload(env, provider)
    orphan, orphan_intent = upload(env, provider)
    retained, _ = upload(env, provider)
    a = env["admin"]
    a.post("/api/hm/staff/projects", json={**project(), "cover": photo(shared)})
    a.post("/api/hm/staff/properties", json={**unit(), "media": [photo(shared)]})
    with database.db(write=True) as c:
        c.execute(
            "INSERT INTO audit_events(actor,action,detail) VALUES ('test','RELEASED',%s)",
            (Jsonb({"snapshot": {"items": [{"media": [photo(retained)]}]}}),),
        )
    age_uploads()
    assert media.cleanup()["candidates"] == [orphan["asset_id"]]
    original = cloudinary.uploader.destroy
    monkeypatch.setattr(cloudinary.uploader, "destroy", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert media.cleanup(True)["failed"] == [orphan["asset_id"]]
    with database.db() as c:
        with pytest.raises(HTTPException):
            media.validate_references(c, [photo(orphan)])
    monkeypatch.setattr(cloudinary.uploader, "destroy", original)
    assert media.cleanup(True)["deleted"] == [orphan["asset_id"]]
    assert orphan_intent["params"]["public_id"] not in provider[0]
    assert len(a.get("/api/hm/staff/media").json()["items"]) == 2


def test_import_preserves_legacy_galleries_and_is_replay_safe(env, provider, tmp_path, monkeypatch):
    for i in range(101):
        (tmp_path / f"{i}.jpg").write_bytes(f"fake-photo-{i}".encode())
    a = env["admin"]
    a.post("/api/hm/staff/projects", json=project("P1"))
    for i in range(1, 4):
        a.post("/api/hm/staff/properties", json={**unit(), "id": f"P1-0{i}", "project_id": "P1"})
    with database.db(write=True) as c:
        c.execute("UPDATE properties SET media=NULL WHERE id='P1-01'")
        c.execute("UPDATE properties SET media=%s WHERE id='P1-02'", (Jsonb([{"asset": 9, "alt": "Original"}]),))
        old = c.execute("SELECT * FROM properties WHERE id='P1-01'").fetchone()
    assert (
        a.put(
            "/api/hm/staff/properties/P1-01",
            json={**old, "area": float(old["area"]), "media": [], "archived": True, "published": False},
        ).status_code
        == 409
    )
    assert media_manage.import_legacy(tmp_path)["units_to_convert"] == 2
    assert not provider[0]
    register = media.register_asset

    def fail_after_upload(c, intent, resource, legacy_asset=None, checksum=None):
        saved = register(c, intent, resource, legacy_asset, checksum)
        if legacy_asset == 2:
            raise RuntimeError("Simulated lost registration transaction")
        return saved

    monkeypatch.setattr(media, "register_asset", fail_after_upload)
    with pytest.raises(RuntimeError):
        media_manage.import_legacy(tmp_path, True)
    assert len(provider[0]) == 3
    with database.db() as c:
        assert c.execute("SELECT media FROM properties WHERE id='P1-01'").fetchone()["media"] is None
        assert c.execute("SELECT count(*) AS n FROM media_assets").fetchone()["n"] == 2
    monkeypatch.setattr(media, "register_asset", register)
    assert media_manage.import_legacy(tmp_path, True)["applied"]
    with database.db() as c:
        rows = c.execute("SELECT * FROM properties ORDER BY id").fetchall()
        assert len(rows[0]["media"]) == 4
        assert rows[1]["media"][0]["alt"] == "Original"
        assert rows[2]["media"] == []
        versions = [r["version"] for r in rows]
    assert media_manage.import_legacy(tmp_path, True)["assets_to_upload"] == 0
    with database.db() as c:
        assert [r["version"] for r in c.execute("SELECT version FROM properties ORDER BY id").fetchall()] == versions
        assert c.execute("SELECT count(*) AS n FROM media_assets").fetchone()["n"] == 101
    assert len(provider[0]) == 101
    with database.db(write=True) as c:
        c.execute("UPDATE projects SET cover=NULL,version=version+1 WHERE id='P1'")
    assert media_manage.import_legacy(tmp_path, True)["project_covers"] == 0
    with database.db() as c:
        assert c.execute("SELECT cover FROM projects WHERE id='P1'").fetchone()["cover"] is None


def test_stale_upload_environment_and_abandoned_intent_cleanup(env, provider, monkeypatch):
    a = env["admin"]
    intent = a.post("/api/hm/staff/media/uploads", json={}).json()
    provider[1]("fake", intent["params"]["public_id"])
    original_config = media.settings
    monkeypatch.setattr(media, "settings", dataclasses.replace(original_config, cloudinary_cloud_name="another-cloud"))
    assert a.post(f"/api/hm/staff/media/uploads/{intent['id']}/complete", json={}).status_code == 409
    monkeypatch.setattr(media, "settings", original_config)
    assert media.cleanup(True)["candidates"] == []
    age_uploads()
    assert media.cleanup(True)["deleted"] == [intent["id"]]
    assert a.post(f"/api/hm/staff/media/uploads/{intent['id']}/complete", json={}).status_code == 404
    assert not provider[0]


# Original provider-fake media checks must never target a shared application DB.
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: E402,F401


@pytest.fixture(autouse=True)
def isolated_media_database(pilot_database, monkeypatch):  # noqa: F811
    selected = dataclasses.replace(database.settings, database_url=pilot_database.migration_url,
                                   migration_database_url='', tenant_enforcement=False)
    monkeypatch.setattr(database, 'settings', selected)
