"""Staff review uses the shared durable import and fenced runtime worker."""
from pathlib import Path

import psycopg
import pytest
from fastapi import HTTPException

from src import worker
from src.core import database
from src.core.tenant_context import tenant_scope
from src.models.consultation import CommitInventoryImport, InventoryImport
from src.services import job_service as jobs
from src.services import staff_import_service as imports
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_commercial_api import (  # noqa: F401
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
)
from tests.integration.test_tenant_isolation import context


@pytest.fixture
def staff_import_env(commercial_env):  # noqa: F811
    env = commercial_env
    with psycopg.connect(env.migration_url) as c:
        c.execute((Path(database.__file__).parent/'migrations/054_staff_import_batches.sql').read_text(encoding='utf-8'),prepare=False)
        c.execute('INSERT INTO schema_version VALUES(54)')
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT,UPDATE ON inventory_state,tenants TO pilot_worker')
        c.execute('GRANT INSERT ON properties,audit_events,conversation_events TO pilot_worker')
        c.execute('GRANT UPDATE ON tickets,customer_sessions,recommendation_drafts,recommendation_publications TO pilot_worker')
        c.execute('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO pilot_worker')
    return env


def data(price=1_000_000_000):
    return InventoryImport(source_name='Synthetic durable source',rights_declaration='Synthetic operator has permission to use fixture records',rows=[{'source_listing_id':'ONE','price':price,'area':50,'published':True}])


def execute_import():
    lease=jobs.claim()
    assert lease and lease.row['kind']=='IMPORT' and jobs.ready(lease)
    with tenant_scope(jobs.actor_context(lease)):
        result=worker.execute(lease)
        # Recovery after database commit but before dispatch completion cannot write twice.
        assert worker.execute(lease)==result
    assert jobs.finish(lease,result=result)['state']=='SUCCEEDED'


def test_review_is_saved_then_queued_and_committed_once(staff_import_env):
    body=data()
    with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
        review=imports.stage(c,'owner-a',body,'preview-one')
        assert not review['errors'] and review['rows'][0]['property']['published'] is False
        assert imports.stage(c,'owner-a',body,'preview-one')==review
        command=CommitInventoryImport(**body.model_dump(),inventory_version=review['inventory_version'],batch_id=review['batch_id'],reviewed=True,idempotency_key='commit-one')
        queued=imports.commit(c,'owner-a',command)
        assert queued['job']['state']=='QUEUED' and queued['state']=='STAGED'
        assert imports.commit(c,'owner-a',command)==queued
        assert not c.execute('SELECT id FROM properties WHERE source_provider=%s',(body.source_name,)).fetchone()
    execute_import()
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        status=imports.status(c,review['batch_id'])
        assert status['state']=='COMMITTED' and status['job']['state']=='SUCCEEDED'
        assert status['result']['creates']==1 and len(status['row_results'])==1
        assert c.execute('SELECT published FROM properties WHERE source_provider=%s',(body.source_name,)).fetchone()['published'] is False
        assert imports.commit(c,'owner-a',command)==queued
    with tenant_scope(context(AGENCY_B)),database.db() as c:
        with pytest.raises(HTTPException) as error:
            imports.status(c,review['batch_id'])
        assert error.value.status_code==404


def test_stale_review_cannot_queue_or_change_inventory(staff_import_env):
    body=data()
    with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
        review=imports.stage(c,'owner-a',body,'preview-stale')
        c.execute('UPDATE inventory_state SET version=version+1')
        command=CommitInventoryImport(**body.model_dump(),inventory_version=review['inventory_version'],batch_id=review['batch_id'],reviewed=True,idempotency_key='commit-stale')
        with pytest.raises(HTTPException) as error:
            imports.commit(c,'owner-a',command)
        assert error.value.status_code==409
        assert not c.execute("SELECT id FROM jobs WHERE kind='IMPORT'").fetchone()
