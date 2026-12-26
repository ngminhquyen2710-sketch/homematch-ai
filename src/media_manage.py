"""Run with python -m src.media_manage. Dry-run is the default for mutations."""

import argparse
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import cloudinary.api
import cloudinary.uploader
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.database import db
from src.services import media_service as media
from src.services.inventory_service import invalidate_inventory


def legacy_gallery(row):
    if row["media"] is not None:
        return row["media"]
    try:
        project, number = row["id"].split("-")
        base = ((int(project.replace("P", "")) - 1) * 25 + int(number)) % 101
    except (ValueError, TypeError):
        base = 1
    return [
        {"asset": (base + offset) % 101, "alt": label, "is_illustration": True}
        for offset, label in enumerate(
            [
                f"Phòng khách và ban công {row['id']} - {row['project_name']}",
                f"Phòng ngủ Master {row['id']}",
                f"Khu bếp và phòng ăn {row['id']}",
                f"Tầm nhìn và ban công {row['id']}",
            ]
        )
    ]


def import_legacy(directory, apply=False):
    directory = Path(directory).resolve()
    with db() as c:
        properties = c.execute(
            "SELECT u.*,p.name AS project_name FROM properties u LEFT JOIN projects p ON p.id=u.project_id ORDER BY u.id"
        ).fetchall()
        projects = c.execute("SELECT * FROM projects ORDER BY id").fetchall()
        covers_imported = c.execute("SELECT name FROM media_imports WHERE name='legacy-project-covers'").fetchone()
        registered = {
            a["legacy_asset"]: a
            for a in c.execute(
                "SELECT * FROM media_assets WHERE legacy_asset IS NOT NULL AND status='READY'"
            ).fetchall()
        }
    pending = [u for u in properties if u["media"] is None or any("asset" in p for p in u["media"])]
    report = {
        "units_to_convert": len(pending),
        "empty_galleries": sum(u["media"] == [] for u in properties),
        "assets_registered": len(registered),
        "assets_to_upload": 101 - len(registered),
        "applied": False,
    }
    # Check every source before uploading any of them.
    sources = {}
    for index in range(101):
        source = directory / f"{index}.jpg"
        checksum = hashlib.sha256(source.read_bytes()).hexdigest()
        if index in registered and registered[index]["source_checksum"] != checksum:
            raise ValueError(f"Source {index}.jpg changed since import; refusing to overwrite its mapping")
        sources[index] = (source, checksum)
    if not apply:
        return report
    media.provider_options()
    if any(a["cloud_name"] != settings.cloudinary_cloud_name for a in registered.values()):
        raise ValueError("Imported assets belong to another Cloudinary environment; use the original environment")
    for index, (source, checksum) in sources.items():
        if index in registered:
            continue
        # Stable remote name makes a retry safe even if upload succeeded before the DB commit failed.
        public_id = f"{settings.cloudinary_prefix}/legacy/{index}-{checksum[:16]}"
        with db(write=True) as c:
            intent = c.execute("SELECT * FROM media_uploads WHERE public_id=%s", (public_id,)).fetchone()
            if not intent:
                intent = c.execute(
                    "INSERT INTO media_uploads(id,public_id,cloud_name,created_by) VALUES (%s,%s,%s,'legacy-import') RETURNING *",
                    (uuid4().hex, public_id, settings.cloudinary_cloud_name),
                ).fetchone()
            if intent["status"] in ("DELETING", "DELETED"):
                raise ValueError("An import upload was retired; resolve its mapping before retrying")
            if intent["cloud_name"] != settings.cloudinary_cloud_name:
                raise ValueError("Import intent belongs to another Cloudinary environment")
        try:
            resource = media.provider_call(cloudinary.api.resource, public_id, resource_type="image", type="upload")
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            resource = media.provider_call(
                cloudinary.uploader.upload,
                str(source),
                public_id=public_id,
                overwrite=False,
                resource_type="image",
                allowed_formats=list(media.FORMATS),
            )
        with db(write=True) as c:
            current = c.execute("SELECT * FROM media_uploads WHERE id=%s FOR UPDATE", (intent["id"],)).fetchone()
            if current["status"] not in ("PENDING", "COMPLETE"):
                raise ValueError("Import upload is being cleaned; retry after resolving the mapping")
            registered[index] = media.register_asset(c, current, resource, index, checksum)

    covers = {"P1": 1, "P2": 26, "P3": 51}
    with db(write=True) as c:
        for row in pending:
            photos = []
            for photo in legacy_gallery(row):
                if "asset_id" in photo:
                    photos.append(photo)
                else:
                    photos.append(
                        {
                            "asset_id": registered[photo["asset"]]["id"],
                            "alt": photo["alt"],
                            "caption": photo.get("caption", ""),
                            "is_illustration": True,
                        }
                    )
            changed = c.execute(
                "UPDATE properties SET media=%s,version=version+1 WHERE id=%s AND version=%s RETURNING id",
                (Jsonb(photos), row["id"], row["version"]),
            ).fetchone()
            if not changed:
                raise ValueError("Inventory changed during upload. Re-run import; verified uploads will be reused.")
        cover_count = 0
        for row in projects:
            if not covers_imported and row["id"] in covers and row.get("cover") is None:
                photo = {
                    "asset_id": registered[covers[row["id"]]]["id"],
                    "alt": row["name"],
                    "caption": "",
                    "is_illustration": True,
                }
                changed = c.execute(
                    "UPDATE projects SET cover=%s,version=version+1 WHERE id=%s AND version=%s RETURNING id",
                    (Jsonb(photo), row["id"], row["version"]),
                ).fetchone()
                if not changed:
                    raise ValueError("Project changed during import; retry to preserve the edit")
                c.execute("UPDATE properties SET version=version+1 WHERE project_id=%s", (row["id"],))
                cover_count += 1
        if pending or cover_count:
            invalidate_inventory(c, "operator", "media", "cloudinary-import")
        c.execute("INSERT INTO media_imports(name) VALUES ('legacy-project-covers') ON CONFLICT DO NOTHING")
    return {**report, "applied": True, "project_covers": cover_count}


def setup_preset(apply=False):
    if not apply:
        return {
            "preset": settings.cloudinary_upload_preset,
            "max_bytes": media.MAX_BYTES,
            "formats": sorted(media.FORMATS),
            "unsigned": False,
            "applied": False,
        }
    try:
        media.check_preset()
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        media.provider_call(
            cloudinary.api.create_upload_preset,
            name=settings.cloudinary_upload_preset,
            unsigned=False,
            allowed_formats=sorted(media.FORMATS),
            overwrite=False,
        )
        media.check_preset()
    return {"preset": settings.cloudinary_upload_preset, "applied": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("setup", "import", "cleanup"))
    parser.add_argument("--source", default="web/public/properties")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "import":
            result = import_legacy(args.source, args.apply)
        elif args.command == "setup":
            result = setup_preset(args.apply)
        else:
            result = media.cleanup(args.apply)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("failed"):
            raise SystemExit(1)
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
