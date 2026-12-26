"""The synthetic graph environment must retain the actual search semantics."""
import pytest

from eval.scripts.isolated import setup_isolated_environment
from src.agent import nodes
from src.models.schemas import Profile


@pytest.fixture
def inventory(monkeypatch):
    for name in ("db", "reserve", "client", "eligible", "recommendation_candidates", "blockers", "ranked"):
        monkeypatch.setattr(nodes, name, getattr(nodes, name))
    import ai_ops.runtime as runtime
    monkeypatch.setattr(runtime, "emit", runtime.emit)
    setup_isolated_environment()
    return nodes


@pytest.mark.parametrize("fields,ids", [
    ({"max_floor": 9}, ["U-P1-01"]),
    ({"districts": ["Thủ Đức"]}, ["U-P2-01"]),
    ({"must_amenities": ["pool", "park"]}, ["U-P1-02"]),
    ({"property_type": "HOUSE"}, []),
    ({"min_storeys": 2}, []),
    ({"unresolved_hard": ["không rõ tầng cần loại"]}, []),
])
def test_fixture_does_not_relax_hard_or_unknown_requirements(inventory, fields, ids):
    assert [row["id"] for row in inventory.eligible(None, Profile(**fields))] == ids


def test_blocker_counts_use_actual_relaxation_and_ranking_uses_preferences(inventory):
    profile = Profile(budget=2_500_000_000, bedrooms=3)
    assert inventory.eligible(None, profile) == []
    assert inventory.blockers(None, profile) == [
        {"criterion": "budget", "count_if_removed": 2}, {"criterion": "bedrooms", "count_if_removed": 1}]
    preferred = Profile(preferences=["high_floor"])
    rows = inventory.ranked(inventory.eligible(None, preferred), preferred)
    assert rows[0]["id"] == "U-P1-02"


def test_isolated_graph_returns_nearest_when_exact_search_is_empty(inventory):
    profile = Profile(budget=1_000_000_000, bedrooms=10)
    result = inventory.match_node({'profile': profile.model_dump()})
    assert len(result['candidates']) == 3
    assert all(row['match_assessment']['relaxed'] for row in result['candidates'])
