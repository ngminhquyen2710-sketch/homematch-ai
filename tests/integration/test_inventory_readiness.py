"""Synthetic policy values exercise freshness; they are not agency defaults."""
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from src.agent.tools import eligible
from src.core import database
from src.models.consultation import InventorySourcePolicy, VerifyInventorySource
from src.models.schemas import Profile
from src.services import inventory_readiness as source
from tests.integration.test_consultation_workflow import pilot_cluster, pilot_database, sales_db  # noqa: F401


def policy(c):
    current = source.readiness(c)
    return source.save_policy(c, 's1', InventorySourcePolicy(version=current['version'], source_owner='s1', freshness_hours=24))


def checked(c, version=1):
    c.execute("UPDATE properties SET source_provider='synthetic-provider',source_listing_id='synthetic-home',district='Synthetic district' WHERE id='home'")
    return source.verify(c, 's1', 'home', VerifyInventorySource(version=version, verified_at=datetime.now(UTC)-timedelta(minutes=1), note='Synthetic source facts checked against fixture'))


def test_policy_unset_is_not_ready_and_required_matching_blocks(sales_db):  # noqa: F811
    with database.db() as c:
        assert not source.readiness(c)['configured']
        with pytest.raises(HTTPException) as error:
            source.fresh_candidates(c, [], required=True)
        assert error.value.status_code == 409


def test_version_and_expiry_bound_eligibility_no_false_no_match(sales_db):  # noqa: F811
    profile = Profile(budget=3_000_000_000, budget_basis='PROPERTY_PRICE', budget_limit='FIRM')
    with database.db(write=True) as c:
        assert not policy(c)['ready']
        with pytest.raises(HTTPException):
            eligible(c, profile)
        with pytest.raises(HTTPException):
            eligible(c, Profile(budget=1, budget_basis='PROPERTY_PRICE', budget_limit='FIRM'))
        checked(c)
        assert source.readiness(c)['ready']
        assert [row['id'] for row in eligible(c, profile)] == ['home']
        c.execute("UPDATE properties SET version=version+1 WHERE id='home'")
        with pytest.raises(HTTPException) as changed:
            eligible(c, profile)
        assert changed.value.status_code == 409
        checked(c, version=2)
        c.execute("UPDATE properties SET source_verified_at=now()-interval '25 hours' WHERE id='home'")
        with pytest.raises(HTTPException):
            eligible(c, profile)
        assert not source.readiness(c)['ready']


def test_named_owner_and_policy_version_are_enforced(sales_db):  # noqa: F811
    with database.db(write=True) as c:
        policy(c)
        body = VerifyInventorySource(version=1,verified_at=datetime.now(UTC),note='Synthetic verification evidence')
        with pytest.raises(HTTPException) as wrong_owner:
            source.verify(c, 's2', 'home', body)
        assert wrong_owner.value.status_code == 403
        with pytest.raises(HTTPException) as missing_source:
            source.verify(c, 's1', 'home', body)
        assert missing_source.value.status_code == 422
        with pytest.raises(HTTPException) as stale_policy:
            source.save_policy(c,'s1',InventorySourcePolicy(version=1,source_owner='s1',freshness_hours=24))
        assert stale_policy.value.status_code == 409


def test_policy_change_withdraws_current_advice_but_keeps_private_history(sales_db):  # noqa: F811
    from src.core.security import digest
    from src.services import ticket_service
    from tests.integration.test_consultation_qa_regressions import published

    with database.db(write=True) as c:
        policy(c)
        checked(c)
    conv=published()
    with database.db(write=True) as c:
        current=source.readiness(c)
        source.save_policy(c,'s1',InventorySourcePolicy(version=current['version'],source_owner='s1',freshness_hours=1))
        publication=c.execute('SELECT status FROM recommendation_publications WHERE conversation_id=%s',(conv['id'],)).fetchone()
        assert publication['status']=='WITHDRAWN'
        historical=ticket_service.public_ticket(c,digest('qa-synthetic-link'))
        assert historical['publication']['items'] and historical['consultation_outdated_reason']
