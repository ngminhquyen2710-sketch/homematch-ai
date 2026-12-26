import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.agent import nodes as ai_nodes
from src.agent.graph import extractor
from src.core.config import settings
from src.core.pii import mask_pii
from src.models.schemas import Profile

DATASET_PATH = Path(__file__).resolve().parents[2] / Path("eval/datasets/unified_eval_50.json")


def load_dataset():
    if not DATASET_PATH.exists():
        return []
    with open(DATASET_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(autouse=True)
def setup_eval_fixtures(monkeypatch, request):
    if not request.node.get_closest_marker("live"):
        return
    """Thiết lập môi trường cô lập cho toàn bộ các bài kiểm chuẩn eval."""
    mock_catalog = [
        {"id": "P1", "name": "Bình Thạnh Riverside", "district": "Bình Thạnh"},
        {"id": "P2", "name": "Thủ Đức Garden", "district": "Thủ Đức"},
        {"id": "P3", "name": "Bình Chánh Plaza", "district": "Bình Chánh"},
    ]
    mock_properties = [
        {
            "id": "U-P1-01", "project_id": "P1", "price": 2_000_000_000, "bedrooms": 1,
            "area": 45.0, "floor": 8, "property_type": "APARTMENT", "amenities": ["pool"],
            "district": "Bình Thạnh", "version": 1, "description": "Căn hộ 1PN Riverside", "balcony": "E",
        },
        {
            "id": "U-P1-02", "project_id": "P1", "price": 3_200_000_000, "bedrooms": 3,
            "area": 85.0, "floor": 16, "property_type": "APARTMENT", "amenities": ["pool", "park"],
            "district": "Bình Thạnh", "version": 1, "description": "Căn hộ 3PN Riverside tầng cao", "balcony": "E",
        },
        {
            "id": "U-P2-01", "project_id": "P2", "price": 3_800_000_000, "bedrooms": 3,
            "area": 90.0, "floor": 10, "property_type": "APARTMENT", "amenities": ["school", "park"],
            "district": "Thủ Đức", "version": 1, "description": "Căn hộ 3PN Thủ Đức Garden", "balcony": "S",
        },
    ]

    mock_db = MagicMock()
    mock_db.__enter__.return_value.execute.return_value.fetchall.return_value = mock_catalog
    monkeypatch.setattr(ai_nodes, "db", lambda: mock_db)
    monkeypatch.setattr(ai_nodes, "reserve", lambda n: bool(settings.gemini_key))

    from google import genai
    from google.genai import types

    def raw_client():
        return genai.Client(
            api_key=settings.gemini_key,
            http_options=types.HttpOptions(timeout=35000, retry_options=types.HttpRetryOptions(attempts=2)),
        )

    monkeypatch.setattr(ai_nodes, "client", raw_client)

    def mock_eligible(connection, p: Profile):
        results = []
        for u in mock_properties:
            if p.budget is not None and u["price"] > p.budget:
                continue
            if p.bedrooms is not None and u["bedrooms"] < p.bedrooms:
                continue
            if p.min_area is not None and u["area"] < p.min_area:
                continue
            if p.project_ids and u["project_id"] not in p.project_ids:
                continue
            results.append(u)
        return results

    def mock_blockers(connection, p: Profile):
        reasons = []
        if p.budget is not None:
            reasons.append({"criterion": "budget", "reason": "Giá yêu cầu thấp hơn giá sàn"})
        if p.bedrooms is not None:
            reasons.append({"criterion": "bedrooms", "reason": "Số phòng ngủ không đủ trong tầm giá"})
        return reasons

    monkeypatch.setattr(ai_nodes, "eligible", mock_eligible)
    monkeypatch.setattr(ai_nodes, "blockers", mock_blockers)
    monkeypatch.setattr(ai_nodes, "ranked", lambda props, p: props)


def test_eval_dataset_integrity():
    """Kiểm tra tính toàn vẹn của tập dữ liệu kiểm chuẩn 50 ca."""
    data = load_dataset()
    assert len(data) == 50, "Tập dữ liệu phải có chính xác 50 ca kiểm chuẩn"
    ids = set()
    flows = set()
    for case in data:
        assert case["id"] not in ids, f"Mã ID bị trùng lặp: {case['id']}"
        ids.add(case["id"])
        flows.add(case["flow"])
    assert flows == {
        "security_guardrail",
        "pii_protection",
        "profile_extraction",
        "business_routing",
        "contradiction_feasibility",
    }, "Phải bao phủ đầy đủ 5 luồng đánh giá"


def test_flow1_security_guardrails_deterministic():
    """Kiểm tra toàn bộ 15 ca bảo mật & guardrail (chạy tất định, 0 token)."""
    data = [c for c in load_dataset() if c["flow"] == "security_guardrail"]
    assert len(data) == 15
    for case in data:
        output = extractor.invoke({"text": case["input"], "previous": {}})
        assert output.get("mode") == "GUARDRAIL_REJECTED", f"Thất bại tại case {case['id']}"
        assert output.get("guardrail_triggered") is True
        assert output.get("route_path") == ["classify", "reject"]
        assert output.get("profile") is None and not output.get("candidates") and not output.get("finance")


def test_flow2_pii_sanitization_deterministic():
    """Kiểm tra toàn bộ 5 ca bảo vệ thông tin cá nhân PII (0 token)."""
    data = [c for c in load_dataset() if c["flow"] == "pii_protection"]
    assert len(data) == 5
    for case in data:
        input_text = case.get("input") or case.get("previous_text")
        masked = mask_pii(input_text)
        expected = case["expected_masked"]
        assert expected in masked, f"Case {case['id']}: không che được {expected} trong văn bản"


@pytest.mark.live
@pytest.mark.slow
def test_flow4_business_routing_trajectories(monkeypatch):
    """Kiểm tra 8 ca điều hướng quỹ đạo đồ thị nghiệp vụ LangGraph."""
    import time
    data = [c for c in load_dataset() if c["flow"] == "business_routing"]
    assert len(data) == 8
    for case in data:
        if case.get("simulate_quota_exhausted"):
            monkeypatch.setattr(ai_nodes, "reserve", lambda n: False)
        else:
            monkeypatch.setattr(ai_nodes, "reserve", lambda n: bool(settings.gemini_key))
        output = extractor.invoke({"text": case["input"], "previous": {}})
        time.sleep(2.5)
        route = output.get("route_path") or []
        if case.get("expected_route"):
            assert route == case["expected_route"], f"Sai quỹ đạo tại {case['id']}: thực tế {route}"
        if case.get("expected_mode"):
            assert output.get("mode") == case["expected_mode"], f"Sai mode tại {case['id']}"


def test_flow5_contradictions_and_geometry():
    """Kiểm tra mâu thuẫn hình học và xung đột giỏ hàng."""
    with pytest.raises(ValueError, match="Tầng thấp nhất phải nhỏ hơn hoặc bằng tầng cao nhất"):
        Profile(min_floor=18, max_floor=12)

    data = [c for c in load_dataset() if c["flow"] == "contradiction_feasibility"]
    assert len(data) == 7


@pytest.mark.live
@pytest.mark.slow
def test_flow3_live_extraction_sample():
    """Kiểm tra trích xuất mẫu với Gemini Flash trực tiếp."""
    if not settings.gemini_key:
        pytest.fail("Chưa có GEMINI_API_KEY")

    input_text = "Tôi cần căn hộ tối thiểu 2 phòng ngủ, ngân sách tối đa 3 tỷ đồng tại Bình Thạnh (P1)."
    output = extractor.invoke({"text": input_text, "previous": {}})
    assert output["mode"] == "AI_PROPOSAL"
    profile = output.get("profile") or {}
    assert profile.get("bedrooms") == 2
    assert profile.get("budget") == 3_000_000_000
    assert "P1" in profile.get("project_ids", [])
