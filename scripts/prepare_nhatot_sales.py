"""Prepare a source-preserving sales manifest; never writes to a server."""

import argparse
import csv
import json
import re
from pathlib import Path

RENTAL = re.compile(r"thuê|\btrọ\b|/\s*tháng|triệu\s*/\s*th|cọc\s*\d*\s*tháng", re.I)
SALE = re.compile(r"\bbán\b|\bmua\b|chuyển\s+nhượng", re.I)
OUT_OF_SCOPE = re.compile(r"bán\s+đất|đất\s+nền|lô\s+đất|văn\s+phòng|mặt\s+bằng|shophouse|khách\s+sạn|tòa\s+nhà|toà\s+nhà|nhà\s+xưởng|ki[ốo]t", re.I)
APARTMENT = re.compile(r"căn\s+hộ|chung\s+cư", re.I)
HOUSE = re.compile(r"bán\s+nhà|nhà\s+riêng|nhà\s+phố|nhà\s+mặt\s+phố|biệt\s+thự", re.I)


def prepare(source):
    source = Path(source)
    listings = {}
    for path in sorted(source.glob("nhatot_*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for record, row in enumerate(csv.DictReader(stream), 2):
                identifier = row["id"]
                entry = listings.setdefault(identifier, {"id": identifier, "sources": [], "raw": row})
                entry["sources"].append({"file": path.name, "record": record})
                # Refuse conflicting duplicate facts instead of picking a file arbitrarily.
                for field, value in row.items():
                    previous = entry["raw"][field]
                    if field in ("price", "bedrooms", "area_m2", "latitude", "longitude") and value and previous:
                        value, previous = float(value), float(previous)
                    if value != previous:
                        raise ValueError(f"Conflicting {field} for listing {identifier}")
    categories = ("sale_candidates", "excluded_rental_wording", "excluded_scope", "pending_transaction_review", "pending_property_review")
    result = {"policy": "Residential apartment/house sales only; exclude rental, land and commercial wording; ambiguous property or promotional posts require review; never invent missing values", **{k: [] for k in categories}}
    for entry in listings.values():
        row = entry["raw"]
        match = RENTAL.search(row["description"])
        if match:
            entry["reason"] = "Rental wording: " + match.group()
            result["excluded_rental_wording"].append(entry)
            continue
        # A low price is a review flag, not proof of rent or a corrected sale price.
        if not SALE.search(row["description"]) or float(row["price"]) < 100_000_000:
            entry["reason"] = "No explicit sale wording or price below 100 million VND needs unit/transaction review"
            result["pending_transaction_review"].append(entry)
            continue
        scope = OUT_OF_SCOPE.search(row["description"])
        if scope:
            entry["reason"] = "Excluded land/commercial wording: " + scope.group()
            result["excluded_scope"].append(entry)
            continue
        apartment, house = bool(APARTMENT.search(row["description"])), bool(HOUSE.search(row["description"]))
        if apartment == house:
            entry["reason"] = "Unclear or mixed residential type; review property and promotional scope"
            result["pending_property_review"].append(entry)
            continue
        entry["proposed_property_type"] = "APARTMENT" if apartment else "HOUSE"
        folder = source / "homematch" / entry["id"]
        entry["image_sources"] = [str(p.relative_to(source)) for p in sorted(folder.iterdir()) if p.is_file()] if folder.is_dir() else []
        entry["missing_source_fields"] = [f for f in ("project", "location", "status", "legal_status", "handover_status", "floor", "direction", "bedrooms") if not row.get(f)]
        entry["publish_ready"] = False
        entry["review_notes"] = ["Sale wording and proposed type require review; they do not verify availability, legal status, price basis or absence of promotional content", "Import as an UNKNOWN draft in properties; exclude rent, land and commercial inventory; never fabricate floor or bedrooms"]
        result["sale_candidates"].append(entry)
    result["summary"] = {k: len(result[k]) for k in categories}
    result["summary"]["unique_source_ids"] = len(listings)
    assert sum(result["summary"][k] for k in categories) == len(listings)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="data/new_final_nhatot")
    parser.add_argument("--output", default="data/new_final_nhatot/sales-manifest.json")
    args = parser.parse_args()
    report = prepare(args.source)
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
