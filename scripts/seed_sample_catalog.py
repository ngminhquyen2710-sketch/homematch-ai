"""Idempotent local sample catalog seeder using tests/fixtures/legacy_apartments.json and local /properties/*.jpg."""

import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from PIL import Image
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "legacy_apartments.json"
PROPERTIES_MEDIA_DIR = ROOT / "web" / "public" / "properties"

DIRECTION_MAP = {
    "Bắc": "N",
    "Nam": "S",
    "Đông": "E",
    "Tây": "W",
    "Đông Bắc": "NE",
    "Tây Bắc": "NW",
    "Đông Nam": "SE",
    "Tây Nam": "SW",
}

STATUS_MAP = {
    "available": "AVAILABLE",
    "reserved": "HELD",
    "sold": "SOLD",
}

PROJECTS = [
    {
        "id": "PRJ-SRH",
        "name": "Saigon Riverside Heights",
        "district": "Thủ Đức",
        "developer": "Saigon Riverside Development",
        "legal_status": "Sổ hồng lâu dài (dữ liệu mẫu)",
        "description": "Khu căn hộ ven sông tại TP. Thủ Đức với hệ tiện ích hồ bơi, gym và công viên nội khu.",
        "cover_num": 1,
    },
    {
        "id": "PRJ-MGC",
        "name": "Metropole Garden City",
        "district": "Quận 2",
        "developer": "Metropole Urban Group",
        "legal_status": "Sổ hồng lâu dài (dữ liệu mẫu)",
        "description": "Tổ hợp căn hộ hiện đại khu Đông kết nối thuận tiện vào trung tâm.",
        "cover_num": 2,
    },
    {
        "id": "PRJ-CPR",
        "name": "Celesta Park Residence",
        "district": "Quận 7",
        "developer": "Celesta Living",
        "legal_status": "Sổ hồng lâu dài (dữ liệu mẫu)",
        "description": "Khu dân cư xanh tại Nam Sài Gòn với không gian yên tĩnh, gần trường học và công viên.",
        "cover_num": 3,
    },
]


def _image_dimensions(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as img:
            return img.size
    except Exception:
        return (1200, 800)


def main() -> None:
    load_dotenv(ROOT / ".env")
    database_url = os.environ["HM_DATABASE_URL"]
    items = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    project_by_name = {p["name"]: p["id"] for p in PROJECTS}

    with psycopg.connect(database_url) as conn:
        for n in range(1, 101):
            img_path = PROPERTIES_MEDIA_DIR / f"{n}.jpg"
            if not img_path.exists():
                continue
            asset_id = f"local-prop-{n}"
            width, height = _image_dimensions(img_path)
            size_bytes = img_path.stat().st_size
            conn.execute(
                """
                INSERT INTO media_uploads(id, public_id, cloud_name, created_by, status)
                VALUES (%s, %s, 'local', 'seed', 'COMPLETE')
                ON CONFLICT DO NOTHING
                """,
                (asset_id, str(n)),
            )
            conn.execute(
                """
                INSERT INTO media_assets(
                    id, cloud_name, provider_asset_id, public_id, version, format,
                    width, height, bytes, secure_url, created_by, status, legacy_asset
                )
                VALUES (%s, 'local', %s, %s, 1, 'jpg', %s, %s, %s, %s, 'seed', 'READY', %s)
                ON CONFLICT DO NOTHING
                """,
                (asset_id, f"local-{n}", str(n), width, height, size_bytes, f"/properties/{n}.jpg", n),
            )

        for project in PROJECTS:
            cover = {
                "asset_id": f"local-prop-{project['cover_num']}",
                "alt": f"Ảnh minh họa dự án {project['name']}",
                "caption": project["name"],
                "is_illustration": True,
            }
            conn.execute(
                """
                INSERT INTO projects(
                    id, name, district, developer, legal_status, description,
                    published, archived, cover
                )
                VALUES (%s, %s, %s, %s, %s, %s, true, false, %s)
                ON CONFLICT DO NOTHING
                """,
                (
                    project["id"],
                    project["name"],
                    project["district"],
                    project["developer"],
                    project["legal_status"],
                    project["description"],
                    Jsonb(cover),
                ),
            )

        for idx, item in enumerate(items):
            project_id = project_by_name[item["project"]]
            balcony = DIRECTION_MAP.get(item.get("direction"))
            availability = STATUS_MAP.get(item.get("status"), "AVAILABLE")
            title = f"{item['project']} · {item['bedrooms']}PN ({item['id']})"
            photo_indices = [4 + ((idx * 3 + offset) % 97) for offset in range(3)]
            media = [
                {
                    "asset_id": f"local-prop-{num}",
                    "alt": f"Ảnh minh họa {title} ({pos})",
                    "caption": "",
                    "is_illustration": True,
                }
                for pos, num in enumerate(photo_indices, 1)
            ]
            conn.execute(
                """
                INSERT INTO properties(
                    id, project_id, title, city, district, property_type,
                    price, bedrooms, area, floor, balcony, amenities, description,
                    availability, verified_info, unverified_info, published, archived, media
                )
                VALUES (
                    %s, %s, %s, 'TP. Hồ Chí Minh', %s, 'APARTMENT',
                    %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, true, false, %s
                )
                ON CONFLICT DO NOTHING
                """,
                (
                    item["id"],
                    project_id,
                    title,
                    item["district"],
                    item["price"],
                    item["bedrooms"],
                    item["area_m2"],
                    item["floor"],
                    balcony,
                    Jsonb(item.get("amenities") or []),
                    item.get("description"),
                    availability,
                    Jsonb(item.get("verified_info") or []),
                    Jsonb(item.get("unverified_info") or []),
                    Jsonb(media),
                ),
            )

        conn.execute("UPDATE inventory_state SET version = version + 1")

        counts = {}
        for tbl in ("projects", "properties", "media_assets"):
            counts[tbl] = conn.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
    print(f"Seed complete: {counts}")


if __name__ == "__main__":
    main()
