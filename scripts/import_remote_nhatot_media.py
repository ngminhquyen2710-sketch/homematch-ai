"""Resumable upload of selected sale-listing photos through the Admin API.

Only checkpoint identifiers/checksums and verified asset views are persisted.
Credentials, cookies, signatures and signed upload parameters stay in memory.
"""

import argparse
import hashlib
import json
import mimetypes
import sys
import time
from pathlib import Path

import requests


class ApiError(Exception):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(f"HTTP {status}: {detail}")


class AdminApi:
    def __init__(self, origin):
        self.origin = origin.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({"Origin": self.origin, "X-HomeMatch": "1"})

    def call(self, path, method="GET", body=None):
        attempts = 3 if method == "GET" else 1
        for attempt in range(attempts):
            try:
                for rate_attempt in range(3):
                    response = self.session.request(method, self.origin + "/api/hm" + path, json=body, timeout=40)
                    # This middleware rejection happens before route execution.
                    # Only this known minute limit is safe to retry for writes.
                    if response.status_code != 429:
                        break
                    try:
                        rate_detail = response.json().get("detail")
                    except ValueError:
                        break
                    if rate_detail != "Vui l\u00f2ng th\u1eed l\u1ea1i sau m\u1ed9t ph\u00fat." or rate_attempt == 2:
                        break
                    time.sleep(60)
                if not response.ok:
                    # App error details are sanitized server-side; never expose provider responses.
                    try:
                        detail = response.json().get("detail", "Request failed")
                    except ValueError:
                        detail = "Request failed"
                    raise ApiError(response.status_code, detail)
                return response.json()
            except (requests.ConnectionError, requests.Timeout):
                # Reads are safe to repeat. Writes remain checkpoint-reconciled by
                # the caller: a timed-out POST may already have committed.
                if attempt == attempts - 1:
                    raise
                time.sleep(attempt + 1)

    def login(self, username, password):
        actor = self.call("/auth/login", "POST", {"username": username, "password": password})
        if actor.get("role") != "ADMIN":
            raise ValueError("Admin role required")


def selected_photos(manifest, source, per_listing):
    photos = []
    for entry in manifest["sale_candidates"]:
        if entry.get("proposed_property_type") not in ("APARTMENT", "HOUSE"):
            raise ValueError("Regenerate and review the residential sale manifest before uploading media")
        hashes, bundle = set(), []
        for relative in entry["image_sources"]:
            path = (source / relative).resolve()
            if not path.is_relative_to(source.resolve()) or path.parent.name != entry["id"]:
                raise ValueError("Image source is outside its listing bundle")
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if checksum in hashes:
                continue
            hashes.add(checksum)
            bundle.append({"listing_id": entry["id"], "relative": relative, "checksum": checksum})
        photos.append(bundle[:per_listing])
    # One cover per listing first, then second photos, etc.
    return [bundle[index] for index in range(per_listing) for bundle in photos if index < len(bundle)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="https://c4-app-108.up.railway.app")
    parser.add_argument("--source", default="data/new_final_nhatot")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--max-images", type=int, default=1)
    parser.add_argument("--per-listing", type=int, default=12)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.per_listing <= 12 or args.max_images < 1:
        parser.error("per-listing must be 1..12 and max-images must be positive")
    source = Path(args.source)
    manifest = json.loads((source / "sales-manifest.json").read_text(encoding="utf-8"))
    photos = selected_photos(manifest, source, args.per_listing)
    checkpoint_path = source / "remote-media-checkpoint.json"
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8")) if checkpoint_path.exists() else {"origin": args.origin, "photos": {}}
    if checkpoint["origin"] != args.origin:
        raise ValueError("Checkpoint belongs to another deployment")

    def save():
        temp = checkpoint_path.with_suffix(".tmp")
        temp.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(checkpoint_path)

    print(json.dumps({"selected": len(photos), "already_registered": sum(bool(v.get('asset')) for v in checkpoint['photos'].values()), "apply": args.apply}), flush=True)
    if not args.apply:
        return
    print("Password input required", flush=True)
    password = sys.stdin.readline().rstrip("\r\n")
    api = AdminApi(args.origin)
    api.login(args.username, password)
    password = None
    completed = 0
    try:
        api.call("/staff/media?limit=1")
        for photo in photos:
            key = photo["listing_id"] + ":" + photo["checksum"]
            state = checkpoint["photos"].get(key)
            if state and state.get("asset"):
                continue
            if completed >= args.max_images:
                break
            if state and state.get("intent_id"):
                try:
                    state["asset"] = api.call(f"/staff/media/uploads/{state['intent_id']}/complete", "POST", {})
                    save()
                    completed += 1
                    continue
                except ApiError as exc:
                    if exc.status != 404:
                        raise
            authorization = api.call("/staff/media/uploads", "POST", {})
            upload_url = authorization["upload_url"]
            if not upload_url.startswith("https://api.cloudinary.com/v1_1/"):
                raise ValueError("Unexpected upload provider")
            state = {**photo, "intent_id": authorization["id"]}
            checkpoint["photos"][key] = state
            save()
            path = source / photo["relative"]
            with path.open("rb") as stream:
                response = requests.post(upload_url, data=authorization["params"], files={"file": (path.name, stream, mimetypes.guess_type(path.name)[0] or "application/octet-stream")}, timeout=90)
            if not response.ok:
                raise RuntimeError(f"Cloudinary upload failed: HTTP {response.status_code}; rerun to reconcile")
            state["asset"] = api.call(f"/staff/media/uploads/{authorization['id']}/complete", "POST", {})
            save()
            completed += 1
            if completed == 1 or completed % 10 == 0:
                print(f"Registered photos this run: {completed}", flush=True)
        print(json.dumps({"registered_this_run": completed, "total_registered": sum(bool(v.get('asset')) for v in checkpoint['photos'].values()), "listings_with_registered_photos": len({v['listing_id'] for v in checkpoint['photos'].values() if v.get('asset')})}), flush=True)
    finally:
        api.call("/auth/logout", "POST", {})


if __name__ == "__main__":
    try:
        main()
    except (ApiError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
