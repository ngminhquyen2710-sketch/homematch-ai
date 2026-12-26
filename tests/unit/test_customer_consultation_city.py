"""Customer city scope, optional-detail refusal and the transition into search."""
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from ai import assistant, copilot, retriever
from ai.schemas import Criteria
from db import database
from db.models import Property


@pytest.fixture
def inventory(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        for identifier, city, kind, price in [
            ('HANOI-HOUSE', 'Hà Nội', 'HOUSE', 4_500_000_000),
            ('HANOI-APT', 'Hà Nội', 'APARTMENT', 3_000_000_000),
            ('OTHER-CITY', 'Đà Nẵng', 'HOUSE', 3_000_000_000),
        ]:
            session.add(Property(id=identifier, property_type=kind, title=identifier, city=city,
                                 district='Quận Hà Đông' if city == 'Hà Nội' else 'Quận Hải Châu',
                                 bedrooms=2, area=70, price=price, availability='AVAILABLE',
                                 published=True, archived=False, verified_info=[], unverified_info=[], amenity_codes=[]))
        session.commit()
    for module in (database, copilot, retriever):
        monkeypatch.setattr(module, 'get_session', lambda: Session(engine))
    monkeypatch.setattr(assistant, 'highlights_for', lambda units: {})
    yield engine
    engine.dispose()


@pytest.mark.parametrize('name', ['Hà Nội', 'hà nội', 'Ha Noi', 'TP. Hà Nội', 'Thành phố Hà Nội'])
def test_city_in_district_field_is_normalized_without_unknown_place_warning(inventory, name):
    data = {'districts': [name]}
    warnings, question, places = copilot._clean_districts(data, released=False)
    assert data['cities'] == ['Hà Nội'] and data['districts'] == []
    assert warnings == [] and question is None and places == []


def test_city_and_specific_district_both_remain_constraints(inventory):
    data = {'districts': ['Hà Nội', 'Hà Đông'], 'districts_hard': True}
    copilot._clean_districts(data, released=False)
    assert data['cities'] == ['Hà Nội'] and data['districts'] == ['Quận Hà Đông']


def test_known_city_without_inventory_is_not_an_unknown_place(monkeypatch):
    monkeypatch.setattr(copilot, 'catalog_districts', lambda: [])
    monkeypatch.setattr(copilot, 'catalog_cities', lambda: [])
    data = {'districts': ['hà nội']}
    warnings, question, places = copilot._clean_districts(data, released=False)
    assert data['cities'] == ['Hà Nội']
    assert warnings == [] and question is None and places == []


def test_rule_search_preserves_city_house_budget_and_bedrooms(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'llm_available', lambda: False)
    output = assistant.answer_customer([{
        'role': 'customer', 'text': 'Tìm nhà riêng 2 phòng ngủ ở hà nội, ngân sách tối đa 5 tỷ, cứ tìm luôn'}])
    assert output['kind'] == 'match'
    assert [unit['id'] for unit in output['units']] == ['HANOI-HOUSE']
    assert output['criteria']['cities'] == ['Hà Nội']
    assert 'Khách nhắc' not in output['reply']


def test_declining_optional_details_searches_even_when_model_readiness_stays_false(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: True)
    monkeypatch.setattr(assistant, 'llm_available', lambda: True)
    monkeypatch.setattr(assistant, '_write_reply', lambda *args: 'Em gửi anh/chị các căn phù hợp bên dưới ạ.')
    turn = 0

    def model(schema, system, user):
        budget = 5_000_000_000 if turn >= 2 else None
        kind = 'HOUSE' if turn >= 3 else None
        missing = ['budget'] if turn == 1 else ['loại nhà'] if turn == 2 else ['household']
        question = ('Anh/chị dự tính ngân sách tối đa khoảng bao nhiêu ạ?' if turn == 1
                    else 'Anh/chị muốn mua căn hộ hay nhà riêng ạ?' if turn == 2
                    else 'Anh/chị dự tính sẽ sinh hoạt bao nhiêu người hoặc mục đích sử dụng nhà là gì ạ?')
        topic = 'budget' if turn == 1 else 'other' if turn == 2 else 'household'
        # Deliberately place the city in districts and omit model-declared refusal.
        return copilot.ConsultationAnalysis(
            criteria=copilot.CriteriaSnapshot(budget_max=budget, bedrooms_min=2,
                                              property_type=kind, districts=['hà nội']),
            missing_info=missing,
            advice=copilot.AdviceResult(ready_to_search=False,
                                        suggested_questions=[copilot.Question(topic=topic, text=question)]))

    monkeypatch.setattr(copilot, '_invoke_structured', model)
    messages = []
    for text in [
        'Xin chào tôi đang tìm nhà có 2 phòng ngủ ở hà nội',
        'Tôi đang tính tầm 5 tỷ',
        'EM muốn nhà riêng',
        'Những phần đó em chưa biết, cứ tìm luôn',
        'Em không muốn tìm tiếp, bạn tìm nhà đi',
        'Giữ nguyên điều kiện, tìm nhà đi',
    ]:
        turn += 1
        messages.append({'role': 'customer', 'text': text})
        output = assistant.answer_customer(messages)
        assert 'Khách nhắc' not in output['reply'] and 'chưa nhận ra' not in output['reply']
        if turn <= 3:
            assert output['kind'] == 'ask' and '?' in output['reply']
        else:
            assert output['kind'] == 'match', output
            assert [unit['id'] for unit in output['units']] == ['HANOI-HOUSE']
            assert 'điều kiện chính' in output['reply'] and '?' not in output['reply']
            assert output['criteria']['budget_max'] == 5_000_000_000
            assert output['criteria']['bedrooms_min'] == 2
            assert output['criteria']['property_type'] == 'HOUSE'
        messages.append({'role': 'assistant', 'text': output['reply']})


def test_proceed_request_does_not_relax_existing_hard_requirements(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'llm_available', lambda: False)
    output = assistant.answer_customer([
        {'role': 'customer', 'text': 'Nhà riêng 2 phòng ngủ ở Hà Nội, tối đa 1 tỷ'},
        {'role': 'assistant', 'text': 'Anh/chị muốn điều chỉnh ngân sách không ạ?'},
        {'role': 'customer', 'text': 'Giữ nguyên điều kiện, tìm nhà đi'},
    ])
    assert output['units'] == [] and output['kind'] == 'conflict'
    assert output['criteria']['budget_max'] == 1_000_000_000
    assert output['criteria']['cities'] == ['Hà Nội']


def test_latest_city_is_from_customer_not_assistant(inventory):
    facts = copilot.latest_customer_facts([
        {'role': 'customer', 'text': 'Nhà riêng ở Hà Nội'},
        {'role': 'sale', 'text': 'Anh/chị muốn xem căn ở Đà Nẵng không?'},
    ])
    assert facts['cities'] == ['Hà Nội']
    changed = copilot._apply_customer_facts(Criteria(cities=['Hà Nội']), [
        {'role': 'customer', 'text': 'Hà Nội'}, {'role': 'customer', 'text': 'Đổi sang Đà Nẵng'}], set())
    assert changed.cities == ['Đà Nẵng']


@pytest.mark.parametrize('text', ['ở Hà Nội gần Bắc Ninh', 'ở Hà Nội gần ranh giới Bắc Ninh', 'nhà ở Hà Nội giáp Bắc Ninh'])
def test_nearby_city_is_a_reference_not_a_second_required_city(inventory, text):
    from ai.extractor import city_mentions, city_proximity_preferences, extract_criteria
    assert city_mentions(text) == ['Hà Nội']
    assert city_proximity_preferences(text)
    extracted = extract_criteria(text + ', nhà riêng 2 phòng ngủ, tối đa 5 tỷ')
    assert extracted.cities == ['Hà Nội']
    assert 'Bắc Ninh' in extracted.semantic_query
    with Session(inventory) as session:
        assert [row.id for row in retriever._hard_filter(session, Criteria.model_validate(extracted.to_dict()))] == ['HANOI-HOUSE']


def test_another_primary_city_is_supported(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'llm_available', lambda: False)
    output = assistant.answer_customer([{'role': 'customer', 'text': 'Nhà riêng 2 phòng ngủ ở Đà Nẵng, tối đa 5 tỷ, cứ tìm luôn'}])
    assert output['kind'] == 'match'
    assert [unit['id'] for unit in output['units']] == ['OTHER-CITY']


def test_historical_internal_warning_cannot_be_repeated_as_a_question():
    analysis = {'criteria': {'bedrooms_min': 2, 'cities': ['Hà Nội']},
                'suggested_questions': ['Dạ em cần làm rõ: Khách nhắc chưa nhận ra Hà Nội, ngân sách bao nhiêu ạ?'],
                'warnings': ['Khách nhắc chưa nhận ra vị trí Hà Nội — cần hỏi lại.']}
    reply = assistant.template_reply(analysis, {'kind': 'ask', 'units': []}, [], [])
    assert 'Khách nhắc' not in reply and 'cần hỏi lại' not in reply
    assert 'ngân sách' in reply and '?' in reply


def test_later_household_answer_restores_real_conflict_check(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: True)
    analysis = copilot.ConsultationAnalysis(
        criteria=copilot.CriteriaSnapshot(budget_max=5_000_000_000, bedrooms_min=2,
                                          cities=['Hà Nội'], property_type='HOUSE'),
        household='6 người',
        advice=copilot.AdviceResult(ready_to_search=False,
            warnings=[copilot.Warning(topic='household', text='Cần xác nhận số phòng cho 6 người.')],
            suggested_questions=[copilot.Question(topic='conflict', text='Nhà mình có 6 người, anh/chị muốn giữ 2 phòng ngủ ạ?')]))
    monkeypatch.setattr(copilot, '_invoke_structured', lambda *args: analysis)
    output = assistant.answer_customer([
        {'role': 'customer', 'text': 'Nhà riêng ở Hà Nội, 5 tỷ, 2 phòng ngủ'},
        {'role': 'assistant', 'text': 'Nhà mình có mấy người ạ?'},
        {'role': 'customer', 'text': 'Em chưa biết'},
        {'role': 'assistant', 'text': 'Em gửi anh/chị căn phù hợp'},
        {'role': 'customer', 'text': 'Nhà em sẽ có 6 người'},
    ])
    assert output['kind'] == 'conflict' and output['units'] == []
    assert '6 người' in output['reply']
