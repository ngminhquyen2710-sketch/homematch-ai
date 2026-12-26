"""Questions about requirements must be answered before searching again."""
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from ai import assistant, copilot
from ai.customer_location_dialogue import location_dialogue, location_review_reply

from tests.unit.test_customer_consultation_flow import chat_inventory, send  # noqa: F401

CATALOG = ['Quận Cầu Giấy', 'Quận Hà Đông']


def history(*texts):
    return [{'role': 'customer', 'text': text} for text in texts]


@pytest.mark.parametrize('question', ['Tôi chọn Cầu Giấy à', 'Tôi chọn cầu giấy à?',
    'Tôi có chọn Cầu Giấy không?', 'Toi chon Cau Giay a?', 'Sao lại ghi nhận Cầu Giấy?'])
def test_location_question_retains_previous_choice_and_explains_it(question):
    state = location_dialogue(history('Tìm nhà ở Cầu Giấy', question), CATALOG)
    assert state['pending'] and state['action'] == 'review'
    assert state['patch']['districts'] == ['Quận Cầu Giấy']
    assert 'trước đó anh/chị có nhắc Cầu Giấy' in location_review_reply(state)


@pytest.mark.parametrize('denial', ['Tôi có chọn cầu giấy đâu?', 'Tôi không chọn Cầu Giấy',
    'Tôi đâu có chọn Cầu Giấy', 'Tôi chưa hề yêu cầu Cầu Giấy', 'Bỏ Cầu Giấy đi'])
def test_denial_retracts_location_and_waits(denial):
    state = location_dialogue(history('Hà Nội, Cầu Giấy', denial, 'Oke'), CATALOG)
    assert state['pending']
    assert state['patch']['districts'] == []
    assert state['patch']['location_intents'] == []
    assert state['patch']['cities'] == ['Hà Nội']


def test_question_does_not_invent_a_choice_from_assistant_suggestion():
    messages = [{'role': 'assistant', 'text': 'Anh/chị muốn Cầu Giấy không?'}]
    messages += history('Tôi chọn Cầu Giấy à?')
    state = location_dialogue(messages, CATALOG)
    assert state['patch']['districts'] == []
    assert 'chưa thấy anh/chị chọn Cầu Giấy' in location_review_reply(state)


def test_retracting_only_area_does_not_keep_its_inferred_city():
    state = location_dialogue(history('Tôi chọn Cầu Giấy', 'Tôi có chọn Cầu Giấy đâu?'), CATALOG)
    assert state['patch']['districts'] == [] and state['patch']['cities'] == []


@pytest.mark.parametrize('text', ['Tôi chọn Cầu Giấy. Có gần trường không?',
    'Tôi muốn Cầu Giấy có căn nào không?', 'Tôi chọn Cầu Giấy, không muốn khu vực khác',
    'Bố mẹ tôi muốn ở Cầu Giấy', 'Cầu Giấy có nhà không?'])
def test_search_choices_and_inventory_questions_are_not_memory_reviews(text):
    assert location_dialogue(history(text), CATALOG)['patch'] is None


@pytest.mark.parametrize('replacement', ['Tôi không chọn Cầu Giấy mà chọn Hà Đông',
    'Tôi có chọn Cầu Giấy đâu? Tôi chọn Hà Đông'])
def test_replacement_in_same_turn_replaces_disputed_location(replacement):
    state = location_dialogue(history('Cầu Giấy', replacement), CATALOG)
    assert not state['pending'] and state['action'] == 'replaced'
    assert state['patch']['districts'] == ['Quận Hà Đông']


def test_review_can_be_resolved_by_keeping_or_changing_location():
    for answer, district in [('Giữ nguyên', 'Quận Cầu Giấy'), ('Hà Đông', 'Quận Hà Đông')]:
        state = location_dialogue(history('Cầu Giấy', 'Tôi chọn Cầu Giấy à?', answer), CATALOG)
        assert not state['pending'] and state['patch']['districts'] == [district]


def test_question_about_other_place_does_not_replace_current_city():
    state = location_dialogue(history('Tôi tìm ở Đà Nẵng', 'Tôi chọn Cầu Giấy à?'), CATALOG)
    assert state['patch']['cities'] == ['Đà Nẵng']
    assert state['patch']['districts'] == []


def test_review_explains_previous_choice_without_restoring_superseded_location():
    state = location_dialogue(history('Cầu Giấy', 'Đổi sang Hà Đông', 'Tôi chọn Cầu Giấy à?'), CATALOG)
    assert state['patch']['districts'] == ['Quận Hà Đông']
    reply = location_review_reply(state)
    assert 'trước đó anh/chị có nhắc Cầu Giấy' in reply
    assert 'Hiện em đang ghi nhận phạm vi Hà Nội, Hà Đông' in reply


def test_keep_acknowledgement_does_not_swallow_a_new_location():
    state = location_dialogue(history('Cầu Giấy', 'Tôi chọn Cầu Giấy à?', 'Đúng rồi, tôi muốn Hà Đông'), CATALOG)
    assert not state['pending'] and state['patch']['districts'] == ['Quận Hà Đông']


def test_explicit_area_restriction_survives_review_and_clause_splitting():
    state = location_dialogue(history('Cầu Giấy', 'Tôi chọn Cầu Giấy à?',
                                     'Tôi chọn Hà Đông, không muốn khu vực khác'), CATALOG)
    assert state['patch']['districts'] == ['Quận Hà Đông']
    assert state['patch']['location_intents'][0]['strict']


@pytest.mark.usefixtures('chat_inventory')
def test_later_location_selection_survives_stale_model_and_old_area_warning(monkeypatch):
    stale = {'criteria': {'budget_max': 5_000_000_000, 'bedrooms_min': 2, 'cities': ['Hà Nội'],
                         'districts': ['Quận Cầu Giấy'], 'districts_hard': True},
             'mode': 'rule', 'feasibility': {'matches': 0},
             'blocking_warnings': ['Khách nhắc Cầu Giấy chưa có căn — lân cận có: Hà Đông.'],
             'suggested_questions': ['Dạ khu vực Cầu Giấy hiện chưa có căn, anh/chị muốn khu vực khác không?']}
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: stale)
    messages = history('Nhà 2 phòng ngủ ở Hà Nội, Cầu Giấy, 5 tỷ, cứ tìm luôn')
    denied = send(messages, 'Tôi có chọn Cầu Giấy đâu?')
    assert denied['kind'] == 'location_review'
    changed = send(messages, 'Tôi chọn Hà Đông')
    assert changed['criteria']['districts'] == ['Quận Hà Đông']
    assert changed['kind'] == 'match' and changed['units']
    assert 'Cầu Giấy' not in changed['reply']


@pytest.mark.usefixtures('chat_inventory')
def test_pending_area_correction_does_not_block_independent_listing_question(monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = history('Nhà 2 phòng ngủ 5 tỷ ở Cầu Giấy, cứ tìm luôn')
    messages.append({'role': 'assistant', 'text': 'Em gửi anh/chị căn tham khảo bên dưới ạ.',
                     'presented_unit_ids': ['THREE-BEDS']})
    denied = send(messages, 'Tôi có chọn Cầu Giấy đâu?')
    assert denied['kind'] == 'location_review'
    details = send(messages, 'Nhà này có đặc điểm gì?')
    assert details['kind'] == 'detail' and '3 phòng ngủ' in details['reply']
    assert details['criteria']['districts'] == []
    paused = send(messages, 'Tìm đi')
    assert paused['kind'] == 'location_review' and paused['units'] == []


@pytest.mark.usefixtures('chat_inventory')
def test_denial_overrides_stale_model_and_cannot_be_accepted_as_search(monkeypatch):
    stale = {'criteria': {'budget_max': 5_000_000_000, 'bedrooms_min': 2, 'cities': ['Hà Nội'],
                         'districts': ['Quận Cầu Giấy'], 'districts_hard': True,
                         'location_intents': [{'reference_place': 'Cầu Giấy', 'relation': 'in'}]},
             'mode': 'llm', 'semantic_query': 'gần Cầu Giấy; gần trường học',
             'feasibility': {'matches': 0}, 'suggested_questions': []}
    original = deepcopy(stale)
    monkeypatch.setattr(assistant, 'analyze_conversation', lambda messages: stale)
    monkeypatch.setattr(assistant, 'search_units', lambda *args: pytest.fail('Disputed criteria must not search'))
    messages = history('Nhà 2 phòng ngủ ở Hà Nội, Cầu Giấy, 5 tỷ')
    result = send(messages, 'Tôi có chọn Cầu Giấy đâu?')
    assert result['kind'] == 'location_review' and result['units'] == []
    assert 'không chọn Cầu Giấy' in result['reply']
    assert result['criteria']['districts'] == []
    assert result['semantic_query'] == 'gần trường học'
    assert result['criteria']['budget_max'] == 5_000_000_000
    again = send(messages, 'Oke')
    assert again['kind'] == 'location_review' and again['criteria']['districts'] == []
    assert stale == original


@pytest.mark.usefixtures('chat_inventory')
def test_real_rule_question_answers_history_instead_of_recommending(monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = history('Nhà 2pn 5 tỷ ở Cầu Giấy, cứ tìm luôn')
    result = send(messages, 'Tôi chọn Cầu Giấy à?')
    assert result['kind'] == 'location_review' and result['units'] == []
    assert 'trước đó anh/chị có nhắc Cầu Giấy' in result['reply']
    assert assistant.SEARCH_CONFIRMATION not in result['reply']
    replacement = send(messages, 'Không, tôi chọn Hà Đông')
    assert replacement['criteria']['districts'] == ['Quận Hà Đông']
    assert 'Cầu Giấy' not in replacement['reply']
    results = send(messages, 'Tìm đi')
    assert results['kind'] == 'match' and results['units']


@pytest.mark.usefixtures('chat_inventory')
def test_denial_with_replacement_confirms_corrected_scope_before_cards(monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    messages = history('Nhà 2pn 5 tỷ ở Cầu Giấy, cứ tìm luôn')
    result = send(messages, 'Tôi có chọn Cầu Giấy đâu? Tôi chọn Hà Đông')
    assert result['units'] == [] and assistant.SEARCH_CONFIRMATION in result['reply']
    assert 'Hà Đông' in result['reply'] and 'Cầu Giấy' not in result['reply']
    results = send(messages, 'Oke')
    assert results['kind'] == 'match' and results['units'], results
