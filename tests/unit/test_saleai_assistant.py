"""Tro ly AI cho khach: phan kiem tra bang code (khong goi LLM)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai import assistant


@pytest.mark.parametrize("semantic", [
    "gần Bắc Ninh",
    "gần trường học; gần Bắc Ninh",
    " GẦN  BẮC NINH , gần trường học ",
])
def test_confirmation_mentions_near_reference_once_and_keeps_school(semantic):
    analysis = {"criteria": {"budget_max": 10_000_000_000, "bedrooms_min": 3,
                             "location_intents": [{"relation": "near", "reference_place": "Bắc Ninh"}],
                             "amenities": ["gần trường học"]}, "semantic_query": semantic}
    reply = assistant.template_reply(analysis, {"consultation_phase": "confirm"}, [], [])
    assert reply.casefold().count("bắc ninh") == 1
    assert reply.count("gần trường học") == 1
    assert "ngân sách tối đa 10 tỷ; từ 3 phòng ngủ; ưu tiên khu vực gần Bắc Ninh" in reply
    assert reply.endswith(assistant.SEARCH_CONFIRMATION)
    assert analysis["semantic_query"] == semantic


@pytest.mark.parametrize("intents, semantic", [
    ([], "gần Bắc Ninh"),
    ([{"relation": "in", "reference_place": "Bắc Ninh"}], "gần Bắc Ninh"),
    ([{"relation": "near", "reference_place": "Bắc Ninh"}], "gần Bắc Ninh để tiện đi làm"),
    ([{"relation": "near", "reference_place": "Bắc Ninh"}], "gần Bắc Ninh và gần bệnh viện"),
])
def test_confirmation_preserves_unrepresented_or_qualified_preferences(intents, semantic):
    analysis = {"criteria": {"location_intents": intents}, "semantic_query": semantic}
    reply = assistant.template_reply(analysis, {"consultation_phase": "confirm"}, [], [])
    assert "; ưu tiên " + semantic in reply


def test_money_values_read_vietnamese_shorthand():
    assert assistant.money_values("tầm 3 tỷ 5") == [3_500_000_000]
    assert assistant.money_values("giá 3.05 tỷ, cọc 200tr") == [3_050_000_000, 200_000_000]
    assert assistant.money_values("900.000.000 đồng") == [900_000_000]


def test_reply_promising_discount_or_hold_is_blocked():
    facts = "- mã APT005, giá 3.05 tỷ"
    assert assistant.check_reply("Dạ em bớt cho anh 100 triệu và giữ căn đến thứ 6 ạ.", facts, "")
    # tu choi / chuyen chuyen vien thi khong phai cam ket
    assert not assistant.check_reply(assistant.HANDOFF, facts, "")


def test_reply_with_price_not_in_facts_is_blocked():
    facts = "- mã APT005, giá 3.05 tỷ"
    assert not assistant.check_reply("Căn APT005 giá 3.05 tỷ ạ.", facts, "tầm 3 tỷ 5")
    assert not assistant.check_reply("Đúng tầm 3 tỷ 5 anh/chị đưa ra ạ.", facts, "tầm 3 tỷ 5")
    assert assistant.check_reply("Căn APT005 giá 2.8 tỷ ạ.", facts, "tầm 3 tỷ 5")


def test_negotiation_amount_is_not_budget():
    topics, amounts = assistant.negotiation_topics("căn này bớt cho em 200 triệu được không, giữ căn giúp em nhé")
    assert topics and 200_000_000 in amounts
    # doi tieu chi khong phai mac ca
    assert assistant.negotiation_topics("thôi giảm xuống 2 phòng ngủ cũng được")[0] == []


def test_template_reply_hands_negotiation_to_sale():
    found = {"kind": "ask", "units": [], "label": ""}
    reply = assistant.template_reply({"suggested_questions": []}, found, [], [], ["bớt cho"])
    assert "chuyên viên" in reply


def test_public_unit_keeps_only_public_fields():
    unit = assistant.public_unit({"id": "APT1", "price": 1, "verified_info": ["x"], "description": "sdt 09..."})
    assert "verified_info" not in unit and "description" not in unit


@pytest.fixture
def customer_pipeline(monkeypatch):
    analysis = {"criteria": {"budget_max": 3_000_000_000, "bedrooms_min": 2, "property_type": "APARTMENT"}, "mode": "llm",
                "suggested_questions": [], "ready_to_search": True, "feasibility": {"matches": 1}}
    unit = {"id": "SYNTHETIC-1", "price": 3_000_000_000, "district": "Hà Đông",
            "status": "AVAILABLE", "verified_info": ["PRIVATE"], "description": "PRIVATE"}
    monkeypatch.setattr(assistant, "analyze_conversation", lambda messages: analysis)
    monkeypatch.setattr(assistant, "feasibility_check", lambda criteria: analysis.get("feasibility", {"matches": 1}))
    monkeypatch.setattr(assistant, "search_units", lambda criteria, query: {
        "kind": "match", "units": [unit.copy()], "alternatives": [], "label": ""})
    monkeypatch.setattr(assistant, "highlights_for", lambda units: {"SYNTHETIC-1": ["Synthetic highlight"]})
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    return analysis


def test_customer_orchestration_replaces_unsupported_price_and_redacts_units(customer_pipeline, monkeypatch):
    monkeypatch.setattr(assistant, "_write_reply", lambda transcript, facts: "Căn này giá 2.8 tỷ ạ.")
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm căn hộ 3 tỷ, cứ tìm luôn"}])
    assert output["mode"] == "rule" and output["blocked"]
    assert "2.8" not in output["reply"]
    assert output["units"][0]["id"] == "SYNTHETIC-1"
    assert "verified_info" not in output["units"][0] and "description" not in output["units"][0]


def test_customer_orchestration_masks_transcript_and_provider_failure_uses_template(customer_pipeline, monkeypatch, caplog):
    transcripts = []

    def unavailable(transcript, facts):
        transcripts.append(transcript)
        raise RuntimeError("synthetic provider failure")

    monkeypatch.setattr(assistant, "_write_reply", unavailable)
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm căn 3 tỷ, gọi 0901234567, cứ tìm luôn"}])
    assert "0901234567" not in transcripts[0]
    assert output["mode"] == "rule" and output["reply"] and output["units"]
    assert 'customer_reply_fallback' in caplog.text
    assert 'synthetic provider failure' not in caplog.text


def test_reply_inventing_amenities_is_blocked():
    facts = "Nhu cầu hệ thống hiểu được: từ 3 phòng ngủ\n- mã 1, Hoàng Mai, giá 3.95 tỷ\nCâu nên hỏi khách: anh/chị có cần bể bơi không?"
    assert assistant.check_reply("Các căn đều có bể bơi và gần trường học ạ.", facts, "")
    # phu dinh / nhac lai mong muon cua khach thi khong phai khang dinh
    assert not assistant.check_reply("Dạ hiện chưa có thông tin về bể bơi của các căn này ạ.", facts, "")
    assert not assistant.check_reply("Căn có bể bơi ạ.", facts + "\n- mã 2, giá 3.95 tỷ, tiện ích: hồ bơi", "")


def test_trailing_summary_line_is_dropped():
    reply = "Dạ em gửi anh/chị 3 căn phù hợp ạ.\n3 căn, giá 4.45-4.65 tỷ, khu vực Gia Lâm, 82-100 m²."
    assert assistant._clean_reply(reply) == "Dạ em gửi anh/chị 3 căn phù hợp ạ."


@pytest.mark.parametrize("criteria,question", [
    ({"property_type": "APARTMENT"}, "ngân sách"),
    ({"budget_max": 3_000_000_000}, "phòng ngủ"),
])
@pytest.mark.parametrize("mode", ["llm", "rule"])
def test_customer_asks_before_searching(customer_pipeline, monkeypatch, criteria, question, mode):
    customer_pipeline.update(criteria=criteria, mode=mode, ready_to_search=False)

    def unexpected(*args):
        pytest.fail("Incomplete consultation must not search or rewrite copilot advice")

    monkeypatch.setattr(assistant, "search_units", unexpected)
    monkeypatch.setattr(assistant, "_write_reply", unexpected)
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm căn hộ"}])
    assert output["kind"] == "ask" and output["units"] == []
    assert question in output["reply"] and output["reply"].count("?") == 1
    assert output["mode"] == mode


def test_customer_sends_one_copilot_question_and_preserves_roles(customer_pipeline, monkeypatch):
    seen = []
    analysis = {**customer_pipeline, "criteria": {}, "ready_to_search": False,
                "suggested_questions": ["Anh/chị dự tính ngân sách bao nhiêu ạ?",
                                        "Anh/chị cần mấy phòng ngủ ạ?", "Anh/chị muốn ở đâu ạ?"]}
    monkeypatch.setattr(assistant, "analyze_conversation", lambda messages: seen.extend(messages) or analysis)
    output = assistant.answer_customer([
        {"role": "customer", "text": "Tìm nhà"},
        {"role": "assistant", "text": "Anh/chị muốn ở đâu ạ?"},
        {"role": "customer", "text": "Hà Đông"},
    ])
    assert seen[1]["role"] == "sale"
    assert output["reply"] == analysis["suggested_questions"][0]
    assert output["units"] == []


def test_customer_resolves_conflict_before_showing_alternatives(customer_pipeline, monkeypatch):
    customer_pipeline.update(ready_to_search=False, feasibility={
        "matches": 0, "relax_options": ["nâng ngân sách lên 3.5 tỷ → 2 căn"]},
        suggested_questions=["Dạ với ngân sách này chưa có căn ạ.", "Anh/chị có thể điều chỉnh ngân sách không ạ?"])
    monkeypatch.setattr(assistant, "search_units", lambda *args: pytest.fail("Do not silently relax"))
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm nhà 3 tỷ, 2 phòng ngủ"}])
    assert output["kind"] == "conflict" and output["units"] == []
    assert "3.5 tỷ" in output["reply"] and "tìm theo hướng điều chỉnh" in output["reply"]
    # A later explicit change is reanalyzed and can search normally.
    customer_pipeline.update(criteria={"budget_max": 3_500_000_000, "bedrooms_min": 2},
                             ready_to_search=True, feasibility={"matches": 1}, suggested_questions=[])
    monkeypatch.setattr(assistant, "search_units", lambda criteria, query: {
        "kind": "match", "units": [], "alternatives": [], "label": ""})
    monkeypatch.setattr(assistant, "_write_reply", lambda *args: "Dạ em đã cập nhật nhu cầu của anh/chị ạ.")
    next_turn = assistant.answer_customer([
        {"role": "customer", "text": "Tìm nhà 3 tỷ, 2 phòng ngủ"},
        {"role": "assistant", "text": output["reply"]},
        {"role": "customer", "text": "Tăng lên 3.5 tỷ nhé, cứ tìm luôn"},
    ])
    assert next_turn["kind"] == "match"
    assert next_turn["criteria"]["budget_max"] == 3_500_000_000


def test_customer_discusses_conversation_conflict_with_available_inventory(customer_pipeline):
    customer_pipeline.update(ready_to_search=False, warnings=["Số phòng ngủ chưa thống nhất."],
                             suggested_questions=["Anh/chị muốn chốt 2 hay 3 phòng ngủ ạ?"])
    output = assistant.answer_customer([{"role": "customer", "text": "2 hay 3 phòng nhỉ"}])
    assert output["kind"] == "conflict" and output["units"] == []
    assert "2 hay 3" in output["reply"] and "xác nhận lại" in output["reply"]


def test_customer_declining_details_can_browse_without_repeated_questions(customer_pipeline, monkeypatch):
    customer_pipeline.update(criteria={}, ready_to_search=False,
                             declined_topics=["budget", "bedrooms", "district"], missing_info=[])
    monkeypatch.setattr(assistant, "_write_reply", lambda *args: "Dạ em gửi anh/chị căn tham khảo ạ.")
    output = assistant.answer_customer([{"role": "customer", "text": "Cứ tìm luôn đi"}])
    assert output["kind"] == "match" and output["units"]


def test_missing_location_is_clarified_even_with_basic_criteria(customer_pipeline):
    customer_pipeline.update(missing_info=["khu vực"], suggested_questions=["Anh/chị ưu tiên khu vực nào ạ?"])
    output = assistant.answer_customer([{"role": "customer", "text": "3 tỷ, 2 phòng ngủ"}])
    assert output["kind"] == "ask" and output["units"] == []
    assert "khu vực nào" in output["reply"]


def test_search_inventory_race_does_not_show_relaxed_or_closest_cards(monkeypatch):
    calls = []

    def retrieve(criteria, query, top_k):
        calls.append(criteria)
        return {"no_match": True, "recommendations": [{"apartment": {"id": "WRONG"}}],
                "relax_options": [{"label": "nâng ngân sách lên 4 tỷ", "count": 2, "criteria": {}}]}

    monkeypatch.setattr(assistant, "retrieve", retrieve)
    result = assistant.search_units(assistant.Criteria(budget_max=3_000_000_000), "")
    assert len(calls) == 1
    assert result["kind"] == "conflict" and result["units"] == []
    assert result["alternatives"] == ["nâng ngân sách lên 4 tỷ (2 căn)"]


def test_asked_unit_remains_available_during_clarification(customer_pipeline, monkeypatch):
    customer_pipeline.update(criteria={}, ready_to_search=False, referenced_units=[
        {"id": "SYNTHETIC-1", "price": 3_000_000_000, "status": "sold"}])
    output = assistant.answer_customer([{"role": "customer", "text": "SYNTHETIC-1 còn không"}])
    assert output["units"] == [] and output["referenced_units"][0]["status"] == "sold"
    assert "đã bán" in output["reply"] and "ngân sách" in output["reply"]


def test_rejected_copilot_commitment_is_not_resent_by_fallback(customer_pipeline):
    customer_pipeline.update(criteria={}, ready_to_search=False,
                             suggested_questions=["Em cam kết giữ căn cho anh/chị, ngân sách bao nhiêu ạ?"])
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm nhà"}])
    assert output["blocked"] and output["mode"] == "rule"
    assert "cam kết" not in output["reply"] and "giữ căn" not in output["reply"]
    assert "ngân sách" in output["reply"]


def test_location_examples_use_matching_inventory_not_model_catalog_examples(customer_pipeline):
    customer_pipeline.update(missing_info=["khu vực"], feasibility={
        "matches": 1, "matching_districts": ["Huyện Thanh Trì"]}, suggested_questions=[
        "Dạ, anh/chị muốn mua nhà ở khu vực nào ạ? (ví dụ: Quận Bắc Từ Liêm, Huyện Gia Lâm)"])
    output = assistant.answer_customer([{"role": "customer", "text": "2 phòng ngủ, tối đa 3 tỷ"}])
    assert output["kind"] == "ask"
    assert "Huyện Thanh Trì" in output["reply"]
    assert "Bắc Từ Liêm" not in output["reply"] and "Gia Lâm" not in output["reply"]
    assert "với các điều kiện" in output["reply"]


def test_location_question_without_inventory_evidence_omits_examples(customer_pipeline):
    customer_pipeline.update(missing_info=["khu vực"], suggested_questions=[
        "Anh/chị muốn ở quận nào, ví dụ Bắc Từ Liêm, Gia Lâm?"], feasibility={"matches": 1})
    output = assistant.answer_customer([{"role": "customer", "text": "Tìm nhà 3 tỷ"}])
    assert output["reply"] == "Anh/chị ưu tiên khu vực nào ạ?"


def test_unfiltered_nearby_statement_does_not_bypass_grounded_location_question(customer_pipeline):
    customer_pipeline.update(missing_info=["khu vực"], suggested_questions=[
        "Dạ khu vực này chưa có căn, bên em có căn ở Gia Lâm, anh/chị muốn xem không ạ?"],
        feasibility={"matches": 1, "matching_districts": ["Huyện Thanh Trì"]})
    output = assistant.answer_customer([{"role": "customer", "text": "3 tỷ, 2 phòng ngủ"}])
    assert "Thanh Trì" in output["reply"] and "Gia Lâm" not in output["reply"]


def test_inventory_conflict_asks_about_proposed_adjustment_not_property_type(customer_pipeline):
    customer_pipeline.update(missing_info=["loại nhà"], ready_to_search=False,
                             feasibility={"matches": 0, "relax_options": [
                                 "giữ ngân sách, mở rộng ra khu vực khác → Huyện Thanh Trì 2PN: 1 căn, 2.25 tỷ"]},
                             suggested_questions=["Dạ, anh/chị muốn mua căn hộ hay nhà riêng ạ?"])
    output = assistant.answer_customer([{"role": "customer", "text": "2 phòng ngủ, tối đa 3 tỷ ở Gia Lâm"}])
    assert output["kind"] == "conflict" and "Thanh Trì" in output["reply"]
    assert "tìm theo hướng điều chỉnh" in output["reply"]
    assert "căn hộ hay nhà riêng" not in output["reply"]


def test_analysis_and_recommendations_enforce_the_same_customer_location(customer_pipeline, monkeypatch):
    customer_pipeline.update(criteria={"budget_max": 3_000_000_000, "bedrooms_min": 2,
                                       "districts": ["Huyện Gia Lâm"], "districts_hard": False})
    seen = []
    monkeypatch.setattr(assistant, "feasibility_check", lambda criteria: seen.append(criteria) or {
        "matches": 0, "matching_districts": [], "relax_options": []})
    monkeypatch.setattr(assistant, "search_units", lambda *args: pytest.fail("No strict location match"))
    output = assistant.answer_customer([{"role": "customer", "text": "Gia Lâm"}])
    assert seen[0].districts_hard and output["criteria"]["districts_hard"]
    assert output["kind"] == "conflict" and output["units"] == []


@pytest.mark.parametrize("first,second,expected_kind", [
    ("Tìm căn hộ", "Ngân sách tối đa 3 tỷ, 2 phòng ngủ ở Hà Đông", "ask"),
    ("Ngân sách tối đa 1 tỷ, 2 phòng ngủ ở Hà Đông", "Tăng ngân sách lên 3 tỷ", "conflict"),
])
def test_real_rule_consultation_searches_only_after_customer_supplies_or_changes_criteria(
        monkeypatch, first, second, expected_kind):
    from ai import copilot, retriever
    from db import database
    from db.models import Property
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Property(id="CONSULTATION-1", property_type="APARTMENT", title="Căn hộ thử nghiệm",
                             city="Hà Nội", district="Quận Hà Đông", bedrooms=2, area=70,
                             price=3_000_000_000, availability="AVAILABLE", published=True, archived=False,
                             verified_info=[], unverified_info=[], amenity_codes=[]))
        session.commit()
    for module in (database, copilot, retriever):
        monkeypatch.setattr(module, "get_session", lambda: Session(engine))
    monkeypatch.setattr(copilot, "llm_available", lambda: False)
    monkeypatch.setattr(assistant, "llm_available", lambda: False)
    monkeypatch.setattr(assistant, "highlights_for", lambda units: {})
    try:
        messages = [{"role": "customer", "text": first}]
        initial = assistant.answer_customer(messages)
        assert initial["kind"] == expected_kind and initial["units"] == []
        assert "?" in initial["reply"]
        messages.extend([{"role": "assistant", "text": initial["reply"]},
                         {"role": "customer", "text": second + ", cứ tìm luôn"}])
        final = assistant.answer_customer(messages)
        assert final["kind"] == "match", final
        assert final["units"][0]["id"] == "CONSULTATION-1"
        assert final["criteria"]["budget_max"] == 3_000_000_000
        assert final["criteria"]["bedrooms_min"] == 2
    finally:
        engine.dispose()


def test_real_inventory_area_examples_remain_matches_when_customer_selects_them(monkeypatch):
    from ai import copilot, retriever
    from db import database
    from db.models import Property
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        for code, district, price, published in [
            ("EXPENSIVE-1", "Quận Bắc Từ Liêm", 5_000_000_000, True),
            ("EXPENSIVE-2", "Huyện Gia Lâm", 4_000_000_000, True),
            ("MATCH", "Huyện Thanh Trì", 2_250_000_000, True),
            ("HIDDEN", "Huyện Gia Lâm", 2_000_000_000, False),
        ]:
            session.add(Property(id=code, property_type="APARTMENT", title=code, city="Hà Nội",
                                 district=district, bedrooms=2, area=70, price=price,
                                 availability="AVAILABLE", published=published, archived=False,
                                 verified_info=[], unverified_info=[], amenity_codes=[]))
        session.commit()
    for module in (database, copilot, retriever):
        monkeypatch.setattr(module, "get_session", lambda: Session(engine))
    monkeypatch.setattr(copilot, "llm_available", lambda: False)
    monkeypatch.setattr(assistant, "llm_available", lambda: False)
    monkeypatch.setattr(assistant, "highlights_for", lambda units: {})
    try:
        messages = [{"role": "customer", "text": "Ngân sách tối đa 2.5 tỷ, cần 2 phòng ngủ"}]
        initial = assistant.answer_customer(messages)
        assert initial["kind"] == "ask" and "Huyện Thanh Trì" in initial["reply"]
        assert "Gia Lâm" not in initial["reply"] and "Bắc Từ Liêm" not in initial["reply"]
        messages.extend([{"role": "assistant", "text": initial["reply"]},
                         {"role": "customer", "text": "Huyện Thanh Trì, cứ tìm luôn"}])
        selected = assistant.answer_customer(messages)
        assert selected["kind"] == "match", selected
        assert [unit["id"] for unit in selected["units"]] == ["MATCH"]
    finally:
        engine.dispose()
