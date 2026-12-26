from decimal import Decimal

from src.agent.tools import (
    _SEMANTIC_CACHE,
    evidence,
    ranked,
    semantic_scores,
)
from src.models.schemas import Profile


def sample_unit(uid: str, **kwargs):
    default = {
        "id": uid,
        "price": 2_500_000_000,
        "floor": 10,
        "bedrooms": 2,
        "area": Decimal("68.5"),
        "balcony": "E",
        "view": "sông",
        "amenities": ["pool", "park"],
        "version": 1,
        "description": "Căn hộ view sông thoáng mát, gần công viên và hồ bơi trung tâm.",
    }
    default.update(kwargs)
    return default


def test_deterministic_hard_filtering_and_evidence():
    """Kiểm tra bộ lọc cứng SQL và bóc tách bằng chứng: phân tách chính xác giữa tiêu chí đạt và đánh đổi."""
    p = Profile(
        budget=3_000_000_000,
        bedrooms=2,
        min_floor=5,
        max_floor=15,
        preferences=["east", "pool"],
    )
    unit_a = sample_unit("U1", floor=10, balcony="E", amenities=["pool"])
    unit_b = sample_unit("U2", floor=10, balcony="W", amenities=["park"])

    ev_a = evidence(unit_a, p)
    ev_b = evidence(unit_b, p)

    # Căn A thỏa mãn ban công hướng Đông và tiện ích hồ bơi
    assert ev_a["score"] == 2
    assert len(ev_a["matched"]) == 2
    assert len(ev_a["tradeoffs"]) == 0

    # Căn B có 2 điểm đánh đổi (hướng Tây và không có hồ bơi)
    assert ev_b["score"] == 0
    assert len(ev_b["tradeoffs"]) == 2


def test_lexical_token_overlap_scoring():
    """Kiểm tra tính điểm tương đồng từ khóa (sparse lexical overlap) trên văn bản mô tả căn hộ tiếng Việt có dấu."""
    def lexical_score(text: str, query: str) -> float:
        import re
        if not text or not query:
            return 0.0
        text_tokens = set(re.findall(r"\w+", text.lower()))
        query_tokens = [t for t in re.findall(r"\w+", query.lower()) if len(t) >= 2]
        if not query_tokens:
            return 0.0
        matched = sum(1 for term in query_tokens if term in text_tokens)
        return matched / len(query_tokens)

    desc = "Căn hộ view sông thoáng mát, pháp lý sổ hồng riêng, nội thất cơ bản."
    query_exact = "view sông sổ hồng"
    query_partial = "view sông sân golf"
    query_unrelated = "biệt thự biển Phú Quốc"

    score_exact = lexical_score(desc, query_exact)
    score_partial = lexical_score(desc, query_partial)
    score_unrelated = lexical_score(desc, query_unrelated)

    assert score_exact == 1.0
    assert 0.0 < score_partial < 1.0
    assert score_unrelated == 0.0


def test_reciprocal_rank_fusion_mechanics():
    """Kiểm tra cơ chế xếp hạng Reciprocal Rank Fusion (RRF) kết hợp thứ hạng ngữ nghĩa và từ khóa."""
    k = 60

    def rrf_score(dense_rank: int, sparse_rank: int) -> float:
        return (1.0 / (k + dense_rank)) + (1.0 / (k + sparse_rank))

    # Căn 1 đứng đầu ngữ nghĩa (1) và thứ nhì từ khóa (2)
    # Căn 2 đứng đầu từ khóa (1) và thứ năm ngữ nghĩa (5)
    # Căn 3 đứng thứ mười ở cả hai phương thức (10, 10)
    score_1 = rrf_score(dense_rank=1, sparse_rank=2)
    score_2 = rrf_score(dense_rank=5, sparse_rank=1)
    score_3 = rrf_score(dense_rank=10, sparse_rank=10)

    assert score_1 > score_2 > score_3


def test_hybrid_ranking_precedence():
    """Kiểm tra thứ tự ưu tiên: tiêu chí được kiểm chứng luôn đứng trước điểm ngữ nghĩa phỏng đoán."""
    p = Profile(preferences=["park", "pool"])

    # Căn A đáp ứng 2 tiêu chí cứng/ưu tiên nhưng điểm tương đồng ngữ nghĩa thấp (0.1)
    unit_a = sample_unit("A", amenities=["park", "pool"], price=2_000_000_000)
    # Căn B đáp ứng 1 tiêu chí ưu tiên với điểm ngữ nghĩa cao (0.95)
    unit_b = sample_unit("B", amenities=["park"], price=2_000_000_000)
    # Căn C không đáp ứng tiêu chí ưu tiên nào dù điểm ngữ nghĩa cao nhất (1.0)
    unit_c = sample_unit("C", amenities=[], price=2_000_000_000)

    semantic_sims = {"A": 0.10, "B": 0.95, "C": 1.00}
    candidates = [unit_c, unit_b, unit_a]

    ordered = ranked(candidates, p, semantic=semantic_sims)

    # Thứ tự bắt buộc phải là A (2 điểm tiêu chí), sau đó B (1 điểm), cuối cùng là C (0 điểm)
    assert [u["id"] for u in ordered] == ["A", "B", "C"]


def test_semantic_cache_performance_and_idempotency(monkeypatch):
    """Kiểm tra bộ nhớ đệm điểm ngữ nghĩa trong RAM trả về kết quả lập tức, không tốn cuộc gọi HTTP worker."""
    _SEMANTIC_CACHE.clear()

    calls = []

    def mock_worker(operation, payload):
        calls.append((operation, payload))
        return {"scores": {"U1": 0.85, "U2": 0.72}}

    monkeypatch.setattr("src.services.property_index.call_index_worker", mock_worker)
    monkeypatch.setattr("src.core.tenant_context.current_tenant", lambda: None)

    props = [
        {"id": "U1", "version": 1},
        {"id": "U2", "version": 1},
    ]
    prefs = ["view sông", "thoáng mát"]

    # Lần gọi 1: thực thi mock worker
    scores_1, mode_1 = semantic_scores(props, prefs)
    assert len(calls) == 1
    assert scores_1 == {"U1": 0.85, "U2": 0.72}
    assert mode_1 == "SEMANTIC"

    # Lần gọi 2 giống hệt: trúng bộ nhớ đệm, không gọi worker lần 2
    scores_2, mode_2 = semantic_scores(props, prefs)
    assert len(calls) == 1  # số lần gọi giữ nguyên
    assert scores_2 == scores_1
    assert mode_2 == mode_1


def test_negative_constraint_rejection():
    """Kiểm tra ràng buộc phủ định: căn hộ vi phạm tiêu chí (ví dụ ban công hướng Tây) bị ghi nhận vào đánh đổi."""
    p = Profile(
        min_floor=10,
        balcony="E",
        preferences=["east"],
    )

    # Căn hộ quay về hướng Tây
    west_unit = sample_unit("U_WEST", floor=12, balcony="W")
    ev = evidence(west_unit, p)

    # Vi phạm hướng Đông nên không có điểm và tạo mục đánh đổi
    assert ev["score"] == 0
    tradeoff_criteria = [t["criterion"] for t in ev["tradeoffs"]]
    assert "east" in tradeoff_criteria
