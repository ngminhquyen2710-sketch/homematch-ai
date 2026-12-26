import pytest

from src.agent.graph import extractor
from src.agent.tools import eligible, semantic_scores
from src.core.config import settings
from src.core.database import db
from src.models.schemas import Profile


@pytest.mark.live
@pytest.mark.slow
def test_live_extraction_and_semantic_search():
    if not settings.gemini_key or settings.daily_calls == 0:
        pytest.fail("Live Gemini evaluation requires GEMINI_API_KEY and HM_DAILY_AI_CALLS > 0")
    output = extractor.invoke(
        {
            "text": "Tôi cần căn hộ tối thiểu 2 phòng ngủ, ngân sách tối đa 3 tỷ đồng. Chưa yêu cầu tính vay.",
            "previous": {},
        }
    )
    assert output["mode"] == "AI_PROPOSAL"
    assert output["profile"]["budget"] == 3_000_000_000
    assert output["profile"]["bedrooms"] == 2
    assert output["profile"]["loan_requested"] is False
    with db() as c:
        properties = [row for row in eligible(c, Profile()) if (row["description"] or "").strip()][:4]
    assert properties, "Live semantic evaluation requires searchable properties with descriptions"
    scores, mode = semantic_scores(properties, ["park"])
    assert mode == "SEMANTIC" and scores
    assert set(scores) <= {u["id"] for u in properties}


if __name__ == "__main__":
    test_live_extraction_and_semantic_search()
    print("PASS")
