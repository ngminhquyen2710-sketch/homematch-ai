"""Uoc tinh vay / tra gop cho chatbot khach (QA KB-B-03): tinh bang code, khong tim can."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai import assistant, finance  # noqa: E402

QA_B03 = ("Tôi có vốn tự có 800 triệu, muốn mua căn 2.38 tỷ và vay 1.5 tỷ trong 15 năm. "
          "Mỗi tháng tôi phải trả khoảng bao nhiêu tiền?")


def test_qa_b03_is_a_finance_question_with_annuity_range():
    assert finance.finance_question(QA_B03)
    result = finance.estimate(QA_B03)
    assert result["terms"] == {"loan": 1_500_000_000, "price": 2_380_000_000, "cash": 800_000_000,
                               "months": 180, "rate": None, "loan_ratio": None}
    plan = result["plans"][0]
    assert 14_000_000 <= plan["monthly_low"] <= plan["monthly_high"] <= 18_000_000
    assert result["gap"] == 80_000_000
    reply = finance.finance_reply(result)
    assert "tham khảo" in reply and "ngân hàng" in reply and "thiếu khoảng 80 triệu" in reply


def test_loan_ratio_and_explicit_rate():
    result = finance.estimate("căn 3 tỷ vay 70% trong 20 năm lãi suất 9% thì góp bao nhiêu")
    assert result["principal"] == 2_100_000_000 and result["rates"] == [9.0, 9.0]
    assert result["plans"][0]["monthly_low"] == finance.annuity(2_100_000_000, 9.0, 240)


def test_missing_numbers_asks_back_and_term_options_when_no_term():
    assert finance.estimate("muốn vay mua nhà, trả góp thế nào?")["status"] == "MISSING_INPUT"
    assert [p["months"] for p in finance.estimate("vay 2 tỷ thì mỗi tháng trả bao nhiêu")["plans"]] == [180, 240, 300]


def test_search_and_negotiation_are_not_finance():
    for text in ("tìm căn 2 phòng ngủ ở Cầu Giấy giá 3 tỷ", "căn này bớt cho em 200 triệu được không",
                 "tìm căn 3 tỷ, không cần vay được không?"):
        assert not finance.finance_question(text)


def test_annuity_matches_closed_form():
    assert finance.annuity(1_200_000_000, 0, 120) == 10_000_000
    assert 14_300_000 < finance.annuity(1_500_000_000, 8.0, 180) < 14_400_000


def test_chatbot_routes_finance_before_search(monkeypatch):
    def no_search(*args, **kwargs):
        raise AssertionError("finance question must not run the search/LLM pipeline")
    monkeypatch.setattr(assistant, "analyze_conversation", no_search)
    out = assistant.answer_customer([{"role": "customer", "text": QA_B03}])
    assert out["kind"] == "finance" and out["units"] == [] and "chưa có căn" not in out["reply"]
    assert "triệu" in out["reply"] and "tham khảo" in out["reply"]
