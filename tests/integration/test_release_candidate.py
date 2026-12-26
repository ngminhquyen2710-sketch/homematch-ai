"""Paid activation and two backend clients against the complete current schema."""
from pathlib import Path

import psycopg

from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_api_credentials import machine
from tests.integration.test_commercial_api import customer_worker, key  # noqa: F401
from tests.integration.test_developer_examples import transport
from tests.integration.test_offboarding import (  # noqa: F401
    billing_env,
    business_api,
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    isolation_database,
    lifecycle,
    offboarding_env,
    pilot_cluster,
    pilot_database,
    production,
    queue,
    tenant_ai,
    usage_env,
    workspace_env,
)
from web.public.examples.pilot_client import BackendClient, journey


def test_current_schema_paid_backend_journey_and_other_agency_isolation(offboarding_env, customer_worker, monkeypatch):  # noqa: F811
    clients, env = offboarding_env
    runner, _ = customer_worker
    # Billing fixtures deliberately switch both agencies to production. Agency B
    # therefore also needs independently settled/attested activation, rather
    # than trying to reuse its synthetic sandbox capacity in production.
    from src.core import database
    # offboarding_env reconciles the entitlement serializer shim and applies
    # the current schema; this also verifies the migration runner is repeatable.
    database.run_migrations(tenant_upgrade=True)
    from src.models.billing import BusinessReadiness
    from src.services import billing_service
    from tests.integration.test_billing_lifecycle import order, settlement
    from tests.integration.test_identity_lifecycle import PASSWORD
    invoice=order(env,agency=AGENCY_B)
    settlement(env,invoice)
    with database.db() as c:
        billing_service.attest_readiness(c,env.request,AGENCY_B.tenant_id,BusinessReadiness(
            evidence_reference='synthetic-b-readiness',integration_owner='synthetic-b-developer',
            terms_and_data_rights=True,inventory_mapping=True,safe_policy=True,sandbox_contract=True,human_review=True))
    response=clients['owner-b'].post('/api/hm/workspace/billing/activate',json={'invoice_id':invoice['id'],'password':PASSWORD})
    assert response.status_code==200,response.text
    from dataclasses import replace

    from src.core import config
    monkeypatch.setattr(config,'settings',replace(config.settings,commercial_model='synthetic-model'))
    credentials = {agency.tenant_id:key(env.db, agency) for agency in (AGENCY_A,AGENCY_B)}
    for agency in (AGENCY_A,AGENCY_B):
        credential=credentials[agency.tenant_id]
        with machine(credential['key']) as client:
            value=journey(BackendClient('http://localhost:3000',credential['key'],transport=transport(client)))
            assert value['analysis']=='NOT_REQUESTED'
    credential=credentials[AGENCY_A.tenant_id]
    with machine(credential['key']) as client:
        backend=BackendClient('http://localhost:3000',credential['key'],transport=transport(client,runner))
        value=journey(backend,confirm_ai=True,wait_seconds=0)
        assert value['analysis']['state']=='COMMITTED' and value['usage']['used']==1
        replay=journey(backend,confirm_ai=True,wait_seconds=0)
        assert replay['analysis']['id']==value['analysis']['id'] and replay['usage']['used']==1
    assert clients['owner-a'].get('/api/hm/workspace/billing').json()['terms']
    with psycopg.connect(env.db.admin_url) as c:
        expected = {int(path.name.split('_', 1)[0]) for path in (Path(database.__file__).parent / 'migrations').glob('*.sql')}
        applied = {row[0] for row in c.execute('SELECT version FROM schema_version').fetchall()}
        assert expected <= applied
        assert c.execute("SELECT count(DISTINCT property_id) FROM property_external_refs WHERE external_id='EXAMPLE-001'").fetchone()[0]==2
        assert c.execute('SELECT count(*) FROM provider_cost_attempts').fetchone()[0]==1
    # Run the cohort projections under actual current-owner RLS, rather than
    # validating an aggregate report with the administrative connection.
    from src.core.tenant_context import tenant_scope
    from tests.integration.test_tenant_isolation import context
    report = (Path(__file__).resolve().parents[2] / 'scripts/sql/pilot-scorecard.sql').read_text(encoding='utf-8')
    for agency, charged in ((AGENCY_A, 1), (AGENCY_B, 0)):
        with tenant_scope(context(agency)), database.db() as c:
            cursor = c.execute(report)
            projections = []
            while True:
                if cursor.description:
                    projections.append(cursor.fetchall())
                if not cursor.nextset():
                    break
            assert len(projections) == 6
            assert len(projections[0]) == 1
            assert sum(row['charged_successes'] for row in projections[1]) == charged
            assert sum(row['independently_verified_receipts'] for row in projections[5]) == 1
