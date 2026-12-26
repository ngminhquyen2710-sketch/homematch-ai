"""Focused role-voice regressions for the Sale AI copilot, without provider calls."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai import copilot  # noqa: E402


@pytest.mark.parametrize("text", [
    "Em ơi, anh/chị cho em biết ngân sách tối đa là bao nhiêu ạ?",
    "Dạ, em ơi, anh/chị cần mấy phòng ngủ?",
    "Em à, anh/chị muốn mua ở đâu?",
    "Em có thể cho anh biết ngân sách không?",
    "Em muốn hỏi anh/chị ngân sách là bao nhiêu?",
    "Em có thể hỏi anh/chị về ngân sách không?",
    # 2026-10-14: cac kieu con lot (loi dan "biết", "cũng", "xin phép"; goi "em" giua cau; goi khach "bạn")
    "Em muốn biết anh/chị dự tính ngân sách khoảng bao nhiêu ạ?",
    "Em cũng muốn hỏi thêm về ngân sách tối đa của anh/chị ạ?",
    "Dạ, em xin phép hỏi ngân sách của anh/chị ạ?",
    "Anh/chị dự tính ngân sách khoảng bao nhiêu ạ, em ơi?",
    "Bạn dự tính ngân sách khoảng bao nhiêu?",
])
def test_role_errors_use_safe_topic_template(text):
    question = copilot.Question(topic="budget", text=text)
    assert copilot._safe_suggested_question(question) == copilot._RULE_QUESTIONS["budget"]


@pytest.mark.parametrize("text", [
    "Dạ, anh/chị dự tính ngân sách tối đa khoảng bao nhiêu ạ?",
    "Anh cần khoảng mấy phòng ngủ ạ?",
    "Chị ưu tiên khu vực nào ạ?",
    "Em gửi anh/chị vài căn tham khảo nhé?",
    "Em có thể gửi anh/chị thông tin căn này ạ?",
    "Nhà mình có bạn bè ở cùng không ạ?",
])
def test_correct_sales_voice_is_preserved(text):
    assert copilot._safe_suggested_question(copilot.Question(topic="other", text=text)) == text


def test_unknown_topic_is_omitted_instead_of_inventing_a_rewrite():
    assert copilot._safe_suggested_question(copilot.Question(topic="conflict", text="Em ơi, hãy tăng ngân sách")) is None
    assert copilot._safe_suggested_question(copilot.Question(topic="other", text="  ")) is None


def test_active_combined_call_guards_questions_and_preserves_profile(monkeypatch):
    calls = []
    analysis = copilot.ConsultationAnalysis(
        criteria=copilot.CriteriaSnapshot(budget_max=3_000_000_000),
        missing_info=["bedrooms", "district"],
        advice=copilot.AdviceResult(ready_to_search=False, suggested_questions=[
            copilot.Question(topic="budget", text="Em ơi, anh/chị có ngân sách bao nhiêu?"),
            copilot.Question(topic="bedrooms", text="Em ơi, anh/chị cần mấy phòng ngủ?"),
            copilot.Question(topic="district", text="Em à, anh/chị mua ở đâu?"),
            copilot.Question(topic="other", text="Em muốn hỏi anh/chị thêm vài điều"),
        ]),
    )

    def invoke(schema, system, user):
        calls.append(system)
        return analysis

    monkeypatch.setattr(copilot, "_invoke_structured", invoke)
    monkeypatch.setattr(copilot, "catalog_districts", lambda: [])
    monkeypatch.setattr(copilot, "extract_criteria", lambda _: SimpleNamespace(
        budget_max=3_000_000_000, bedrooms_min=None, bedrooms_hard=True))
    monkeypatch.setattr(copilot, "feasibility_check", lambda _: {
        "matches": 1, "summary": {}, "relax_options": []})
    result = copilot._analyze_llm(
        [{"role": "customer", "text": "Ngân sách tối đa 3 tỷ."}], {"keep": []})
    assert len(calls) == 1 and copilot.QUESTION_VOICE_PROMPT in calls[0]
    assert result["mode"] == "llm" and result["criteria"]["budget_max"] == 3_000_000_000
    assert result["suggested_questions"] == [
        copilot._RULE_QUESTIONS["bedrooms"], copilot._RULE_QUESTIONS["districts"]]


def test_customer_chatbot_reply_with_wrong_voice_falls_back_to_template(monkeypatch):
    from ai import assistant
    analysis = {"criteria": {"budget_max": 3_000_000_000}, "mode": "llm", "suggested_questions": []}
    unit = {"id": "SYNTHETIC-1", "price": 3_000_000_000, "district": "Hà Đông", "status": "available"}
    monkeypatch.setattr(assistant, "analyze_conversation", lambda messages: analysis)
    monkeypatch.setattr(assistant, "prepare_customer_analysis", lambda analysis, convo, check: analysis)
    monkeypatch.setattr(assistant, "consultation_kind", lambda analysis, criteria: None)
    monkeypatch.setattr(assistant, "customer_search_phase", lambda messages: None)
    monkeypatch.setattr(assistant, "search_units", lambda criteria, query: {
        "kind": "match", "units": [unit.copy()], "alternatives": [], "label": ""})
    monkeypatch.setattr(assistant, "highlights_for", lambda units: {})
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "_write_reply", lambda transcript, facts: "Em ơi, căn này giá 3 tỷ ạ. Em muốn biết anh/chị ở mấy người?")
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm căn hộ 3 tỷ"}])
    assert output["mode"] == "rule" and "sai vai xưng hô với khách" in output["blocked"]
    assert "Em ơi" not in output["reply"] and "Em muốn biết" not in output["reply"]
