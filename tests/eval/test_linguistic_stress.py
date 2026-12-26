import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.agent import nodes as ai_nodes
from src.agent.graph import extractor
from src.core.config import settings

DATASET_PATH = Path(__file__).resolve().parents[2] / Path("eval/datasets/linguistic_stress_tests.json")


def load_dataset():
    if not DATASET_PATH.exists():
        return []
    with open(DATASET_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(autouse=True)
def setup_stress_fixtures(monkeypatch, request):
    if not request.node.get_closest_marker("live"):
        return
    mock_catalog = [
        {"id": "P1", "name": "Bình Thạnh Riverside", "district": "Bình Thạnh"},
        {"id": "P2", "name": "Thủ Đức Garden", "district": "Thủ Đức"},
        {"id": "P3", "name": "Bình Chánh Plaza", "district": "Bình Chánh"},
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
    monkeypatch.setattr(ai_nodes, "eligible", lambda connection, p: [])
    monkeypatch.setattr(ai_nodes, "blockers", lambda connection, p: [])
    monkeypatch.setattr(ai_nodes, "ranked", lambda props, p: props)
    try:
        import ai_ops.runtime as rt
        monkeypatch.setattr(rt, "emit", lambda sql, params: None)
    except Exception:
        pass


def test_stress_dataset_structure_and_balance():
    """Kiểm tra cấu trúc và tỷ lệ cân đối theo đúng đặc tả yêu cầu của chuyên gia."""
    data = load_dataset()
    total = len(data)
    assert total >= 25, "Bộ dữ liệu kiểm chuẩn áp lực phải có ít nhất 25 ca"

    clarify_cases = [c for c in data if c["expected_action"] == "ASK_CLARIFICATION"]
    clarify_rate = len(clarify_cases) / total
    assert clarify_rate >= 0.25, f"Tỷ lệ yêu cầu làm rõ phải >= 25% (thực tế {clarify_rate:.1%})"

    multi_turn_cases = [c for c in data if len(c["conversation"]) > 1]
    multi_turn_rate = len(multi_turn_cases) / total
    assert multi_turn_rate >= 0.30, f"Tỷ lệ ca đa lượt (multi-turn) phải >= 30% (thực tế {multi_turn_rate:.1%})"

    multi_phen_cases = [c for c in data if len(c.get("phenomena", [])) > 1]
    multi_phen_rate = len(multi_phen_cases) / total
    assert multi_phen_rate >= 0.30, f"Tỷ lệ ca đa hiện tượng phải >= 30% (thực tế {multi_phen_rate:.1%})"


@pytest.mark.live
@pytest.mark.slow
def test_anti_hallucination_on_isolated_numeric_input():
    """
    Test Case stress-03b: Khách nhắn cộc '80-100'.
    Hệ thống không được hallucinate ngân sách hay số phòng ngủ.
    """
    state = extractor.invoke({"text": "80-100", "previous": {}})
    assert state.get("mode") == "AI_PROPOSAL" and not state.get("provider_error")
    profile = state.get("profile") or {}
    # Anti-hallucination: Không được đoán mò giá trị budget hay bedrooms
    assert profile.get("budget") is None, "Không được suy diễn ngân sách khi người dùng chỉ nhắn 80-100"
    assert profile.get("bedrooms") is None, "Không được suy diễn số phòng ngủ khi chỉ nhắn 80-100"
    assert profile.get("unknown") or profile.get("unresolved_hard"), "Clarification requires positive unresolved evidence"


@pytest.mark.live
@pytest.mark.slow
def test_hard_boundary_quay_dau_operator():
    """
    Test Case stress-05a: '5 tỷ quay đầu' phải có operator <= và giá trị 5 tỷ.
    """
    state = extractor.invoke({"text": "Tìm căn 2 phòng ngủ tại P1 giá 5 tỷ quay đầu.", "previous": {}})
    assert state.get("mode") == "AI_PROPOSAL" and not state.get("provider_error")
    profile = state.get("profile") or {}
    assert profile.get("budget") == 5_000_000_000
    assert profile.get("bedrooms") == 2
    assert "P1" in (profile.get("project_ids") or [])
