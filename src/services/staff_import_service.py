"""Reviewed canonical inventory imports; omitted rows never imply deletion."""
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError

from src.core.database import audit
from src.core.tenant_context import current_tenant
from src.models.staff import PropertyWrite
from src.services import import_service, inventory_service, job_service
from src.services.command_replay import fingerprint, replay
from src.services.conversation_service import to_jsonb


def preview(c, body):
    version = c.execute('SELECT version FROM inventory_state').fetchone()['version']
    rows, errors, seen = [], [], set()
    scope = str(current_tenant().tenant_id) if current_tenant() else 'legacy'
    for index, raw in enumerate(body.rows, 1):
        try:
            external = raw.get('source_listing_id')
            if not isinstance(external, str) or not external.strip() or external in seen:
                raise ValueError('Mã tin nguồn thiếu hoặc lặp trong tệp.')
            external = external.strip()
            if external in seen:
                raise ValueError('Mã tin nguồn lặp trong tệp.')
            seen.add(external)
            current = c.execute('SELECT * FROM properties WHERE source_provider=%s AND source_listing_id=%s',
                                (body.source_name, external)).fetchone()
            identifier = current['id'] if current else str(uuid5(NAMESPACE_URL, f'{scope}:{body.source_name}:{external}'))
            if raw.get('id') and raw['id'] != identifier:
                raise ValueError('Mã nhà không khớp với mã tin nguồn; kiểm tra ánh xạ trước khi nhập.')
            baseline = {key: value for key, value in (current or {}).items() if key in PropertyWrite.model_fields}
            data = PropertyWrite.model_validate({**baseline, **raw, 'id':identifier,
                'source_provider':body.source_name,'source_listing_id':external,'version':current['version'] if current else 0,
                'published':False})
            rows.append({'row':index,'action':'UPDATE' if current else 'NEW','property':data.model_dump(mode='json')})
        except ValidationError as error:
            errors.append({'row':index,'fields':[{'field':'.'.join(map(str,item['loc'])),'reason':item['type']} for item in error.errors(include_input=False)]})
        except (ValueError, AttributeError) as error:
            errors.append({'row':index,'message':str(error)})
    return {'inventory_version':version,'rows':rows,'errors':errors,'creates':sum(row['action']=='NEW' for row in rows),
            'updates':sum(row['action']=='UPDATE' for row in rows),'deletes':0}


def stage(c,actor,body,key):
    if not 1 <= len(key) <= 64:
        raise HTTPException(422,'Mã thử lại phải có từ 1 đến 64 ký tự.')
    review=preview(c,body)
    if current_tenant() is None:
        return review
    if not c.execute("SELECT 1 FROM pg_attribute WHERE attrelid=to_regclass('import_batches') AND attname='staff_actor' AND NOT attisdropped").fetchone():
        raise HTTPException(503,'Cần cập nhật dịch vụ nhập kho trước khi kiểm tra tệp của đơn vị.')
    digest=fingerprint(body.model_dump())
    identifier=import_service.persist(c,body,f'staff:{actor}:{key}',digest,review['rows'],review['errors'],
                                      review['inventory_version'],staff_actor=actor)
    row=c.execute('SELECT * FROM import_batches WHERE id=%s',(identifier,)).fetchone()
    return {**review,**reviewed_result(row),'inventory_version':row['inventory_version'],'rows':row['rows'],'errors':row['errors'],'batch_id':str(identifier),'batch_version':row['version']}


def status(c,identifier):
    row=c.execute("SELECT * FROM import_batches WHERE id=%s AND origin='STAFF'",(identifier,)).fetchone()
    if not row:
        raise HTTPException(404,'Không tìm thấy lần nhập kho.')
    job=c.execute('SELECT * FROM jobs WHERE id=%s',(row['job_id'],)).fetchone() if row['job_id'] else None
    return jsonable_encoder({'batch_id':str(row['id']),'state':row['state'],'errors':row['errors'],
            'row_results':[{'row':item['row'],'action':item['action'],'property_id':item['property']['id']} for item in row['rows']] if row['state']=='COMMITTED' else [],
            'result':reviewed_result(row) if row['state']=='COMMITTED' else None,
            'job':job_service.projection(job) if job else None})


def reviewed_result(row):
    return {'creates':sum(item['action']=='NEW' for item in row['rows']),
            'updates':sum(item['action']=='UPDATE' for item in row['rows']), 'deletes':0,
            'property_ids':[item['property']['id'] for item in row['rows']]}


def execute_reviewed(c,row):
    version=c.execute('SELECT version FROM inventory_state FOR UPDATE').fetchone()['version']
    if version != row['inventory_version'] or row['errors']:
        raise HTTPException(409,'IMPORT_REVIEW_STALE')
    for item in row['rows']:
        data=PropertyWrite.model_validate(item['property'])
        inventory_service.save(c,'properties',data,row['staff_actor'],create=item['action']=='NEW')
    result=reviewed_result(row)
    audit(c,None,row['staff_actor'],'STAFF_INVENTORY_IMPORTED',{'source':row['source_name'],**result})
    return result


def commit(c, actor, body):
    request_hash, previous = replay(c,actor,'STAFF_INVENTORY_IMPORT',body.idempotency_key,
                                    body.model_dump(mode='json',exclude={'idempotency_key'}))
    if previous is not None:
        return previous
    if current_tenant() is not None:
        if not body.batch_id:
            raise HTTPException(422,'Cần kiểm tra tệp và chọn lần nhập đã lưu trước khi nhập.')
        row=c.execute("SELECT * FROM import_batches WHERE id=%s AND origin='STAFF' FOR UPDATE",(body.batch_id,)).fetchone()
        if not row or row['staff_actor'] != actor:
            raise HTTPException(404,'Không tìm thấy lần kiểm tra tệp của bạn.')
        payload=body.model_dump(include={'source_name','rights_declaration','rows'})
        if row['payload_digest'] != fingerprint(payload):
            raise HTTPException(409,'Nội dung tệp đã thay đổi. Kiểm tra lại trước khi nhập.')
        version=c.execute('SELECT version FROM inventory_state FOR UPDATE').fetchone()['version']
        if version != row['inventory_version'] or version != body.inventory_version or row['errors']:
            raise HTTPException(409,'Tệp có lỗi hoặc kho đã thay đổi. Kiểm tra lại trước khi nhập.')
        if not row['job_id']:
            from src.services.commercial_service import queue_room
            queue_room(c,len(row['rows'])+1)
            job=job_service.enqueue(c,'IMPORT',{'batch_id':str(row['id']),'reviewed_version':row['version']},'staff-import:'+str(row['id']))
            c.execute('UPDATE import_batches SET job_id=%s WHERE id=%s',(job['id'],row['id']))
        result=status(c,row['id'])
        c.execute("INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'STAFF_INVENTORY_IMPORT',%s,%s,%s)",
                  (actor,body.idempotency_key,request_hash,to_jsonb(result)))
        return result
    version = c.execute('SELECT version FROM inventory_state FOR UPDATE').fetchone()['version']
    if version != body.inventory_version:
        raise HTTPException(409,'Kho nhà đã thay đổi sau khi kiểm tra tệp. Kiểm tra lại trước khi nhập.')
    review = preview(c,body)
    if review['errors']:
        raise HTTPException(422,'Tệp còn lỗi theo dòng. Sửa và kiểm tra lại trước khi nhập.')
    identifiers = []
    for row in review['rows']:
        data = PropertyWrite.model_validate(row['property'])
        inventory_service.save(c,'properties',data,actor,create=row['action']=='NEW')
        identifiers.append(data.id)
    result = {'creates':review['creates'],'updates':review['updates'],'deletes':0,'property_ids':identifiers}
    audit(c,None,actor,'STAFF_INVENTORY_IMPORTED',{'source':body.source_name,'rights_declaration':body.rights_declaration,**result})
    c.execute("INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,'STAFF_INVENTORY_IMPORT',%s,%s,%s)",
              (actor,body.idempotency_key,request_hash,to_jsonb(result)))
    return result
