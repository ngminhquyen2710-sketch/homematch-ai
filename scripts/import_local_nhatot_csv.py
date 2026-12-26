"""Import real residential sale listings from a local Nhatot CSV and download live photos."""

import argparse
import csv
import io
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from PIL import Image
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.prepare_reviewed_nhatot_import import APARTMENTS  # noqa: E402

NHATOT_MEDIA_DIR = ROOT / "web" / "public" / "properties" / "nhatot"
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
PIL_FORMAT_MAP = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}

DIRECTION_RULES = [
    (re.compile(r"đông\s*nam", re.I), "SE"),
    (re.compile(r"tây\s*nam", re.I), "SW"),
    (re.compile(r"đông\s*bắc", re.I), "NE"),
    (re.compile(r"tây\s*bắc", re.I), "NW"),
    (re.compile(r"hướng\s*bắc\b", re.I), "N"),
    (re.compile(r"hướng\s*nam\b", re.I), "S"),
    (re.compile(r"hướng\s*đông\b", re.I), "E"),
    (re.compile(r"hướng\s*tây\b", re.I), "W"),
]


def _extract_title(listing_id: str, description: str, bedrooms: int | None, district: str) -> str:
    if listing_id in APARTMENTS:
        return APARTMENTS[listing_id]
    for raw_line in description.splitlines():
        line = re.sub(r"^(Dự án|Thông tin chi tiết)\s*:\s*", "", raw_line.strip(), flags=re.I)
        line = re.sub(r"^[\W_]+", "", line, flags=re.U).strip()
        if len(line) >= 12:
            return line[:87].rstrip() + "..." if len(line) > 90 else line
    if bedrooms is not None:
        return f"Căn hộ {bedrooms}PN · {district}"
    return f"Căn hộ · {district}"


def _extract_floor(description: str) -> int | None:
    match = re.search(r"(?:tầng|t)\s*(\d{1,2})\b", description, re.I)
    if match:
        floor = int(match.group(1))
        if 0 <= floor <= 80:
            return floor
    return None


def _extract_balcony(description: str) -> str | None:
    for pattern, code in DIRECTION_RULES:
        if pattern.search(description):
            return code
    return None


def _extract_legal_status(description: str) -> str | None:
    if re.search(r"sổ\s*đồng\s*sở\s*hữu", description, re.I):
        return "Sổ đồng sở hữu"
    if re.search(r"sổ\s*hồng\s*(?:lâu\s*dài|chính\s*chủ|cất\s*két|riêng|sẵn)?", description, re.I):
        return "Sổ hồng"
    if re.search(r"sổ\s*đỏ\s*(?:chính\s*chủ|lâu\s*dài|riêng|cất\s*két|sẵn)?", description, re.I):
        return "Sổ đỏ"
    if re.search(r"hợp\s*đồng\s*mua\s*bán|\bHĐMB\b", description, re.I):
        return "Hợp đồng mua bán"
    return None


def _dedupe_urls(raw_urls: list[str]) -> list[str]:
    by_stem: dict[str, str] = {}
    order: list[str] = []
    for url in raw_urls:
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        stem = url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if stem not in by_stem:
            by_stem[stem] = url
            order.append(stem)
        elif "preset:view" in url and "preset:view" not in by_stem[stem]:
            by_stem[stem] = url
    return [by_stem[s] for s in order]


def _download_one(url: str) -> tuple[bytes, str, int, int] | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            if resp.status != 200:
                return None
            data = resp.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            return None
        with Image.open(io.BytesIO(data)) as img:
            fmt = PIL_FORMAT_MAP.get(img.format or "")
            width, height = img.size
        if not fmt or width <= 0 or height <= 0 or width * height > MAX_PIXELS:
            return None
        return data, fmt, width, height
    except Exception:
        return None


def _download_listing_photos(listing_id: str, urls: list[str], max_photos: int, workers: int) -> list[dict]:
    candidates = _dedupe_urls(urls)
    if not candidates:
        return []
    saved: list[dict] = []
    listing_dir = NHATOT_MEDIA_DIR / listing_id
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_download_one, candidates[: max_photos * 2]))
    idx = 0
    for item in results:
        if item is None:
            continue
        idx += 1
        data, fmt, width, height = item
        listing_dir.mkdir(parents=True, exist_ok=True)
        out_path = listing_dir / f"{idx}.{fmt}"
        out_path.write_bytes(data)
        saved.append({
            "idx": idx,
            "asset_id": f"nhatot-{listing_id}-{idx}",
            "public_id": f"{listing_id}/{idx}",
            "format": fmt,
            "width": width,
            "height": height,
            "bytes": len(data),
        })
        if idx >= max_photos:
            break
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default="data/nhatot/nhatot_ha_noi_real.csv")
    parser.add_argument("--max-photos", type=int, default=5)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    database_url = os.environ["HM_DATABASE_URL"]
    csv_path = ROOT / args.csv if not Path(args.csv).is_absolute() else Path(args.csv)

    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))

    excluded_rentals = 0
    sale_rows = []
    for row in rows:
        price = int(float(row["price"]))
        if price < 100_000_000:
            excluded_rentals += 1
            continue
        sale_rows.append(row)

    listings_with_photos = 0
    listings_without_photos = 0
    total_photos = 0

    with psycopg.connect(database_url) as conn:
        for row in sale_rows:
            listing_id = row["id"].strip()
            district = row["district"].strip()
            description = row["description"].strip()
            price = int(float(row["price"]))
            area = float(row["area_m2"])
            bedrooms = int(float(row["bedrooms"])) if row.get("bedrooms") else None
            if bedrooms is not None and not (0 <= bedrooms <= 30):
                bedrooms = None
            lat = float(row["latitude"]) if row.get("latitude") else None
            lon = float(row["longitude"]) if row.get("longitude") else None
            title = _extract_title(listing_id, description, bedrooms, district)
            floor = _extract_floor(description)
            balcony = _extract_balcony(description)
            legal_status = _extract_legal_status(description) or (row.get("legal_status") or "").strip() or None
            amenities = json.loads(row["amenities"]) if row.get("amenities") else []
            image_urls = json.loads(row["image_urls"]) if row.get("image_urls") else []

            photos = _download_listing_photos(listing_id, image_urls, args.max_photos, args.workers)
            if photos:
                listings_with_photos += 1
                total_photos += len(photos)
            else:
                listings_without_photos += 1

            media_refs = []
            for p in photos:
                conn.execute(
                    """
                    INSERT INTO media_uploads(id, public_id, cloud_name, created_by, status)
                    VALUES (%s, %s, 'local_nhatot', 'nhatot-import', 'COMPLETE')
                    ON CONFLICT DO NOTHING
                    """,
                    (p["asset_id"], p["public_id"]),
                )
                conn.execute(
                    """
                    INSERT INTO media_assets(
                        id, cloud_name, provider_asset_id, public_id, version, format,
                        width, height, bytes, secure_url, created_by, status, legacy_asset
                    )
                    VALUES (%s, 'local_nhatot', %s, %s, 1, %s, %s, %s, %s, %s, 'nhatot-import', 'READY', NULL)
                    ON CONFLICT DO NOTHING
                    """,
                    (
                        p["asset_id"],
                        p["asset_id"],
                        p["public_id"],
                        p["format"],
                        p["width"],
                        p["height"],
                        p["bytes"],
                        f"/properties/nhatot/{p['public_id']}.{p['format']}",
                    ),
                )
                media_refs.append({
                    "asset_id": p["asset_id"],
                    "alt": f"{title} ({p['idx']})",
                    "caption": "",
                    "is_illustration": False,
                })

            conn.execute(
                """
                INSERT INTO properties(
                    id, project_id, title, city, district, property_type,
                    price, bedrooms, area, floor, balcony, amenities, description,
                    legal_status, latitude, longitude, availability,
                    source_provider, source_listing_id, source_payload,
                    published, archived, media
                )
                VALUES (
                    %s, NULL, %s, 'Hà Nội', %s, 'APARTMENT',
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, 'AVAILABLE',
                    'nhatot', %s, %s,
                    true, false, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title,
                    city = EXCLUDED.city,
                    district = EXCLUDED.district,
                    price = EXCLUDED.price,
                    bedrooms = EXCLUDED.bedrooms,
                    area = EXCLUDED.area,
                    floor = EXCLUDED.floor,
                    balcony = EXCLUDED.balcony,
                    amenities = EXCLUDED.amenities,
                    description = EXCLUDED.description,
                    legal_status = EXCLUDED.legal_status,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude,
                    availability = EXCLUDED.availability,
                    source_payload = EXCLUDED.source_payload,
                    published = EXCLUDED.published,
                    archived = EXCLUDED.archived,
                    media = EXCLUDED.media,
                    version = properties.version + 1
                """,
                (
                    listing_id,
                    title,
                    district,
                    price,
                    bedrooms,
                    area,
                    floor,
                    balcony,
                    Jsonb(amenities),
                    description,
                    legal_status,
                    lat,
                    lon,
                    listing_id,
                    Jsonb(row),
                    Jsonb(media_refs),
                ),
            )

        conn.execute("UPDATE inventory_state SET version = version + 1")

    print(
        json.dumps(
            {
                "total_csv_rows": len(rows),
                "excluded_rentals": excluded_rentals,
                "imported_sales": len(sale_rows),
                "listings_with_real_photos": listings_with_photos,
                "listings_without_photos": listings_without_photos,
                "total_photos_downloaded": total_photos,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
