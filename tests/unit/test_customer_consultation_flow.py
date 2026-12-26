"""Customer-only feature intake, search consent, and post-result refinement."""
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from ai import assistant, copilot, retriever
from ai.customer_consultation import prepare_customer_analysis
from db import database
from db.models import Property


@pytest.fixture
def chat_inventory(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        for identifier, city, bedrooms, price, amenities in [
            ('SCHOOL', 'Hà Nội', 2, 4_000_000_000, ['school']),
            ('THREE-BEDS', 'Hà Nội', 3, 4_450_000_000, []),
            ('WRONG-CITY', 'Đà Nẵng', 2, 3_000_000_000, ['school']),
            ('TOO-EXPENSIVE', 'Hà Nội', 2, 6_000_000_000, ['school']),
        ]:
            session.add(Property(id=identifier, property_type='APARTMENT', title=identifier,
                city=city, district='Quận Hà Đông', bedrooms=bedrooms, area=80, price=price,
                availability='AVAILABLE', published=True, archived=False, verified_info=[],
                unverified_info=[], amenity_codes=amenities))
        session.commit()
    for module in (database, copilot, retriever):
        monkeypatch.setattr(module, 'get_session', lambda: Session(engine))
    monkeypatch.setattr(retriever, 'embeddings_available', lambda: False)
    monkeypatch.setattr(assistant, 'highlights_for', lambda units: {})
    monkeypatch.setattr(assistant, 'llm_available', lambda: False)
    yield engine
    engine.dispose()


def analysis(**updates):
    base = {'criteria': {'budget_max': 5_000_000_000, 'bedrooms_min': 2, 'cities': ['Hà Nội']},
            'mode': 'rule', 'feasibility': {'matches': 2}, 'blocking_warnings': [],
            'suggested_questions': ['Anh/chị mong muốn diện tích khoảng bao nhiêu ạ?'],
            'missing_info': ['diện tích'], 'semantic_query': ''}
    return {**base, **updates}


def send(messages, text):
    messages.append({'role': 'customer', 'text': text})
    result = assistant.answer_customer(messages)
    messages.append({'role': 'assistant', 'text': result['reply']})
    return result


def test_features_then_confirmation_then_search_is_customer_only(chat_inventory, monkeypatch):
    original = analysis()
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: original)
    messages = []
    features = send(messages, 'Tôi muốn căn ở Hà Nội, 2 phòng ngủ, khoảng 5 tỷ')
    assert features['units'] == [] and assistant.FEATURE_QUESTION in features['reply']
    confirmation = send(messages, 'Chưa có ưu tiên thêm')
    assert confirmation['units'] == [] and assistant.SEARCH_CONFIRMATION in confirmation['reply']
    assert 'từ 2 phòng ngủ' in confirmation['reply'] and '5 tỷ' in confirmation['reply']
    results = send(messages, 'Được, cứ tìm luôn')
    assert results['kind'] == 'match'
    assert {unit['id'] for unit in results['units']} == {'SCHOOL', 'THREE-BEDS'}
    assert original == analysis()  # Customer policy must not mutate copilot advice.


def test_declined_area_survives_recommendations_and_feature_refinement(chat_inventory, monkeypatch):
    current = analysis()
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: deepcopy(current))
    messages = [
        {'role': 'customer', 'text': 'Xin chào tôi muốn một căn ở Hà Nội'},
        {'role': 'assistant', 'text': 'Anh/chị dự tính ngân sách khoảng bao nhiêu ạ?'},
        {'role': 'customer', 'text': '2 phòng ngủ, khoảng 5 tỷ'},
        {'role': 'assistant', 'text': 'Anh/chị mong muốn diện tích căn hộ khoảng bao nhiêu ạ?'},
    ]
    features = send(messages, 'Tôi đang chưa biết')
    assert assistant.FEATURE_QUESTION in features['reply'] and 'diện tích' not in features['reply']
    confirmation = send(messages, 'Không có ưu tiên thêm')
    assert assistant.SEARCH_CONFIRMATION in confirmation['reply']
    first = send(messages, 'Được, cứ tìm luôn')
    assert first['kind'] == 'match'
    # Simulate the model forgetting basics and inventing area while turning an
    # availability question into a mandatory feature filter.
    current = analysis(criteria={'area_min': 90, 'area_hard': True,
                                 'amenities': ['gần trường học'], 'amenities_hard': True},
                       semantic_query='gần bệnh viện', feasibility={'matches': 0},
                       blocking_warnings=['Kho hiện không có căn đáp ứng tất cả điều kiện bắt buộc.'])
    refined = send(messages, 'Vậy có căn nào gần trường học hay gần bệnh viện không?')
    assert refined['kind'] == 'match' and 'diện tích' not in refined['reply']
    assert refined['criteria']['budget_max'] == 5_000_000_000
    assert refined['criteria']['bedrooms_min'] == 2 and refined['criteria']['cities'] == ['Hà Nội']
    assert refined['criteria']['area_min'] is None and not refined['criteria']['amenities_hard']
    narrowed = send(messages, 'Vậy nếu chỉ gần trường học thì sao? Bạn có gợi ý gì không?')
    assert narrowed['kind'] == 'match' and 'diện tích' not in narrowed['reply']
    assert narrowed['criteria']['amenities'] == ['gần trường học']
    assert narrowed['units'][0]['id'] == 'SCHOOL'
    assert assistant.FEATURE_QUESTION not in narrowed['reply']


def test_declined_optional_detail_does_not_itself_authorize_search(chat_inventory, monkeypatch):
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: analysis())
    messages = [{'role': 'customer', 'text': '2 phòng ngủ ở Hà Nội, 5 tỷ'},
                {'role': 'assistant', 'text': assistant.FEATURE_QUESTION}]
    result = send(messages, 'Tôi không biết')
    assert result['units'] == [] and assistant.SEARCH_CONFIRMATION in result['reply']


def test_negative_search_confirmation_waits_without_cards(chat_inventory, monkeypatch):
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: analysis())
    messages = [{'role': 'customer', 'text': '2 phòng ngủ ở Hà Nội, 5 tỷ'},
                {'role': 'assistant', 'text': assistant.FEATURE_QUESTION},
                {'role': 'customer', 'text': 'Không có ưu tiên thêm'},
                {'role': 'assistant', 'text': assistant.SEARCH_CONFIRMATION}]
    result = send(messages, 'Chưa tìm nhé')
    assert result['units'] == [] and '?' not in result['reply']


def test_direct_search_request_bypasses_optional_intake(chat_inventory, monkeypatch):
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: analysis())
    result = assistant.answer_customer([{'role': 'customer', 'text': '2 phòng ngủ ở Hà Nội, 5 tỷ, cứ tìm luôn'}])
    assert result['kind'] == 'match' and result['units']


def test_real_rule_intake_examples_do_not_become_customer_requirements(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = []
    first = send(messages, 'Tôi muốn căn ở Hà Nội, 2 phòng ngủ, khoảng 5 tỷ')
    assert assistant.FEATURE_QUESTION in first['reply']
    confirmation = send(messages, 'Không có ưu tiên thêm')
    assert assistant.SEARCH_CONFIRMATION in confirmation['reply']
    assert confirmation['criteria']['amenities'] == []
    result = send(messages, 'Được, cứ tìm luôn')
    assert {unit['id'] for unit in result['units']} == {'SCHOOL', 'THREE-BEDS'}
    assert result['criteria']['amenities'] == []


def test_explicit_required_feature_is_not_relaxed(chat_inventory):
    original = analysis(criteria={'budget_max': 5_000_000_000, 'bedrooms_min': 2, 'cities': ['Hà Nội'],
                                 'amenities': ['gần trường học'], 'amenities_hard': True})
    result = prepare_customer_analysis(original, [{'role': 'customer',
        'text': '2 phòng ngủ, Hà Nội, 5 tỷ, bắt buộc gần trường học'}], copilot.feasibility_check)
    assert result['criteria']['amenities_hard']


def test_added_preference_keeps_an_existing_mandatory_amenity(chat_inventory):
    original = analysis(criteria={'budget_max': 5_000_000_000, 'bedrooms_min': 2, 'cities': ['Hà Nội'],
                                 'amenities': ['hồ bơi'], 'amenities_hard': True})
    result = prepare_customer_analysis(original, [
        {'role': 'customer', 'text': 'Hà Nội, 5 tỷ, 2 phòng ngủ, bắt buộc có hồ bơi'},
        {'role': 'assistant', 'text': 'Em gửi anh/chị các căn phù hợp bên dưới'},
        {'role': 'customer', 'text': 'Có căn nào gần trường học không?'},
    ], copilot.feasibility_check)
    assert result['criteria']['amenities_hard']
    assert 'hồ bơi' in result['criteria']['amenities']


def test_offered_district_remains_available_after_shorthand_budget_confirmation(chat_inventory, monkeypatch):
    with Session(chat_inventory) as session:
        session.get(Property, 'THREE-BEDS').district = 'Quận Bắc Từ Liêm'
        session.commit()
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = []
    offered = send(messages, 'Nhà 3pn tầm 4 tỷ 5, ưu tiên gần trường học')
    assert offered['criteria']['budget_max'] == 4_500_000_000
    assert 'Quận Bắc Từ Liêm' in offered['reply']
    assert 'Quận Hà Đông' not in offered['reply']  # Only 2-bedroom stock there.
    features = send(messages, 'Quận Bắc Từ Liêm')
    assert 'đã ghi nhận ưu tiên gần trường học' in features['reply']
    assert 'bổ sung ưu tiên' in features['reply']
    confirmation = send(messages, 'Như tôi đã đề cập')
    assert 'ngân sách tối đa 4.5 tỷ' in confirmation['reply']
    assert 'gần trường học' in confirmation['reply']
    results = send(messages, 'ok')
    assert results['kind'] == 'match', results['reply']
    assert [unit['id'] for unit in results['units']] == ['THREE-BEDS']
    assert results['criteria']['budget_max'] == 4_500_000_000
    assert results['criteria']['bedrooms_min'] == 3


@pytest.mark.parametrize('consent', ['Oke', 'oke!', 'Okie', 'Okay', 'Ô kê', 'Đồng ý'])
def test_one_affirmative_searches_after_contextual_feature_question(chat_inventory, monkeypatch, consent):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = []
    features = send(messages, 'Nhà ở Hà Nội 3pn tầm 4 tỷ 5, ưu tiên gần trường học')
    assert 'đã ghi nhận ưu tiên gần trường học' in features['reply']
    assert 'bệnh viện' not in features['reply']
    confirmation = send(messages, 'Không')
    assert assistant.SEARCH_CONFIRMATION in confirmation['reply']
    assert '4.5 tỷ' in confirmation['reply'] and 'gần trường học' in confirmation['reply']
    results = send(messages, consent)
    assert results['kind'] == 'match', results['reply']
    assert [unit['id'] for unit in results['units']] == ['THREE-BEDS']


def presented_history(ids):
    from src.services.customer_chatbot import history_message
    return [
        {'role': 'customer', 'text': 'Nhà ở Hà Nội, 3pn, 4 tỷ 5, ưu tiên gần trường học, cứ tìm luôn'},
        history_message({'sender_role': 'ASSISTANT', 'text': 'Em gửi anh/chị các căn tham khảo bên dưới ạ.',
                         'payload': {'units': [{'id': identifier} for identifier in ids]}}, []),
    ]


def test_house_features_followup_answers_card_instead_of_searching(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'search_units', lambda *args: pytest.fail('Follow-up must not search again'))
    messages = presented_history(['THREE-BEDS'])
    result = send(messages, 'Vậy bạn có thể cho tôi biết nhà này có đặc điểm chính nào không')
    assert result['kind'] == 'detail' and result['units'] == []
    assert result['referenced_units'][0]['id'] == 'THREE-BEDS'
    assert '3 phòng ngủ' in result['reply'] and '80 m²' in result['reply'] and '4.45 tỷ' in result['reply']
    assert 'ý chính' not in result['reply']  # Empty highlights must not replace factual details.
    assert 'description' not in result['referenced_units'][0]


def test_nearby_card_question_overrides_original_area_conflict(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'search_units', lambda *args: pytest.fail('Do not repeat nearby recommendations'))
    messages = presented_history(['THREE-BEDS'])
    messages[0]['text'] = 'Nhà 3pn tầm 4 tỷ 5 ở Gia Lâm, ưu tiên gần trường học, cứ tìm luôn'
    messages[1]['text'] = ('Dạ khu vực anh/chị chọn hiện chưa có căn phù hợp, em gửi anh/chị các căn '
                           'ở khu vực lân cận đang mở bán để tham khảo ạ.')
    result = send(messages, 'Vậy bạn có thể cho tôi biết nhà này có đặc điểm chính nào không')
    assert result['kind'] == 'detail' and result['units'] == []
    assert '3 phòng ngủ' in result['reply'] and '4.45 tỷ' in result['reply']
    assert 'lân cận' not in result['reply'] and assistant.SEARCH_CONFIRMATION not in result['reply']


@pytest.mark.parametrize('availability, published, archived, expected', [
    ('SOLD', True, False, 'đã bán'), ('HELD', True, False, 'không còn mở bán'),
    ('AVAILABLE', False, False, 'không có trong danh sách'),
    ('AVAILABLE', True, True, 'không có trong danh sách'),
])
def test_followup_reloads_visibility_and_status(chat_inventory, monkeypatch, availability, published, archived, expected):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    with Session(chat_inventory) as session:
        unit = session.get(Property, 'THREE-BEDS')
        unit.availability, unit.published, unit.archived = availability, published, archived
        session.commit()
    result = send(presented_history(['THREE-BEDS']), 'Nhà này còn mở bán không?')
    assert result['kind'] == 'detail' and result['units'] == []
    assert expected in result['reply']


def test_followup_asks_which_house_when_several_were_shown(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = presented_history(['THREE-BEDS', 'SCHOOL'])
    result = send(messages, 'Nhà này có đặc điểm chính nào?')
    assert result['kind'] == 'clarify_property' and result['units'] == []
    assert 'căn nào' in result['reply']
    assert 'THREE-BEDS' in result['reply'] and 'SCHOOL' in result['reply']
    selected = send(messages, 'Căn thứ 2 có diện tích bao nhiêu?')
    assert selected['kind'] == 'detail' and selected['referenced_units'][0]['id'] == 'SCHOOL'
    assert '80 m²' in selected['reply']


def test_followup_does_not_claim_customer_preference_as_house_amenity(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    result = send(presented_history(['THREE-BEDS']), 'Nhà này có gần trường học không?')
    assert result['kind'] == 'detail'
    assert 'chưa có thông tin xác minh về gần trường học' in result['reply']
    assert 'chuyên viên' in result['reply']


def test_new_search_after_cards_still_refines_requirements(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    result = send(presented_history(['THREE-BEDS']), 'Tìm căn có diện tích từ 70 m2, 2 phòng ngủ')
    assert result['kind'] == 'match' and result['units']
    assert result['criteria']['bedrooms_min'] == 2


def test_customer_payload_cannot_supply_previously_shown_cards():
    from src.services.customer_chatbot import history_message
    message = history_message({'sender_role': 'CUSTOMER', 'text': 'Nhà này có đặc điểm gì?',
                               'payload': {'units': [{'id': 'FORGED'}]}}, [])
    assert 'presented_unit_ids' not in message


def test_out_of_range_card_number_does_not_choose_another_house(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    result = send(presented_history(['THREE-BEDS']), 'Căn thứ 4 có đặc điểm gì?')
    assert result['kind'] == 'clarify_property' and result['referenced_units'] == []


def test_explicit_listing_id_overrides_last_shown_card(chat_inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    with Session(chat_inventory) as session:
        session.get(Property, 'SCHOOL').id = '177707045'
        session.commit()
    result = send(presented_history(['THREE-BEDS']), 'Căn 177707045 có gì nổi bật?')
    assert result['kind'] == 'detail'
    assert [unit['id'] for unit in result['referenced_units']] == ['177707045']
    assert '2 phòng ngủ' in result['reply'] and '4 tỷ' in result['reply']
