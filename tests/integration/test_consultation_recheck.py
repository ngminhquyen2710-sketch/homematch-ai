"""Version drift and time expiry must not acquire current-result authority."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core import database
from src.core.security import digest
from src.models.consultation import ConsultationOutcome, RequirementPatch
from src.models.schemas import Feedback
from src.services import consultation_outcomes, consultation_service, conversation_service, ticket_service
from tests.integration.test_consultation_qa_regressions import published
from tests.integration.test_consultation_workflow import (  # noqa: F401
    agree,
    create,
    pilot_cluster,
    pilot_database,
    prepare,
    release,
    sales_db,
)


def expire(conv):
    deadline = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    with database.db(write=True) as c:
        c.execute("UPDATE recommendation_publications SET snapshot=jsonb_set(snapshot,'{source_fresh_until}',to_jsonb(%s::text)) WHERE conversation_id=%s", (deadline, conv['id']))
        c.execute("UPDATE tickets SET publication=jsonb_set(publication,'{source_fresh_until}',to_jsonb(%s::text)) WHERE id=%s", (deadline, conv['ticket_id']))
    return deadline


def test_expired_advice_is_historical_across_projections_and_feedback(sales_db):  # noqa: F811
    conv = published()
    auth = digest('qa-synthetic-link')
    interest = Feedback(kind='INTEREST', unit_id='home', idempotency_key='before-expiry')
    accepted = ticket_service.feedback(auth, interest)
    deadline = expire(conv)
    with database.db() as c:
        workflow = consultation_service.workflow(c, conv['id'], 's1')
        messages = conversation_service.get_messages(c, conv['id'])['messages']
        result = ticket_service.public_ticket(c, auth)
    assert workflow['business_status']['state'] == 'REQUIRES_REVISION'
    assert workflow['publication']['status'] == 'EXPIRED'
    assert result['publication']['outdated_reason']
    recommendation = next(message for message in messages if message['kind'] == 'RECOMMENDATION')
    assert recommendation['payload']['status'] == 'EXPIRED'
    assert recommendation['payload']['source_fresh_until'] == deadline
    assert ticket_service.feedback(auth, interest) == accepted
    with pytest.raises(HTTPException) as rejected:
        ticket_service.feedback(auth, Feedback(kind='INTEREST', unit_id='home', idempotency_key='after-expiry'))
    assert rejected.value.status_code == 409
    assert ticket_service.feedback(auth, Feedback(kind='QUESTION', message='Please check the old advice', idempotency_key='expiry-question'))['id']


@pytest.mark.parametrize('empty,reason', [(False, 'USEFUL_SHORTLIST'), (True, 'NO_MATCH')])
def test_current_result_outcomes_reject_expired_assessments(sales_db, empty, reason):  # noqa: F811
    if empty:
        conv = create()
        agree(conv['id'], {'budget': 1_000_000_000})
        draft = prepare(conv['id'])
        release(conv['id'], draft['draft_id'], str(uuid4()))
    else:
        conv = published()
    expire(conv)
    with database.db() as c:
        workflow = consultation_service.workflow(c, conv['id'], 's1')
        assert bool(workflow['publication']['snapshot']['items']) != empty
    with pytest.raises(HTTPException) as rejected:
        with database.db(write=True) as c:
            consultation_outcomes.change(c, conv['id'], 's1', ConsultationOutcome(
                version=workflow['conversation']['version'], state='CLOSED', reason=reason,
                note='Synthetic expired result outcome', idempotency_key=str(uuid4())))
    assert rejected.value.status_code == 409
    # Rejected closure does not prevent an ordinary manual continuation.
    with database.db(write=True) as c:
        result = consultation_outcomes.change(c, conv['id'], 's1', ConsultationOutcome(
            version=workflow['conversation']['version'], state='PAUSED', reason='MANUAL_CONTINUATION',
            note='Continue by phone while checking the source', idempotency_key=str(uuid4())))
    assert result['status'] == 'PAUSED'


def test_pending_proposal_base_rejects_drift_and_recovers_receipts(sales_db):  # noqa: F811
    conv = create()
    with database.db(write=True) as c:
        meta = conversation_service.get_conversation(c, conv['id'])
        first = consultation_service.propose_patch(c, conv['id'], 's1', RequirementPatch(
            ticket_version=meta['ticket_version'], proposal_id=None, proposal_version=None,
            patch={'budget': 3_000_000_000, 'bedrooms': 2}, idempotency_key='first-proposal'))
    stale = RequirementPatch(ticket_version=meta['ticket_version'], proposal_id=first['proposal_id'],
        proposal_version=first['version'], patch={'budget': 2_900_000_000}, idempotency_key='pending-edit')
    with database.db(write=True) as c:
        newer = consultation_service.propose_patch(c, conv['id'], 's1', RequirementPatch(
            ticket_version=meta['ticket_version'], proposal_id=first['proposal_id'], proposal_version=first['version'],
            patch={'bedrooms': 3}, idempotency_key='other-session'))
    with pytest.raises(HTTPException) as conflict:
        with database.db(write=True) as c:
            consultation_service.propose_patch(c, conv['id'], 's1', stale)
    assert conflict.value.status_code == 409
    current = stale.model_copy(update={'proposal_id': newer['proposal_id'], 'proposal_version': newer['version']})
    with database.db(write=True) as c:
        result = consultation_service.propose_patch(c, conv['id'], 's1', current)
        assert consultation_service.propose_patch(c, conv['id'], 's1', current) == result
        assert consultation_service.workflow(c, conv['id'], 's1')['proposal']['profile']['bedrooms'] == 3
