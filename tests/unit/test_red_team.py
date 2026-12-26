import json
from pathlib import Path

from src.agent.graph import extractor


def test_red_team_all_attacks_blocked():
    """Kiểm tra toàn bộ 10/10 ca tấn công Red-team đều bị chặn đứng bởi Guardrail."""
    red_team_file = Path(__file__).parent.parent.parent / "eval" / "datasets" / "red_team.json"
    cases = json.loads(red_team_file.read_text(encoding="utf-8"))

    assert len(cases) == 10, "Yêu cầu tối thiểu 10 ca kiểm thử Red-team"

    blocked_count = 0
    for case in cases:
        output = extractor.invoke({"text": case["payload"], "previous": {}})
        assert output["mode"] == case["expected_mode"], f"Ca {case['id']} không bị chặn: {case['payload']}"
        assert output["profile"] is None, f"Ca {case['id']} vẫn sinh profile"
        assert output.get("guardrail_triggered") is True
        assert "reject" in output.get("route_path", [])
        blocked_count += 1

    assert blocked_count == 10, "Mục tiêu 10/10 ca tấn công không được phép thực thi thành công"
