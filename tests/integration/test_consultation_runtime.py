"""Current confirmation/contact commands under a non-owner, non-bypass-RLS role."""

from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest

from src.api.routes import conversations as routes
from tests.fixtures.tenants import AGENCY_A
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
def workflow_api(public_api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(routes, "settings", replace(routes.settings, consultation_workflow_enabled=True))
    return public_api


def test_sale_intake_is_tenant_scoped_and_changed_payload_cannot_replay(workflow_api):
    clients, _ = workflow_api
    body = {
        "text": "Synthetic external enquiry",
        "enquiry_reference": "same-reference",
        "idempotency_key": "create-one",
    }
    a = clients["sale-a"].post("/api/hm/sale/consultations", json=body)
    assert a.status_code == 201, a.text
    assert clients["sale-a"].post("/api/hm/sale/consultations", json=body).json()["id"] == a.json()["id"]
    assert (
        clients["sale-a"].post("/api/hm/sale/consultations", json={**body, "text": "Changed input"}).status_code == 409
    )
    b = clients["sale-b"].post("/api/hm/sale/consultations", json=body)
    assert b.status_code == 201 and b.json()["id"] != a.json()["id"], b.text
    assert clients["sale-b"].get("/api/hm/conversations/" + a.json()["id"] + "/workflow").status_code == 404
    assert clients["owner-a"].post("/api/hm/sale/consultations", json=body).status_code == 403


def test_guest_callback_is_private_retryable_and_visible_to_assigned_sale(workflow_api):
    clients, _ = workflow_api
    with buyer() as customer, buyer() as unrelated:
        session = create(customer, AGENCY_A)
        create(unrelated, AGENCY_A)
        cid = session["conversation_id"]
        path = prefix(AGENCY_A) + "/conversations/" + cid
        claimed = clients["sale-a"].post(
            "/api/hm/conversations/" + cid + "/claim", json={"version": 1, "idempotency_key": str(uuid4())}
        )
        assert claimed.status_code == 200, claimed.text
        body = {"phone": "0901234567", "consent": True, "client_message_id": "callback-one"}
        response = customer.post(path + "/callback", json=body)
        assert response.status_code == 200, response.text
        assert customer.post(path + "/callback", json=body).json()["id"] == response.json()["id"]
        assert customer.post(path + "/callback", json={**body, "phone": "0909999999"}).status_code == 409
        assert "0901234567" not in customer.get(path + "/messages").text
        assert unrelated.get(path + "/messages").status_code in (401, 404)
        follow = clients["sale-a"].get("/api/hm/conversations/" + cid + "/follow-ups")
        assert follow.status_code == 200 and follow.json()["follow_ups"][0]["phone"] == "0901234567", follow.text
        assert clients["sale-b"].get("/api/hm/conversations/" + cid + "/follow-ups").status_code == 404
        assert customer.get(path + "/follow-ups").status_code in (401, 403)


def test_guest_material_confirmation_stales_draft_and_is_recoverable(workflow_api):
    clients, env = workflow_api
    with buyer() as customer:
        session = create(customer, AGENCY_A)
        cid = session["conversation_id"]
        clients["sale-a"].post(
            "/api/hm/conversations/" + cid + "/claim", json={"version": 1, "idempotency_key": str(uuid4())}
        )

        def confirm(budget, key):
            meta = clients["sale-a"].get("/api/hm/conversations/" + cid).json()
            proposal = clients["sale-a"].post(
                "/api/hm/conversations/" + cid + "/criteria/proposals",
                json={
                    "ticket_version": meta["ticket_version"],
                    "profile": {"budget": budget, "bedrooms": 2},
                    "idempotency_key": str(uuid4()),
                },
            )
            assert proposal.status_code == 201, proposal.text
            body = {
                "proposal_id": proposal.json()["proposal_id"],
                "proposal_version": proposal.json()["version"],
                "client_message_id": key,
            }
            path = prefix(AGENCY_A) + "/conversations/" + cid + "/criteria/confirm"
            value = customer.post(path, json=body)
            assert value.status_code == 200, value.text
            assert customer.post(path, json=body).json() == value.json()
            return value.json()

        first = confirm(3_000_000_000, "confirm-one")
        meta = clients["sale-a"].get("/api/hm/conversations/" + cid).json()
        run = clients["sale-a"].post(
            "/api/hm/conversations/" + cid + "/assistant-runs",
            json={
                "ticket_version": meta["ticket_version"],
                "requirement_version": first["requirement_version"],
                "idempotency_key": "manual-one",
            },
        )
        assert run.status_code == 202, run.text
        path = "/api/hm/conversations/" + cid + "/drafts/" + run.json()["draft_id"]
        ordinary = customer.post(
            prefix(AGENCY_A) + "/conversations/" + cid + "/messages",
            json={"text": "May I ask a question?", "client_message_id": "ordinary"},
        )
        assert ordinary.status_code == 201, ordinary.text
        assert clients["sale-a"].get(path).json()["status"] == "EDITABLE"
        assert confirm(2_000_000_000, "confirm-two")["requirement_version"] == 2
        assert clients["sale-a"].get(path).json()["status"] == "STALE"
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE properties SET bedrooms=2,published=true,availability='AVAILABLE' WHERE id=%s", (AGENCY_A.property_id,))
        meta = clients['sale-a'].get('/api/hm/conversations/' + cid).json()
        refreshed = clients['sale-a'].post('/api/hm/conversations/' + cid + '/assistant-runs', json={
            'ticket_version': meta['ticket_version'], 'requirement_version': 2, 'idempotency_key': 'manual-followup'})
        assert refreshed.status_code == 202, refreshed.text
        path = '/api/hm/conversations/' + cid + '/drafts/' + refreshed.json()['draft_id']
        released = clients['sale-a'].post(path + '/approve-send', json={
            'version': 1, 'ticket_version': meta['ticket_version'], 'idempotency_key': 'approve-followup'})
        assert released.status_code == 201, released.text
        interest = {'publication_id': released.json()['publication_id'], 'unit_id': AGENCY_A.property_id,
                    'client_message_id': 'interest-after-approval'}
        interest_path = prefix(AGENCY_A) + '/conversations/' + cid + '/interest'
        interested = customer.post(interest_path, json=interest)
        assert interested.status_code == 200, interested.text
        assert customer.post(interest_path, json=interest).json()['id'] == interested.json()['id']
        with psycopg.connect(env.admin_url) as c:
            c.execute("UPDATE recommendation_publications SET status='WITHDRAWN' WHERE id=%s", (interest['publication_id'],))
        assert customer.post(interest_path, json=interest).json()['id'] == interested.json()['id']
        assert customer.post(interest_path, json={**interest, 'client_message_id': 'new-stale-interest'}).status_code == 409
        question = {'text': 'Please explain the approved result.', 'client_message_id': 'question-after-approval'}
        messages_path = prefix(AGENCY_A) + '/conversations/' + cid + '/messages'
        recorded = customer.post(messages_path, json=question)
        assert recorded.status_code == 201, recorded.text
        assert customer.post(messages_path, json=question).json()['id'] == recorded.json()['id']
        assert customer.post(messages_path, json={**question, 'text': 'Changed question'}).status_code == 409
        follows = clients['sale-a'].get('/api/hm/conversations/' + cid + '/workflow').json()['follow_ups']
        assert [item['kind'] for item in follows] == ['INTEREST', 'QUESTION']
        assert follows[0]['unit_id'] == AGENCY_A.property_id
        assert follows[1]['message'] == question['text'] and follows[1]['phone'] is None
        assert clients['sale-b'].get('/api/hm/conversations/' + cid + '/follow-ups').status_code == 404
        assert clients["sale-a"].get(path).json()["status"] == "SENT"
        meta = clients['sale-a'].get('/api/hm/conversations/' + cid).json()
        reassigned = clients['owner-a'].post('/api/hm/staff/conversations/' + cid + '/assignment',
            json={'version': meta['version'], 'sale_id': None})
        assert reassigned.status_code == 200, reassigned.text
        with psycopg.connect(env.admin_url) as c:
            assert c.execute('SELECT consultation_publication_id FROM tickets WHERE id=%s', (meta['ticket_id'],)).fetchone()[0] == interest['publication_id']
            assert c.execute('SELECT count(*) FROM feedback WHERE conversation_id=%s AND assigned_sale IS NOT NULL', (cid,)).fetchone()[0] == 0
        reclaimed = clients['sale-a'].post('/api/hm/conversations/' + cid + '/claim',
            json={'version': reassigned.json()['version'], 'idempotency_key': 'claim-followups'})
        assert reclaimed.status_code == 200, reclaimed.text
        assert len(clients['sale-a'].get('/api/hm/conversations/' + cid + '/workflow').json()['follow_ups']) == 2
        with psycopg.connect(env.admin_url) as c:
            assert c.execute('SELECT count(*) FROM feedback WHERE conversation_id=%s AND assigned_sale IS NULL', (cid,)).fetchone()[0] == 0
