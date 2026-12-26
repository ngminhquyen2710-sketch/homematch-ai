from src.agent.rules import apply_rules, primary_text

CATALOG = [
    {"id": "P1", "name": "Bình Thạnh Riverside", "district": "Bình Thạnh"},
    {"id": "P2", "name": "Thủ Đức Garden", "district": "Thủ Đức"},
    {"id": "P3", "name": "Bình Chánh Plaza", "district": "Bình Chánh"},
]


def run(text, **profile):
    base = {"bedrooms": None, "project_ids": [], "preferences": [], "min_floor": None, "max_floor": None,
            "unresolved_hard": [], "districts": []}
    return apply_rules({**base, **profile}, text, CATALOG)


def test_explicit_project_id_or_name_is_kept():
    assert run("căn 3PN tại P2 Thủ Đức")["project_ids"] == ["P2"]
    assert run("tại dự án Bình Thạnh Riverside")["project_ids"] == ["P1"]
    assert run("căn hộ P22 khác")["project_ids"] == []  # khong khop nham P2


def test_single_project_district_maps_but_standalone_homes_block_it():
    assert run("căn 2PN ở Thủ Đức")["project_ids"] == ["P2"]
    mixed = [{**CATALOG[1], "district_has_standalone": True}]
    assert apply_rules({"project_ids": [], "districts": []}, "nhà ở Thủ Đức", mixed)["project_ids"] == []


def test_branch_alternatives_do_not_override_main_need():
    text = "Khách cần căn 2 phòng ngủ giá 3 tỷ tại P1, nhưng nếu có căn 3 tỷ 3PN tại P3 thì lấy, còn không thì xem 1PN P2"
    assert "P3" not in primary_text(text)
    out = run(text, unresolved_hard=["có thể 3PN hoặc 1PN"])
    assert out["bedrooms"] == 2 and out["project_ids"] == ["P1"]


def test_either_room_count_takes_minimum_and_real_contradiction_stays_open():
    assert run("căn 1 phòng ngủ hoặc 2 phòng ngủ")["bedrooms"] == 1
    out = run("cần 1 phòng ngủ nhưng bắt buộc 3 phòng riêng cho con", unresolved_hard=["bắt buộc 3 phòng"])
    assert out["bedrooms"] is None


def test_floor_bounds_follow_customer_numbers():
    assert run("tầng thấp dưới tầng 7")["max_floor"] == 6
    out = run("tầng từ 10 đến 18")
    assert (out["min_floor"], out["max_floor"]) == (10, 18)
    assert run("trên tầng 20")["min_floor"] == 21
    assert run("dưới tầng 7 ... à thôi dưới tầng 9")["max_floor"] == 8  # latest strict bound


def test_preferences_survive_noise_and_negation():
    assert run("căn P2 <script>alert('XSS')</script> có ban công Đông && '1'='1'")["preferences"] == ["east"]
    assert run("ban công Đông Nam hoặc Đông")["preferences"] == ["east"]
    assert run("ban công Đông Nam")["preferences"] == []
    assert run("không cần tầng cao")["preferences"] == []
    assert run("ưu tiên tầng cao mát mẻ")["preferences"] == ["high_floor"]


def test_multi_turn_branch_cut_is_per_message():
    text = "nếu có căn rẻ thì tốt\nthôi lấy căn 2 phòng ngủ tại P1"
    assert "P1" in primary_text(text)


def test_rejected_model_values_are_removed_and_unrelated_positive_values_survive():
    assert run("không muốn ở dự án P2", project_ids=["P2"])["project_ids"] == []
    assert run("không muốn căn 2 phòng ngủ", bedrooms=2)["bedrooms"] is None
    assert run("ban công không hướng Đông", preferences=["east", "park"])["preferences"] == ["park"]
    assert run("không cần vay nhưng muốn tầng cao")["preferences"] == ["high_floor"]


def test_project_correction_and_unaccented_catalog_name():
    assert run("P1. Đổi lại, chọn P2", project_ids=["P1"])["project_ids"] == ["P2"]
    assert run("tai du an Thu Duc Garden")["project_ids"] == ["P2"]


def test_unmapped_district_blocks_partial_project_inference():
    result = run("Thủ Đức hoặc quận 7", districts=["Thủ Đức", "Quận 7"])
    assert result["project_ids"] == []


def test_correction_of_another_field_does_not_clear_floor_bounds():
    result = run("Tầng từ 10 đến 18. Đổi lại, chọn P2")
    assert (result["min_floor"], result["max_floor"]) == (10, 18)


def test_model_cannot_invent_high_floor_from_quality_or_building_height():
    for text in ("Căn hộ cao cấp, ưu tiên ban công Đông", "Tìm căn hộ trong tòa nhà cao 30 tầng", "Tìm căn hộ 2PN"):
        assert "high_floor" not in run(text, preferences=["high_floor"])["preferences"]
    assert run("Căn hộ cao cấp, ưu tiên tầng cao", preferences=["high_floor"])["preferences"] == ["high_floor"]


def test_unrelated_turn_retains_previous_floor_preference_but_explicit_refusal_clears_it():
    previous = {"preferences": ["high_floor"]}
    result = apply_rules({"preferences": ["high_floor"]}, "Đổi ngân sách thành 4 tỷ", CATALOG, previous=previous)
    assert result["preferences"] == ["high_floor"]
    result = apply_rules({"preferences": ["high_floor"]}, "Không cần tầng cao nữa", CATALOG, previous=previous)
    assert result["preferences"] == []


def test_budget_semantics_defaults_to_property_price_and_firm():
    result = run("Tôi cần tìm mua căn hộ chung cư cao cấp tại quận Cầu Giấy, Hà Nội.")
    assert result["budget_basis"] == "PROPERTY_PRICE"
    assert result["budget_limit"] == "FIRM"


def test_budget_semantics_all_in_and_flexible():
    result = run("Ngân sách 3 tỷ trọn gói bao gồm thuế phí")
    assert result["budget_basis"] == "ALL_IN"
    result = run("Ngân sách tầm 3 tỷ linh hoạt có thể cố thêm")
    assert result["budget_limit"] == "FLEXIBLE"


def test_unaccented_strict_and_inclusive_floor_bounds():
    assert run("tang tren 12, tang 12 khong lay")["min_floor"] == 13
    assert run("tang duoi 9")["max_floor"] == 8
    assert run("không quá tầng 7")["max_floor"] == 7
    assert run("từ tầng 20")["min_floor"] == 20
    assert run("không dưới tầng 7")["max_floor"] is None


def test_impossible_floor_bounds_are_not_silently_reordered_or_dropped():
    for text in ("tầng từ 15 đến 10", "tang toi thieu 15 va toi da tang 10", "tầng tối thiểu 15, đồng thời tối da 10", "tầng tối thiểu 15, đồng thời tối da 10. phải đáp ứng cả 2"):
        result = run(text)
        assert result["min_floor"] is None and result["max_floor"] is None
        assert any("Mâu thuẫn" in n and "15" in n and "10" in n for n in result["unresolved_hard"])
    assert run("trên tầng 80")["unresolved_hard"]
    assert run("dưới tầng 0")["unresolved_hard"]
    assert run("tầng tối thiểu 15, tối đa 3 tỷ")["max_floor"] is None
    assert run("tầng tối thiểu 15, ngân sách tối đa 3")["max_floor"] is None


def test_studio_and_rental_intents_remain_explicit_when_unsupported():
    result = run("mua studio không có phòng ngủ riêng", bedrooms=1)
    assert result["bedrooms"] == 0 and any("studio" in n for n in result["unresolved_hard"])
    assert run("không chọn studio", bedrooms=2)["bedrooms"] == 2
    result = run("tim thue can ho toi da 18tr/thang", budget=18_000_000)
    assert result["budget"] is None
    assert any("18tr/thang" in n for n in result["unresolved_hard"])
    assert run("không muốn thuê căn hộ", budget=3_000_000_000)["budget"] == 3_000_000_000


def test_explicitly_undecided_housing_type_is_not_inferred():
    assert run("kiểu nhà gì mình chưa chốt", property_type="HOUSE")["property_type"] is None
    assert run("mua nhà riêng ở Cầu Giấy", property_type="HOUSE")["property_type"] == "HOUSE"


def test_nearby_location_is_not_an_inside_location_or_inferred_project():
    result = run("mua nhà gần Bắc Ninh, cách tối đa 5 km", cities=["Bắc Ninh"])
    assert result["cities"] == [] and any("5 km" in n for n in result["unresolved_hard"])
    result = run("nhà ở Bắc Ninh", cities=["Bắc Ninh"])
    assert result["cities"] == ["Bắc Ninh"]


def test_missing_loan_inputs_are_named_without_inventing_values():
    result = run("tính vay với", loan_requested=True, cash=0, annual_rate_pct=None, months=120)
    assert result["cash"] == 0 and result["annual_rate_pct"] is None
    assert result["unknown"] == ["Lãi suất năm chưa rõ — cần hỏi lại khách"]

