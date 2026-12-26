"""Nearest alternatives never rewrite original requirements or hide low fit."""
import pytest

from src.agent import tools
from src.models.schemas import Profile
from tests.unit.test_match_assessment import unit


def test_exact_matches_are_preferred_over_alternatives(monkeypatch):
    exact = unit(id='exact')
    near = unit(id='near', price=3_100_000_000)
    monkeypatch.setattr(tools, 'available_recommendations', lambda c: [near, exact])
    assert tools.recommendation_candidates(None, Profile(budget=3_000_000_000, bedrooms=2)) == [exact]


def test_no_exact_match_returns_nearest_with_original_criteria(monkeypatch):
    profile = Profile(budget=3_000_000_000, bedrooms=2)
    original = profile.model_dump()
    near = unit(id='near', price=3_100_000_000)
    far = unit(id='far', price=5_000_000_000, bedrooms=1)
    monkeypatch.setattr(tools, 'available_recommendations', lambda c: [far, near])
    rows = tools.ranked(tools.recommendation_candidates(None, profile), profile)
    assert [row['id'] for row in rows] == ['near', 'far']
    assessment = tools.recommendation_assessment(rows[0], profile, 7)
    assert assessment['relaxed'] and not assessment['mandatory_eligible']
    assert assessment['criteria_revision'] == 7
    assert 'vượt ngân sách' in assessment['fit_reason']
    assert profile.model_dump() == original


def test_zero_fit_still_returns_real_inventory(monkeypatch):
    row = unit(price=10_000_000_000, bedrooms=0)
    monkeypatch.setattr(tools, 'available_recommendations', lambda c: [row])
    profile = Profile(budget=1_000_000_000, bedrooms=5)
    assert tools.recommendation_candidates(None, profile) == [row]
    assert tools.recommendation_assessment(row, profile)['percentage'] == 0


def test_unknown_requirement_is_disclosed_without_blocking(monkeypatch):
    row = unit()
    monkeypatch.setattr(tools, 'available_recommendations', lambda c: [row])
    profile = Profile(budget=3_000_000_000, bedrooms=2, unresolved_hard=['Sound insulation unverified'])
    assert tools.recommendation_candidates(None, profile) == [row]
    result = tools.recommendation_assessment(row, profile)
    assert result['relaxed'] and result['reasons'][-1]['state'] == 'unknown'
    assert result['reasons'][-1]['label'] == 'Sound insulation unverified'


def test_empty_inventory_remains_empty(monkeypatch):
    monkeypatch.setattr(tools, 'available_recommendations', lambda c: [])
    assert tools.recommendation_candidates(None, Profile()) == []


def test_freshness_errors_are_not_converted_to_no_match(monkeypatch):
    def stale(c):
        raise RuntimeError('source verification expired')
    monkeypatch.setattr(tools, 'available_recommendations', stale)
    with pytest.raises(RuntimeError, match='source verification expired'):
        tools.recommendation_candidates(None, Profile())


def test_api_assessment_does_not_require_sale_ai_package(monkeypatch):
    import builtins
    original_import = builtins.__import__

    def api_runtime_import(name, *args, **kwargs):
        if name == 'sale_ai' or name.startswith('sale_ai.'):
            raise ModuleNotFoundError('Sale AI is not shipped in the API image')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', api_runtime_import)
    assessment = tools.recommendation_assessment(unit(district='Quận Ba Đình'),
        Profile(budget=3_000_000_000, bedrooms=2, districts=['Quận Tây Hồ']))
    district = next(row for row in assessment['reasons'] if row['field'] == 'district')
    assert district['credit'] == 0.6 and assessment['relaxed']
