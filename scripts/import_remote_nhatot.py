"""Import a reviewed plan with resumable media; publish only with --publish.

Run with the project venv. Dry run is the default; --apply reads a password
from stdin. The plan and checkpoint never contain credentials or upload signatures.
"""

import argparse
import hashlib
import json
import mimetypes
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.import_remote_nhatot_media import AdminApi, ApiError, selected_photos
from scripts.prepare_nhatot_sales import OUT_OF_SCOPE, RENTAL, SALE
from src.models.staff import PropertyWrite


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate_plan(plan, source):
    properties, ids = [], set()
    for entry in plan:
        body = PropertyWrite.model_validate(entry["property"]).model_dump()
        if body["id"] in ids:
            raise ValueError("Duplicate property ID in plan")
        ids.add(body["id"])
        if body["published"] or body["archived"] or body["availability"] != "UNKNOWN" or body["media"] or body["version"]:
            raise ValueError("Importer accepts only new private UNKNOWN drafts without preattached media")
        if body["source_provider"] != "nhatot" or body["source_listing_id"] != body["id"] or not body["source_payload"]:
            raise ValueError("Original Nhatot identity and provenance required")
        description = body["description"] or ""
        scope = OUT_OF_SCOPE.search(description)
        reviewed = entry.get("scope_review", {})
        explicit_review = reviewed.get("residential_sale") is True and bool(reviewed.get("reason"))
        # A building mention in an apartment description is not a whole-building
        # sale. Other excluded commercial/land wording cannot be overridden.
        incidental_building = scope and scope.group().lower() in ("tòa nhà", "toà nhà") and body["property_type"] == "APARTMENT" and explicit_review
        if RENTAL.search(description) or (scope and not incidental_building) or (not SALE.search(description) and not explicit_review):
            raise ValueError("Listing fails residential sale scope")
        photos = selected_photos({"sale_candidates": [{"id": body["id"], "proposed_property_type": body["property_type"], "image_sources": entry["images"]}]}, source, 12)
        if (not photos and not entry.get("no_images_reason")) or len(entry["images"]) > 12:
            raise ValueError("A reviewed gallery of up to 12 images or an explicit missing-photo reason is required")
        for photo in photos:
            path = source / photo["relative"]
            if not 0 < path.stat().st_size <= 10 * 1024 * 1024:
                raise ValueError("Image exceeds provider byte limit")
            with Image.open(path) as picture:
                if picture.format not in ("JPEG", "PNG", "WEBP") or not 0 < picture.width * picture.height <= 40_000_000:
                    raise ValueError("Unsupported image format or dimensions")
                picture.verify()
        properties.append((body, photos))
    if not properties:
        raise ValueError("Empty reviewed plan")
    return properties


def find_property(api, identifier):
    rows = api.call(f"/staff/properties?q={identifier}&limit=100")["items"]
    return next((row for row in rows if row["id"] == identifier), None)


def check_existing(row, body, publish=False):
    # Compare all editable facts, not only an importer marker. Stop if a human
    # edited a draft, published it, or reused the ID. PUT also checks its version.
    for key, expected in body.items():
        if publish and key in ("published", "availability"):
            continue
        if key not in ("version", "media") and row.get(key) != expected:
            raise ValueError(f"Existing property {body['id']} differs at {key}; refusing overwrite")
    if publish and (row.get("published"), row.get("availability")) not in ((False, "UNKNOWN"), (True, "AVAILABLE")):
        raise ValueError(f"Existing property {body['id']} has an unexpected publication or transaction state")


def upload_photo(api, source, photo, checkpoint, save, wait_for_quota=False):
    key = photo["listing_id"] + ":" + photo["checksum"]
    state = checkpoint["photos"].setdefault(key, dict(photo))
    if state.get("asset"):
        return state["asset"]
    if state.get("intent_id"):
        try:
            state["asset"] = api.call(f"/staff/media/uploads/{state['intent_id']}/complete", "POST", {})
            save()
            return state["asset"]
        except ApiError as exc:
            if exc.status != 404:
                raise
    while True:
        try:
            authorization = api.call("/staff/media/uploads", "POST", {})
            if checkpoint.pop("quota_wait_started", None):
                print("Hourly image quota available; resuming uploads", flush=True)
            break
        except ApiError as exc:
            if exc.status != 429 or not wait_for_quota:
                raise
            if not checkpoint.get("quota_wait_started"):
                checkpoint["quota_wait_started"] = time.time()
                save()
                print("Hourly image quota reached; waiting and retrying automatically", flush=True)
            time.sleep(30)
    url = urlparse(authorization["upload_url"])
    if url.scheme != "https" or url.hostname != "api.cloudinary.com" or not url.path.startswith("/v1_1/"):
        raise ValueError("Unexpected upload provider")
    state["intent_id"] = authorization["id"]
    save()
    path = source / photo["relative"]
    with path.open("rb") as stream:
        result = requests.post(authorization["upload_url"], data=authorization["params"], files={"file": (path.name, stream, mimetypes.guess_type(path.name)[0])}, timeout=60)
    if not result.ok:
        raise RuntimeError(f"Image provider returned HTTP {result.status_code}; rerun to reconcile")
    state["asset"] = api.call(f"/staff/media/uploads/{state['intent_id']}/complete", "POST", {})
    save()
    return state["asset"]


def verify_delivery(view):
    url = urlparse(view["thumbnail"])
    if url.scheme != "https" or url.hostname != "res.cloudinary.com":
        raise ValueError("Unexpected delivery provider")
    for attempt in range(3):
        try:
            response = requests.head(view["thumbnail"], timeout=30)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
            continue
        if not response.ok or not response.headers.get("Content-Type", "").startswith("image/"):
            raise ValueError("Saved image failed delivery verification")
        return


def import_plan(api, properties, source, checkpoint, save, publish=False, wait_for_quota=False):
    results = []
    # Preflight every identity before the first write.
    for body, _ in properties:
        row = find_property(api, body["id"])
        if row:
            check_existing(row, body, publish)
    for body, photos in properties:
        checkpoint["current_listing"] = body["id"]
        save()
        gallery = []
        for index, photo in enumerate(photos, 1):
            asset = upload_photo(api, source, photo, checkpoint, save, wait_for_quota)
            gallery.append({"asset_id": asset["asset_id"], "alt": f"Ảnh nguồn Nhatot {body['id']} — {index}", "caption": "", "is_illustration": False})
            print(f"{body['id']}: image {index}/{len(photos)} registered", flush=True)
        row = find_property(api, body["id"])
        if row is None:
            api.call("/staff/properties", "POST", {**body, "media": gallery})
            row = find_property(api, body["id"])
        check_existing(row, body, publish)
        if row.get("media") and row["media"] != gallery:
            raise ValueError("Existing gallery differs; refusing overwrite")
        if row.get("media") != gallery:
            api.call(f"/staff/properties/{body['id']}", "PUT", {**body, "media": gallery, "version": row["version"]})
        row = find_property(api, body["id"])
        check_existing(row, body, publish)
        if row["media"] != gallery or len(row["media_view"]) != len(gallery):
            raise ValueError("Saved gallery failed verification")
        # An unchanged public/AVAILABLE gallery passed delivery validation before
        # its previous publication. Do not repeat hundreds of CDN checks on resume.
        if not (publish and row["published"] and row["availability"] == "AVAILABLE"):
            for view in row["media_view"]:
                verify_delivery(view)
        if publish and (not row["published"] or row["availability"] != "AVAILABLE"):
            api.call(f"/staff/properties/{body['id']}", "PUT", {**body, "media": gallery, "published": True, "availability": "AVAILABLE", "version": row["version"]})
            row = find_property(api, body["id"])
            check_existing(row, body, publish=True)
            if not row["published"] or row["availability"] != "AVAILABLE" or row["media"] != gallery:
                raise ValueError("Publication failed verification")
        results.append({"id": body["id"], "type": body["property_type"], "images": len(gallery), "published": row["published"], "availability": row["availability"]})
        verified = {item["id"]: item for item in checkpoint.get("verified_results", [])}
        verified.update({item["id"]: item for item in results})
        checkpoint["verified_results"] = list(verified.values())
        save()
        print(json.dumps(results[-1]), flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="https://c4-app-108.up.railway.app")
    parser.add_argument("--source", default="data/new_final_nhatot")
    parser.add_argument("--plan", default="pilot-import-plan.json")
    parser.add_argument("--checkpoint")
    parser.add_argument("--reuse-checkpoint", help="Seed matching photo identities from a previous checkpoint on the same origin")
    parser.add_argument("--publish", action="store_true", help="Explicitly publish verified records and mark them AVAILABLE")
    parser.add_argument("--wait-for-quota", action="store_true", help="Pause and retry automatically when the Admin hourly image quota is reached")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    source = Path(args.source).resolve()
    plan = json.loads((source / args.plan).read_text(encoding="utf-8"))
    properties = validate_plan(plan, source)
    checkpoint_path = source / (args.checkpoint or ("remote-pilot-checkpoint.json" if args.plan == "pilot-import-plan.json" else Path(args.plan).stem + "-checkpoint.json"))
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8")) if checkpoint_path.exists() else {"origin": args.origin.rstrip("/"), "plan_hash": digest(plan), "photos": {}}
    if checkpoint["origin"] != args.origin.rstrip("/") or checkpoint["plan_hash"] != digest(plan):
        raise ValueError("Checkpoint belongs to a different deployment or reviewed plan")
    if args.reuse_checkpoint:
        previous = json.loads((source / args.reuse_checkpoint).read_text(encoding="utf-8"))
        if previous["origin"] != checkpoint["origin"]:
            raise ValueError("Media checkpoint belongs to another deployment")
        allowed = {photo["listing_id"] + ":" + photo["checksum"] for _, photos in properties for photo in photos}
        for key, state in previous["photos"].items():
            if key in allowed and state.get("asset") and key not in checkpoint["photos"]:
                checkpoint["photos"][key] = state

    def save():
        temp = checkpoint_path.with_suffix(".tmp")
        temp.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(checkpoint_path)

    print(json.dumps({"properties": len(properties), "images": sum(len(photos) for _, photos in properties), "reusable_images": sum(bool(p.get("asset")) for p in checkpoint["photos"].values()), "apply": args.apply, "publish": args.publish}), flush=True)
    if not args.apply:
        return
    print("Password input required", flush=True)
    password = sys.stdin.readline().rstrip("\r\n")
    if not password:
        raise ValueError("A password must be supplied on stdin")
    api = AdminApi(args.origin)
    api.login("admin", password)
    password = None
    try:
        checkpoint["status"] = "RUNNING"
        save()
        print(json.dumps({"existing_properties": api.call("/staff/properties?limit=1")["total"], "existing_projects": api.call("/staff/projects?limit=1")["total"]}), flush=True)
        results = import_plan(api, properties, source, checkpoint, save, publish=args.publish, wait_for_quota=args.wait_for_quota)
        if args.publish:
            public = api.call("/catalog/properties?limit=100")["items"]
            by_id = {row["id"]: row for row in public}
            for body, _ in properties:
                row = by_id.get(body["id"])
                if not row or row["availability"] != "AVAILABLE":
                    raise ValueError("Imported listing missing from available public catalog")
                if len(row["media"]) != next(r["images"] for r in results if r["id"] == row["id"]):
                    raise ValueError("Public gallery failed verification")
            print(json.dumps({"verified_public_available": len(results), "public_total": len(public)}), flush=True)
        checkpoint["verified_results"] = results
        checkpoint["status"] = "COMPLETE"
        checkpoint.pop("current_listing", None)
        save()
    except Exception:
        checkpoint["status"] = "FAILED"
        save()
        raise
    finally:
        api.call("/auth/logout", "POST", {})


if __name__ == "__main__":
    try:
        main()
    except (ApiError, ValueError, RuntimeError, requests.RequestException) as exc:
        # Never dump request objects, signed parameters or provider response text.
        message = "Network request failed; rerun to reconcile" if isinstance(exc, requests.RequestException) else str(exc)
        print(message, file=sys.stderr)
        raise SystemExit(1)
