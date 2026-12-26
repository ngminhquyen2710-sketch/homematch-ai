"""Nearest alternatives pass the actual release/share flow without weakening inventory checks."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from src.core import database
from src.models.consultation import SharePublication
from src.services import assistant_service as assistant
from src.services import consultation_sharing, job_service, ticket_service
from tests.integration.test_consultation_workflow import (  # noqa: F401
    agree,
    create,
    pilot_cluster,
    pilot_database,
    prepare,
    release,
    sales_db,
)


def test_low_fit_can_be_approved_and_shared_without_rewriting_budget(sales_db, monkeypatch):  # noqa: F811
    configured = replace(consultation_sharing.settings, consultation_link_max_days=7,
                         identity_secret=Fernet.generate_key().decode())
    monkeypatch.setattr(consultation_sharing, 'settings', configured)
    monkeypatch.setattr(job_service, 'settings', configured)
    conv = create()
    agree(conv['id'], {'budget': 100_000_000, 'bedrooms': 10})
    draft = prepare(conv['id'])
    assert draft['items_count'] == 1
    published = release(conv['id'], draft['draft_id'], str(uuid4()))
    snapshot = published['message']['payload']
    assessment = snapshot['items'][0]['match_assessment']
    assert assessment['percentage'] == 0 and assessment['relaxed']
    assert snapshot['criteria']['budget'] == 100_000_000
    assert 'chưa đạt' in assessment['fit_reason']
    with database.db(write=True) as c:
        version = c.execute('SELECT version FROM tickets WHERE id=%s', (conv['ticket_id'],)).fetchone()['version']
        link = consultation_sharing.issue(c, conv['id'], published['publication_id'], 's1', SharePublication(
            ticket_version=version, expires_at=datetime.now(UTC)+timedelta(days=1), idempotency_key='nearest-link'))
    assert link['publication_id'] == published['publication_id'] and link['token']


def test_unknown_requirements_do_not_block_but_empty_inventory_still_returns_empty(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 3_000_000_000, 'bedrooms': 2, 'unresolved_hard': ['Unverified sound insulation']})
    draft = prepare(conv['id'])
    item = release(conv['id'], draft['draft_id'], str(uuid4()))['message']['payload']['items'][0]
    assert item['match_assessment']['reasons'][-1]['state'] == 'unknown'
    with database.db(write=True) as c:
        c.execute("UPDATE properties SET availability='SOLD',version=version+1 WHERE id='home'")
    empty = prepare(conv['id'])
    assert empty['items_count'] == 0
    assert release(conv['id'], empty['draft_id'], str(uuid4()))['message']['payload']['items'] == []


def test_sold_property_cannot_be_sent_as_nearest(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 100_000_000, 'bedrooms': 10})
    with database.db(write=True) as c:
        c.execute("UPDATE properties SET availability='SOLD' WHERE id='home'")
    with pytest.raises(HTTPException) as error:
        with database.db(write=True) as c:
            assistant.send_units_directly(c, conv['id'], 's1', ['home'], 'Synthetic alternative', str(uuid4()))
    assert error.value.status_code == 422


def test_legacy_ticket_flow_also_releases_disclosed_nearest(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 100_000_000, 'bedrooms': 10})
    with database.db() as c:
        version = c.execute('SELECT version FROM tickets WHERE id=%s', (conv['ticket_id'],)).fetchone()['version']
    matched = ticket_service.match('s1', conv['ticket_id'], version)
    assert len(matched['items']) == 1
    published = ticket_service.release('s1', conv['ticket_id'], matched['ticket']['version'])['publication']
    assert published['items'][0]['match_assessment']['percentage'] == 0
    assert published['criteria']['budget'] == 100_000_000


def test_manual_candidate_endpoint_includes_nearest_assessment(sales_db, monkeypatch):  # noqa: F811
    from src.api.routes import conversations
    conv = create()
    agree(conv['id'], {'budget': 100_000_000, 'bedrooms': 10})
    monkeypatch.setattr(conversations, 'require_workflow', lambda: None)
    result = conversations.manual_candidates(conv['id'], actor={'id': 's1'})
    assert len(result['properties']) == 1
    assert result['properties'][0]['match_assessment']['percentage'] == 0
    assert result['properties'][0]['match_assessment']['relaxed']
