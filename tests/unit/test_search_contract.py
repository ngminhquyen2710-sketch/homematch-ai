import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.models.public_api import Candidate, SearchResult, UsageResult
from src.models.schemas import Profile
from src.models.search_contract import Constraint, SearchCriteria, assess, from_profile, from_sale_criteria


def property_row(**changes):
    return {'id':'synthetic-a','version':3,'price':3_000_000_000,'bedrooms':2,'area':60,'floor':12,
            'property_type':'APARTMENT','storeys':None,'district':'Thủ Đức','project_id':None,
            'balcony':'E','entrance_direction':None,'amenities':['pool'],'published':True,'archived':False,
            'availability':'AVAILABLE',**changes}


def sale_criteria(**fields):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'sale_ai'))
    from ai.schemas import Criteria
    return Criteria(**fields)


def test_profile_and_sale_adapters_preserve_equivalent_hard_meaning():
    profile=from_profile(Profile(budget=3_000_000_000,bedrooms=2,balcony='E',min_area=60,must_amenities=['pool']))
    sale=from_sale_criteria(sale_criteria(budget_max=3_000_000_000,bedrooms_min=2,directions=['Đông'],
        directions_hard=True,area_min=60,area_hard=True,amenities=['hồ bơi'],amenities_hard=True))
    for row in (property_row(),property_row(price=4_000_000_000),property_row(bedrooms=None),property_row(amenities=None)):
        assert assess(row,profile)['eligible']==assess(row,sale)['eligible']


def test_soft_requests_never_become_hard_and_unknown_gets_no_credit():
    normalized=from_sale_criteria(sale_criteria(bedrooms_min=3,bedrooms_hard=False,directions=['Đông'],directions_hard=False))
    assert not normalized.hard and len(normalized.soft)==2
    result=assess(property_row(bedrooms=None,balcony=None),normalized)
    assert result['eligible'] and result['soft_score']==0
    assert all(item['passed'] is None for item in result['soft'])


def test_city_is_an_explicit_mandatory_fact_in_shared_search_and_scores():
    from src.services.match_assessment import match_assessment

    criteria = from_sale_criteria(sale_criteria(cities=['Hà Nội'], budget_max=5_000_000_000, bedrooms_min=2))
    assert any(item.field == 'city' and item.value == ['Hà Nội'] for item in criteria.hard)
    assert assess(property_row(city='Hà Nội'), criteria)['eligible']
    assert not assess(property_row(city='Đà Nẵng'), criteria)['eligible']
    assert not assess(property_row(city=None), criteria)['eligible']
    score = match_assessment(property_row(city='Đà Nẵng'), criteria)
    assert not score['mandatory_eligible']
    assert next(reason for reason in score['reasons'] if reason['field'] == 'city')['state'] == 'unmet'


@pytest.mark.parametrize('changes',[{'price':3_000_000_001},{'bedrooms':None},{'amenities':{'pool':False}},
                                   {'amenities':{}},{'published':False},{'availability':'SOLD'},{'archived':True}])
def test_hard_facts_cannot_be_rescued_by_ranking(changes):
    normalized=from_profile(Profile(budget=3_000_000_000,bedrooms=2,must_amenities=['pool'],preferences=['east']))
    result=assess(property_row(**changes),normalized)
    assert result['eligible'] is False


def test_unsupported_mandatory_requests_are_explicit_no_match():
    profile=from_profile(Profile(unresolved_hard=['Bắt buộc cách metro dưới 100m']))
    sale=from_sale_criteria(sale_criteria(unclear=['Bắt buộc cách metro dưới 100m']))
    assert not assess(property_row(),profile)['eligible']
    assert not assess(property_row(),sale)['eligible']
    assert sale.unknown and sale.unresolved_hard


def test_house_direction_and_source_version_are_canonical():
    normalized=from_profile(Profile(property_type='HOUSE',balcony='W',min_storeys=2))
    result=assess(property_row(property_type='HOUSE',storeys=2,entrance_direction='W',balcony=None),normalized)
    assert result['eligible']
    direction=next(item for item in result['hard'] if item['field']=='direction')
    assert direction['source']=='properties.entrance_direction' and direction['property_version']==3


def test_orm_amenity_adapter_uses_stored_facts_not_display_labels():
    row=SimpleNamespace(**property_row(),amenity_codes={'pool':False})
    assert not assess(row,from_profile(Profile(must_amenities=['pool'])))['eligible']


@pytest.mark.parametrize('value',[-1,float('nan'),float('inf'),1.5])
def test_price_contract_rejects_invalid_and_fractional_currency(value):
    with pytest.raises(ValidationError):
        Constraint(field='price',operator='LTE',value=value)


def test_finance_consent_and_assumptions_are_not_inferred():
    plain=from_profile(Profile(budget=3_000_000_000))
    assert not plain.finance.loan_requested and plain.finance.cash is None
    requested=from_profile(Profile(loan_requested=True,cash=1_000_000_000,annual_rate_pct=7,months=240))
    assert requested.finance.loan_requested and requested.finance.annual_rate_pct==7
    assert 'insurance' in requested.finance.exclusions


def test_public_results_and_usage_cannot_claim_inconsistent_states():
    with pytest.raises(ValidationError):
        SearchResult(inventory_version=1,criteria=SearchCriteria(),no_match=False)
    with pytest.raises(ValidationError):
        Candidate(external_id='LISTING-001',property_version=3,facts={},hard_evidence=[
            {'field':'bedrooms','operator':'GTE','required':2,'actual':None,'passed':None,
             'source':'properties.bedrooms','property_version':3}])
    with pytest.raises(ValidationError):
        UsageResult(granted=10,reserved=1,used=2,available=10,key_used=2)
