from src.agent.money import UNCLEAR_BUDGET_NOTE, budget_mentions, sanitize_budget


def test_unitless_small_amounts_are_not_trusted_as_budget():
    # eval stress-04a / 02a / 13: LLM gan 100 trieu, 15 trieu cho so khong ro don vi
    for text, wrong in (("cần 3pn 2wc 100 đổ lại", 100_000_000), ("khoảng 100", 100_000_000),
                        ("budget tầm 15M", 15_000_000)):
        out = sanitize_budget({"budget": wrong}, text)
        assert out["budget"] is None
        assert UNCLEAR_BUDGET_NOTE in out["unknown"]


def test_price_per_square_metre_times_area():
    # eval stress-18: "40 củ một mét" x 80 m2 = 3.2 ty (LLM tra 3.2 trieu)
    text = "Sale: Mức giá anh quan tâm khoảng bao nhiêu ạ?\nKhách: Tầm 40 củ một mét đổ lại thôi em"
    assert sanitize_budget({"budget": 3_200_000, "min_area": 80.0}, text)["budget"] == 3_200_000_000
    assert sanitize_budget({"budget": None, "min_area": 70.0}, "đơn giá tầm 45 triệu/m2")["budget"] == 3_150_000_000


def test_explicit_latest_amount_wins_over_model():
    assert sanitize_budget({"budget": 10_000_000_000}, "toi muon doi sang can 5 ti")["budget"] == 5_000_000_000
    assert sanitize_budget({"budget": 5_000_000_000}, "dưới 5... thôi chốt tối đa 5.5 tỷ")["budget"] == 5_500_000_000
    assert sanitize_budget({"budget": None}, "ngân sách 900000000")["budget"] == 900_000_000


def test_amounts_that_are_not_the_purchase_budget_are_ignored():
    assert budget_mentions("Có căn nào rẻ hơn 300 triệu không em?") == []
    assert budget_mentions("giá 4.2 tỷ, có sẵn tiền mặt 1.5 tỷ, đặt cọc 200 triệu") == [4_200_000_000]
    assert budget_mentions("thuê 15 triệu/tháng") == []
    assert budget_mentions("đơn giá 45 triệu/m2") == []
    # loi cua Sale (hay nhac gia can) khong tinh
    assert sanitize_budget({"budget": 1_700_000_000}, "Sale: căn này giá 2 tỷ ạ\nKhách: rẻ hơn 300 triệu nhé")["budget"] == 1_700_000_000


def test_unitless_amount_answering_budget_question_is_kept():
    # eval stress-17a: "tầm 4" tra loi cau hoi ngan sach — LLM hieu 4 ty, code khong duoc pha
    assert sanitize_budget({"budget": 4_000_000_000}, "Thủ Đức, tầm 4")["budget"] == 4_000_000_000


def test_half_billion_and_strict_caps_preserve_explicit_precision():
    for text in ("tối đa 3 tỷ rưỡi", "toi da 3 ty ruoi", "không quá 3,5 tỷ"):
        assert sanitize_budget({"budget": 3_000_000_000}, text)["budget"] == 3_500_000_000
    assert sanitize_budget({}, "giá dưới 2 tỷ rưỡi")["budget"] == 2_499_999_999
    assert sanitize_budget({}, "dưới 3 tỷ, đúng 3 tỷ thì không lấy")["budget"] == 2_999_999_999
    assert sanitize_budget({}, "dưới 3 tỷ, đổi lại tối đa 3 tỷ")["budget"] == 3_000_000_000
    result = sanitize_budget({}, "không dưới 3 tỷ")
    assert result["budget"] is None and result["unresolved_hard"]


def test_half_billion_cash_does_not_replace_purchase_cap():
    assert budget_mentions("giá tối đa 5 tỷ rưỡi, có sẵn 1 tỷ rưỡi") == [5_500_000_000]


def test_unitless_cap_is_ambiguous_even_when_model_invents_a_large_valid_budget():
    for text in ("căn hộ 100 đổ lại", "tim nha 75 do lai", "120 trở xuống"):
        result = sanitize_budget({"budget": 100_000_000_000}, text)
        assert result["budget"] is None and UNCLEAR_BUDGET_NOTE in result["unknown"]
    assert sanitize_budget({}, "giá 3 tỷ đổ lại")["budget"] == 3_000_000_000
