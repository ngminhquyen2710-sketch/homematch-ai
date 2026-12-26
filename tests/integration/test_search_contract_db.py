from uuid import uuid4

import psycopg
import pytest

from src.agent.tools import eligible
from src.core import database
from src.core.tenant_context import tenant_scope
from src.models.schemas import Profile
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401
from tests.integration.test_api_credentials import credential_api  # noqa: F401
from tests.integration.test_identity_lifecycle import lifecycle  # noqa: F401
from tests.integration.test_tenant_isolation import business_api, context, isolation_database  # noqa: F401


@pytest.fixture
def contracts(credential_api):  # noqa: F811
    clients,env=credential_api
    database.run_migrations(tenant_upgrade=True,target_version=17)
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT,INSERT,UPDATE,DELETE ON property_external_refs,inquiry_external_refs TO pilot_runtime')
    return clients,env


def test_external_display_ids_are_tenant_local_and_cross_binding_is_rejected(contracts):
    _,env=contracts
    for agency in (AGENCY_A,AGENCY_B):
        with tenant_scope(context(agency)),database.db() as c:
            c.execute('INSERT INTO property_external_refs VALUES (%s,%s,%s)',(agency.tenant_id,'LISTING-001',agency.property_id))
            c.execute('INSERT INTO inquiry_external_refs VALUES (%s,%s,%s,1,%s)',(uuid4(),agency.tenant_id,'INQUIRY-001','synthetic-input-digest'))
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        assert c.execute('SELECT property_id FROM property_external_refs WHERE external_id=%s',('LISTING-001',)).fetchone()['property_id']==AGENCY_A.property_id
        assert c.execute('SELECT count(*) AS n FROM inquiry_external_refs').fetchone()['n']==1
        with pytest.raises(psycopg.errors.ForeignKeyViolation),c.transaction():
            c.execute('INSERT INTO property_external_refs VALUES (%s,%s,%s)',(AGENCY_A.tenant_id,'CROSS-BIND',AGENCY_B.property_id))


def test_psycopg_hard_match_checks_house_direction_and_false_amenity(contracts):
    _,env=contracts
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE properties SET published=true,availability='AVAILABLE',property_type='HOUSE',storeys=2,entrance_direction='W',balcony=NULL,amenities='{\"pool\":false}' WHERE id=%s",(AGENCY_A.property_id,))
    with tenant_scope(context(AGENCY_A)),database.db() as c:
        assert [row['id'] for row in eligible(c,Profile(property_type='HOUSE',min_storeys=2,balcony='W'))]==[AGENCY_A.property_id]
        assert eligible(c,Profile(property_type='HOUSE',must_amenities=['pool']))==[]
        assert eligible(c,Profile(unresolved_hard=['Bắt buộc gần metro dưới 100m']))==[]
