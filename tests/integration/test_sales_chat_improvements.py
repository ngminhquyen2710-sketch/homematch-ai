"""Inbox/read/publication contracts on a disposable PostgreSQL database."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from src.api.routes.conversations import ReadPosition, mark_conversation_read, sale_conversations, unread_summary
from src.core import database
from src.services import assistant_service
from src.services import conversation_service as conversations
from src.services.sales_match_snapshot import attach_snapshot
from tests.integration.pilot_database import pilot_cluster, pilot_database  # noqa: F401


@pytest.fixture
def sales_db(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database, 'settings', replace(database.settings, tenant_enforcement=False,
        database_url=pilot_database.migration_url, migration_database_url=pilot_database.migration_url))
    database.run_migrations()
    with database.db() as c:
        c.execute("INSERT INTO sales(id,username,password_hash) VALUES ('s1','synthetic-sales','unused'),('s2','synthetic-other','unused')")
        c.execute("INSERT INTO properties(id,price,area,bedrooms,published,availability,title) VALUES ('home',2800000000,70,2,true,'AVAILABLE','Synthetic home')")
        for identifier, assigned in [('old','s1'),('new','s1'),('waiting',None),('other','s2')]:
            c.execute('INSERT INTO customer_sessions(id) VALUES (%s)', (identifier,))
            c.execute('INSERT INTO tickets(id,session_id,assigned_sale) VALUES (%s,%s,%s)', (identifier,identifier,assigned))
            c.execute('INSERT INTO conversations(id,session_id,ticket_id,created_at,last_activity_at) VALUES (%s,%s,%s,now()-%s::interval,now()-%s::interval)',
                      (identifier,identifier,identifier,'10 days' if identifier=='old' else '1 day','10 days' if identifier=='old' else '1 day'))
        c.execute("INSERT INTO requirements(session_id,version,profile,customer_confirmed,confirmation_note,confirmation_kind,confirmation_source,agreement_at) "
                  "VALUES('old',1,%s,true,'Synthetic buyer agreement','BUYER_IN_APP','IN_APP',now())",
                  (conversations.to_jsonb({'budget':3000000000,'bedrooms':2}),))
        c.execute("UPDATE tickets SET requirement_version=1 WHERE id='old'")
    return {'id':'s1'}


def incoming(identifier, text='Synthetic message'):
    with database.db(write=True) as c:
        return conversations.send_message(c, identifier, 'CUSTOMER', None, text, str(uuid4()))


def test_old_conversation_activity_moves_before_pagination_and_read_is_monotonic(sales_db):
    before = sale_conversations(limit=1,offset=0,queue='assigned',actor=sales_db)
    assert before['conversations'][0]['id'] == 'new'
    first = incoming('old')
    after = sale_conversations(limit=1,offset=0,queue='assigned',actor=sales_db)
    assert after['conversations'][0]['id'] == 'old'
    assert after['conversations'][0]['unread_count'] == 1
    assert unread_summary(sales_db) == {'conversations':1,'messages':1}
    incoming('old', 'Newer customer message')
    mark_conversation_read('old',ReadPosition(through_seq=first['seq']),sales_db)
    assert unread_summary(sales_db)['messages'] == 1
    mark_conversation_read('old',ReadPosition(through_seq=0),sales_db)
    assert unread_summary(sales_db)['messages'] == 1
    assert sale_conversations(limit=50,offset=0,queue='unassigned',actor=sales_db)['total'] == 1
    with pytest.raises(HTTPException) as error:
        mark_conversation_read('other',ReadPosition(through_seq=0),sales_db)
    assert error.value.status_code == 403
    with pytest.raises(HTTPException):
        mark_conversation_read('old',ReadPosition(through_seq=100),sales_db)
    with database.db() as c:
        public = conversations.get_conversation(c,'old')
        assert 'sale_read_positions' not in public and 'sale_search_snapshot' not in public


def search(actor):
    return attach_snapshot({'criteria':{'budget_max':3_000_000_000,'bedrooms_min':2},
        'recommendations':[{'apartment':{'id':'home'}}]},'old',actor,1)


def test_search_evidence_survives_send_and_stale_customer_revision_is_rejected(sales_db):
    incoming('old')
    result = search(sales_db)
    assert result['recommendations'][0]['match_assessment']['percentage'] == 100
    with database.db(write=True) as c:
        assistant_service.send_units_directly(c,'old','s1',['home'],'Synthetic proposal',str(uuid4()),result['search_snapshot_id'])
    with database.db() as c:
        messages = conversations.get_messages(c,'old')['messages']
        published = next(m for m in messages if m['kind']=='RECOMMENDATION')
        assert published['payload']['items'][0]['match_assessment']['percentage'] == 100
        assert published['payload']['status'] == 'CURRENT'
    incoming('old', 'Changed needs')
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant_service.send_units_directly(c,'old','s1',['home'],'Synthetic proposal',str(uuid4()),result['search_snapshot_id'])
    assert error.value.status_code == 409


def test_changed_property_and_wrong_snapshot_are_rejected(sales_db):
    incoming('old')
    result = search(sales_db)
    with database.db(write=True) as c:
        c.execute("UPDATE properties SET version=version+1 WHERE id='home'")
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant_service.send_units_directly(c,'old','s1',['home'],'Synthetic proposal',str(uuid4()),result['search_snapshot_id'])
    assert error.value.status_code == 409
    with database.db(write=True) as c, pytest.raises(HTTPException):
        assistant_service.send_units_directly(c,'old','s1',['home'],'Synthetic proposal',str(uuid4()),'forged')


def test_relaxed_results_are_assessed_against_original_needs(sales_db):
    incoming('old')
    original = attach_snapshot({'criteria':{'budget_max':2_000_000_000,'bedrooms_min':2},'recommendations':[]},'old',sales_db,1)
    relaxed = attach_snapshot({'criteria':{'budget_max':3_000_000_000,'bedrooms_min':2},'recommendations':[{'apartment':{'id':'home'}}]},'old',sales_db,1,original['search_snapshot_id'])
    assessment = relaxed['recommendations'][0]['match_assessment']
    # v2: 2.8 tỷ vượt ngân sách 2 tỷ 40% (> 30%) -> 0 điểm giá; đủ phòng ngủ 20/50 điểm
    assert assessment['percentage'] == 40 and assessment['mandatory_eligible'] is False
    # Returning to an original result within this revision remains valid.
    again = attach_snapshot({'criteria':{'budget_max':3_000_000_000,'bedrooms_min':2},'recommendations':[{'apartment':{'id':'home'}}]},'old',sales_db,1,original['search_snapshot_id'])
    assert again['search_snapshot_id'] == relaxed['search_snapshot_id']


def test_rollout_backfills_history_without_a_new_unread_flood(pilot_database, monkeypatch):  # noqa: F811
    monkeypatch.setattr(database,'settings',replace(database.settings,tenant_enforcement=False,
        database_url=pilot_database.migration_url,migration_database_url=pilot_database.migration_url))
    database.run_migrations(target_version=9)
    with database.db() as c:
        c.execute("INSERT INTO sales(id,username,password_hash) VALUES ('legacy-sale','legacy-fixture','unused')")
        c.execute("INSERT INTO customer_sessions(id) VALUES ('history')")
        c.execute("INSERT INTO tickets(id,session_id,assigned_sale) VALUES ('history','history','legacy-sale')")
        c.execute("INSERT INTO conversations(id,session_id,ticket_id,last_message_seq,created_at) VALUES ('history','history','history',1,now()-interval '10 days')")
        c.execute("INSERT INTO messages(id,conversation_id,seq,sender_role,kind,text,client_message_id) VALUES ('history-message','history',1,'CUSTOMER','TEXT','Synthetic historical message','history-message')")
    database.run_migrations()
    with database.db() as c:
        row=c.execute("SELECT sale_read_positions,last_activity_at>created_at AS moved FROM conversations WHERE id='history'").fetchone()
        assert row['sale_read_positions']=={'legacy-sale':1} and row['moved']


@pytest.mark.parametrize('conversation_id', ['new', 'old'])
def test_staff_send_reviews_current_search_without_customer_confirmation(sales_db, conversation_id):
    incoming(conversation_id, 'Need three bedrooms in Tay Ho')
    result = attach_snapshot({'criteria': {'budget_max': 10_000_000_000,
        'bedrooms_min': 3, 'districts': ['Tây Hồ'], 'districts_hard': False},
        'semantic_query': 'gần trường học', 'recommendations': [{'apartment': {'id': 'home'}}]}, conversation_id, sales_db, 1)
    key = str(uuid4())
    with database.db(write=True) as c:
        sent = assistant_service.send_units_directly(c, conversation_id, 's1', ['home'],
            'Staff-reviewed suggestion', key, result['search_snapshot_id'])
    with database.db(write=True) as c:
        replayed = assistant_service.send_units_directly(c, conversation_id, 's1', ['home'],
            'Staff-reviewed suggestion', key, result['search_snapshot_id'])
        assert replayed['publication_id'] == sent['publication_id']
        assert replayed['message']['id'] == sent['message']['id']
    with database.db() as c:
        req = c.execute('SELECT r.* FROM requirements r JOIN tickets t ON t.session_id=r.session_id '
            'AND t.requirement_version=r.version WHERE t.id=%s', (conversation_id,)).fetchone()
        assert req['customer_confirmed'] is False
        assert req['confirmed_by'] == 's1' and req['confirmation_kind'] == 'SALE_REVIEW'
        assert req['confirmation_source'] == 'SALE_SEARCH_SEND'
        assert req['profile']['bedrooms'] == 3
        criteria = sent['message']['payload']['search_criteria']
        assert any(item['field'] == 'district' and item['value'] == ['Tây Hồ'] for item in criteria['soft'])
        assert sent['message']['payload']['confirmation_kind'] == 'SALE_REVIEW'
        assert criteria['semantic_query'] == 'gần trường học'
        assert req['version'] == (2 if conversation_id == 'old' else 1)
        assert len([m for m in conversations.get_messages(c, conversation_id)['messages']
                    if m['kind'] == 'RECOMMENDATION']) == 1
        assert c.execute('SELECT count(*) AS n FROM criteria_proposals WHERE conversation_id=%s',
                         (conversation_id,)).fetchone()['n'] == 0


def test_staff_search_send_retains_assignment_and_closed_conversation_checks(sales_db):
    incoming('old')
    result = search(sales_db)
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant_service.send_units_directly(c, 'old', 's2', ['home'], 'Suggestion',
            str(uuid4()), result['search_snapshot_id'])
    assert error.value.status_code == 403
    with database.db(write=True) as c:
        c.execute("UPDATE conversations SET status='CLOSED' WHERE id='old'")
    with database.db(write=True) as c, pytest.raises(HTTPException) as error:
        assistant_service.send_units_directly(c, 'old', 's1', ['home'], 'Suggestion',
            str(uuid4()), result['search_snapshot_id'])
    assert error.value.status_code == 409
