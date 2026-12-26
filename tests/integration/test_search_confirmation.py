"""AI handoff search -> explicit buyer agreement -> refreshed search -> Sale send."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.api.routes.conversations import propose_criteria
from src.core import database
from src.models.conversation import ProposeCriteriaRequest
from src.services import assistant_service, conversation_service
from src.services.sales_match_snapshot import attach_snapshot, customer_revision
from tests.integration.test_sales_chat_improvements import (  # noqa: F401
    incoming,
    pilot_cluster,
    pilot_database,
    sales_db,
)


def find(actor):
    with database.db() as c:
        revision = customer_revision(c, 'new')
    return attach_snapshot({'criteria': {'budget_max': 8_000_000_000, 'bedrooms_min': 3,
        'amenities': ['gần trường học'], 'location_intents': [{'relation': 'near', 'reference_place': 'Bắc Ninh'}]},
        'semantic_query': 'gần Bắc Ninh', 'recommendations': [{'apartment': {'id': 'home'}}]}, 'new', actor, revision)


def test_handoff_confirmation_and_personalized_release_without_new_workflow_flag(sales_db):  # noqa: F811
    incoming('new', 'Synthetic buyer needs')
    with database.db(write=True) as c:
        c.execute("UPDATE properties SET city='Hà Nội',district='Huyện Gia Lâm',bedrooms=3 WHERE id='home'")
    result = find(sales_db)
    with pytest.raises(HTTPException) as error, database.db(write=True) as c:
        assistant_service.send_units_directly(c, 'new', 's1', ['home'], 'Synthetic homes', str(uuid4()), result['search_snapshot_id'])
    assert error.value.status_code == 409
    with database.db() as c:
        meta = conversation_service.get_conversation(c, 'new')
    body = ProposeCriteriaRequest(ticket_version=meta['ticket_version'], search_snapshot_id=result['search_snapshot_id'],
                                  idempotency_key=str(uuid4()))
    proposal = propose_criteria('new', body, sales_db)
    assert proposal['profile']['cities'] == ['Hà Nội']
    assert proposal['profile']['preferences'] == ['school']
    assert propose_criteria('new', body, sales_db) == proposal
    with database.db(write=True) as c:
        confirmed = conversation_service.confirm_criteria(c, 'new', 'new', proposal['proposal_id'], proposal['version'], 'buyer-confirm')
        assert confirmed['requirement_version'] == 1
    # Lost proposal responses remain recoverable even after buyer confirmation.
    assert propose_criteria('new', body, sales_db) == proposal
    with pytest.raises(HTTPException) as error, database.db(write=True) as c:
        assistant_service.send_units_directly(c, 'new', 's1', ['home'], 'Synthetic homes', str(uuid4()), result['search_snapshot_id'])
    assert error.value.status_code == 409
    refreshed = find(sales_db)
    with database.db(write=True) as c:
        assistant_service.send_units_directly(c, 'new', 's1', ['home'], 'Synthetic homes', str(uuid4()), refreshed['search_snapshot_id'])
    with database.db() as c:
        messages = conversation_service.get_messages(c, 'new')['messages']
    published = next(message for message in messages if message['kind'] == 'RECOMMENDATION')
    assert published['payload']['items'][0]['match_assessment']['mandatory_eligible']
    assert 'Bắc Ninh' in str(published['payload'])


@pytest.mark.parametrize('mutation', ['forged', 'another-sale', 'customer-revision'])
def test_search_proposal_rejects_invalid_snapshot_context(sales_db, mutation):  # noqa: F811
    incoming('new')
    result = find(sales_db)
    snapshot_id = result['search_snapshot_id']
    if mutation == 'forged':
        snapshot_id = 'forged'
    elif mutation == 'another-sale':
        with database.db(write=True) as c:
            c.execute("UPDATE conversations SET sale_search_snapshot=jsonb_set(sale_search_snapshot,'{sale_id}','\"s2\"') WHERE id='new'")
    else:
        incoming('new', 'Changed needs')
    with database.db() as c:
        meta = conversation_service.get_conversation(c, 'new')
    with pytest.raises(HTTPException) as error:
        propose_criteria('new', ProposeCriteriaRequest(ticket_version=meta['ticket_version'], search_snapshot_id=snapshot_id,
                         idempotency_key=str(uuid4())), sales_db)
    assert error.value.status_code == 409
