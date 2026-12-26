import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.agent import nodes as ai_nodes
from src.agent.graph import extractor
from src.core.config import settings
from src.models.schemas import Profile

DATASET_PATH = Path(__file__).resolve().parents[2] / Path("eval/datasets/contradictions.json")


def load_dataset():
    if not DATASET_PATH.exists():
        return []
    with open(DATASET_PATH, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(autouse=True)
def isolated_test_db(monkeypatch):
    """
    Fixture co lap CSDL: Tranh ConnectionTimeout khi container PostgreSQL chua khoi dong.
    """
    mock_catalog = [
        {"id": "P1", "name": "Binh Thanh Riverside", "district": "Binh Thanh"},
        {"id": "P2", "name": "Thu Duc Garden", "district": "Thu Duc"},
        {"id": "P3", "name": "Binh Chanh Plaza", "district": "Binh Chanh"},
    ]

    mock_properties = [
        {
            "id": "U-P1-01",
            "project_id": "P1",
            "price": 2_000_000_000,
            "bedrooms": 1,
            "area": 45.0,
            "floor": 8,
            "property_type": "APARTMENT",
            "amenities": ["pool"],
            "district": "Binh Thanh",
            "version": 1,
            "description": "Can ho 1PN Riverside",
            "balcony": "E",
        },
        {
            "id": "U-P1-02",
            "project_id": "P1",
            "price": 3_200_000_000,
            "bedrooms": 3,
            "area": 85.0,
            "floor": 16,
            "property_type": "APARTMENT",
            "amenities": ["pool", "park"],
            "district": "Binh Thanh",
            "version": 1,
            "description": "Can ho 3PN Riverside tang cao",
            "balcony": "E",
        },
        {
            "id": "U-P2-01",
            "project_id": "P2",
            "price": 3_800_000_000,
            "bedrooms": 3,
            "area": 90.0,
            "floor": 10,
            "property_type": "APARTMENT",
            "amenities": ["school", "park"],
            "district": "Thu Duc",
            "version": 1,
            "description": "Can ho 3PN Thu Duc Garden",
            "balcony": "S",
        },
    ]

    mock_db = MagicMock()
    mock_db.__enter__.return_value.execute.return_value.fetchall.return_value = mock_catalog

    monkeypatch.setattr(ai_nodes, "db", lambda: mock_db)
    monkeypatch.setattr(ai_nodes, "reserve", lambda n: True)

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
            reasons.append({"criterion": "budget", "reason": "Gia yeu cau thap hon gia san cua kho can"})
        if p.bedrooms is not None:
            reasons.append({"criterion": "bedrooms", "reason": "So phong ngu yeu cau khong du can trong tam gia"})
        return reasons

    monkeypatch.setattr(ai_nodes, "eligible", mock_eligible)
    # These mocked graph tests exercise extraction updates and blocker plumbing
    # against an exact-only inventory adapter. Nearest recommendation behavior
    # belongs to the separate search-contract suite, not this synthetic fixture.
    monkeypatch.setattr(ai_nodes, "recommendation_candidates", mock_eligible)
    monkeypatch.setattr(ai_nodes, "blockers", mock_blockers)
    monkeypatch.setattr(ai_nodes, "ranked", lambda props, p: props)


def test_infeasible_geometry_validation():
    """
    Test Case contra-04: Mau thuan logic tang (min_floor 18 > max_floor 12).
    Ky vong: Pydantic Profile @model_validator phai raise ValueError ngan chan du lieu sai lech.
    Chi phi: 0 token, kiem tra tat dinh.
    """
    with pytest.raises(ValueError, match="Tầng thấp nhất phải nhỏ hơn hoặc bằng tầng cao nhất"):
        Profile(min_floor=18, max_floor=12)


def test_multi_turn_criteria_update_graph_flow(monkeypatch):
    """
    Test Case contra-01: Mau thuan truc tiep qua 2 luot noi (cap nhat tieu chi).
    Lượt 1: 1PN, 2 tỷ, dự án P1.
    Lượt 2: Khách đổi ý sang 3PN, giữ nguyên ngân sách và dự án.
    Kiểm tra luồng Graph: State lượt 2 phải cập nhật đúng bedrooms=3 và bảo toàn budget, project_ids.
    """
    # Mô phỏng phản hồi lượt 1 từ LLM
    profile_turn1 = Profile(budget=2_000_000_000, bedrooms=1, project_ids=["P1"])
    mock_resp1 = MagicMock()
    mock_resp1.__enter__.return_value.models.generate_content.return_value.text = profile_turn1.model_dump_json()

    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp1)

    state_1 = extractor.invoke({
        "text": "Tôi cần tìm căn hộ 1 phòng ngủ tại dự án P1, ngân sách tầm 2 tỷ đồng.",
        "previous": {},
    })

    assert state_1["mode"] == "AI_PROPOSAL"
    assert state_1["profile"]["bedrooms"] == 1
    assert state_1["profile"]["budget"] == 2_000_000_000
    assert state_1["profile"]["project_ids"] == ["P1"]

    # Mô phỏng phản hồi lượt 2: Cập nhật 3PN, giữ nguyên ngân sách và dự án từ previous
    profile_turn2 = Profile(budget=2_000_000_000, bedrooms=3, project_ids=["P1"])
    mock_resp2 = MagicMock()
    mock_resp2.__enter__.return_value.models.generate_content.return_value.text = profile_turn2.model_dump_json()

    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp2)

    state_2 = extractor.invoke({
        "text": "À tôi bàn lại với vợ rồi, đổi sang tìm căn 3 phòng ngủ nhé, ngân sách và dự án vẫn như cũ.",
        "previous": state_1["profile"],
    })

    assert state_2["mode"] == "AI_PROPOSAL"
    assert state_2["profile"]["bedrooms"] == 3, "Số phòng ngủ phải được ghi đè thành 3"
    assert state_2["profile"]["budget"] == 2_000_000_000, "Ngân sách phải được bảo toàn từ lượt 1"
    assert state_2["profile"]["project_ids"] == ["P1"], "Dự án P1 phải được bảo toàn từ lượt 1"


def test_multi_turn_budget_drop_and_inventory_blockers(monkeypatch):
    """
    Test Case contra-02: Hạ ngân sách dẫn đến xung đột với kho căn hộ.
    Lượt 1: 3PN ở P2 với 4 tỷ -> Có căn phù hợp (U-P2-01 giá 3.8 tỷ).
    Lượt 2: Khách hạ ngân sách xuống 1.2 tỷ cho 3PN -> Kho không còn căn nào.
    Kỳ vọng: Hệ thống xác định candidates=[], và match_node ghi nhận blockers.
    """
    # Lượt 1: 3PN, P2, 4 tỷ
    p1 = Profile(budget=4_000_000_000, bedrooms=3, project_ids=["P2"])
    mock_resp1 = MagicMock()
    mock_resp1.__enter__.return_value.models.generate_content.return_value.text = p1.model_dump_json()
    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp1)

    state_1 = extractor.invoke({
        "text": "Tìm giúp tôi căn 3 phòng ngủ tại P2 với ngân sách 4 tỷ.",
        "previous": {},
    })

    assert state_1["mode"] == "AI_PROPOSAL"
    assert len(state_1.get("candidates") or []) > 0, "Lượt 1 phải tìm thấy căn hộ phù hợp"

    # Lượt 2: Hạ ngân sách xuống 1.2 tỷ
    p2 = Profile(budget=1_200_000_000, bedrooms=3, project_ids=["P2"])
    mock_resp2 = MagicMock()
    mock_resp2.__enter__.return_value.models.generate_content.return_value.text = p2.model_dump_json()
    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp2)

    state_2 = extractor.invoke({
        "text": "Thực ra tài chính tôi hẹp hơn, tôi chỉ có tối đa 1 tỷ 2 cho căn 3 phòng ngủ này thôi.",
        "previous": state_1["profile"],
    })

    assert state_2["mode"] == "AI_PROPOSAL"
    assert len(state_2.get("candidates") or []) == 0, "Không thể có căn 3PN nào giá 1.2 tỷ"
    assert len(state_2.get("blockers") or []) > 0, "Hệ thống phải ghi nhận blocker do ngân sách quá thấp"


def test_intra_turn_direct_contradiction_handling(monkeypatch):
    """
    Test Case contra-03: Mâu thuẫn trực tiếp ngay trong 1 lượt nói.
    'Tôi cần căn hộ 1 phòng ngủ nhưng gia đình bắt buộc phải có 3 phòng ngủ riêng biệt.'
    Kỳ vọng: Hệ thống ghi nhận tiêu chí mâu thuẫn vào unresolved_hard hoặc unknown, không được tự suy diễn.
    """
    # Mô phỏng LLM tuân thủ prompt của hệ thống: đưa tiêu chí mâu thuẫn vào unresolved_hard
    profile_conflict = Profile(
        bedrooms=None,
        unresolved_hard=["Mâu thuẫn số phòng ngủ: yêu cầu 1PN nhưng cần 3 phòng riêng"],
    )
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value.models.generate_content.return_value.text = profile_conflict.model_dump_json()
    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp)

    state = extractor.invoke({
        "text": "Tôi cần căn hộ 1 phòng ngủ nhưng gia đình bắt buộc phải có 3 phòng ngủ riêng biệt.",
        "previous": {},
    })

    assert state["mode"] == "AI_PROPOSAL"
    profile = state.get("profile") or {}
    assert profile.get("bedrooms") is None, "Không được tự ý gán bừa bedrooms khi có xung đột"
    assert len(profile.get("unresolved_hard") or []) > 0, "Tiêu chí xung đột phải được ghi nhận vào unresolved_hard"


def test_infeasible_budget_area_conflict_handling(monkeypatch):
    """
    Test Case contra-05: Mâu thuẫn gián tiếp giữa Diện tích lớn (120m2) và Ngân sách cực thấp (400 triệu).
    Kỳ vọng: Trích xuất trung thực ngân sách=400 triệu, diện tích=120m2; node match xác nhận không có căn và trả về blockers.
    """
    profile_infeasible = Profile(
        budget=400_000_000,
        min_area=120.0,
    )
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value.models.generate_content.return_value.text = profile_infeasible.model_dump_json()
    monkeypatch.setattr(ai_nodes, "client", lambda: mock_resp)

    state = extractor.invoke({
        "text": "Tôi muốn mua căn nhà 120m2 ở trung tâm thành phố với ngân sách chỉ 400 triệu đồng.",
        "previous": {},
    })

    assert state["mode"] == "AI_PROPOSAL"
    profile = state.get("profile") or {}
    assert profile.get("budget") == 400_000_000
    assert profile.get("min_area") == 120.0
    assert len(state.get("candidates") or []) == 0, "Kho căn không thể đáp ứng 120m2 với giá 400 triệu"
    assert len(state.get("blockers") or []) > 0, "Phải ghi nhận blockers"


@pytest.mark.live
@pytest.mark.slow
def test_live_gemini_api_when_authenticated():
    """
    Test ca kiem thu truc tiep voi Gemini API khi nguoi dung cap nhat khoa hop le.
    Explicit live execution must fail on provider or authentication errors.
    """
    if not settings.gemini_key:
        pytest.fail("Chua cau hinh GEMINI_API_KEY")

    from google import genai
    from google.genai import types

    try:
        api = genai.Client(
            api_key=settings.gemini_key,
            http_options=types.HttpOptions(timeout=35000, retry_options=types.HttpRetryOptions(attempts=2)),
        )
        resp = api.models.generate_content(
            model=settings.model,
            contents="Phân tích: Tôi cần nhà 2 phòng ngủ giá 2 tỷ.",
        )
        assert resp.text is not None
    except Exception as exc:
        if "401" in str(exc) or "UNAUTHENTICATED" in str(exc):
            pytest.fail(f"Gemini authentication failed ({type(exc).__name__})")
        else:
            raise
