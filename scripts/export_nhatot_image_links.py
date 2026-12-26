"""Export existing Cloudinary links by source ID from the public site (no login).

Run with the project venv. Source CSVs and import checkpoints are read-only.
"""

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import requests


def export(origin, source, output):
    source_ids = set()
    for name in ("nhatot_homematch_data.csv", "nhatot_nhadat_ha_noi_data.csv"):
        with (source / name).open(encoding="utf-8-sig", newline="") as stream:
            source_ids.update(row["id"].strip() for row in csv.DictReader(stream) if row["id"].strip())

    endpoint = origin.rstrip("/") + "/api/hm/catalog/properties"
    properties, offset, seen_offsets = {}, 0, set()
    with requests.Session() as session:
        while offset is not None:
            if offset in seen_offsets:
                raise ValueError("Catalog pagination repeated an offset")
            seen_offsets.add(offset)
            response = session.get(endpoint, params={"limit": 100, "offset": offset}, timeout=40)
            response.raise_for_status()
            page = response.json()
            for item in page["items"]:
                identifier = str(item["id"])
                if identifier in properties:
                    raise ValueError("Catalog repeated a property ID")
                properties[identifier] = item
            offset = page["next_offset"]
        if len(properties) != page["total"]:
            raise ValueError("Catalog count changed during export; rerun")

    mapping, rows, statuses = {}, [], {}
    for identifier in sorted(source_ids):
        item = properties.get(identifier)
        mapping[identifier] = []
        statuses[identifier] = "not_in_public_catalog" if item is None else "public_without_images"
        for index, media in enumerate(item.get("media", []) if item else [], 1):
            url = media["path"]
            if urlparse(url).scheme != "https" or urlparse(url).hostname != "res.cloudinary.com":
                raise ValueError(f"Unexpected image provider for {identifier}")
            mapping[identifier].append(url)
            statuses[identifier] = "public_with_images"
            rows.append({
                "id": identifier,
                "position": media.get("position", index),
                "image_url": url,
                "thumbnail_url": media.get("thumbnail", ""),
                "card_url": media.get("card", ""),
                "asset_id": media.get("asset_id", media.get("id", "")),
            })

    checkpoint_path = source / "reviewed-import-plan-checkpoint.json"
    checkpoint_matches = None
    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint["origin"].rstrip("/") == origin.rstrip("/"):
            expected = {(str(p["listing_id"]), p["asset"]["path"]) for p in checkpoint["photos"].values() if p.get("asset")}
            actual = {(row["id"], row["image_url"]) for row in rows}
            checkpoint_matches = expected == actual

    report = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "source": endpoint,
        "source_id_count": len(source_ids),
        "public_catalog_count": len(properties),
        "matched_public_id_count": len(source_ids & properties.keys()),
        "image_link_count": len(rows),
        "checkpoint_links_match": checkpoint_matches,
        "ids_without_public_listing": [i for i, s in statuses.items() if s == "not_in_public_catalog"],
        "public_ids_without_images": [i for i, s in statuses.items() if s == "public_without_images"],
        "status_by_id": statuses,
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, value in (("cloudinary-image-links.json", mapping), ("cloudinary-image-links-report.json", report)):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (output / "cloudinary-image-links.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "position", "image_url", "thumbnail_url", "card_url", "asset_id"])
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({key: value for key, value in report.items() if key not in ("status_by_id", "ids_without_public_listing")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="https://c4-app-108.up.railway.app")
    parser.add_argument("--source", type=Path, default=Path("data/new_final_nhatot"))
    parser.add_argument("--output", type=Path, help="Defaults to the source directory")
    args = parser.parse_args()
    export(args.origin, args.source, args.output or args.source)
