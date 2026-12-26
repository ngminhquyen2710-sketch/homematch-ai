from src.agent.consistency import BEDROOM_CONFLICT_NOTE, resolve_bedrooms


def test_contradictory_bedrooms_are_cleared_and_flagged():
    # eval stress-11: "1 phòng ngủ nhưng bắt buộc 3 phòng riêng cho con" -> khong loc voi 1 phong
    profile = {"bedrooms": 1, "unresolved_hard": ["gia đình bắt buộc phải có 3 phòng riêng cho con cái"]}
    out = resolve_bedrooms(profile, "Tôi cần căn hộ 1 phòng ngủ nhưng bắt buộc 3 phòng riêng cho con.", {})
    assert out["bedrooms"] is None
    assert BEDROOM_CONFLICT_NOTE.format(values="1, 3") in out["unknown"]


def test_bare_number_is_not_taken_as_bedrooms():
    # eval stress-01b: "Hà Đông, 5, 70" -> khong tu gan 5 phong ngu
    assert resolve_bedrooms({"bedrooms": 5}, "Anh cần căn ở Hà Đông, 5, 70.", {})["bedrooms"] is None
    assert resolve_bedrooms({"bedrooms": 3}, "Thủ Đức, nhà có 4 người ở", {"bedrooms": 3})["bedrooms"] == 3


def test_explicit_bedroom_mentions_are_kept():
    for text, beds in (("cần 3pn 2wc", 3), ("can cc 2n 2vs", 2), ("3 phòng ngủ... thôi 2 phòng cũng được", 2)):
        assert resolve_bedrooms({"bedrooms": beds}, text, {})["bedrooms"] == beds
