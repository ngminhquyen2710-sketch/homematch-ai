import csv

from scripts.prepare_nhatot_sales import prepare


def test_preparation_separates_residential_scope_and_rental_wording(tmp_path):
    path = tmp_path / "nhatot_mixed.csv"
    rows = [
        {"id": "house", "description": "Bán nhà riêng 4 tầng", "price": "5000000000"},
        {"id": "flat", "description": "Bán căn hộ chung cư", "price": "3000000000"},
        {"id": "land", "description": "Bán lô đất", "price": "3000000000"},
        {"id": "office", "description": "Bán văn phòng", "price": "3000000000"},
        {"id": "rental", "description": "Bán căn hộ đang cho thuê", "price": "3000000000"},
        {"id": "unclear", "description": "Bán bất động sản", "price": "3000000000"},
        {"id": "mixed", "description": "Bán nhà riêng hoặc căn hộ", "price": "3000000000"},
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    result = prepare(tmp_path)
    assert result["summary"] == {"sale_candidates": 2, "excluded_rental_wording": 1, "excluded_scope": 2, "pending_transaction_review": 0, "pending_property_review": 2, "unique_source_ids": 7}
    assert {row["proposed_property_type"] for row in result["sale_candidates"]} == {"APARTMENT", "HOUSE"}
    assert all(not row["publish_ready"] for row in result["sale_candidates"])
