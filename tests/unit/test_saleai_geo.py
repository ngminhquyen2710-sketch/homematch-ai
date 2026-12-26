"""Khu vuc lan can Ha Noi: khach hoi quan khong co can thi goi y quan giap ranh."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai.geo import bordering, match_catalog, nearby_districts  # noqa: E402

CATALOG = ["Quận Ba Đình", "Quận Cầu Giấy", "Quận Hoàng Mai", "Huyện Gia Lâm", "Bình Thạnh"]


def test_nearby_districts_only_returns_bordering_districts_in_inventory():
    assert nearby_districts(["Tây Hồ"], CATALOG) == ["Quận Ba Đình", "Quận Cầu Giấy"]
    assert nearby_districts(["tay ho"], CATALOG) == ["Quận Ba Đình", "Quận Cầu Giấy"]  # khong dau
    assert nearby_districts(["Paris"], CATALOG) == []


def test_names_match_regardless_of_prefix_and_accents():
    assert match_catalog("Cầu Giấy", CATALOG) == "Quận Cầu Giấy"
    assert match_catalog("q. cau giay", CATALOG) == "Quận Cầu Giấy"
    assert match_catalog("Tây Hồ", CATALOG) is None


def test_bordering_explains_why_a_unit_is_close():
    assert bordering("Quận Ba Đình", ["Tây Hồ"]) == "Tây Hồ"
    assert bordering("Quận Hoàng Mai", ["Tây Hồ"]) is None


HANOI_CATALOG = ["Quận Cầu Giấy", "Quận Đống Đa", "Quận Tây Hồ", "Quận Nam Từ Liêm", "Huyện Gia Lâm", "Quận Hà Đông"]


def test_landmarks_resolve_to_their_district():
    from ai.geo import resolve_place
    assert resolve_place("Hồ Gươm") == {"kind": "landmark", "district": "Hoàn Kiếm", "inner": True}
    assert resolve_place("gần ho guom")["district"] == "Hoàn Kiếm"  # khong dau, co "gan"
    assert resolve_place("Đà Nẵng")["kind"] == "province"
    assert resolve_place("Ecopark")["kind"] == "province"  # Hung Yen, khong phai Ha Noi
    assert resolve_place("Huyện Ba Vì") == {"kind": "district", "district": "Ba Vì", "inner": False}
    assert resolve_place("khu Xyz")["kind"] == "unknown"


def test_far_suburb_has_no_neighbor_but_nearest_with_distance():
    from ai.geo import FAR_KM, nearby_districts, nearest_in_catalog
    assert nearby_districts(["Ba Vì"], HANOI_CATALOG) == []
    name, km = nearest_in_catalog("Ba Vì", HANOI_CATALOG)[0]
    assert name == "Quận Nam Từ Liêm" and km > FAR_KM
    # Hoan Kiem khong co hang nhung giap Dong Da
    assert "Quận Đống Đa" in nearby_districts(["Hoàn Kiếm"], HANOI_CATALOG)


def test_mentions_place():
    from ai.geo import mentions_place
    assert mentions_place("cho mình căn gần hồ gươm")
    assert mentions_place("Nam từ Liêm")
    assert not mentions_place("vậy ở đâu cũng được")
