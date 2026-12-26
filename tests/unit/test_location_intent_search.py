"""Location intent regression journeys use real isolated inventory, no providers."""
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

from src.core.location_intent import latest_location_patch, location_intents


@pytest.fixture
def inventory(monkeypatch):
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    database.Base.metadata.create_all(engine)
    with Session(engine) as session:
        for identifier, city, district, kind, price, bedrooms, availability in [
            ('NEIGHBOR', 'Hà Nội', 'Quận Nam Từ Liêm', 'HOUSE', 4_000_000_000, 2, 'AVAILABLE'),
            ('BORDER-AREA', 'Hà Nội', 'Huyện Gia Lâm', 'HOUSE', 4_500_000_000, 2, 'AVAILABLE'),
            ('OVER-BUDGET', 'Hà Nội', 'Huyện Gia Lâm', 'HOUSE', 9_000_000_000, 2, 'AVAILABLE'),
            ('TOO-SMALL', 'Hà Nội', 'Huyện Gia Lâm', 'HOUSE', 3_000_000_000, 1, 'AVAILABLE'),
            ('WRONG-TYPE', 'Hà Nội', 'Huyện Gia Lâm', 'APARTMENT', 3_000_000_000, 2, 'AVAILABLE'),
            ('SOLD', 'Hà Nội', 'Huyện Gia Lâm', 'HOUSE', 3_000_000_000, 2, 'SOLD'),
            ('OTHER-CITY', 'Đà Nẵng', 'Huyện Gia Lâm', 'HOUSE', 3_000_000_000, 2, 'AVAILABLE'),
        ]:
            session.add(Property(id=identifier, property_type=kind, title=identifier, city=city,
                                 district=district, bedrooms=bedrooms, area=70, price=price,
                                 availability=availability, published=True, archived=False,
                                 verified_info=[], unverified_info=[], amenity_codes=[]))
        session.commit()
    for module in (database, copilot, retriever):
        monkeypatch.setattr(module, 'get_session', lambda: Session(engine))
    monkeypatch.setattr(copilot, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'llm_available', lambda: False)
    monkeypatch.setattr(assistant, 'highlights_for', lambda units: {})
    monkeypatch.setattr(retriever, '_semantic_scores', lambda *args: {})
    yield engine
    engine.dispose()


def ask(text):
    return assistant.answer_customer([{'role': 'customer', 'text': text}])


@pytest.mark.parametrize('text,relation,strict', [
    ('nhà ở Hà Đông', 'in', False),
    ('có nhà Hà Đông không?', 'in', False),
    ('chỉ Hà Đông', 'in', True),
    ('chỉ muốn nhà ở Hà Đông', 'in', True),
    ('Hà Đông thôi', 'in', True),
    ('nhà gần Bắc Ninh', 'near', False),
    ('gần ranh giới Bắc Ninh', 'near', False),
    ('nhà giáp tỉnh Bắc Ninh', 'near', False),
    ('bắt buộc gần Bắc Ninh', 'near', True),
    ('near Bac Ninh', 'near', False),
    ('gần Bắc Ninh trong 5 km', 'near', True),
])
def test_intent_relation_and_restriction(text, relation, strict):
    intents = location_intents(text)
    assert len(intents) == 1
    assert intents[0]['relation'] == relation
    assert intents[0]['strict'] is strict


def test_budget_words_do_not_make_location_exclusive():
    assert location_intents('cần nhà ở Hà Đông, tối đa 5 tỷ')[0]['strict'] is False


def test_missing_district_offers_neighbor_with_original_requirements(inventory):
    output = ask('Nhà riêng ở Hà Đông, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'nearby', output
    assert [u['id'] for u in output['units']] == ['NEIGHBOR']
    assert 'lân cận' in output['reply'] and 'Nam Từ Liêm' in output['reply']
    assert output['criteria']['districts'] == ['Hà Đông']
    assert output['criteria']['budget_max'] == 5_000_000_000


def test_exact_district_wins_before_neighbor(inventory):
    with Session(inventory) as session:
        session.add(Property(id='EXACT', property_type='HOUSE', title='exact', city='Hà Nội',
                             district='Quận Hà Đông', bedrooms=2, area=70, price=4_800_000_000,
                             availability='AVAILABLE', published=True, archived=False,
                             verified_info=[], unverified_info=[], amenity_codes=[]))
        session.commit()
    output = ask('Nhà riêng ở Hà Đông, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'match'
    assert [u['id'] for u in output['units']] == ['EXACT']


def test_exclusive_district_never_shows_neighbor(inventory):
    output = ask('Nhà riêng chỉ ở Hà Đông, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'conflict' and output['units'] == []


@pytest.mark.parametrize('location', ['gần Bắc Ninh', 'ở Hà Nội gần Bắc Ninh', 'ở Hà Nội giáp tỉnh Bắc Ninh'])
def test_external_reference_uses_reviewed_area_and_keeps_other_requirements(inventory, location):
    output = ask(f'Nhà riêng {location}, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'match', output
    assert [u['id'] for u in output['units']] == ['BORDER-AREA']
    assert 'Bắc Ninh' not in output['criteria']['cities']
    assert output['criteria']['districts'] == []
    assert 'cần xác nhận địa chỉ' in output['reply']
    assert ' km' not in output['reply']


def test_in_external_province_does_not_mean_near_it(inventory):
    output = ask('Nhà riêng ở Bắc Ninh, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['units'] == []
    assert output['criteria']['cities'] == ['Bắc Ninh']


def test_near_local_district_can_match_neighbor_directly(inventory):
    output = ask('Nhà riêng gần Hà Đông, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'match', output
    assert [u['id'] for u in output['units']] == ['NEIGHBOR']
    assert output['criteria']['districts'] == []


def test_specific_district_and_external_reference_are_both_kept(inventory):
    output = ask('Nhà riêng ở Nam Từ Liêm gần Bắc Ninh, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    # Near an external reference cannot be silently discarded to show an exact
    # district home that does not satisfy the reviewed reference-area scope.
    assert output['units'] == []
    assert output['criteria']['districts'] == ['Quận Nam Từ Liêm']


def test_unmapped_reference_never_returns_unrelated_inventory(inventory):
    output = ask('Nhà riêng gần Bắc Giang, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'conflict' and output['units'] == []


def test_mandatory_proximity_is_not_claimed_from_area_adjacency(inventory):
    output = ask('Nhà riêng bắt buộc gần Bắc Ninh, 2 phòng ngủ, tối đa 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'conflict' and output['units'] == []


def test_latest_customer_revision_replaces_exact_city_with_reference():
    patch = latest_location_patch([
        {'role': 'customer', 'text': 'ở Bắc Ninh'},
        {'role': 'sale', 'text': 'Anh/chị xem Hà Đông nhé?'},
        {'role': 'customer', 'text': 'đổi sang gần Bắc Ninh'},
    ], [])
    assert patch['cities'] == [] and patch['districts'] == []
    assert patch['location_intents'] == [{'reference_place': 'Bắc Ninh', 'relation': 'near', 'strict': False}]


def test_location_release_clears_reference(inventory):
    result = copilot.analyze_conversation([
        {'role': 'customer', 'text': 'Nhà riêng gần Bắc Ninh, 2 phòng ngủ, 5 tỷ'},
        {'role': 'customer', 'text': 'Ở đâu cũng được, cứ tìm luôn'},
    ])
    assert result['criteria']['location_intents'] == []
    assert result['criteria']['cities'] == [] and result['criteria']['districts'] == []


def test_legacy_explicit_hard_payload_stays_strict(inventory):
    found = assistant.search_units(Criteria(districts=['Hà Đông'], districts_hard=True,
                                            budget_max=5_000_000_000, bedrooms_min=2), '')
    assert found['units'] == [] and found['kind'] == 'conflict'


def test_later_refusal_of_other_areas_keeps_original_location(inventory):
    output = assistant.answer_customer([
        {'role': 'customer', 'text': 'Nhà riêng Hà Đông, 2 phòng ngủ, 5 tỷ'},
        {'role': 'assistant', 'text': 'Anh/chị xem Nam Từ Liêm nhé?'},
        {'role': 'customer', 'text': 'Không chấp nhận khu vực khác, cứ tìm luôn'},
    ])
    assert output['units'] == [] and output['kind'] == 'conflict'
    assert output['criteria']['location_intents'][0]['strict'] is True


def test_nearby_search_does_not_relax_budget(inventory):
    output = ask('Nhà riêng Hà Đông, 2 phòng ngủ, tối đa 1 tỷ, cứ tìm luôn')
    assert output['units'] == [] and output['kind'] == 'conflict'


def test_shared_evidence_contract_retains_reference_scope():
    from src.models.search_contract import assess, from_sale_criteria
    criteria = from_sale_criteria(Criteria(location_intents=[
        {'reference_place': 'Bắc Ninh', 'relation': 'near'}]))
    row = {'city': 'Hà Nội', 'district': 'Huyện Gia Lâm', 'published': True,
           'archived': False, 'availability': 'AVAILABLE'}
    assert assess(row, criteria)['eligible'] is True
    assert assess({**row, 'district': 'Quận Hà Đông'}, criteria)['eligible'] is False
    assert assess({**row, 'city': 'Đà Nẵng'}, criteria)['eligible'] is False
    assert criteria.unknown and 'chưa xác minh' in criteria.unknown[0]


@pytest.mark.parametrize('reference,strict', [('Bắc Giang', False), ('Bắc Ninh', True)])
def test_shared_contract_cannot_verify_unmapped_or_mandatory_proximity(reference, strict):
    from src.models.search_contract import from_sale_criteria
    criteria = from_sale_criteria(Criteria(location_intents=[
        {'reference_place': reference, 'relation': 'near', 'strict': strict}]))
    assert criteria.unresolved_hard


def test_structured_provider_wrong_city_is_corrected_before_cleaning(inventory, monkeypatch):
    monkeypatch.setattr(copilot, 'llm_available', lambda: True)
    monkeypatch.setattr(copilot, '_invoke_structured', lambda *args: copilot.ConsultationAnalysis(
        criteria=copilot.CriteriaSnapshot(cities=['Bắc Ninh'], districts=['Bắc Ninh'],
            budget_max=5_000_000_000, bedrooms_min=2, property_type='HOUSE'),
        advice=copilot.AdviceResult(ready_to_search=True)))
    output = ask('Nhà riêng gần Bắc Ninh, 2 phòng ngủ, 5 tỷ, cứ tìm luôn')
    assert output['kind'] == 'match', output
    assert [u['id'] for u in output['units']] == ['BORDER-AREA']
    assert output['criteria']['cities'] == [] and output['criteria']['districts'] == []
