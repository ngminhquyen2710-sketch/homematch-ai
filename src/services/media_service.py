"""Verified Cloudinary assets. Provider calls must stay outside write transactions."""

import re
import time
from uuid import uuid4

import cloudinary.api
import cloudinary.uploader
import cloudinary.utils
from fastapi import HTTPException

from src.core.config import settings
from src.core.database import audit, db
from src.core.tenant_context import current_tenant

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
FORMATS = {"jpg", "png", "webp"}


def provider_options():
    if not all((settings.cloudinary_cloud_name, settings.cloudinary_api_key, settings.cloudinary_api_secret)):
        raise HTTPException(503, "Chưa cấu hình dịch vụ ảnh. Liên hệ quản trị hệ thống.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", settings.cloudinary_cloud_name):
        raise HTTPException(503, "Cấu hình dịch vụ ảnh không hợp lệ.")
    if not re.fullmatch(r"[A-Za-z0-9_/-]+", settings.cloudinary_prefix):
        raise HTTPException(503, "Cấu hình thư mục ảnh không hợp lệ.")
    return dict(
        cloud_name=settings.cloudinary_cloud_name,
        api_key=settings.cloudinary_api_key,
        api_secret=settings.cloudinary_api_secret,
        secure=True,
        timeout=20,
    )


def provider_call(fn, *args, **kwargs):
    options = provider_options()
    try:
        return fn(*args, **kwargs, **options)
    except cloudinary.api.NotFound:
        raise HTTPException(404, "Không tìm thấy ảnh trên dịch vụ lưu trữ.") from None
    except Exception:
        # Provider errors can include signed parameters. Do not expose/log them.
        raise HTTPException(502, "Dịch vụ ảnh chưa phản hồi. Vui lòng thử lại.") from None


def check_preset():
    preset = provider_call(cloudinary.api.upload_preset, settings.cloudinary_upload_preset)
    options = preset.get("settings", {})
    formats = options.get("allowed_formats", [])
    if isinstance(formats, str):
        formats = formats.split(",")
    # No incoming transforms: validate the original bytes and preserve photo provenance.
    if (
        preset.get("unsigned") is not False
        or not formats
        or not set(formats) <= FORMATS
        or options.get("transformation")
    ):
        raise HTTPException(503, "Upload preset phải có chữ ký và chỉ nhận JPG, PNG, WebP.")


def require_active_admin(c, actor):
    context = current_tenant()
    if context is not None:
        if not c.execute("SELECT id FROM memberships WHERE id=%s AND legacy_sale_id=%s AND state='ACTIVE' AND role IN ('OWNER','ADMIN')",
                         (context.membership_id, actor)).fetchone():
            raise HTTPException(403, 'Media administration is required in this workspace')
        return
    if not c.execute("SELECT id FROM sales WHERE id=%s AND role='ADMIN' AND active=true", (actor,)).fetchone():
        raise HTTPException(403, "Tài khoản không còn quyền quản lý ảnh.")


def authorize_upload(actor):
    check_preset()
    identifier = uuid4().hex
    public_id = f"{settings.cloudinary_prefix}/{identifier}"
    params = {
        "timestamp": int(time.time()),
        "public_id": public_id,
        "overwrite": "false",
        "upload_preset": settings.cloudinary_upload_preset,
    }
    signature = cloudinary.utils.api_sign_request(params, settings.cloudinary_api_secret)
    with db(write=True) as c:
        require_active_admin(c, actor)
        # Durable quota also covers multiple API processes.
        count = c.execute(
            "SELECT count(*) AS n FROM media_uploads WHERE created_by=%s AND created_at > now() - interval '1 hour'",
            (actor,),
        ).fetchone()["n"]
        if count >= 100:
            raise HTTPException(429, "Đã đạt giới hạn 100 ảnh mỗi giờ. Vui lòng thử lại sau.")
        c.execute(
            "INSERT INTO media_uploads(id,public_id,cloud_name,created_by) VALUES (%s,%s,%s,%s)",
            (identifier, public_id, settings.cloudinary_cloud_name, actor),
        )
    return {
        "id": identifier,
        "upload_url": f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/image/upload",
        "params": {**params, "api_key": settings.cloudinary_api_key, "signature": signature},
        "max_bytes": MAX_BYTES,
    }


def validate_resource(resource, public_id):
    if (
        resource.get("public_id") != public_id
        or resource.get("resource_type") != "image"
        or resource.get("type") != "upload"
        or resource.get("format") not in FORMATS
        or not resource.get("asset_id")
        or int(resource.get("version", 0)) <= 0
        or not 0 < int(resource.get("bytes", 0)) <= MAX_BYTES
        or not 0 < int(resource.get("width", 0)) * int(resource.get("height", 0)) <= MAX_PIXELS
        or int(resource.get("width", 0)) <= 0
        or int(resource.get("height", 0)) <= 0
    ):
        raise HTTPException(422, "Ảnh không hợp lệ: chỉ nhận JPG, PNG, WebP, tối đa 10 MB và 40 megapixel.")


def delivery_url(asset, width=1600):
    cloud = asset.get("cloud_name")
    public_id = str(asset.get("public_id", ""))
    fmt = asset.get("format", "")
    if cloud == "local" and public_id.isdigit() and fmt in FORMATS:
        return f"/properties/{public_id}.{fmt}"
    if cloud == "local_nhatot" and re.fullmatch(r"[0-9]+/[0-9]+", public_id) and fmt in FORMATS:
        return f"/properties/nhatot/{public_id}.{fmt}"
    # Use stored verified identifiers, never a URL supplied by the browser.
    url, _ = cloudinary.utils.cloudinary_url(
        asset["public_id"],
        cloud_name=asset["cloud_name"],
        secure=True,
        version=asset["version"],
        format=asset["format"],
        resource_type="image",
        type="upload",
        crop="limit",
        width=width,
        quality="auto",
        fetch_format="auto",
    )
    return url


def register_asset(c, intent, resource, legacy_asset=None, checksum=None):
    validate_resource(resource, intent["public_id"])
    values = dict(
        id=intent["id"],
        cloud_name=settings.cloudinary_cloud_name,
        provider_asset_id=resource["asset_id"],
        public_id=resource["public_id"],
        version=resource["version"],
        format=resource["format"],
        width=resource["width"],
        height=resource["height"],
        bytes=resource["bytes"],
        created_by=intent["created_by"],
        legacy_asset=legacy_asset,
        source_checksum=checksum,
    )
    values["secure_url"] = delivery_url(values)
    c.execute(
        """INSERT INTO media_assets
        (id,cloud_name,provider_asset_id,public_id,version,format,width,height,bytes,secure_url,created_by,legacy_asset,source_checksum)
        VALUES (%(id)s,%(cloud_name)s,%(provider_asset_id)s,%(public_id)s,%(version)s,%(format)s,%(width)s,%(height)s,
                %(bytes)s,%(secure_url)s,%(created_by)s,%(legacy_asset)s,%(source_checksum)s)
        ON CONFLICT (id) DO NOTHING""",
        values,
    )
    c.execute("UPDATE media_uploads SET status='COMPLETE' WHERE id=%s", (intent["id"],))
    audit(c, None, intent["created_by"], "MEDIA_REGISTERED", {"asset_id": intent["id"]})
    return c.execute("SELECT * FROM media_assets WHERE id=%s", (intent["id"],)).fetchone()


def complete_upload(identifier, actor):
    with db() as c:
        intent = c.execute("SELECT * FROM media_uploads WHERE id=%s AND created_by=%s", (identifier, actor)).fetchone()
        existing = c.execute("SELECT * FROM media_assets WHERE id=%s AND status='READY'", (identifier,)).fetchone()
    if not intent or intent["status"] not in ("PENDING", "COMPLETE"):
        raise HTTPException(404, "Phiên tải ảnh không khả dụng.")
    if intent["cloud_name"] != settings.cloudinary_cloud_name:
        raise HTTPException(409, "Dịch vụ ảnh đã đổi môi trường. Vui lòng tải lại ảnh.")
    if existing:
        return asset_view(existing)
    # Authenticated Admin API lookup authenticates every metadata field, unlike the upload response signature.
    resource = provider_call(cloudinary.api.resource, intent["public_id"], resource_type="image", type="upload")
    validate_resource(resource, intent["public_id"])
    with db(write=True) as c:
        require_active_admin(c, actor)
        current = c.execute("SELECT * FROM media_uploads WHERE id=%s FOR UPDATE", (identifier,)).fetchone()
        if current["status"] not in ("PENDING", "COMPLETE"):
            raise HTTPException(409, "Phiên tải ảnh đã kết thúc. Vui lòng tải lại ảnh.")
        return asset_view(register_asset(c, current, resource))


def asset_view(asset):
    return {
        "asset_id": asset["id"],
        "path": delivery_url(asset),
        "thumbnail": delivery_url(asset, 320),
        "card": delivery_url(asset, 640),
        "width": asset["width"],
        "height": asset["height"],
    }


def resolve_media(c, galleries):
    """Resolve many galleries with one query; old references never become guessed photos."""
    ids = list({p["asset_id"] for gallery in galleries for p in (gallery or []) if p.get("asset_id")})
    if not ids:
        return [[] for _ in galleries]
    assets = {
        a["id"]: a
        for a in c.execute("SELECT * FROM media_assets WHERE id=ANY(%s) AND status='READY'", (ids,)).fetchall()
    }
    return [
        [
            {
                **asset_view(assets[p["asset_id"]]),
                "id": p["asset_id"],
                "alt": p["alt"],
                "caption": p.get("caption", ""),
                "is_illustration": p.get("is_illustration", True),
                "position": i + 1,
            }
            for i, p in enumerate(gallery or [])
            if p.get("asset_id") in assets
        ]
        for gallery in galleries
    ]


def validate_references(c, photos):
    ids = [p["asset_id"] for p in photos]
    if not ids:
        return
    rows = c.execute(
        "UPDATE media_assets SET last_used_at=now() WHERE id=ANY(%s) AND status='READY' RETURNING id", (ids,)
    ).fetchall()
    if {r["id"] for r in rows} != set(ids):
        raise HTTPException(422, "Ảnh chưa được xác minh hoặc đã bị xóa. Vui lòng chọn lại.")


def enrich_items(c, items):
    ids = list({str(item.get("unit_id") or item.get("id")) for item in items})
    if not ids:
        return items
    rows = c.execute(
        "SELECT u.id,u.media FROM properties u LEFT JOIN projects p ON p.id=u.project_id "
        "WHERE u.id=ANY(%s) AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))",
        (ids,),
    ).fetchall()
    media = dict(zip([r["id"] for r in rows], resolve_media(c, [r["media"] for r in rows])))
    return [{**item, "media": media.get(str(item.get("unit_id") or item.get("id")), [])} for item in items]


def is_referenced(c, identifier):
    # Include retained snapshots and messages, even if a publication was withdrawn.
    from psycopg.types.json import Jsonb

    photo = Jsonb({"asset_id": identifier})
    gallery = Jsonb([{"asset_id": identifier}])
    snapshot = Jsonb({"items": [{"media": [{"asset_id": identifier}]}]})
    return c.execute(
        """SELECT EXISTS (
        SELECT 1 FROM properties WHERE media @> %s
        UNION ALL SELECT 1 FROM projects WHERE cover @> %s
        UNION ALL SELECT 1 FROM recommendation_publications WHERE snapshot @> %s
        UNION ALL SELECT 1 FROM recommendation_drafts WHERE items @> %s
        UNION ALL SELECT 1 FROM messages WHERE payload @> %s
        UNION ALL SELECT 1 FROM tickets WHERE publication @> %s
        UNION ALL SELECT 1 FROM audit_events WHERE detail @> %s
    ) AS used""",
        (
            gallery,
            photo,
            snapshot,
            Jsonb([{"media": [{"asset_id": identifier}]}]),
            snapshot,
            snapshot,
            Jsonb({"snapshot": {"items": [{"media": [{"asset_id": identifier}]}]}}),
        ),
    ).fetchone()["used"]


def cleanup(apply=False):
    """Grace period exceeds Cloudinary's signature lifetime. DELETING is retryable."""
    with db() as c:
        candidates = c.execute("""SELECT u.* FROM media_uploads u LEFT JOIN media_assets a ON a.id=u.id
            WHERE u.status='DELETING' OR (u.status!='DELETED' AND u.expires_at < now() - interval '24 hours'
            AND (a.id IS NULL OR (a.legacy_asset IS NULL AND a.last_used_at < now() - interval '7 days')))""").fetchall()
    result = {"candidates": [], "deleted": [], "failed": []}
    for intent in candidates:
        with db(write=True) as c:
            if intent["cloud_name"] != settings.cloudinary_cloud_name:
                result["failed"].append(intent["id"])
                continue
            if is_referenced(c, intent["id"]):
                continue
            # Recheck usage age after waiting for the write lock.
            asset = c.execute("SELECT * FROM media_assets WHERE id=%s", (intent["id"],)).fetchone()
            recent = c.execute(
                "SELECT id FROM media_assets WHERE id=%s AND (legacy_asset IS NOT NULL "
                "OR last_used_at >= now() - interval '7 days')",
                (intent["id"],),
            ).fetchone()
            if recent:
                continue
            result["candidates"].append(intent["id"])
            if not apply:
                continue
            if asset and asset["cloud_name"] != settings.cloudinary_cloud_name:
                result["failed"].append(intent["id"])
                continue
            c.execute("UPDATE media_uploads SET status='DELETING' WHERE id=%s", (intent["id"],))
            c.execute("UPDATE media_assets SET status='DELETING' WHERE id=%s", (intent["id"],))
        try:
            response = provider_call(
                cloudinary.uploader.destroy, intent["public_id"], resource_type="image", invalidate=True
            )
            if response.get("result") not in ("ok", "not found"):
                raise ValueError("Deletion incomplete")
            with db(write=True) as c:
                c.execute("UPDATE media_assets SET status='DELETED' WHERE id=%s", (intent["id"],))
                c.execute("UPDATE media_uploads SET status='DELETED' WHERE id=%s", (intent["id"],))
                audit(c, None, "operator", "MEDIA_DELETED", {"asset_id": intent["id"]})
            result["deleted"].append(intent["id"])
        except (HTTPException, ValueError):
            result["failed"].append(intent["id"])
    return result
