"""Copilot / tro ly khach: khu vuc khach bo ("o dau cung duoc"), phan loai noi kho khong ban, ngan sach vo ly."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai import copilot  # noqa: E402
from ai.schemas import SearchArgs  # noqa: E402

CATALOG = ["Quận Cầu Giấy", "Quận Đống Đa", "Quận Tây Hồ", "Quận Nam Từ Liêm", "Quận Hà Đông"]


def _customer(*texts):
    return [{"role": "customer", "text": t} for t in texts]


def test_anywhere_releases_location_until_customer_names_a_place_again():
    assert copilot.location_released(_customer("căn gần Hồ Gươm", "Nam từ Liêm", "Vậy ở đâu cũng được"))
    assert copilot.location_released(_customer("khu vực nào cũng được, miễn 3 phòng ngủ"))
    assert not copilot.location_released(_customer("ở đâu cũng được", "à thôi lấy Cầu Giấy"))
    assert not copilot.location_released(_customer("căn nào cũng được"))  # khong noi ve khu vuc


def test_places_are_classified_not_listed():
    verdicts = {p["label"]: p["verdict"] for p in copilot.assess_places(["Hồ Gươm", "Ba Vì", "Đà Nẵng", "Xyz"], CATALOG)}
    assert verdicts == {"Hồ Gươm": "near", "Ba Vì": "far", "Đà Nẵng": "outside", "Xyz": "unknown"}


def test_rejection_message_is_direct_and_short(monkeypatch):
    monkeypatch.setattr(copilot, "catalog_cities", lambda: ["Hà Nội"])
    places = copilot.assess_places(["Ba Vì", "Đà Nẵng"], CATALOG)
    message = copilot._district_rejection_message(places)
    assert "chỉ bán nhà ở Hà Nội" in message and "khá xa" in message and " km" in message
    # khong liet ke toan bo kho nhu truoc
    assert "Cầu Giấy" not in message


def test_released_location_clears_districts():
    data = {"districts": ["Hồ Gươm", "Nam Từ Liêm"], "districts_hard": True}
    copilot._clean_districts(data, released=True)
    assert data["districts"] == [] and data["districts_hard"] is False


def test_unrealistic_budget_is_said_plainly():
    args = SearchArgs(budget_max=1_000_000_000, bedrooms_min=3)
    warnings, questions = copilot._budget_reality(args, {"matches": 0, "cheapest_without_budget": 4_500_000_000})
    assert warnings and "4.5 tỷ" in questions[0]
    # lech it (tren 70%) -> de phuong an "nang ngan sach" xu ly, khong noi la vo ly
    assert copilot._budget_reality(SearchArgs(budget_max=4_000_000_000), {
        "matches": 0, "cheapest_without_budget": 4_500_000_000}) == ([], [])
