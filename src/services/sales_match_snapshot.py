"""Keep the server's search criteria/versions through the explicit send action."""
import json
import uuid

from fastapi import HTTPException

from src.core.database import db
from src.models.search_contract import from_sale_criteria
from src.services.conversation_service import to_jsonb
from src.services.match_assessment import fit_reason, match_assessment
from src.services.staff_access import sale_conversation


def customer_revision(c, conversation_id):
    return c.execute("SELECT coalesce(max(seq),0) AS seq FROM messages WHERE conversation_id=%s AND sender_role='CUSTOMER'",
                     (conversation_id,)).fetchone()['seq']


def attach_snapshot(result, conversation_id, actor, input_revision, original_id=None):
    if not result or result.get('loading') or result.get('error'):
        return result
    with db(write=True) as c:
        conv = sale_conversation(c, conversation_id, actor['id'], write=True)
        from src.services.ai_chat_agreement import recover
        requirement_version = recover(c, conversation_id)
        if customer_revision(c, conversation_id) != input_revision:
            raise HTTPException(409, 'Khách vừa thay đổi nhu cầu. Vui lòng tìm lại.')
        criteria = from_sale_criteria(result.get('criteria') or {})
        original = criteria
        if original_id:
            previous = conv.get('sale_search_snapshot') or {}
            previous = next((item for item in [previous, *previous.get('history', [])] if item.get('id') == original_id), {})
            if previous.get('input_revision') != input_revision or previous.get('sale_id') != actor['id']:
                raise HTTPException(409, 'Kết quả gốc đã thay đổi. Vui lòng tìm lại.')
            from src.models.search_contract import SearchCriteria
            original = SearchCriteria.model_validate(previous['original_criteria'])
        recommendations = [*result.get('recommendations', []), *result.get('referenced_units', [])]
        ids = [item['apartment']['id'] for item in recommendations]
        rows = c.execute("SELECT u.* FROM properties u LEFT JOIN projects p ON p.id=u.project_id "
                         "WHERE u.id=ANY(%s) AND u.published AND NOT u.archived AND (u.project_id IS NULL OR (p.published AND NOT p.archived))", (ids,)).fetchall() if ids else []
        units = {row['id']: row for row in rows}
        for item in recommendations:
            row = units.get(item['apartment']['id'])
            if row is None:
                raise HTTPException(409, 'Kho nhà đã thay đổi. Vui lòng tìm lại.')
            if item['apartment'].get('version') is not None and item['apartment']['version'] != row['version']:
                raise HTTPException(409, 'Kho nhà đã thay đổi. Vui lòng tìm lại.')
            item['apartment'] = {**item['apartment'], 'version': row['version'], 'price': row['price'],
                'bedrooms': row['bedrooms'], 'area_m2': float(row['area']), 'floor': row['floor'],
                'property_type': row['property_type'], 'district': row['district'], 'title': row.get('title'),
                'direction': row.get('entrance_direction') if row['property_type']=='HOUSE' else row.get('balcony')}
            # fit_hints: khoang cach / giap ranh quan do Sale AI tinh (co du lieu dia ly) -> diem tung phan khu vuc
            item['match_assessment'] = match_assessment(row, original, input_revision, hints=item.get('fit_hints'))
            item['match_assessment']['relaxed'] = original_id is not None or not item['match_assessment']['mandatory_eligible']
            item['fit_reason'] = fit_reason(item['match_assessment'])
        snapshot = {'sale_id': actor['id'], 'input_revision': input_revision,
                    'original_criteria': original.model_dump(), 'search_criteria': criteria.model_dump(),
                    'semantic_query': (previous.get('semantic_query') if original_id else result.get('semantic_query')) or '',
                    'relaxed': original_id is not None,
                    'unit_versions': {identifier: row['version'] for identifier, row in units.items()},
                    'fit_hints': {item['apartment']['id']: item['fit_hints'] for item in recommendations if item.get('fit_hints')}}
        snapshot['id'] = str(uuid.uuid5(uuid.NAMESPACE_OID, json.dumps(snapshot,sort_keys=True,separators=(',',':'))))
        previous = conv.get('sale_search_snapshot') or {}
        snapshot['history'] = [{k:v for k,v in item.items() if k != 'history'}
            for item in [previous, *previous.get('history', [])]
            if item.get('id') and item['id'] != snapshot['id'] and item.get('input_revision') == input_revision][:6]
        c.execute('UPDATE conversations SET sale_search_snapshot=%s WHERE id=%s', (to_jsonb(snapshot), conversation_id))
        return {**result, 'search_snapshot_id': snapshot['id'], 'requirement_version': requirement_version}
