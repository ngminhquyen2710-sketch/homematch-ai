"""Reviewed source mappings update intended rows and never delete omitted rows."""
import pytest
from fastapi import HTTPException

from src.core import database
from src.models.consultation import CommitInventoryImport, InventoryImport
from src.services import staff_import_service as imports
from tests.integration.test_consultation_workflow import pilot_cluster, pilot_database, sales_db  # noqa: F401


def body(rows):
    return InventoryImport(source_name='synthetic-source',rights_declaration='Synthetic operator authorized to use these fixture listings',rows=rows)


def commit(c, data, preview, key):
    return imports.commit(c,'s1',CommitInventoryImport(**data.model_dump(),inventory_version=preview['inventory_version'],reviewed=True,idempotency_key=key))


def test_corrected_import_updates_stable_source_preserves_missing_rows_and_replays(sales_db):  # noqa: F811
    data=body([{'source_listing_id':'one','price':1_000_000_000,'area':50},
               {'source_listing_id':'two','price':2_000_000_000,'area':60}])
    with database.db(write=True) as c:
        review=imports.preview(c,data)
        assert review['creates']==2 and not review['errors']
        result=commit(c,data,review,'import-one')
        assert commit(c,data,review,'import-one')==result
        first=review['rows'][0]['property']['id']
        corrected=body([{'source_listing_id':'one','price':1_100_000_000,'area':50}])
        newer=imports.preview(c,corrected)
        assert newer['updates']==1 and newer['creates']==0 and newer['deletes']==0
        assert newer['rows'][0]['property']['id']==first
        commit(c,corrected,newer,'import-corrected')
        assert c.execute('SELECT price FROM properties WHERE id=%s',(first,)).fetchone()['price']==1_100_000_000
        assert c.execute("SELECT count(*) AS n FROM properties WHERE source_provider='synthetic-source'").fetchone()['n']==2
        assert c.execute('SELECT id FROM properties WHERE id=%s',(result['property_ids'][1],)).fetchone()
        with pytest.raises(HTTPException) as payload:
            commit(c,corrected,review,'import-one')
        assert payload.value.status_code==409


def test_row_errors_duplicate_source_and_stale_preview_block_commit(sales_db):  # noqa: F811
    with database.db(write=True) as c:
        invalid=body([{'source_listing_id':'same','price':1,'area':-2},
                      {'source_listing_id':'same','price':1,'area':30}])
        review=imports.preview(c,invalid)
        assert [row['row'] for row in review['errors']]==[1,2]
        with pytest.raises(HTTPException) as error:
            commit(c,invalid,review,'invalid-import')
        assert error.value.status_code==422
        valid=body([{'source_listing_id':'one','price':1_000_000_000,'area':50}])
        review=imports.preview(c,valid)
        c.execute('UPDATE inventory_state SET version=version+1')
        with pytest.raises(HTTPException) as stale:
            commit(c,valid,review,'stale-import')
        assert stale.value.status_code==409
        assert c.execute("SELECT count(*) AS n FROM properties WHERE source_provider='synthetic-source'").fetchone()['n']==0
