"""Prepare the reviewed 2026-10-02 residential sale batch; never contacts a server.

Review decisions are explicit IDs and source-backed mappings, not filename inference.
Original CSV rows are retained unchanged in every property's source_payload.
"""

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path

from PIL import Image

from scripts.prepare_nhatot_sales import prepare

# The two pilot records are preserved exactly from their already imported plan.
APARTMENTS = {
    "176566553": "Căn hộ 1 phòng ngủ tại Vinhomes Ocean Park",
    "179100995": "Căn hộ 3 phòng ngủ tại Vinhomes Ocean Park",
    "179101375": "Căn hộ Chelsea Residence, 48 Trần Kim Xuyến",
    "176565294": "Căn hộ 2 phòng ngủ tại Gia Lâm",
    "179100562": "Căn hộ 1 phòng ngủ tại Vinhomes Ocean Park",
    "179100853": "Căn hộ Sky Central, 176 Định Công",
    "179064133": "Căn hộ CT3, khu X2 Đại Kim",
    "176550690": "Căn hộ Lilama, 52 Lĩnh Nam",
    "179090989": "Căn hộ tại Vinhomes Ocean Park",
    "175432156": "Căn hộ mini tại Mỹ Đình, Phạm Hùng",
    "178110900": "Căn hộ mini tại Xuân La, Võ Chí Công",
    "178281931": "Căn hộ tầng 22, HH Linh Đàm",
    "179093401": "Căn hộ Le Parc Place, ParkCity Hanoi",
    "176739431": "Căn hộ mini mặt phố Hoàng Mai",
    "179078322": "Căn hộ C5, view Công viên Thanh Xuân",
    "179061496": "Căn hộ Ruby 3, Phúc Lợi",
    "177334404": "Căn hộ mini tại Xuân La, Tây Hồ",
    "178975935": "Căn hộ tòa G2, Vinhomes Smart City",
    "179091723": "Căn hộ tầng 11, SM2 Greenera Southmark",
    "179089461": "Căn hộ mini tại 45 ngõ 80 Hoàng Đạo Thành",
    "177707045": "Căn hộ tập thể khu di dân Tân Mai",
    "177978327": "Căn hộ Golden Park, Dương Đình Nghệ",
    "179101902": "Căn hộ tập thể C3 Kim Liên",
    "179074399": "Căn hộ CT3 Nam Cường, Hoàng Quốc Việt",
    "179030238": "Căn hộ tập thể tầng 3 tại Bắc Từ Liêm",
    "179099147": "Căn hộ 3 phòng ngủ, tòa S1 tại Gia Lâm",
    "179053092": "Căn hộ 2 phòng ngủ, tòa S1 tại Gia Lâm",
    "179069608": "Căn hộ tầng 17, CT14 A2",
    "177185762": "Căn hộ mini tại Hà Trì, Hà Đông",
    "175640297": "Căn hộ HH Linh Đàm",
    "179069846": "Căn hộ duplex tại Trung Kính",
    "178402309": "Căn hộ mini tại Quan Nhân",
    "174047887": "Căn hộ mini tại Hồ Quan Nhân, Cự Lộc",
    "179099482": "Căn hộ Cầu Tiên, 1277 Giải Phóng",
    "179094358": "Căn hộ góc tại Tây Nam Linh Đàm",
}
HOUSES = {
    "178576594": "Nhà riêng tại Bái Ân, Nghĩa Đô",
    "177807883": "Nhà một tầng có gác lửng tại Thanh Trì",
    "179025591": "Nhà riêng tại Văn Hương, Đống Đa",
    "177813039": "Nhà riêng gần Khuất Duy Tiến, Trần Duy Hưng",
    "179102089": "Nhà riêng tại An Đào, Gia Lâm",
}
PROMOTIONAL = {"178638795", "179102195", "177560142", "177814734", "176167065", "179091750", "179099407"}
LAND = {"178713694", "178771824", "179102115"}
COMMERCIAL = {"179102925"}
HELD = {
    "179071495": "CSV area 41 m² conflicts with description 45 m²; 3.5 storeys is not an integer floor count",
    "179001195": "No explicit sale transaction or total price in description; CSV has 4 bedrooms but description says 5; no source images",
}
CORRECTIONS = {
    "179100853": {"area": 66.1, "entrance_direction": "SE", "balcony": "NW"},
    "179064133": {"area": 123.4},
    "179090989": {"bedrooms": None},
    "178281931": {"floor": 22},
    "176739431": {"floor": 5},
    "179061496": {"entrance_direction": "NW", "balcony": "SE"},
    "179091723": {"floor": 11},
    "177707045": {"entrance_direction": "S", "balcony": "N"},
    "179030238": {"floor": 3},
    "179069608": {"floor": 17},
    "179099482": {"floor": 4},
    "179094358": {"area": 82},
    "177807883": {"storeys": 1},
    "179025591": {"storeys": 4, "bedrooms": None},
    "177813039": {"storeys": 4},
    "179102089": {"storeys": 4, "bedrooms": 3},
}
NOTES = {
    "176566553": "Diện tích 47 m² tim tường, 43 m² thông thủy; phòng +1 không tính thành phòng ngủ riêng.",
    "179100562": "Diện tích tổng 47 m², thông thủy 43 m²; khả năng cải tạo thêm phòng không tính là phòng ngủ hiện có.",
    "179100853": "Diện tích dùng 66,1 m² theo mô tả cụ thể, thay cho CSV làm tròn 66 m²; hướng cửa và ban công theo mô tả.",
    "179064133": "Diện tích dùng 123,4 m² theo mô tả, thay cho CSV 123 m²; tầng cao không xác định số tầng.",
    "179090989": "Nguồn vừa ghi studio vừa ghi 1 phòng ngủ; để số phòng ngủ chưa xác định. Diện tích tổng 31 m², thông thủy 28 m².",
    "175432156": "Mô tả mâu thuẫn đã làm sổ và đang làm sổ; pháp lý chưa xác minh.",
    "178110900": "Giá CSV 2,25 tỷ; mô tả giá gần 2,2x tỷ. Nguồn nêu đồng sở hữu và vi bằng, chưa xác minh.",
    "176739431": "Tầng 5 theo t5/8 trong mô tả; nguồn nêu đồng sở hữu và vi bằng, chưa xác minh.",
    "177334404": "Giá CSV 2,36 tỷ; mô tả chỉ ghi 2,xx tỷ. Nguồn nói đang làm sổ đồng sở hữu, chưa xác minh.",
    "178975935": "Diện tích thông thủy 55 m². Nguồn dự kiến bàn giao quý 1/2027 và đã thanh toán 50% hợp đồng; AVAILABLE là đang chào bán, không phải sẵn ở.",
    "179091723": "Diện tích thông thủy 79,3 m², tim tường 85,8 m². Giá toàn bộ 6,2 tỷ; hơn 2 tỷ là tiền đã thanh toán. Hướng Tây Nam không rõ cửa hay ban công nên không gán trường hướng.",
    "177707045": "Diện tích sử dụng 90 m²; diện tích sổ đỏ 50 m². Hai cơ sở diện tích được giữ trong mô tả nguồn.",
    "177978327": "Nguồn ghi tầng 2x; không tự đoán số tầng.",
    "179101902": "Nguồn ghi 23/50 m² nhưng không giải thích rõ cơ sở từng diện tích; giữ diện tích CSV 50 m².",
    "179074399": "CSV 67,5 m²; mô tả làm tròn 68 m². Giữ độ chính xác CSV, cần xác minh.",
    "179099147": "Diện tích thông thủy 100 m²; giá CSV 4,65 tỷ tương thích mô tả 4,6x tỷ.",
    "179069846": "CSV 22 tỷ, mô tả nhỉnh 22 tỷ; đây là giá chào xấp xỉ.",
    "179094358": "Mô tả lặp lại diện tích 82 m²; dùng 82 m² thay cho CSV 83 m².",
    "178576594": "Diện tích CSV 34 m² gồm 27 m² trên sổ và sân xây thêm. Nguồn ghi 4,5 tầng, 4 tầng và tầng 5 là tum; để số tầng chưa xác định.",
    "177807883": "Một tầng và gác lửng theo nguồn. Nguồn nêu nhà trên đất xen kẹt; pháp lý chưa xác minh.",
    "179025591": "Nguồn ghi 5 phòng ngủ nhưng bố trí từng tầng chỉ thể hiện 4; để số phòng ngủ chưa xác định.",
    "177813039": "4 tầng chính và 1 tum; không tính tum thành một tầng hoàn chỉnh. Không có thư mục ảnh theo ID nguồn.",
    "179102089": "3 phòng ngủ hiện có; phòng làm việc có thể cải tạo không tính thành phòng ngủ. CSV ghi 4 phòng ngủ. Nhà 4 tầng chính và 1 tum.",
}


def number(raw, field, integer=False):
    if not raw.get(field):
        return None
    value = Decimal(raw[field])
    if integer:
        if value != value.to_integral_value():
            raise ValueError(f"Noninteger {field}")
        return int(value)
    return float(value)


def gallery(source, identifier, limit):
    folder = source / "homematch" / identifier
    photos, hashes = [], set()
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                continue
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if checksum in hashes:
                continue
            hashes.add(checksum)
            with Image.open(path) as picture:
                # Prefer full source pictures to tiny website thumbnails.
                pixels = picture.width * picture.height
            photos.append((path, pixels))
    large = [(path, pixels) for path, pixels in photos if pixels >= 250_000]
    selection = large if len(large) >= min(limit, len(photos)) else photos
    return [path.relative_to(source).as_posix() for path, _ in selection[:limit]]


def build(source, per_listing):
    manifest = prepare(source)
    entries = {e["id"]: e for category in ("sale_candidates", "excluded_rental_wording", "excluded_scope", "pending_transaction_review", "pending_property_review") for e in manifest[category]}
    plan = json.loads((source / "pilot-import-plan.json").read_text(encoding="utf-8"))
    accepted = {e["property"]["id"] for e in plan} | APARTMENTS.keys() | HOUSES.keys()
    excluded = {}
    for identifier, entry in entries.items():
        if identifier in accepted:
            continue
        if identifier in HELD:
            category, reason = "needs_review", HELD[identifier]
        elif identifier in PROMOTIONAL:
            category, reason = "promotional", "Whole-building, multi-listing promotion or project comparison rather than one sale property"
        elif identifier in LAND:
            category, reason = "land", "Land sale is outside the requested scope"
        elif identifier in COMMERCIAL:
            category, reason = "commercial", "Office transfer is outside the requested scope"
        else:
            category, reason = "rental", entry.get("reason", "Low-price room offering with rental/occupancy terms; not a residential sale")
        excluded[identifier] = {"category": category, "reason": reason, "sources": entry["sources"]}
    for identifier, title in {**APARTMENTS, **HOUSES}.items():
        entry = entries[identifier]
        raw = entry["raw"]
        kind = "HOUSE" if identifier in HOUSES else "APARTMENT"
        correction = CORRECTIONS.get(identifier, {})
        note = NOTES.get(identifier)
        body = {
            "id": identifier, "property_type": kind, "title": title,
            "city": "Hà Nội", "district": raw["district"],
            "price": number(raw, "price", True), "area": number(raw, "area_m2"),
            "bedrooms": number(raw, "bedrooms", True),
            "latitude": number(raw, "latitude"), "longitude": number(raw, "longitude"),
            "description": raw["description"],
            "source_provider": "nhatot", "source_listing_id": identifier,
            "source_payload": {"sources": entry["sources"], "raw": raw, "mapping_notes": {"city": "Hanoi source dataset; not independently verified", "corrections": correction, "field_review": note, "status": "User explicitly requested public and AVAILABLE on 2026-10-02; not independent availability verification"}},
            "verified_info": [],
            "unverified_info": ["Giá, diện tích, phòng ngủ, vị trí và pháp lý theo nguồn; chưa xác minh độc lập."] + ([note] if note else []),
            "availability": "UNKNOWN", "published": False,
            **correction,
        }
        photos = gallery(source, identifier, per_listing)
        item = {"property": body, "images": photos, "scope_review": {"residential_sale": True, "reason": "Reviewed description: one residential apartment/house offered at a total sale price; abbreviations and incidental building mentions interpreted in context"}}
        if not photos:
            item["no_images_reason"] = "No source image bundle for this CSV ID; no replacement images invented"
        plan.append(item)
    report = {"unique_source_ids": len(entries), "accepted": len(plan), "types": {kind: sum(e["property"]["property_type"] == kind for e in plan) for kind in ("APARTMENT", "HOUSE")}, "images": sum(len(e["images"]) for e in plan), "no_images": [e["property"]["id"] for e in plan if not e["images"]], "excluded_counts": {kind: sum(e["category"] == kind for e in excluded.values()) for kind in ("rental", "promotional", "land", "commercial", "needs_review")}, "excluded": excluded}
    assert report["accepted"] + len(excluded) == len(entries)
    return plan, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="data/new_final_nhatot")
    parser.add_argument("--per-listing", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.per_listing <= 12:
        parser.error("per-listing must be 1..12")
    source = Path(args.source)
    plan, report = build(source, args.per_listing)
    for filename, value in (("reviewed-import-plan.json", plan), ("reviewed-import-report.json", report)):
        (source / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "excluded"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
