"""QA probes assert required behavior; failures are evidence, not accepted regressions."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core import database
from src.core.security import digest
from src.models.consultation import ConsultationOutcome, ReopenConsultation
from src.models.schemas import Feedback
from src.models.staff import Close
from src.services import (
    consultation_outcomes,
    consultation_service,
    conversation_service,
    staff_service,
    ticket_service,
)
from tests.integration.test_consultation_inventory import change
from tests.integration.test_consultation_workflow import (  # noqa: F401
    agree,
    create,
    pilot_cluster,
    pilot_database,
    prepare,
    release,
    sales_db,
)


def published():
    conv = create()
    agree(conv['id'], {'budget': 3_000_000_000, 'bedrooms': 2})
    draft = prepare(conv['id'])
    release(conv['id'], draft['draft_id'], str(uuid4()))
    with database.db(write=True) as c:
        c.execute("UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '1 day' WHERE id=%s",
                  (digest('qa-synthetic-link'), conv['session_id']))
    return conv


def test_new_result_interest_rejected_after_withdrawal(sales_db):  # noqa: F811
    published()
    change('home', 3_500_000_000)
    with pytest.raises(HTTPException) as error:
        ticket_service.feedback(digest('qa-synthetic-link'), Feedback(
            kind='INTEREST', unit_id='home', idempotency_key='new-stale-interest'))
    assert error.value.status_code == 409


def test_callback_requires_digits_after_normalization(sales_db):  # noqa: F811
    conv = published()
    try:
        body = Feedback(kind='CALLBACK', phone='--------', consent=True, idempotency_key='empty-number')
        ticket_service.feedback(digest('qa-synthetic-link'), body)
    except (ValueError, HTTPException):
        return
    with database.db() as c:
        phone = c.execute('SELECT phone FROM feedback WHERE ticket_id=%s', (conv['ticket_id'],)).fetchone()['phone']
    assert phone, 'Callback accepted and saved with an empty normalized phone'


def test_reopen_partial_correction_preserves_previous_needs(sales_db):  # noqa: F811
    conv = published()
    with database.db(write=True) as c:
        meta = consultation_service.workflow(c, conv['id'], 's1')['conversation']
        consultation_outcomes.change(c, conv['id'], 's1', ConsultationOutcome(
            version=meta['version'], state='PAUSED', reason='MANUAL_CONTINUATION',
            note='Synthetic pause for later review', idempotency_key='pause'))
    with database.db(write=True) as c:
        meta = consultation_service.workflow(c, conv['id'], 's1')['conversation']
        consultation_outcomes.change(c, conv['id'], 's1', ReopenConsultation(
            version=meta['version'], reviewed_current_needs_and_inventory=True,
            note='Synthetic review before reopening', idempotency_key='reopen'), reopen=True)
    agree(conv['id'], {'budget': 2_900_000_000})
    with database.db() as c:
        profile = consultation_service.workflow(c, conv['id'], 's1')['requirement']['profile']
    assert profile['bedrooms'] == 2, 'Omitted previous bedrooms silently lost after reopen'


def test_interest_receipt_recovers_but_new_interest_blocks_and_questions_remain(sales_db):  # noqa: F811
    published()
    auth = digest('qa-synthetic-link')
    body = Feedback(kind='INTEREST', unit_id='home', idempotency_key='accepted-before-change')
    accepted = ticket_service.feedback(auth, body)
    change('home', 3_500_000_000)
    assert ticket_service.feedback(auth, body) == accepted
    with pytest.raises(HTTPException) as changed:
        ticket_service.feedback(auth, Feedback(kind='QUESTION', message='Changed payload', idempotency_key=body.idempotency_key))
    assert changed.value.status_code == 409
    assert ticket_service.feedback(auth, Feedback(kind='QUESTION', message='Please check the historical price', idempotency_key='history-question'))['id']
    assert ticket_service.feedback(auth, Feedback(kind='CALLBACK', phone='+84 (90) 123-4567', consent=True, idempotency_key='history-callback'))['id']


@pytest.mark.parametrize('entry', ['chat', 'workflow'])
def test_closure_entry_points_require_outcome_and_preserve_private_history(sales_db, entry):  # noqa: F811
    conv = published()
    with database.db() as c:
        meta = conversation_service.get_conversation(c, conv['id'])
        assert meta['consultation_workflow'] is True
    with pytest.raises(HTTPException) as missing:
        with database.db(write=True) as c:
            conversation_service.close_conversation(c, conv['id'], 's1', meta['version'], 'missing-evidence')
    assert missing.value.status_code == 422
    with pytest.raises(HTTPException) as admin_bypass:
        with database.db(write=True) as c:
            staff_service.update_conversation(c, conv['id'], Close(version=meta['version']), 's1', close=True)
    assert admin_bypass.value.status_code == 409
    with database.db(write=True) as c:
        if entry == 'chat':
            conversation_service.close_conversation(c, conv['id'], 's1', meta['version'], 'valid-close',
                                                    reason='MANUAL_CONTINUATION', note='Continue the discussion by telephone')
        else:
            consultation_outcomes.change(c, conv['id'], 's1', ConsultationOutcome(version=meta['version'],
                state='CLOSED', reason='MANUAL_CONTINUATION', note='Continue the discussion by telephone', idempotency_key='valid-close'))
        current = consultation_service.workflow(c, conv['id'], 's1')
        assert current['outcome']['reason'] == 'MANUAL_CONTINUATION'
        assert current['publication'] is not None
    with database.db() as c:
        assert ticket_service.public_ticket(c, digest('qa-synthetic-link'))['publication']['items']
