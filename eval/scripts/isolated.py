"""Explicit synthetic inventory adapter for isolated developer benchmarks."""
import time
from unittest.mock import MagicMock

from src.agent import nodes as ai_nodes
from src.core.config import settings
from src.models.schemas import Profile
from src.models.search_contract import assess, from_profile

DISPATCH = {"calls": 0, "max_calls": 100, "last_call": 0, "wait_seconds": 0, "interval": 6}


def setup_isolated_environment(*, max_calls=100, request_interval=6):
    """Thiết lập môi trường cô lập, bảo đảm không lỗi kết nối CSDL và gọi Gemini ổn định."""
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
    for row in mock_properties:
        row.update(published=True, archived=False, availability="AVAILABLE", view=None, storeys=None)
    mock_db.__enter__.return_value.execute.return_value.fetchall.return_value = mock_catalog
    ai_nodes.db = lambda: mock_db
    DISPATCH.update(calls=0, max_calls=max_calls, last_call=0, wait_seconds=0, interval=request_interval)

    def reserve(amount):
        if not settings.gemini_key:
            return False
        if DISPATCH["calls"] + amount > DISPATCH["max_calls"]:
            raise RuntimeError("Evaluation provider call budget exhausted")
        wait = max(0, DISPATCH["interval"] - (time.monotonic() - DISPATCH["last_call"]))
        if wait:
            time.sleep(wait)
        DISPATCH["wait_seconds"] += wait
        DISPATCH["calls"] += amount
        DISPATCH["last_call"] = time.monotonic()
        return True

    ai_nodes.reserve = reserve

    from google import genai
    from google.genai import types

    def raw_client():
        if settings.tenant_enforcement:
            raise RuntimeError('Isolated raw-provider evaluation is disabled in tenant deployments')
        return genai.Client(
            api_key=settings.gemini_key,
            http_options=types.HttpOptions(timeout=30000, retry_options=types.HttpRetryOptions(attempts=1)),
        )

    ai_nodes.client = raw_client

    def mock_eligible(connection, p: Profile):
        criteria = from_profile(p)
        return [row for row in mock_properties if assess(row, criteria)["eligible"]]

    def mock_blockers(connection, p: Profile):
        reasons = []
        for field in ("budget", "bedrooms", "min_area", "project_ids", "min_floor", "max_floor",
                      "property_type", "min_storeys", "districts", "balcony", "must_amenities"):
            value = getattr(p, field)
            if value is not None and value != []:
                relaxed = p.model_copy(update={field: [] if isinstance(value, list) else None})
                reasons.append({"criterion": field, "count_if_removed": len(mock_eligible(connection, relaxed))})
        return reasons

    ai_nodes.eligible = mock_eligible
    ai_nodes.recommendation_candidates = lambda connection, p: mock_eligible(connection, p) or mock_properties
    ai_nodes.blockers = mock_blockers
    from src.agent.tools import ranked
    ai_nodes.ranked = ranked

    try:
        import ai_ops.runtime as rt
        rt.emit = lambda sql, params: None
    except Exception:
        pass
