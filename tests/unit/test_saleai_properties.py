"""Sale AI must read canonical visibility and handle unknown property facts."""
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sale_ai"))
from ai.extractor import ExtractedCriteria, extract_criteria  # noqa: E402
from ai.matcher import _passes_hard_filters  # noqa: E402
from ai.retriever import _hard_filter, _soft_score  # noqa: E402
from ai.schemas import Criteria  # noqa: E402
from db.database import Base  # noqa: E402
from db.models import Project, Property  # noqa: E402


def test_description_vectors_refresh_by_hash_and_skip_unchanged(session, monkeypatch):
    from ai import retriever
    from db.models import PropertyEmbedding

    house = session.get(Property, "HOUSE")
    house.description = "Nhà yên tĩnh, gần công viên."
    session.commit()
    calls = []
    monkeypatch.setattr(retriever, "embed_documents", lambda docs: calls.append(docs) or [[1.0, 0.0]])
    assert retriever._load_vectors(session, [house]) == {"HOUSE": [1.0, 0.0]}
    assert retriever._load_vectors(session, [house]) == {"HOUSE": [1.0, 0.0]}
    house.description = "Không có hồ bơi; gần bể bơi công cộng."
    session.commit()
    retriever._load_vectors(session, [house])
    assert calls == [["Nhà yên tĩnh, gần công viên."], [house.description]]
    assert session.query(PropertyEmbedding).count() == 1
    assert _hard_filter(session, Criteria(amenities=["hồ bơi"], amenities_hard=True)) == []
    _, _, tradeoffs = _soft_score(house, Criteria(amenities=["hồ bơi"], amenities_hard=False))
    assert "chưa ghi nhận hồ bơi; cần xác minh" in tradeoffs


def test_index_property_cleans_hidden_or_empty_description(session, monkeypatch):
    from ai import retriever
    from db.models import PropertyEmbedding

    monkeypatch.setattr(retriever, "get_session", lambda: session)
    monkeypatch.setattr(retriever, "embed_documents", lambda docs: [[1.0, 0.0]])
    house = session.get(Property, "HOUSE")
    house.description = "Nhà thoáng."
    session.commit()
    assert retriever.index_property("HOUSE") == 1
    house = session.get(Property, "HOUSE")
    house.published = False
    session.commit()
    assert retriever.index_property("HOUSE") == 0
    assert session.query(PropertyEmbedding).count() == 0
    assert retriever.index_property("DRAFT") == 0
    house = session.get(Property, "HOUSE")
    house.published = True
    house.description = " "
    session.commit()
    assert retriever.index_property("HOUSE") == 0


def test_description_changed_during_embedding_is_not_saved(session, monkeypatch):
    from ai import retriever
    from db.models import PropertyEmbedding

    house = session.get(Property, "HOUSE")
    house.description = "Mô tả cũ."
    session.commit()

    def embed(docs):
        house.description = "Mô tả mới."
        session.commit()
        return [[1.0, 0.0]]

    monkeypatch.setattr(retriever, "embed_documents", embed)
    assert retriever._load_vectors(session, [house]) == {}
    assert session.query(PropertyEmbedding).count() == 0


def test_preferred_amenities_search_description_without_checkbox(session, monkeypatch):
    from ai import retriever

    queries = []
    monkeypatch.setattr(retriever, "get_session", lambda: session)
    monkeypatch.setattr(retriever, "embeddings_available", lambda: True)
    monkeypatch.setattr(retriever, "_semantic_scores", lambda session, candidates, query: queries.append(query) or {"HOUSE": 0.9})
    result = retriever.retrieve(Criteria(amenities=["công viên"], amenities_hard=False))
    assert queries == ["công viên"]
    assert result["retrieval"]["semantic_used"]


def test_shared_scores_reject_hidden_and_old_versions(session, monkeypatch):
    from ai import retriever

    monkeypatch.setattr(retriever, "get_session", lambda: session)
    seen = []
    monkeypatch.setattr(retriever, "_semantic_scores", lambda session, rows, query: seen.extend(row.id for row in rows) or {row.id: 0.9 for row in rows})
    assert retriever.score_properties({"HOUSE": 0, "DRAFT": 1}, "yên tĩnh") == {}
    assert not seen
    assert retriever.score_properties({"HOUSE": 1, "DRAFT": 1}, "yên tĩnh") == {"HOUSE": 0.9}
    assert seen == ["HOUSE"]


def test_embedding_fallback_keeps_results_without_exposing_exception(session, monkeypatch, caplog):
    from ai import retriever

    def failed(*args):
        raise RuntimeError('PRIVATE provider credential and source text')

    monkeypatch.setattr(retriever, 'get_session', lambda: session)
    monkeypatch.setattr(retriever, 'embeddings_available', lambda: True)
    monkeypatch.setattr(retriever, '_semantic_scores', failed)
    result = retriever.retrieve(Criteria(amenities=['công viên'], amenities_hard=False))
    assert result['recommendations']
    assert result['retrieval']['semantic_used'] is False
    assert result['retrieval']['semantic_error'] == 'lỗi gọi embedding (RuntimeError)'
    assert 'semantic_ranking_fallback' in caplog.text
    assert 'PRIVATE' not in str(result) + caplog.text


def test_nearest_match_embedding_failure_is_observable_without_exception_text(session, monkeypatch, caplog):
    from ai import retriever

    def failed(*args):
        raise RuntimeError('PRIVATE provider credential')

    monkeypatch.setattr(retriever, 'embeddings_available', lambda: True)
    monkeypatch.setattr(retriever, '_semantic_scores', failed)
    info = {'semantic_used': False}
    result = retriever.closest_units(session, Criteria(budget_max=1_000_000), 'công viên', retrieval_info=info)
    assert result
    assert info['semantic_error'] == 'lỗi gọi embedding (RuntimeError)'
    assert 'nearest_match_semantic_fallback' in caplog.text
    assert 'PRIVATE' not in str(info) + caplog.text


@pytest.mark.asyncio
async def test_index_endpoint_requires_service_token_and_hides_provider_failure(monkeypatch):
    from backend import bridge
    from httpx import ASGITransport, AsyncClient

    monkeypatch.setenv("HM_SALE_AI_TOKEN", "test-token")
    monkeypatch.setattr(bridge, "index_property", lambda identifier: 1)
    async with AsyncClient(transport=ASGITransport(app=bridge.app), base_url="http://worker") as client:
        assert (await client.post("/api/ai/index_property", json={"property_id": "HOUSE"})).status_code == 401
        response = await client.post("/api/ai/index_property", json={"property_id": "HOUSE"}, headers={"X-Sale-AI-Token": "test-token"})
        assert response.json() == {"indexed": 1}

        def unavailable(identifier):
            raise RuntimeError("private provider detail")

        monkeypatch.setattr(bridge, "index_property", unavailable)
        response = await client.post("/api/ai/index_property", json={"property_id": "HOUSE"}, headers={"X-Sale-AI-Token": "test-token"})
        assert response.status_code == 503 and "private provider detail" not in response.text


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    # Test-only metadata creation; service startup never performs DDL.
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Project(id="HIDDEN", name="Hidden", published=False, archived=False))
        for identifier, extra in (
            ("HOUSE", {"property_type": "HOUSE"}),
            ("ARCHIVED", {"archived": True}),
            ("DRAFT", {"published": False}),
            ("UNKNOWN", {"availability": "UNKNOWN"}),
            ("PROJECT", {"project_id": "HIDDEN"}),
        ):
            session.add(Property(**{
                "id": identifier, "title": identifier, "city": "Hà Nội", "district": "Quận Cầu Giấy",
                "property_type": "APARTMENT", "price": 3_000_000_000, "area": 60,
                "availability": "AVAILABLE", "published": True, "archived": False,
                "verified_info": [], "unverified_info": [], "amenity_codes": [], **extra,
            }))
        session.commit()
        yield session
    engine.dispose()


def test_only_canonical_searchable_properties_are_candidates(session):
    assert [p.id for p in _hard_filter(session, Criteria())] == ["HOUSE"]
    assert _hard_filter(session, Criteria(property_type="APARTMENT")) == []
    assert _hard_filter(session, Criteria(bedrooms_min=2)) == []
    assert _hard_filter(session, Criteria(floor_min=1, floor_hard=True)) == []
    assert _hard_filter(session, Criteria(districts=["Not in inventory"], districts_hard=True)) == []


def test_unknown_values_do_not_crash_or_gain_preference_scores(session):
    house = session.get(Property, "HOUSE")
    score, matched, tradeoffs = _soft_score(house, Criteria(bedrooms_min=2, bedrooms_hard=False, floor_min=2))
    assert score == 0 and not matched and tradeoffs
    assert house.to_dict()["floor"] is None and house.to_dict()["bedrooms"] is None
    assert Property.__tablename__ == "properties"
    assert "apartments" not in Base.metadata.tables


def test_rule_fallback_respects_house_type_and_unknown_storeys(session, monkeypatch):
    monkeypatch.setattr("ai.extractor.catalog_districts", lambda: ["Quận Cầu Giấy"])
    criteria = extract_criteria("Cần nhà riêng, nhà 3 tầng ở Quận Cầu Giấy")
    assert criteria.property_type == "HOUSE" and criteria.storeys_min == 3
    house = session.get(Property, "HOUSE").to_dict()
    assert not _passes_hard_filters(house, criteria)[0]
    assert _passes_hard_filters(house, ExtractedCriteria(property_type="HOUSE"))[0]
    assert not _passes_hard_filters(house, ExtractedCriteria(property_type="APARTMENT"))[0]


@pytest.mark.parametrize("bedrooms", [None, 1, 2, 3])
def test_soft_bedroom_preference_preserves_tradeoffs_in_both_matchers(session, bedrooms):
    from ai.matcher import _soft_score as rule_score

    house = session.get(Property, "HOUSE")
    house.bedrooms = bedrooms
    results = [
        rule_score(house.to_dict(), ExtractedCriteria(bedrooms_min=2, bedrooms_hard=False)),
        _soft_score(house, Criteria(bedrooms_min=2, bedrooms_hard=False)),
    ]
    assert results[0] == results[1]
    score, matched, tradeoffs = results[0]
    if bedrooms is None:
        assert score == 0 and not matched
        assert tradeoffs == ["chưa rõ số phòng ngủ (mong muốn 2); cần xác minh"]
    elif bedrooms < 2:
        assert score == 0 and not matched
        assert tradeoffs == ["chỉ có 1 phòng ngủ, ít hơn mong muốn 2"]
    else:
        assert score == 1 and matched and not tradeoffs
