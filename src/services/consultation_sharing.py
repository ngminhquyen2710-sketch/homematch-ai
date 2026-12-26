"""Private capability issue/revoke and independently recorded manual delivery."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from src.agent.tools import available_recommendations
from src.core.config import settings
from src.core.database import audit
from src.core.security import digest, new_token
from src.core.tenant_context import current_tenant
from src.services.command_replay import replay
from src.services.conversation_service import to_jsonb
from src.services.job_service import decrypt, encrypt
from src.services.staff_access import sale_conversation


def locked(c, cid, publication_id, sale_id, allow_outdated=False):
    conv = sale_conversation(c, cid, sale_id)
    c.execute('SELECT id FROM conversations WHERE id=%s FOR UPDATE', (cid,))
    ticket = c.execute('SELECT * FROM tickets WHERE id=%s FOR UPDATE', (conv['ticket_id'],)).fetchone()
    publication = c.execute('SELECT * FROM recommendation_publications WHERE id=%s AND conversation_id=%s',
                            (publication_id, cid)).fetchone()
    if not publication or publication_id != ticket['consultation_publication_id'] or (publication['status'] != 'CURRENT' and not (allow_outdated and publication['status'] == 'WITHDRAWN')):
        raise HTTPException(409, 'Bản tư vấn đã thay đổi. Tải lại trước khi chia sẻ.')
    from src.services.inventory_readiness import snapshot_expired
    if not allow_outdated and snapshot_expired(publication['snapshot']):
        raise HTTPException(409, 'Dữ kiện nguồn đã hết thời hạn kiểm tra. Kiểm tra và duyệt lại trước khi chia sẻ.')
    return conv, ticket, publication


def check_version(ticket, version):
    if ticket['version'] != version:
        raise HTTPException(409, 'Tư vấn đã thay đổi. Tải lại trước khi tiếp tục.')


def receipt(c, actor, operation, key, request_hash, response):
    c.execute('INSERT INTO idempotency_receipts(actor_scope,operation,key,request_hash,response) VALUES(%s,%s,%s,%s,%s)',
              (actor, operation, key, request_hash, to_jsonb(response)))


def issue(c, cid, publication_id, sale_id, body):
    request_hash, recovered = replay(c, sale_id, 'CONSULTATION_SHARE', body.idempotency_key,
        {'conversation_id': cid, 'publication_id': publication_id, **body.model_dump(mode='json', exclude={'idempotency_key'})})
    conv, ticket, publication = locked(c, cid, publication_id, sale_id)
    if recovered:
        link = decrypt(recovered['encrypted_link'])
        valid = c.execute('SELECT id FROM customer_sessions WHERE id=%s AND public_hash=%s AND public_expires>now()',
                          (conv['session_id'], digest(link['token']))).fetchone()
        if not valid:
            raise HTTPException(409, 'Liên kết đã được thay thế hoặc thu hồi. Tải lại và tạo liên kết mới.')
        return link
    check_version(ticket, body.ticket_version)
    if conv['status'] != 'OPEN' or ticket['requirement_version'] != publication['requirement_version']:
        raise HTTPException(409, 'Cần kiểm tra lại nhu cầu trước khi chia sẻ.')
    now = datetime.now(UTC)
    if settings.consultation_link_max_days <= 0:
        raise HTTPException(409, 'Chưa cấu hình chính sách thời hạn liên kết của đơn vị.')
    if not now < body.expires_at <= now + timedelta(days=settings.consultation_link_max_days):
        raise HTTPException(422, 'Chọn thời hạn tương lai trong chính sách liên kết đã cấu hình.')
    c.execute('SELECT id FROM properties WHERE id=ANY(%s) FOR SHARE',
              ([item['unit_id'] for item in publication['snapshot']['items']],))
    c.execute('SELECT version FROM inventory_state FOR SHARE')
    allowed = {row['id']: row for row in available_recommendations(c)}
    items = publication['snapshot']['items']
    if any(item['unit_id'] not in allowed or item['unit_version'] != allowed[item['unit_id']]['version'] for item in items) or (not items and allowed):
        raise HTTPException(409, 'Kho nhà liên quan đã thay đổi. Chuẩn bị và duyệt lại trước khi chia sẻ.')
    route = None
    if current_tenant():
        routes = c.execute('SELECT host,slug FROM tenant_public_routes WHERE tenant_id=%s AND approved ORDER BY slug LIMIT 2',
                           (current_tenant().tenant_id,)).fetchall()
        if len(routes) != 1:
            raise HTTPException(409, 'Cần một tuyến truy cập đại lý đã được duyệt để chia sẻ.')
        route = routes[0]
    token = new_token()
    c.execute('UPDATE customer_sessions SET public_hash=%s,public_expires=%s WHERE id=%s',
              (digest(token), body.expires_at, conv['session_id']))
    c.execute('UPDATE tickets SET version=version+1 WHERE id=%s', (ticket['id'],))
    result = {'token': token, 'publication_id': publication_id, 'expires_at': body.expires_at.isoformat(),
              'host': route['host'] if route else None, 'agency_slug': route['slug'] if route else None}
    receipt(c, sale_id, 'CONSULTATION_SHARE', body.idempotency_key, request_hash, {'encrypted_link': encrypt(result)})
    audit(c, ticket['id'], sale_id, 'CONSULTATION_LINK_ISSUED', {'publication_id': publication_id, 'expires_at': result['expires_at']})
    return result


def revoke(c, cid, publication_id, sale_id, body):
    request_hash, recovered = replay(c, sale_id, 'CONSULTATION_REVOKE', body.idempotency_key,
        {'conversation_id': cid, 'publication_id': publication_id, **body.model_dump(mode='json', exclude={'idempotency_key'})})
    conv, ticket, _ = locked(c, cid, publication_id, sale_id, allow_outdated=True)
    if recovered:
        return recovered
    check_version(ticket, body.ticket_version)
    c.execute('UPDATE customer_sessions SET public_hash=NULL,public_expires=NULL WHERE id=%s', (conv['session_id'],))
    c.execute('UPDATE tickets SET version=version+1 WHERE id=%s', (ticket['id'],))
    result = {'status': 'REVOKED', 'publication_id': publication_id}
    receipt(c, sale_id, 'CONSULTATION_REVOKE', body.idempotency_key, request_hash, result)
    audit(c, ticket['id'], sale_id, 'CONSULTATION_LINK_REVOKED', {'publication_id': publication_id})
    return result


def delivered(c, cid, publication_id, sale_id, body):
    request_hash, recovered = replay(c, sale_id, 'CONSULTATION_DELIVERY', body.idempotency_key,
        {'conversation_id': cid, 'publication_id': publication_id, **body.model_dump(mode='json', exclude={'idempotency_key'})})
    _, ticket, _ = locked(c, cid, publication_id, sale_id)
    if recovered:
        return recovered
    check_version(ticket, body.ticket_version)
    c.execute('UPDATE tickets SET consultation_delivered_at=%s,consultation_delivery_channel=%s,consultation_delivery_note=%s,version=version+1 WHERE id=%s',
              (body.delivered_at, body.channel, body.note, ticket['id']))
    result = {'status': 'DELIVERY_RECORDED', 'publication_id': publication_id}
    receipt(c, sale_id, 'CONSULTATION_DELIVERY', body.idempotency_key, request_hash, result)
    audit(c, ticket['id'], sale_id, 'CONSULTATION_DELIVERY_RECORDED', {'publication_id': publication_id, 'channel': body.channel, 'delivered_at': body.delivered_at.isoformat()})
    return result
