"""New offers use the existing verified settlement/entitlement trust boundary."""
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from src.models.billing import BillingOrder
from src.services.subscription_catalog import PLANS
from tests.integration.test_billing_lifecycle import (  # noqa: F401
    activate,
    billing_env,
    business_api,
    isolation_database,
    lifecycle,
    owner,
    pilot_cluster,
    pilot_database,
    readiness,
    settlement,
)


@pytest.mark.parametrize('plan', PLANS, ids=lambda p: p['name'])
def test_plan_order_settlement_and_quota_snapshot(billing_env, plan):  # noqa: F811
    env = billing_env
    migration = Path('src/core/migrations/042_subscription_plans.sql').read_text(encoding='utf-8')
    with psycopg.connect(env.db.admin_url) as c:
        c.execute(migration)
        rows = c.execute('SELECT id,first_price_vnd,renewal_price_vnd,term_days,actions,listings,memberships,key_families,input_characters FROM billing_plan_versions ORDER BY first_price_vnd').fetchall()
        assert len(rows) == 4
        for row, expected in zip(rows, PLANS, strict=True):
            assert row == tuple(expected[k] for k in ('id','first_price_vnd','renewal_price_vnd','term_days','actions','listings','memberships','key_families','input_characters'))
    invoice = owner(env, 'order', BillingOrder(kind='BASE_TERM', version_id=plan['id'], request_key=uuid4().hex))
    assert invoice['amount_vnd'] == plan['first_price_vnd']
    settlement(env, invoice)
    readiness(env)
    activate(env, invoice)
    with psycopg.connect(env.db.admin_url) as c:
        snapshot = c.execute('SELECT listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit FROM tenant_entitlement_snapshots WHERE source_reference=%s', ('invoice:' + invoice['id'],)).fetchone()
        assert snapshot == (plan['listings'], plan['memberships'], plan['key_families'], plan['actions'], plan['input_characters'])
        grant = c.execute('SELECT actions FROM usage_grants WHERE source_reference=%s', ('invoice:' + invoice['id'],)).fetchone()
        assert grant == (plan['actions'],)
