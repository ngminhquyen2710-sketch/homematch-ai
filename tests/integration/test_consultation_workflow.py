"""Synthetic Sale intake → agreement → manual review → release → callback contracts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core import database
from src.models.consultation import (
    ConsultationOutcome,
    ExternalConfirmation,
    ReopenConsultation,
    RequirementPatch,
    SaleIntake,
)
from src.services import assistant_service as assistant
from src.services import consultation_outcomes
from src.services import consultation_service as work
from src.services import conversation_service as chat
from tests.integration.test_sales_chat_improvements import pilot_cluster, pilot_database, sales_db  # noqa: F401


def create(text="Synthetic customer enquiry", reference=None, key=None, separate=False):
    body = SaleIntake(
        text=text, enquiry_reference=reference, idempotency_key=key or str(uuid4()), create_separate=separate
    )
    with database.db(write=True) as c:
        return work.intake(c, "s1", body)


def test_pause_reopen_requires_new_agreement_and_retains_history(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 3_000_000_000})
    draft = prepare(conv['id'])
    with database.db() as c:
        meta = chat.get_conversation(c, conv['id'])
    body = ConsultationOutcome(version=meta['version'], state='PAUSED', reason='MANUAL_CONTINUATION',
                               note='Continue by telephone next week', idempotency_key='pause-one')
    with database.db(write=True) as c:
        result = consultation_outcomes.change(c, conv['id'], 's1', body)
        assert consultation_outcomes.change(c, conv['id'], 's1', body) == result
        assert work.workflow(c, conv['id'], 's1')['business_status']['state'] == 'PAUSED'
    with pytest.raises(HTTPException):
        prepare(conv['id'])
    with pytest.raises(HTTPException) as closed_edit:
        with database.db(write=True) as c:
            assistant.update_draft(c, draft['draft_id'], 's1', 1, [], 'Edited after pause', 'Explicit edit reason', 'closed-edit')
    assert closed_edit.value.status_code == 409
    reopen = ReopenConsultation(version=result['version'], reviewed_current_needs_and_inventory=True,
                                note='Reviewed current needs and inventory', idempotency_key='reopen-one')
    with database.db(write=True) as c:
        opened = consultation_outcomes.change(c, conv['id'], 's1', reopen, reopen=True)
        assert consultation_outcomes.change(c, conv['id'], 's1', reopen, reopen=True) == opened
        current = work.workflow(c, conv['id'], 's1')
        assert current['requirement'] is None
        assert current['business_status']['state'] == 'NEEDS_CLARIFICATION'
        assert c.execute('SELECT count(*) AS n FROM requirements WHERE session_id=%s', (conv['session_id'],)).fetchone()['n'] == 1
    with pytest.raises(HTTPException) as error:
        prepare(conv['id'])
    assert error.value.status_code == 409
    agree(conv['id'], {'budget': 3_000_000_000})
    assert prepare(conv['id'])['state'] == 'SUCCEEDED'


def agree(cid, patch, sale_id='s1'):
    with database.db(write=True) as c:
        metadata = chat.get_conversation(c, cid)
        proposal = work.propose_patch(
            c,
            cid,
            sale_id,
            RequirementPatch(
                ticket_version=metadata["ticket_version"],
                requirement_version=metadata["requirement_version"],
                patch={'budget_basis': 'PROPERTY_PRICE', 'budget_limit': 'FIRM', **patch},
                idempotency_key=str(uuid4()),
            ),
        )
        return work.external_confirmation(
            c,
            cid,
            sale_id,
            ExternalConfirmation(
                ticket_version=metadata["ticket_version"],
                proposal_id=proposal["proposal_id"],
                proposal_version=proposal["version"],
                source="PHONE",
                note="Synthetic buyer explicitly agreed",
                agreement_at=datetime.now(UTC) - timedelta(minutes=1),
                idempotency_key=str(uuid4()),
            ),
        )


def prepare(cid):
    with database.db(write=True) as c:
        meta = chat.get_conversation(c, cid)
        return assistant.start_assistant_run(
            c, cid, "s1", meta["ticket_version"], meta["requirement_version"], str(uuid4())
        )


def release(cid, draft_id, key, ticket_version=None):
    with database.db(write=True) as c:
        meta = chat.get_conversation(c, cid)
        draft = assistant.get_draft(c, draft_id, "s1")
        return assistant.approve_and_send(c, cid, draft_id, "s1", draft["version"], ticket_version or meta["ticket_version"], key)


def test_intake_replay_duplicate_choice_and_changed_payload(sales_db):  # noqa: F811
    first = create(reference="synthetic-enquiry", key="create-one")
    assert create(reference="synthetic-enquiry", key="create-one")["id"] == first["id"]
    with pytest.raises(HTTPException) as error:
        create(text="Changed input", reference="synthetic-enquiry", key="create-one")
    assert error.value.status_code == 409
    with pytest.raises(HTTPException):
        create(reference="synthetic-enquiry")
    assert create(reference="synthetic-enquiry", separate=True)["id"] != first["id"]
    with database.db() as c:
        assert not work.duplicates(c, "s2", "synthetic-enquiry")


def test_manual_run_keys_are_scoped_to_sale_and_payload(sales_db):  # noqa: F811
    first = create()
    with database.db(write=True) as c:
        second = work.intake(c, 's2', SaleIntake(text='Another synthetic enquiry', idempotency_key='another-intake'))
    outcomes = []
    for conv, actor in [(first, 's1'), (second, 's2')]:
        agree(conv['id'], {'budget': 3_000_000_000}, actor)
        with database.db(write=True) as c:
            meta = chat.get_conversation(c, conv['id'])
            result = assistant.start_assistant_run(c, conv['id'], actor, meta['ticket_version'], meta['requirement_version'], 'shared-client-key')
            recovered = assistant.start_assistant_run(c, conv['id'], actor, meta['ticket_version'], meta['requirement_version'], 'shared-client-key')
            assert {key: recovered[key] for key in ('run_id', 'draft_id', 'state', 'items_count')} == {key: result[key] for key in ('run_id', 'draft_id', 'state', 'items_count')}
            outcomes.append(result['run_id'])
        with pytest.raises(HTTPException) as conflict:
            with database.db(write=True) as c:
                assistant.start_assistant_run(c, conv['id'], actor, meta['ticket_version'] + 1, meta['requirement_version'], 'shared-client-key')
        assert conflict.value.status_code == 409
    assert outcomes[0] != outcomes[1]


def test_new_sale_patch_preserves_unknown_budget_semantics(sales_db):  # noqa: F811
    conv = create()
    with database.db(write=True) as c:
        meta = chat.get_conversation(c, conv['id'])
        proposal = work.propose_patch(c, conv['id'], 's1', RequirementPatch(
            ticket_version=meta['ticket_version'], patch={'budget': 3_000_000_000}, idempotency_key='ambiguous-budget'))
        assert proposal['profile']['budget_basis'] == 'UNKNOWN'
        assert proposal['profile']['budget_limit'] == 'UNKNOWN'


def test_concurrent_same_reference_requires_separate_choice(sales_db):  # noqa: F811
    def attempt(key):
        try:
            return create(reference='concurrent-enquiry', key=key)['id']
        except HTTPException as error:
            assert error.status_code == 409
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ['concurrent-one', 'concurrent-two']))
    assert sum(result is not None for result in results) == 1
    with database.db() as c:
        assert len(work.duplicates(c, 's1', 'concurrent-enquiry')) == 1


def test_feedback_preserves_publication_and_confirmed_patch_supersedes(sales_db):  # noqa: F811
    conv = create()
    cid = conv["id"]
    assert agree(cid, {"budget": 3_000_000_000, "bedrooms": 2})["requirement_version"] == 1
    draft = prepare(cid)
    assert draft["items_count"] == 1
    with database.db() as c:
        original_version = chat.get_conversation(c, cid)['ticket_version']
    published = release(cid, draft["draft_id"], "release-once", original_version)
    assert release(cid, draft["draft_id"], "release-once", original_version)["publication_id"] == published["publication_id"]
    with database.db(write=True) as c:
        chat.send_message(c, cid, "CUSTOMER", None, "Could we discuss the balcony?", "ordinary-question")
        chat.send_message(
            c,
            cid,
            "CUSTOMER",
            None,
            "Interested",
            "interest",
            "INTEREST",
            {"publication_id": published["publication_id"], "unit_id": "home"},
        )
        assert (
            c.execute(
                "SELECT status FROM recommendation_publications WHERE id=%s", (published["publication_id"],)
            ).fetchone()["status"]
            == "CURRENT"
        )
    assert agree(cid, {})["requirement_version"] == 1
    assert agree(cid, {"budget": 2_000_000_000})["requirement_version"] == 2
    with database.db() as c:
        assert (
            c.execute(
                "SELECT status FROM recommendation_publications WHERE id=%s", (published["publication_id"],)
            ).fetchone()["status"]
            == "SUPERSEDED"
        )
        profile = c.execute(
            "SELECT profile FROM requirements WHERE session_id=%s AND version=2", (conv["session_id"],)
        ).fetchone()["profile"]
        assert profile["bedrooms"] == 2
    nearest = prepare(cid)
    assert nearest["items_count"] == 1
    alternative = release(cid, nearest["draft_id"], str(uuid4()))["message"]["payload"]["items"][0]
    assert alternative['match_assessment']['relaxed']
    assert not alternative['match_assessment']['mandatory_eligible']


def test_callback_keeps_usable_private_contact_and_payload_bound_replay(sales_db):  # noqa: F811
    conv = create()
    cid = conv["id"]
    with database.db(write=True) as c:
        msg = chat.record_callback(c, cid, conv["session_id"], "0901234567", True, "callback-once")
    with database.db(write=True) as c:
        assert chat.record_callback(c, cid, conv["session_id"], "0901234567", True, "callback-once")["id"] == msg["id"]
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        chat.record_callback(c, cid, conv["session_id"], "0909999999", True, "callback-once")
    assert error.value.status_code == 409
    with database.db() as c:
        rows = c.execute(
            "SELECT phone,assigned_sale,consent_purpose FROM feedback WHERE conversation_id=%s", (cid,)
        ).fetchall()
        assert rows == [{"phone": "0901234567", "assigned_sale": "s1", "consent_purpose": "CONSULTATION_CALLBACK"}]
        assert "0901234567" not in str(chat.get_messages(c, cid))
        assert "0901234567" not in str(
            c.execute("SELECT payload FROM conversation_events WHERE conversation_id=%s", (cid,)).fetchall()
        )
        with pytest.raises(HTTPException):
            work.workflow(c, cid, "s2")


def test_release_requires_confirmation_allows_nearest_and_rejects_changed_replay(sales_db):  # noqa: F811
    cid = create()["id"]
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant.send_units_directly(c, cid, "s1", ["home"], "Synthetic", str(uuid4()))
    assert error.value.status_code == 409
    agree(cid, {"budget": 2_000_000_000})
    with database.db(write=True) as c:
        result = assistant.send_units_directly(c, cid, "s1", ["home"], "Synthetic alternative", str(uuid4()))
    assert result['message']['payload']['items'][0]['match_assessment']['relaxed']
    agree(cid, {"budget": 3_000_000_000})
    draft = prepare(cid)
    release(cid, draft["draft_id"], "shared-key")
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant.approve_and_send(c, cid, "another-draft", "s1", 1, 1, "shared-key")
    assert error.value.status_code == 409


def test_buyer_confirmation_is_retryable_and_unchanged_agreement_keeps_revision(sales_db):  # noqa: F811
    conv = create()
    cid = conv["id"]
    with database.db(write=True) as c:
        proposal = chat.propose_criteria(c, cid, "s1", 1, {"budget": 3_000_000_000, "bedrooms": 2}, 0, "propose-one")
        result = chat.confirm_criteria(
            c, cid, conv["session_id"], proposal["proposal_id"], proposal["version"], "confirm-one"
        )
    with database.db(write=True) as c:
        assert (
            chat.confirm_criteria(
                c, cid, conv["session_id"], proposal["proposal_id"], proposal["version"], "confirm-one"
            )
            == result
        )
        assert (
            c.execute("SELECT revision FROM customer_sessions WHERE id=%s", (conv["session_id"],)).fetchone()[
                "revision"
            ]
            == 1
        )
        with pytest.raises(HTTPException):
            chat.send_message(c, cid, "CUSTOMER", None, "Changed text", "confirm-one")
