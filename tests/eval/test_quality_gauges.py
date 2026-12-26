"""Full customer-assistant capture uses only the disposable database fixture."""
import os

import pytest

from eval.quality.runner import run
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401, F811


@pytest.mark.live
@pytest.mark.slow
def test_quality_gauges(pilot_database):  # noqa: F811
    mode = os.getenv("HM_QUALITY_MODE", "live")
    _, summary = run(pilot_database.migration_url.replace("postgresql://", "postgresql+psycopg://"),
                     mode=mode, budget_limit=int(os.getenv("HM_QUALITY_BUDGET", "50")),
                     dataset=os.getenv("HM_QUALITY_DATASET") or None,
                     generator=os.getenv("HM_QUALITY_GENERATOR", "production"),
                     case_limit=int(os.environ["HM_QUALITY_CASES"]) if os.getenv("HM_QUALITY_CASES") else None)
    if mode == "offline":
        assert not summary["errors"]
        assert summary["captured_cases"] == summary["planned_cases"]
    else:
        assert summary["complete"], "Incomplete quality measurement; inspect the local report"
