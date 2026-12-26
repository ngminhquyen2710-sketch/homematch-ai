from unittest.mock import Mock

from src.api.routes.sale_ai import existing_unit_codes
from src.core.pii import mask_pii, unit_code_candidates


def test_masks_only_phone_and_personal_id():
    assert mask_pii("sdt 0912345678, CCCD 079123456789, CMND 123456789") == "sdt [SĐT], CCCD [CCCD], CMND [CCCD]"
    assert mask_pii("số căn cước 012345678") == "số căn cước [CCCD]"
    # khong che ten/email; khong nham "Quận Hoàng Mai" la ten nguoi
    text = "Anh tên là Bằng, email bang@gmail.com, tìm căn ở Quận Hoàng Mai"
    assert mask_pii(text) == text


def test_keeps_unit_codes_by_context_or_inventory():
    assert mask_pii("Tôi quan tâm đến căn hộ 177707045.") == "Tôi quan tâm đến căn hộ 177707045."
    assert mask_pii("xem NHATOT-177707045 với APT012") == "xem NHATOT-177707045 với APT012"
    assert mask_pii("177707045 còn không ạ") == "[CCCD] còn không ạ"
    assert mask_pii("177707045 còn không ạ", keep={"177707045"}) == "177707045 còn không ạ"
    # SDT dung sau chu "căn" van bi che
    assert mask_pii("căn 0912345678") == "căn [SĐT]"


def test_personal_id_context_always_wins_over_inventory_match():
    text = "177707045 còn không ạ? CMND của em là 177707045"
    assert mask_pii(text, keep={"177707045"}) == "177707045 còn không ạ? CMND của em là [CCCD]"


def test_money_is_not_mistaken_for_personal_id():
    for text in ("ngân sách 900000000", "giá dưới 800000000đ", "khoảng 100000000000", "tầm 900.000.000 đồng"):
        assert mask_pii(text) == text


def test_inventory_lookup_only_for_bare_numbers():
    assert unit_code_candidates("177707045 còn không, ngân sách 900000000, CCCD 123456789") == ["177707045"]
    in_stock = Mock()
    in_stock.execute.return_value.fetchone.return_value = {"exists": 1}
    assert existing_unit_codes(in_stock, ["177707045 còn không ạ"]) == {"177707045"}
    not_in_stock = Mock()
    not_in_stock.execute.return_value.fetchone.return_value = None
    assert existing_unit_codes(not_in_stock, ["179999999 còn không ạ"]) == set()
