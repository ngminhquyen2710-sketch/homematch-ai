"""Relevant dependencies preserve approved history; unrelated edits preserve authority."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.core import database
from src.core.security import digest
from src.services import inventory_service, ticket_service
from tests.integration.test_consultation_workflow import (  # noqa: F401
    agree,
    create,
    pilot_cluster,
    pilot_database,
    prepare,
    release,
    sales_db,
)


def change(identifier, price):
    with database.db(write=True) as c:
        c.execute('UPDATE properties SET price=%s,version=version+1 WHERE id=%s', (price, identifier))
        inventory_service.invalidate_inventory(c, 's1', 'properties', identifier, f'{identifier}: giá đã thay đổi.')


def test_unrelated_edit_preserves_draft_and_approved_result(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 3_000_000_000})
    draft = prepare(conv['id'])
    with database.db(write=True) as c:
        c.execute("INSERT INTO properties(id,price,area,published,availability) VALUES('unrelated',9000000000,60,true,'AVAILABLE')")
    change('unrelated', 8_000_000_000)
    result = release(conv['id'], draft['draft_id'], str(uuid4()))
    with database.db(write=True) as c:
        c.execute("UPDATE customer_sessions SET public_hash=%s,public_expires=now()+interval '1 day' WHERE id=%s", (digest('synthetic-link'),conv['session_id']))
    change('unrelated', 7_000_000_000)
    with database.db() as c:
        public = ticket_service.public_ticket(c, digest('synthetic-link'))['publication']
        assert public['publication_id'] == result['publication_id']
        assert public['outdated_reason'] is None
    change('home', 3_500_000_000)
    with database.db() as c:
        public = ticket_service.public_ticket(c, digest('synthetic-link'))['publication']
        assert public['items'][0]['price'] == 2_800_000_000  # preserved approved fact
        assert 'giá' in public['outdated_reason']
        status = c.execute('SELECT status FROM recommendation_publications WHERE id=%s', (result['publication_id'],)).fetchone()['status']
        assert status == 'WITHDRAWN'


def test_selected_change_stales_draft_and_nearest_publication_retains_history(sales_db):  # noqa: F811
    conv = create()
    agree(conv['id'], {'budget': 3_000_000_000})
    draft = prepare(conv['id'])
    change('home', 3_500_000_000)
    with pytest.raises(HTTPException) as error:
        release(conv['id'], draft['draft_id'], str(uuid4()))
    assert error.value.status_code == 409
    nearest = prepare(conv['id'])
    assert nearest['items_count'] == 1
    published = release(conv['id'], nearest['draft_id'], str(uuid4()))
    change('home', 2_000_000_000)
    with database.db() as c:
        ticket = c.execute('SELECT * FROM tickets WHERE id=%s', (conv['ticket_id'],)).fetchone()
        assert ticket['publication']['items'][0]['price'] == 3_500_000_000
        assert ticket['publication']['items'][0]['match_assessment']['relaxed']
        assert ticket['consultation_outdated_reason']
        assert c.execute('SELECT status FROM recommendation_publications WHERE id=%s', (published['publication_id'],)).fetchone()['status'] == 'WITHDRAWN'
