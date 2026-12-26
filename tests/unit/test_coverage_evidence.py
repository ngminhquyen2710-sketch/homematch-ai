"""Coverage cannot certify a partial or unsuccessful integration suite."""
import json

import pytest

from scripts.coverage_gate import integration_evidence


@pytest.mark.parametrize('rows,required', [
    ([{'module': 'one.py', 'exit_code': 0}], {'one.py', 'two.py'}),
    ([{'module': 'one.py', 'exit_code': 1}], {'one.py'}),
    ([{'module': 'one.py', 'exit_code': 0, 'profile': 'smoke'}], {'one.py'}),
    ([{'module': 'one.py', 'exit_code': 0}, {'module': 'one.py', 'exit_code': 0}], {'one.py'}),
])
def test_partial_failed_or_duplicated_module_evidence_cannot_pass(tmp_path, rows, required):
    path = tmp_path / 'results.json'
    path.write_text(json.dumps(rows), encoding='utf-8')
    (tmp_path / 'coverage').mkdir()
    (tmp_path / 'coverage/.coverage.fixture').touch()
    with pytest.raises(ValueError):
        integration_evidence([path], required)
