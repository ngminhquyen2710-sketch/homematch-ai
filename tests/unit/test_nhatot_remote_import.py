import copy

import pytest
from PIL import Image

from scripts import import_remote_nhatot as importer


def plan_fixture(tmp_path):
    folder = tmp_path / "homematch" / "123"
    folder.mkdir(parents=True)
    Image.new("RGB", (10, 10)).save(folder / "001.jpg")
    return [{"property": {"id": "123", "price": 3000000000, "area": 55, "description": "Bán căn hộ chung cư", "source_provider": "nhatot", "source_listing_id": "123", "source_payload": {"raw": {"id": "123"}}}, "images": ["homematch/123/001.jpg"]}]


@pytest.mark.parametrize("change", [{"published": True}, {"availability": "AVAILABLE"}, {"description": "Bán căn hộ đang cho thuê"}, {"description": "Bán lô đất"}])
def test_rejects_visible_or_out_of_scope_plan(tmp_path, change):
    plan = plan_fixture(tmp_path)
    plan[0]["property"].update(change)
    with pytest.raises(ValueError):
        importer.validate_plan(plan, tmp_path)


def test_unknown_facts_and_bundle_guard(tmp_path):
    plan = plan_fixture(tmp_path)
    bodies = importer.validate_plan(plan, tmp_path)
    assert bodies[0][0]["floor"] is None
    assert bodies[0][0]["bedrooms"] is None
    plan[0]["images"] = ["../outside.jpg"]
    with pytest.raises(ValueError, match="outside"):
        importer.validate_plan(plan, tmp_path)


class Api:
    def __init__(self):
        self.row = None
        self.writes = []

    def call(self, path, method="GET", body=None):
        if method == "GET":
            return {"items": [copy.deepcopy(self.row)] if self.row else []}
        self.writes.append(method)
        self.row = {**copy.deepcopy(body), "version": body["version"] + 1, "media_view": [{"thumbnail": "https://res.cloudinary.com/demo/image.jpg"} for _ in body["media"]]}
        return self.row


def test_resume_does_not_duplicate_and_refuses_human_edits(tmp_path, monkeypatch):
    properties = importer.validate_plan(plan_fixture(tmp_path), tmp_path)
    api = Api()
    monkeypatch.setattr(importer, "upload_photo", lambda *args: {"asset_id": "asset1"})
    monkeypatch.setattr(importer.requests, "head", lambda *args, **kwargs: type("Response", (), {"ok": True, "headers": {"Content-Type": "image/jpeg"}})())
    for _ in range(2):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None)
    assert api.writes == ["POST"]
    assert api.row["media"][0]["is_illustration"] is False
    api.row["price"] = 4000000000
    with pytest.raises(ValueError, match="refusing overwrite"):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None)
    assert api.writes == ["POST"]


def test_uploaded_intent_reconciles_without_second_transfer(tmp_path, monkeypatch):
    checkpoint = {"photos": {"123:checksum": {"intent_id": "intent1"}}}
    calls = []

    class MediaApi:
        def call(self, path, method, body):
            calls.append(path)
            return {"asset_id": "asset1"}

    monkeypatch.setattr(importer.requests, "post", lambda *args, **kwargs: pytest.fail("Unexpected second upload"))
    photo = {"listing_id": "123", "checksum": "checksum"}
    for _ in range(2):
        assert importer.upload_photo(MediaApi(), tmp_path, photo, checkpoint, lambda: None)["asset_id"] == "asset1"
    assert calls == ["/staff/media/uploads/intent1/complete"]


def test_provider_failure_does_not_create_empty_draft(tmp_path, monkeypatch):
    properties = importer.validate_plan(plan_fixture(tmp_path), tmp_path)
    api = Api()

    def fail(*args):
        raise importer.ApiError(503, "Invalid provider configuration")

    monkeypatch.setattr(importer, "upload_photo", fail)
    with pytest.raises(importer.ApiError):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None)
    assert api.writes == []


def test_publication_is_explicit_and_idempotent(tmp_path, monkeypatch):
    properties = importer.validate_plan(plan_fixture(tmp_path), tmp_path)
    api = Api()
    monkeypatch.setattr(importer, "upload_photo", lambda *args: {"asset_id": "asset1"})
    monkeypatch.setattr(importer.requests, "head", lambda *args, **kwargs: type("Response", (), {"ok": True, "headers": {"Content-Type": "image/jpeg"}})())
    importer.import_plan(api, properties, tmp_path, {}, lambda: None)
    assert not api.row["published"]
    for _ in range(2):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None, publish=True)
    assert api.writes == ["POST", "PUT"]
    assert api.row["published"] and api.row["availability"] == "AVAILABLE"
    api.row["availability"] = "HELD"
    with pytest.raises(ValueError, match="unexpected publication"):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None, publish=True)
    assert api.writes == ["POST", "PUT"]


def test_failed_delivery_cannot_publish(tmp_path, monkeypatch):
    properties = importer.validate_plan(plan_fixture(tmp_path), tmp_path)
    api = Api()
    monkeypatch.setattr(importer, "upload_photo", lambda *args: {"asset_id": "asset1"})
    monkeypatch.setattr(importer.requests, "head", lambda *args, **kwargs: type("Response", (), {"ok": False})())
    with pytest.raises(ValueError, match="delivery verification"):
        importer.import_plan(api, properties, tmp_path, {}, lambda: None, publish=True)
    assert api.row["published"] is False


def test_reviewed_abbreviation_and_missing_photos_do_not_bypass_rent_or_land(tmp_path):
    plan = plan_fixture(tmp_path)
    plan[0]["images"] = []
    plan[0]["no_images_reason"] = "No source bundle exists"
    plan[0]["scope_review"] = {"residential_sale": True, "reason": "One apartment and explicit total sale price in source"}
    plan[0]["property"]["description"] = "CCMN 2PN, giá 3 tỷ"
    assert importer.validate_plan(plan, tmp_path)[0][1] == []
    for text in ("CCMN cho thuê giá 3 tỷ", "Bán đất giá 3 tỷ"):
        plan[0]["property"]["description"] = text
        with pytest.raises(ValueError, match="scope"):
            importer.validate_plan(plan, tmp_path)


def test_hourly_quota_waits_without_duplicating_transfer(tmp_path, monkeypatch):
    photo = importer.validate_plan(plan_fixture(tmp_path), tmp_path)[0][1][0]
    checkpoint = {"photos": {}}
    uploads, waits = [], []

    class QuotaApi:
        attempts = 0

        def call(self, path, method, body):
            if path == "/staff/media/uploads":
                self.attempts += 1
                if self.attempts == 1:
                    raise importer.ApiError(429, "Hourly quota")
                return {"id": "intent1", "upload_url": "https://api.cloudinary.com/v1_1/demo/image/upload", "params": {}}
            assert path == "/staff/media/uploads/intent1/complete"
            return {"asset_id": "asset1"}

    monkeypatch.setattr(importer.time, "sleep", lambda duration: waits.append(duration))

    def transfer(*args, **kwargs):
        uploads.append(True)
        return type("Response", (), {"ok": True})()

    monkeypatch.setattr(importer.requests, "post", transfer)
    assert importer.upload_photo(QuotaApi(), tmp_path, photo, checkpoint, lambda: None, wait_for_quota=True)["asset_id"] == "asset1"
    assert waits == [30] and uploads == [True]
    assert "quota_wait_started" not in checkpoint


@pytest.mark.parametrize("method,expected_attempts", [("GET", 3), ("POST", 1), ("PUT", 1)])
def test_admin_reads_retry_transport_failures_but_writes_do_not(monkeypatch, method, expected_attempts):
    from scripts import import_remote_nhatot_media as media

    api = media.AdminApi("https://example.invalid")
    attempts, waits = [], []

    def request(*args, **kwargs):
        attempts.append(args[0])
        if len(attempts) < 3:
            raise media.requests.ReadTimeout("transport timeout")
        return type("Response", (), {"ok": True, "status_code": 200, "json": lambda self: {"items": []}})()

    monkeypatch.setattr(api.session, "request", request)
    monkeypatch.setattr(media.time, "sleep", lambda seconds: waits.append(seconds))
    if method == "GET":
        assert api.call("/staff/properties", method)["items"] == []
        assert waits == [1, 2]
    else:
        with pytest.raises(media.requests.ReadTimeout):
            api.call("/staff/properties", method, {})
        assert waits == []
    assert len(attempts) == expected_attempts


def test_published_unchanged_gallery_does_not_repeat_cdn_checks(tmp_path, monkeypatch):
    properties = importer.validate_plan(plan_fixture(tmp_path), tmp_path)
    api = Api()
    monkeypatch.setattr(importer, "upload_photo", lambda *args: {"asset_id": "asset1"})
    monkeypatch.setattr(importer.requests, "head", lambda *args, **kwargs: type("Response", (), {"ok": True, "headers": {"Content-Type": "image/jpeg"}})())
    importer.import_plan(api, properties, tmp_path, {}, lambda: None, publish=True)
    monkeypatch.setattr(importer.requests, "head", lambda *args, **kwargs: pytest.fail("Repeated delivery check for unchanged published gallery"))
    importer.import_plan(api, properties, tmp_path, {}, lambda: None, publish=True)
    assert api.writes == ["POST", "PUT"]


def test_delivery_read_timeout_recovers_without_publishing_early(monkeypatch):
    calls, waits = [], []

    def head(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise importer.requests.ReadTimeout("delivery timeout")
        return type("Response", (), {"ok": True, "headers": {"Content-Type": "image/jpeg"}})()

    monkeypatch.setattr(importer.requests, "head", head)
    monkeypatch.setattr(importer.time, "sleep", lambda seconds: waits.append(seconds))
    importer.verify_delivery({"thumbnail": "https://res.cloudinary.com/demo/image.jpg"})
    assert len(calls) == 2 and waits == [1]


@pytest.mark.parametrize("method", ["GET", "POST", "PUT"])
def test_known_minute_limit_waits_before_retrying_rejected_request(monkeypatch, method):
    from scripts import import_remote_nhatot_media as media

    api = media.AdminApi("https://example.invalid")
    responses = [
        type("Response", (), {"ok": False, "status_code": 429, "json": lambda self: {"detail": "Vui l\u00f2ng th\u1eed l\u1ea1i sau m\u1ed9t ph\u00fat."}})(),
        type("Response", (), {"ok": True, "status_code": 200, "json": lambda self: {"saved": True}})(),
    ]
    waits = []
    monkeypatch.setattr(api.session, "request", lambda *args, **kwargs: responses.pop(0))
    monkeypatch.setattr(media.time, "sleep", waits.append)
    assert api.call("/staff/properties", method, {}) == {"saved": True}
    assert waits == [60]


def test_other_rate_limit_is_left_to_caller(monkeypatch):
    from scripts import import_remote_nhatot_media as media

    api = media.AdminApi("https://example.invalid")
    response = type("Response", (), {"ok": False, "status_code": 429, "json": lambda self: {"detail": "Hourly quota"}})()
    monkeypatch.setattr(api.session, "request", lambda *args, **kwargs: response)
    monkeypatch.setattr(media.time, "sleep", lambda seconds: pytest.fail("Unexpected retry"))
    with pytest.raises(media.ApiError):
        api.call("/staff/media/uploads", "POST", {})
