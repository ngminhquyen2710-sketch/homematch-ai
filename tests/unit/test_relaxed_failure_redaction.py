"""Invalid relaxation criteria must not reflect private validation inputs."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sale_ai'))
from backend import bridge  # noqa: E402


def test_invalid_relaxed_criteria_exposes_only_safe_message(caplog):
    body = bridge.FindRelaxedRequest(criteria={'bedrooms_min': 'PRIVATE input'})
    result = bridge._find_relaxed(body)
    assert result['error'].startswith('Tiêu chí không hợp lệ.')
    assert 'relaxed_criteria_invalid' in caplog.text
    assert 'PRIVATE' not in str(result) + caplog.text
