"""Deterministic reproducer for AUD-WORKER-01; retain expected failure until fixed."""
import pytest
from fastapi import HTTPException

from src.services import job_service as jobs
from tests.integration.test_job_recovery import (  # noqa: F401
    business_api,
    credential_api,
    enqueue,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
)
from tests.integration.test_job_recovery import (
    queue as queue,
)


@pytest.mark.xfail(strict=True,raises=TypeError,reason='AUD-WORKER-01: RLS hides job after clock expiry; ready dereferences None')
def test_expiry_between_lease_lock_and_metadata_read_fails_closed(queue,monkeypatch):
    enqueue(key='audit-expiry-between-statements')
    lease=jobs.claim(lease_seconds=120)
    original=jobs.lock_lease
    def expire_after_lock(c,current):
        original(c,current)
        # Force the real SQL expiry boundary after the lock check; no dependency
        # on scheduler speed and no fake returned row or changed RLS policy.
        c.execute("UPDATE job_dispatch_directory SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s",(current.job_id,))
    monkeypatch.setattr(jobs,'lock_lease',expire_after_lock)
    with pytest.raises(HTTPException) as lost:
        jobs.ready(lease)
    assert lost.value.status_code==409
