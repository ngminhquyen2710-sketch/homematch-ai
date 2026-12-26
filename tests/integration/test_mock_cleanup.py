import psycopg
import pytest

from src.core.database import db
from src.services.mock_cleanup import purge_mock_catalog
from tests.integration.test_staff_dashboard import env  # noqa: F401


def insert_catalog():
    with db(write=True) as c:
        c.execute("INSERT INTO projects(id,name,district,developer,legal_status,description,published,archived) VALUES ('SRH-TD','Saigon Riverside Heights','Thủ Đức','Demo','Unknown','Demo',false,true)")
        c.execute("INSERT INTO properties(id,project_id,title,price,area,archived,published) VALUES ('APT001','SRH-TD','Saigon Riverside Heights · APT001',1700000000,38,true,false),('REAL',NULL,'Real house',5000000000,60,false,false)")
        c.execute("UPDATE properties SET property_type='HOUSE', source_provider='nhatot',source_listing_id='123' WHERE id='REAL'")


def test_purge_preserves_real_inventory_and_conversation_history(env):  # noqa: F811
    insert_catalog()
    response = env['customer'].post('/api/hm/customer/session', json={})
    assert response.status_code == 201
    conversation = response.json()['conversation_id']
    with db(write=True) as c:
        ticket = c.execute("UPDATE conversations SET entry_unit_id='APT001' WHERE id=%s RETURNING ticket_id", (conversation,)).fetchone()['ticket_id']
        c.execute("INSERT INTO recommendation_items(ticket_id,unit_id,unit_version,sale_rank,evidence) VALUES (%s,'APT001',1,1,'{}')", (ticket,))
        c.execute("INSERT INTO financial_scenarios(ticket_id,unit_id,result) VALUES (%s,'APT001','{}')", (ticket,))
        c.execute("INSERT INTO feedback(id,ticket_id,unit_id,kind,message) VALUES ('f',%s,'APT001','INTEREST','Keep my feedback')", (ticket,))
        c.execute("INSERT INTO property_embeddings VALUES ('APT001','test','hash','[1]')")
        report = purge_mock_catalog(c)
        assert not report['apply'] and report['property_ids'] == ['APT001']
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 2
    with db(write=True) as c:
        purge_mock_catalog(c, apply=True)
    with db() as c:
        assert [r['id'] for r in c.execute("SELECT id FROM properties").fetchall()] == ['REAL']
        assert c.execute("SELECT count(*) AS n FROM projects").fetchone()['n'] == 0
        assert c.execute("SELECT entry_unit_id FROM conversations WHERE id=%s", (conversation,)).fetchone()['entry_unit_id'] is None
        assert c.execute("SELECT unit_id,message FROM feedback WHERE id='f'").fetchone() == {'unit_id': None, 'message': 'Keep my feedback'}
        assert c.execute("SELECT count(*) AS n FROM financial_scenarios").fetchone()['n'] == 0
        assert c.execute("SELECT count(*) AS n FROM property_embeddings").fetchone()['n'] == 0
    with db(write=True) as c:
        assert purge_mock_catalog(c, apply=True)['property_ids'] == []


def test_unexpected_reference_rolls_back_the_entire_cleanup(env):  # noqa: F811
    insert_catalog()
    with db(write=True) as c:
        c.execute("CREATE TABLE extra_reference(property_id text REFERENCES properties(id))")
        c.execute("INSERT INTO extra_reference VALUES ('APT001')")
        before = c.execute("SELECT version FROM inventory_state").fetchone()['version']
    with pytest.raises(psycopg.errors.ForeignKeyViolation), db(write=True) as c:
        purge_mock_catalog(c, apply=True)
    with db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 2
        assert c.execute("SELECT version FROM inventory_state").fetchone()['version'] == before


@pytest.mark.parametrize('mutation', [
    "media='[{\"asset_id\":\"new-real-photo\"}]'",
    "source_provider='nhatot', source_listing_id='456'",
    "published=true, archived=false",
])
def test_reused_or_modified_mock_id_is_not_deleted(env, mutation):  # noqa: F811
    insert_catalog()
    with db(write=True) as c:
        # These are fixed test-owned SQL fragments, never external input.
        c.execute("UPDATE properties SET " + mutation + " WHERE id='APT001'")
    with pytest.raises(ValueError), db(write=True) as c:
        purge_mock_catalog(c, apply=True)
    with db() as c:
        assert c.execute("SELECT count(*) AS n FROM properties").fetchone()['n'] == 2
