import pytest
from fastapi import HTTPException

from src.models.search_contract import assess, from_profile, from_sale_criteria
from src.services.search_confirmation import profile_from_search


def snapshot(**criteria):
    return {'original_criteria': from_sale_criteria(criteria).model_dump(), 'semantic_query': 'gần Bắc Ninh'}


def test_handoff_profile_retains_near_reference_budget_bedrooms_and_optional_school():
    original = snapshot(budget_max=8_000_000_000, bedrooms_min=3, amenities=['gần trường học'],
                        location_intents=[{'relation': 'near', 'reference_place': 'Bắc Ninh'}])
    profile = profile_from_search(original)
    assert profile['budget'] == 8_000_000_000 and profile['bedrooms'] == 3
    assert profile['preferences'] == ['school'] and not profile['must_amenities']
    assert profile['cities'] == ['Hà Nội']
    assert 'Huyện Gia Lâm' in profile['districts']
    assert any('chưa xác minh khoảng cách' in value for value in profile['unknown'])
    normalized = from_profile(profile)
    home = {'price': 7_800_000_000, 'bedrooms': 3, 'city': 'Hà Nội', 'district': 'Huyện Gia Lâm',
            'published': True, 'archived': False, 'availability': 'AVAILABLE', 'amenities': []}
    assert assess(home, normalized)['eligible']
    assert not assess({**home, 'city': 'Hồ Chí Minh'}, normalized)['eligible']
    assert not assess({**home, 'district': 'Quận Hà Đông'}, normalized)['eligible']
    assert not assess({**home, 'price': 8_100_000_000}, normalized)['eligible']


def test_bridge_does_not_promote_unsupported_soft_constraints_to_mandatory():
    with pytest.raises(HTTPException) as error:
        profile_from_search(snapshot(bedrooms_min=3, bedrooms_hard=False))
    assert error.value.status_code == 422


def test_bridge_intersects_district_constraints_instead_of_broadening_them():
    profile = profile_from_search(snapshot(districts=['Huyện Gia Lâm'], districts_hard=True,
        location_intents=[{'relation': 'near', 'reference_place': 'Bắc Ninh'}]))
    assert profile['districts'] == ['Huyện Gia Lâm']


def test_bridge_preserves_mandatory_unverified_proximity():
    profile = profile_from_search(snapshot(location_intents=[
        {'relation': 'near', 'reference_place': 'Bắc Ninh', 'strict': True}]))
    assert profile['unresolved_hard']


def test_city_changes_are_material_confirmation_revisions():
    from src.services.consultation_contract import material_change
    assert material_change({'cities': ['Hà Nội']}, {'cities': ['Hồ Chí Minh']})
    assert not material_change({}, {'cities': []})


def test_relaxed_search_cannot_replace_original_budget_in_confirmation():
    original = snapshot(budget_max=2_000_000_000, bedrooms_min=3)
    original['search_criteria'] = from_sale_criteria({'budget_max': 8_000_000_000, 'bedrooms_min': 3}).model_dump()
    assert profile_from_search(original)['budget'] == 2_000_000_000
