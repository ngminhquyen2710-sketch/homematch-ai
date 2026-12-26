from src.models.search_contract import from_profile, from_sale_criteria
from src.services.match_assessment import fit_reason, match_assessment


def unit(**changes):
    return {**dict(id='synthetic', version=3, property_type='APARTMENT', published=True, archived=False,
                   availability='AVAILABLE', price=2_800_000_000, bedrooms=2, area=70, floor=12,
                   balcony='E', amenities=['pool'], district='Thủ Đức'), **changes}


def test_weighted_coverage_and_floor_range_counted_once():
    criteria = from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 2,
                                  'floor_min': 10, 'floor_max': 20, 'amenities': ['pool', 'gym']})
    result = match_assessment(unit(), criteria, 5)
    # gia 30 + phong 20 + tang 5 + tien ich 1/2 x 10 = 60 / 65
    assert result['percentage'] == 92
    assert result['applicable_points'] == 65 and result['criteria_count'] == 4
    assert result['earned_points'] == 60
    assert result['criteria_revision'] == 5
    assert result['property_version'] == 3


def test_unknown_inventory_does_not_receive_credit():
    row = unit()
    row['floor'] = None
    result = match_assessment(row, from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 2, 'floor_min': 10}))
    assert result['percentage'] == 91  # 50 / 55
    assert result['assessed_criteria'] == 2
    assert result['reasons'][-1]['state'] == 'unknown'


def test_hard_failure_stays_visible_and_small_overrun_gets_partial_credit():
    criteria = from_sale_criteria({'budget_max': 2_500_000_000, 'bedrooms_min': 2, 'districts': ['Thủ Đức'], 'area_min': 65})
    result = match_assessment(unit(), criteria)
    price = next(r for r in result['reasons'] if r['field'] == 'price')
    assert price['state'] == 'partial' and price['credit'] == 0.6 and 'vượt ngân sách 12%' in price['note']
    assert result['percentage'] == 85 and result['mandatory_eligible'] is False


def test_partial_credit_for_close_misses():
    criteria = from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 3, 'area_min': 80,
                                  'districts': ['Quận Tây Hồ'], 'districts_hard': True})
    near = match_assessment(unit(district='Quận Ba Đình'), criteria,
                            hints={'district_near': 'Tây Hồ', 'district_km': 4.0, 'bordering': True})
    far = match_assessment(unit(district='Quận Hà Đông'), criteria,
                           hints={'district_near': 'Tây Hồ', 'district_km': 15.0, 'bordering': False})
    by = {r['field']: r for r in near['reasons']}
    assert by['bedrooms']['credit'] == 0.5          # thieu 1 phong
    assert 0 < by['area']['credit'] < 1              # 70/80 m2
    assert by['district']['credit'] == 0.6 and 'giáp Tây Hồ' in by['district']['note']
    assert near['score'] > far['score']             # giap ranh xep tren quan xa


def test_exploratory_results_do_not_invent_percentage():
    for data in ({}, {'districts': ['Thủ Đức']}, {'budget_max': 3_000_000_000}):
        assert match_assessment(unit(), from_sale_criteria(data))['percentage'] is None


def test_shared_profiles_have_same_meaning_and_unverified_notes_stay_out_of_denominator():
    a = match_assessment(unit(), from_profile({'budget': 3_000_000_000, 'bedrooms': 2, 'min_area': 65, 'unknown': ['Cách âm']}))
    b = match_assessment(unit(), from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 2, 'area_min': 65}))
    assert a['percentage'] == b['percentage'] == 100
    assert a['criteria_count'] == 3
    assert a['reasons'][-1]['state'] == 'unknown'


def test_partial_unknown_amenities_keep_known_credit_and_coverage_honest():
    row = unit()
    row['amenities'] = {'pool': True, 'gym': None}
    result = match_assessment(row, from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 2, 'amenities': ['pool','gym']}))
    assert result['earned_points'] == 55
    assert result['assessed_criteria'] == 2
    assert result['reasons'][-1]['state'] == 'unknown'


def test_every_assessment_has_a_reason():
    criteria = from_sale_criteria({'budget_max': 2_000_000_000, 'bedrooms_min': 3, 'districts': ['Thủ Đức']})
    reason = fit_reason(match_assessment(unit(), criteria))
    assert reason.startswith('Chọn vì') and 'khu vực' in reason and 'ngân sách' in reason and 'phòng ngủ' in reason


def test_far_over_budget_is_capped_and_described_as_multiple():
    # can 7.35 ty, khach 1 ty: dung quan, dung so phong van KHONG duoc hien "63% phu hop"
    criteria = from_sale_criteria({'budget_max': 1_000_000_000, 'bedrooms_min': 2, 'districts': ['Thủ Đức'], 'districts_hard': True})
    result = match_assessment(unit(price=7_350_000_000), criteria)
    assert result['percentage'] == 40 and 'vượt ngân sách từ 50%' in result['cap_note']
    price = next(r for r in result['reasons'] if r['field'] == 'price')
    assert 'gấp 7.3 lần ngân sách' in price['note']


def test_mandatory_bedrooms_completely_missed_is_capped():
    criteria = from_sale_criteria({'budget_max': 3_000_000_000, 'bedrooms_min': 4, 'districts': ['Thủ Đức'], 'districts_hard': True})
    result = match_assessment(unit(), criteria)  # 2PN so voi bat buoc 4PN
    assert result['percentage'] == 50 and 'phòng ngủ bắt buộc' in result['cap_note']
    assert match_assessment(unit(bedrooms=3), criteria)['cap_note'] is None  # thieu 1 phong = gan dat, khong ca
