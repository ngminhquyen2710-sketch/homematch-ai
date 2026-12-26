"""A small CI selection must stay explicit and cannot claim full coverage."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ci_smoke import MANIFEST, load_manifest
from tests.conftest import pytest_collection_finish


def test_reviewed_smoke_selection_has_thirty_unit_and_ten_integration_cases():
    manifest = load_manifest()
    assert sum(map(len, manifest['unit'].values())) == 30
    assert sum(map(len, manifest['integration'].values())) == 10


@pytest.mark.parametrize('change', ['missing', 'duplicate', 'traversal'])
def test_invalid_smoke_selection_cannot_pass(tmp_path, change):
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    module = next(iter(manifest['unit']))
    if change == 'missing':
        manifest['unit'][module].pop()
    elif change == 'duplicate':
        manifest['unit'][module][-1] = manifest['unit'][module][0]
    else:
        manifest['unit']['tests/unit/../../outside.py'] = manifest['unit'].pop(module)
    path = tmp_path / 'selection.json'
    path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError):
        load_manifest(path)


@pytest.mark.parametrize('collected', [29, 31])
def test_collection_budget_rejects_missing_or_expanded_cases(collected):
    session = SimpleNamespace(config=SimpleNamespace(getoption=lambda name: 30), items=[None] * collected)
    with pytest.raises(pytest.UsageError):
        pytest_collection_finish(session)


def test_push_workflow_keeps_expensive_gates_in_manual_release():
    root = Path(__file__).resolve().parents[2]
    automatic = (root / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    manual = (root / '.github/workflows/pilot-release.yml').read_text(encoding='utf-8')
    assert 'python scripts/ci_smoke.py' in automatic
    assert 'python scripts/verify_pilot.py --postgres-major 17 --smoke' in automatic
    for command in ('--coverage', 'npm run test:e2e', 'docker build'):
        assert command not in automatic
        assert command in manual
    assert 'python scripts/coverage_gate.py' in manual
