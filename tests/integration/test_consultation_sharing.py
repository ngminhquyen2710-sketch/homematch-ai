"""Actual Sale-issued private capability, retry, delivery and runtime-RLS isolation."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from cryptography.fernet import Fernet

from src.services import consultation_sharing, job_service
from tests.fixtures.tenants import AGENCY_A, AGENCY_B
from tests.integration.test_consultation_runtime import workflow_api  # noqa: F401
from tests.integration.test_public_tenant_context import (  # noqa: F401
    business_api,
    buyer,
    create,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    prefix,
    public_api,
)


@pytest.fixture
def share_api(workflow_api, monkeypatch):  # noqa: F811
    configured = replace(consultation_sharing.settings, consultation_link_max_days=7,
                         identity_secret=Fernet.generate_key().decode())
    monkeypatch.setattr(consultation_sharing, 'settings', configured)
    monkeypatch.setattr(job_service, 'settings', configured)
    return workflow_api


def approved(client, path=None):
    if path is None:
        intake = client.post('/api/hm/sale/consultations', json={'text': 'Synthetic external enquiry', 'idempotency_key': str(uuid4())})
        assert intake.status_code == 201, intake.text
        path = '/api/hm/conversations/' + intake.json()['id']
    meta = client.get(path).json()
    proposal = client.post(path + '/criteria/patch', json={'ticket_version': meta['ticket_version'],
        'patch': {'budget': 3_000_000_000, 'budget_basis': 'PROPERTY_PRICE', 'budget_limit': 'FIRM'}, 'idempotency_key': str(uuid4())})
    assert proposal.status_code == 200, proposal.text
    confirmation = client.post(path + '/criteria/external-confirm', json={'ticket_version': meta['ticket_version'],
        'proposal_id': proposal.json()['proposal_id'], 'proposal_version': proposal.json()['version'],
        'source': 'PHONE', 'note': 'Synthetic buyer explicitly agreed the needs',
        'agreement_at': (datetime.now(UTC) - timedelta(minutes=1)).isoformat(), 'idempotency_key': str(uuid4())})
    assert confirmation.status_code == 200, confirmation.text
    meta = client.get(path).json()
    draft = client.post(path + '/assistant-runs', json={'ticket_version': meta['ticket_version'],
        'requirement_version': meta['requirement_version'], 'idempotency_key': str(uuid4())})
    assert draft.status_code == 202, draft.text
    released = client.post(path + '/drafts/' + draft.json()['draft_id'] + '/approve-send',
        json={'version': 1, 'ticket_version': meta['ticket_version'], 'idempotency_key': str(uuid4())})
    assert released.status_code == 201, released.text
    return path, released.json()['publication_id']


def test_deadline_expiry_is_consistent_for_guest_chat_result_and_outcomes(share_api):
    clients, env = share_api
    sale = clients['sale-a']
    with buyer() as customer:
        session = create(customer, AGENCY_A)
        path = '/api/hm/conversations/' + session['conversation_id']
        assert sale.post(path + '/claim', json={'version': 1, 'idempotency_key': str(uuid4())}).status_code == 200
        _, publication = approved(sale, path)
        snapshot = sale.get(path + '/workflow').json()['publication']['snapshot']
        assert snapshot['items']
        unit = snapshot['items'][0]['unit_id']
        chat_path = prefix(AGENCY_A) + '/conversations/' + session['conversation_id']
        interest = {'publication_id': publication, 'unit_id': unit, 'client_message_id': 'before-source-expiry'}
        accepted = customer.post(chat_path + '/interest', json=interest)
        assert accepted.status_code == 200, accepted.text
        share = sale.post(path + '/publications/' + publication + '/share', json={
            'ticket_version': sale.get(path).json()['ticket_version'],
            'expires_at': (datetime.now(UTC) + timedelta(days=1)).isoformat(), 'idempotency_key': 'expiry-share'})
        assert share.status_code == 200, share.text
        deadline = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        # Fixture-only source clock transition; application reads use non-owner RLS roles.
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE recommendation_publications SET snapshot=jsonb_set(snapshot,'{source_fresh_until}',to_jsonb(%s::text)) WHERE id=%s", (deadline, publication))
            c.execute("UPDATE tickets SET publication=jsonb_set(publication,'{source_fresh_until}',to_jsonb(%s::text)) WHERE session_id=%s", (deadline, session['session_id']))
        transcript = customer.get(chat_path + '/messages')
        assert transcript.status_code == 200, transcript.text
        recommendation = next(message for message in transcript.json()['messages'] if message['kind'] == 'RECOMMENDATION')
        assert recommendation['payload']['status'] == 'EXPIRED'
        assert recommendation['payload']['source_fresh_until'] == deadline
        workflow = sale.get(path + '/workflow').json()
        assert workflow['publication']['status'] == 'EXPIRED'
        assert workflow['business_status']['state'] == 'REQUIRES_REVISION'
        result = customer.get(prefix(AGENCY_A) + '/result', headers={'Authorization': 'Bearer ' + share.json()['token']})
        assert result.status_code == 200 and result.json()['outdated_reason'], result.text
        assert customer.post(chat_path + '/interest', json=interest).json() == accepted.json()
        assert customer.post(chat_path + '/interest', json={**interest, 'client_message_id': 'new-expired-interest'}).status_code == 409
        outcome = {'version': sale.get(path).json()['version'], 'state': 'CLOSED', 'reason': 'USEFUL_SHORTLIST',
            'note': 'Synthetic expired outcome evidence', 'idempotency_key': 'expired-outcome'}
        assert sale.post(path + '/outcome', json=outcome).status_code == 409
        assert customer.post(chat_path + '/messages', json={'text': 'Please check this historical advice', 'client_message_id': 'history-question'}).status_code == 201
        outcome['version'] = sale.get(path).json()['version']
        assert sale.post(path + '/outcome', json={**outcome, 'reason': 'MANUAL_CONTINUATION', 'idempotency_key': 'manual-outcome'}).status_code == 200


def test_private_share_reissue_revoke_delivery_and_open_are_independent(share_api):
    clients, _ = share_api
    sale = clients['sale-a']
    path, publication = approved(sale)
    command_path = path + '/publications/' + publication
    body = {'ticket_version': sale.get(path).json()['ticket_version'],
        'expires_at': (datetime.now(UTC) + timedelta(days=1)).isoformat(), 'idempotency_key': 'share-one'}
    link = sale.post(command_path + '/share', json=body)
    assert link.status_code == 200, link.text
    value = link.json()
    assert value['agency_slug'] == AGENCY_A.slug
    assert sale.post(command_path + '/share', json=body).json() == value
    assert sale.post(command_path + '/share', json={**body, 'expires_at': (datetime.now(UTC) + timedelta(days=2)).isoformat()}).status_code == 409
    assert clients['sale-b'].post(command_path + '/share', json=body).status_code in (403, 404)
    with buyer() as customer:
        auth = {'Authorization': 'Bearer ' + value['token']}
        result = customer.get(prefix(AGENCY_A) + '/result', headers=auth)
        assert result.status_code == 200 and result.json()['publication_id'] == publication, result.text
        assert result.json()['reviewer_id'] and result.json()['reviewed_at'] and result.json()['criteria']['budget'] == 3_000_000_000
        assert customer.get(prefix(AGENCY_B) + '/result', headers=auth).status_code == 404
        assert customer.get(prefix(AGENCY_A) + '/result', headers={'Authorization': 'Bearer forged'}).status_code == 404
        feedback_path = prefix(AGENCY_A) + '/feedback'
        contact = {'kind': 'CALLBACK', 'phone': '0901234567', 'consent': False, 'idempotency_key': 'contact-one'}
        assert customer.post(feedback_path, json=contact, headers=auth).status_code == 422
        contact['consent'] = True
        first = customer.post(feedback_path, json=contact, headers=auth)
        assert first.status_code == 201, first.text
        assert customer.post(feedback_path, json=contact, headers=auth).json() == first.json()
        assert customer.post(feedback_path, json={**contact, 'phone': '0909999999'}, headers=auth).status_code == 409
        question = customer.post(feedback_path, json={'kind': 'QUESTION', 'message': 'Synthetic question about the approved proposal', 'idempotency_key': 'question-one'}, headers=auth)
        assert question.status_code == 201, question.text
        follows = sale.get(path + '/workflow').json()['follow_ups']
        assert len(follows) == 2 and follows[0]['phone'] == '0901234567'
        assert clients['sale-b'].get(path + '/follow-ups').status_code == 404
        assert '0901234567' not in sale.get(path + '/messages').text
        for item in follows:
            completion = {'note': 'Synthetic Sale handled this manual follow-up', 'idempotency_key': 'complete-' + item['id']}
            finish_path = path + '/follow-ups/' + item['id'] + '/complete'
            assert sale.post(finish_path, json=completion).status_code == 200
            assert sale.post(finish_path, json=completion).status_code == 200
            assert sale.post(finish_path, json={**completion, 'note': 'Changed completion evidence'}).status_code == 409
        assert not sale.get(path + '/workflow').json()['follow_ups']
        # Access does not fabricate actual delivery.
        workflow = sale.get(path + '/workflow').json()
        assert workflow['sharing']['opened_at'] and not workflow['sharing']['delivered_at']
        delivery = {'ticket_version': sale.get(path).json()['ticket_version'], 'channel': 'MANUAL_MESSAGE',
            'note': 'Synthetic Sale manually sent the private link', 'delivered_at': (datetime.now(UTC) - timedelta(minutes=1)).isoformat(), 'idempotency_key': 'delivery-one'}
        assert sale.post(command_path + '/delivery', json=delivery).status_code == 200
        assert sale.post(command_path + '/delivery', json=delivery).status_code == 200
        assert sale.get(path + '/workflow').json()['business_status']['state'] == 'SHARED_WITH_BUYER'
        new = sale.post(command_path + '/share', json={**body, 'ticket_version': sale.get(path).json()['ticket_version'], 'idempotency_key': 'share-two'})
        assert new.status_code == 200, new.text
        assert new.json()['token'] != value['token']
        assert customer.get(prefix(AGENCY_A) + '/result', headers=auth).status_code == 404
        new_auth = {'Authorization': 'Bearer ' + new.json()['token']}
        assert customer.get(prefix(AGENCY_A) + '/result', headers=new_auth).status_code == 200
        assert sale.post(command_path + '/revoke-link', json={'ticket_version': sale.get(path).json()['ticket_version'], 'idempotency_key': 'revoke-one'}).status_code == 200
        assert customer.get(prefix(AGENCY_A) + '/result', headers=new_auth).status_code == 404
        assert sale.post(command_path + '/share', json=body).status_code == 409


def test_missing_link_policy_and_expiry_outside_policy_block_issue(share_api, monkeypatch):
    clients, _ = share_api
    sale = clients['sale-a']
    path, publication = approved(sale)
    command_path = path + '/publications/' + publication + '/share'
    body = {'ticket_version': sale.get(path).json()['ticket_version'], 'idempotency_key': 'policy-check',
        'expires_at': (datetime.now(UTC) + timedelta(days=8)).isoformat()}
    assert sale.post(command_path, json=body).status_code == 422
    monkeypatch.setattr(consultation_sharing, 'settings', replace(consultation_sharing.settings, consultation_link_max_days=0))
    assert sale.post(command_path, json=body).status_code == 409


def test_expired_link_and_outcome_reopen_under_runtime_authority(share_api):
    clients, env = share_api
    sale = clients['sale-a']
    path, publication = approved(sale)
    meta = sale.get(path).json()
    link = sale.post(path + '/publications/' + publication + '/share', json={
        'ticket_version': meta['ticket_version'], 'expires_at': (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        'idempotency_key': 'expiring-link'})
    assert link.status_code == 200, link.text
    with psycopg.connect(env.admin_url) as c:
        c.execute("UPDATE customer_sessions SET public_expires=now()-interval '1 second' WHERE id=%s", (meta['session_id'],))
    with buyer() as customer:
        assert customer.get(prefix(AGENCY_A) + '/result', headers={'Authorization': 'Bearer ' + link.json()['token']}).status_code == 404
    workflow = sale.get(path + '/workflow').json()
    has_items = bool(workflow['publication']['snapshot']['items'])
    body = {'version': sale.get(path).json()['version'], 'state': 'CLOSED',
        'reason': 'NO_MATCH' if has_items else 'USEFUL_SHORTLIST',
        'note': 'Synthetic consultation outcome evidence', 'idempotency_key': 'wrong-outcome'}
    assert sale.post(path + '/outcome', json=body).status_code == 409
    body.update(reason='USEFUL_SHORTLIST' if has_items else 'NO_MATCH', idempotency_key='close-outcome')
    closed = sale.post(path + '/outcome', json=body)
    assert closed.status_code == 200, closed.text
    assert sale.post(path + '/outcome', json=body).json() == closed.json()
    assert sale.post(path + '/outcome', json={**body, 'note': 'Changed outcome evidence'}).status_code == 409
    reopen = {'version': closed.json()['version'], 'reviewed_current_needs_and_inventory': True,
        'note': 'Reviewed current needs and inventory', 'idempotency_key': 'runtime-reopen'}
    assert clients['sale-b'].post(path + '/reopen', json=reopen).status_code == 404
    assert sale.post(path + '/reopen', json={**reopen, 'reviewed_current_needs_and_inventory': False}).status_code == 422
    opened = sale.post(path + '/reopen', json=reopen)
    assert opened.status_code == 200, opened.text
    assert sale.post(path + '/reopen', json=reopen).json() == opened.json()
    assert sale.get(path + '/workflow').json()['business_status']['state'] == 'NEEDS_CLARIFICATION'


def test_historical_result_interest_guard_and_chat_close_use_runtime_authority(share_api):
    clients, env = share_api
    sale = clients['sale-a']
    path, publication = approved(sale)
    meta = sale.get(path).json()
    link = sale.post(path + '/publications/' + publication + '/share', json={
        'ticket_version': meta['ticket_version'], 'expires_at': (datetime.now(UTC)+timedelta(days=1)).isoformat(),
        'idempotency_key': 'runtime-history-link'})
    assert link.status_code == 200, link.text
    with buyer() as customer:
        auth = {'Authorization': 'Bearer ' + link.json()['token']}
        result = customer.get(prefix(AGENCY_A)+'/result', headers=auth).json()
        assert result['items']
        body = {'kind': 'INTEREST', 'unit_id': result['items'][0]['unit_id'], 'idempotency_key': 'runtime-interest'}
        accepted = customer.post(prefix(AGENCY_A)+'/feedback', json=body, headers=auth)
        assert accepted.status_code == 201, accepted.text
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE recommendation_publications SET status='WITHDRAWN' WHERE id=%s", (publication,))
            c.execute("UPDATE tickets SET consultation_outdated_reason='Synthetic source change' WHERE id=%s", (meta['ticket_id'],))
        assert customer.post(prefix(AGENCY_A)+'/feedback', json=body, headers=auth).json() == accepted.json()
        assert customer.post(prefix(AGENCY_A)+'/feedback', json={**body,'idempotency_key':'new-runtime-interest'}, headers=auth).status_code == 409
        assert customer.post(prefix(AGENCY_A)+'/feedback', json={'kind':'QUESTION','message':'Please check the historical listing','idempotency_key':'historical-question'}, headers=auth).status_code == 201
        assert customer.get(prefix(AGENCY_B)+'/result', headers=auth).status_code == 404
        close = {'version':sale.get(path).json()['version'],'idempotency_key':'legacy-visible-close'}
        assert sale.post(path+'/close', json=close).status_code == 422
        close.update(reason='MANUAL_CONTINUATION',note='Continue by telephone after source recheck')
        assert sale.post(path+'/close', json=close).status_code == 200
        assert sale.post(path+'/close', json=close).status_code == 200
        assert sale.get(path+'/workflow').json()['outcome']['reason'] == close['reason']
        assert customer.get(prefix(AGENCY_A)+'/result', headers=auth).status_code == 200
