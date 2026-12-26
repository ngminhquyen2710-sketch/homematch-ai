"""Read-only source audit. Never changes the CSVs, images, or database."""

import argparse
import csv
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image


def audit(source):
    source = Path(source)
    result = {"files": {}, "images": {}, "issues": []}
    all_ids = []
    datasets = {}
    for path in sorted(source.glob("nhatot_*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
            fields = reader.fieldnames
        ids = [r["id"] for r in rows]
        datasets[path.name] = {r["id"]: r for r in rows}
        all_ids.extend(ids)
        summary = {
            "rows": len(rows), "fields": fields,
            "missing": {f: sum(not (r.get(f) or "").strip() for r in rows) for f in fields},
            "duplicate_ids": [k for k, n in Counter(ids).items() if n > 1],
            "categories": {f: dict(Counter(r[f] for r in rows)) for f in ("status", "legal_status", "handover_status")},
            "numeric_ranges": {}, "rental_signals": [], "sale_signals": [],
            "absent_sale_ai_fields": [f for f in ("floor", "direction", "verified_info", "unverified_info") if f not in fields],
        }
        for row_number, row in enumerate(rows, 2):
            def issue(field, reason):
                result["issues"].append({"file": path.name, "record": row_number, "id": row["id"], "field": field, "reason": reason})

            if None in row or any(v is None for v in row.values()):
                issue("csv", "Column count differs from header")
            for field in ("id", "project", "district", "status"):
                if not (row.get(field) or "").strip():
                    issue(field, "Missing required Sale AI value")
            for field, low, high in (("price", 0, 100_000_000_000), ("area_m2", 0, 1000), ("bedrooms", 0, 6), ("latitude", -90, 90), ("longitude", -180, 180)):
                value = row.get(field)
                if not value:
                    if field in ("price", "area_m2", "bedrooms"):
                        issue(field, "Missing required catalog value")
                    continue
                try:
                    number = float(value)
                    valid = math.isfinite(number) and (low <= number <= high if field in ("latitude", "longitude") else low < number <= high)
                    if field in ("price", "bedrooms"):
                        valid = valid and number.is_integer()
                    if not valid:
                        issue(field, "Outside current catalog limits or non-integral count/currency")
                except ValueError:
                    issue(field, "Invalid number")
            for field in ("amenities", "image_urls"):
                try:
                    value = json.loads(row[field] or "[]")
                    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                        issue(field, "Expected JSON array of strings")
                except (ValueError, TypeError):
                    issue(field, "Invalid JSON array")
            if len(row.get("description") or "") > 4000:
                issue("description", "Exceeds 4000 characters")
            if re.search(r"cho\s+thuê|/\s*tháng|triệu\s*/\s*th|phòng\s+trọ", row.get("description", ""), re.I):
                summary["rental_signals"].append(row["id"])
            if re.search(r"\bbán\b", row.get("description", ""), re.I):
                summary["sale_signals"].append(row["id"])
        for field in ("price", "area_m2", "bedrooms", "latitude", "longitude"):
            numbers = []
            for row in rows:
                try:
                    value = float(row[field])
                    if math.isfinite(value):
                        numbers.append(value)
                except (ValueError, TypeError):
                    pass
            summary["numeric_ranges"][field] = [min(numbers), max(numbers)] if numbers else None
        summary["missing_image_bundles"] = [i for i in ids if not (source / "homematch" / i).is_dir()]
        result["files"][path.name] = summary
    folders = [p for p in (source / "homematch").iterdir() if p.is_dir()]
    image_report = {"bundles": len(folders), "files": 0, "bytes": 0, "formats": Counter(), "invalid": [], "duplicate_files": [], "over_12_images": [], "empty_bundles": [], "orphan_bundles": sorted(p.name for p in folders if p.name not in set(all_ids))}
    for folder in sorted(folders):
        files = [p for p in sorted(folder.iterdir()) if p.is_file()]
        if not files:
            image_report["empty_bundles"].append(folder.name)
        hashes = defaultdict(list)
        unique_valid = 0
        for path in files:
            image_report["files"] += 1
            image_report["bytes"] += path.stat().st_size
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            hashes[checksum].append(path.name)
            try:
                with Image.open(path) as img:
                    image_report["formats"][img.format] += 1
                    if img.format not in ("JPEG", "PNG", "WEBP") or img.width * img.height > 40_000_000 or path.stat().st_size > 10 * 1024 * 1024:
                        raise ValueError("Exceeds provider/app format, pixel or byte limit")
                    img.verify()
                unique_valid += 1
            except Exception as exc:
                image_report["invalid"].append({"path": str(path.relative_to(source)), "reason": str(exc)})
        duplicate_count = 0
        for names in hashes.values():
            if len(names) > 1:
                duplicate_count += len(names) - 1
                image_report["duplicate_files"].append({"id": folder.name, "files": names})
        if unique_valid - duplicate_count > 12:
            image_report["over_12_images"].append({"id": folder.name, "unique_images": unique_valid - duplicate_count})
    image_report["formats"] = dict(image_report["formats"])
    result["images"] = image_report
    result["unique_listing_ids"] = len(set(all_ids))
    result["cross_file_overlaps"] = []
    names = list(datasets)
    for index, name in enumerate(names):
        for other in names[index + 1:]:
            for identifier in sorted(datasets[name].keys() & datasets[other].keys()):
                left, right = datasets[name][identifier], datasets[other][identifier]
                differences = []
                for field in fields:
                    a, b = left[field], right[field]
                    if field in ("price", "area_m2", "bedrooms", "latitude", "longitude") and a and b:
                        try:
                            a, b = float(a), float(b)
                        except ValueError:
                            pass
                    if a != b:
                        differences.append(field)
                result["cross_file_overlaps"].append({"id": identifier, "files": [name, other], "conflicting_fields": differences})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="data/new_final_nhatot")
    parser.add_argument("--output", default="data/new_final_nhatot/audit-report.json")
    args = parser.parse_args()
    report = audit(args.source)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"files": {k: {**v, "rental_signals": len(v["rental_signals"]), "sale_signals": len(v["sale_signals"]), "missing_image_bundles": len(v["missing_image_bundles"])} for k, v in report["files"].items()}, "images": {k: len(v) if isinstance(v, list) else v for k, v in report["images"].items()}, "issues_by_field": dict(Counter(i["field"] for i in report["issues"])), "unique_listing_ids": report["unique_listing_ids"], "cross_file_overlaps": len(report["cross_file_overlaps"]), "conflicting_overlaps": sum(bool(x["conflicting_fields"]) for x in report["cross_file_overlaps"])}, ensure_ascii=False, indent=2))
