import dataclasses

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.media_manage import legacy_gallery
from src.models.staff import Photo, PropertyWrite
from src.services import media_service as media


def resource(**overrides):
    return {
        "public_id": "homematch/test",
        "asset_id": "provider-test",
        "version": 123,
        "resource_type": "image",
        "type": "upload",
        "format": "jpg",
        "width": 1200,
        "height": 800,
        "bytes": 1000,
        **overrides,
    }


@pytest.mark.parametrize(
    "override",
    [
        {"public_id": "other"},
        {"format": "svg"},
        {"resource_type": "raw"},
        {"bytes": media.MAX_BYTES + 1},
        {"bytes": 0},
        {"width": 0},
        {"width": 100000},
        {"type": "authenticated"},
        {"version": 0},
    ],
)
def test_invalid_provider_metadata_is_rejected(override):
    with pytest.raises(HTTPException) as exc:
        media.validate_resource(resource(**override), "homematch/test")
    assert exc.value.status_code == 422


def test_canonical_url_ignores_untrusted_url():
    asset = {**resource(), "cloud_name": "test-cloud", "secure_url": "https://untrusted.example/photo"}
    url = media.delivery_url(asset, 640)
    assert url.startswith("https://res.cloudinary.com/test-cloud/image/upload/")
    assert "w_640" in url and "f_auto" in url and "q_auto" in url
    assert "/v123/homematch/test.jpg" in url


def test_photo_schema_rejects_old_asset_and_arbitrary_url():
    with pytest.raises(ValidationError):
        Photo.model_validate({"asset": 4, "alt": "Living room"})
    with pytest.raises(ValidationError):
        Photo.model_validate({"asset_id": "verified", "alt": "Living room", "url": "https://example.com"})
    assert Photo(asset_id="verified", alt="Living room").is_illustration
    assert PropertyWrite.model_fields["media"].default_factory() == []


def test_legacy_null_mapping_preserves_selection_and_empty_gallery():
    row = {"id": "P2-01", "project_name": "Project", "media": None}
    assert [p["asset"] for p in legacy_gallery(row)] == [26, 27, 28, 29]
    assert legacy_gallery({**row, "media": []}) == []
    photos = [{"asset": 100, "alt": "Balcony"}, {"asset": 0, "alt": "Kitchen"}]
    assert legacy_gallery({**row, "media": photos}) == photos
    assert legacy_gallery({**row, "id": "CUSTOM"})[0]["asset"] == 1


def test_provider_errors_do_not_expose_credentials(monkeypatch):
    monkeypatch.setattr(
        media,
        "settings",
        dataclasses.replace(
            media.settings,
            cloudinary_cloud_name="test",
            cloudinary_api_key="test-key",
            cloudinary_api_secret="secret-test",
        ),
    )

    def fail(**kwargs):
        raise RuntimeError("secret-test")

    with pytest.raises(HTTPException) as exc:
        media.provider_call(fail)
    assert exc.value.status_code == 502
    assert "secret-test" not in str(exc.value.detail)


def test_preset_requires_signed_restricted_originals(monkeypatch):
    preset = {"unsigned": False, "settings": {"allowed_formats": ["jpg", "png", "webp"]}}
    monkeypatch.setattr(media, "provider_call", lambda *args, **kwargs: preset)
    media.check_preset()
    for bad in [
        {"unsigned": True},
        {"settings": {"allowed_formats": ["svg"]}},
        {"settings": {"allowed_formats": ["jpg"], "transformation": "w_100"}},
    ]:
        preset.update(bad)
        with pytest.raises(HTTPException):
            media.check_preset()
