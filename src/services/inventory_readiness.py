"""Explicit owner policy and version-bound source checks for consultation matching."""
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from src.core.database import audit


def snapshot_expired(snapshot):
    expiry = snapshot.get('source_fresh_until') if snapshot else None
    return bool(expiry and datetime.fromisoformat(expiry) <= datetime.now(UTC))


def effective_publication_status(publication):
    """Time changes validity without rewriting immutable advice or stored history."""
    if not publication:
        return 'WITHDRAWN'
    status = publication['status']
    return 'EXPIRED' if status == 'CURRENT' and snapshot_expired(publication['snapshot']) else status


def publication_deadline(c, selected):
    policy = c.execute('SELECT source_owner,freshness_hours FROM inventory_state').fetchone()
    if not policy or not policy['source_owner'] or not policy['freshness_hours']:
        return None
    if selected:
        oldest = min(row['source_verified_at'] for row in selected)
    else:
        oldest = c.execute("SELECT min(source_verified_at) AS checked FROM properties WHERE published AND NOT archived AND availability='AVAILABLE'").fetchone()['checked'] or datetime.now(UTC)
    return (oldest + timedelta(hours=policy['freshness_hours'])).isoformat()


def readiness(c):
    policy = c.execute('SELECT version,source_owner,freshness_hours FROM inventory_state').fetchone()
    owner = c.execute('SELECT id FROM sales WHERE id=%s AND active', (policy['source_owner'],)).fetchone()
    configured = bool(owner and policy['freshness_hours'])
    rows = c.execute('SELECT id,version,source_verified_version,source_verified_at FROM properties '
                     "WHERE published AND NOT archived AND availability='AVAILABLE'").fetchall()
    cutoff = datetime.now(UTC) - timedelta(hours=policy['freshness_hours'] or 0)
    verified = sum(bool(row['source_verified_at'] and row['source_verified_at'] >= cutoff
                        and row['source_verified_version'] == row['version']) for row in rows) if configured else 0
    owners = c.execute('SELECT id,username FROM sales WHERE active ORDER BY username').fetchall()
    return {**policy, 'owners': owners, 'configured': configured, 'ready': configured and verified > 0,
            'available_count': len(rows), 'verified_count': verified,
            'blockers': ([] if configured else ['Chọn người phụ trách nguồn và thời hạn kiểm tra do đơn vị thống nhất.'])
                        + ([] if verified else ['Chưa có căn còn bán với dữ kiện nguồn được kiểm tra đúng phiên bản và còn hạn.'])}


def save_policy(c, actor, body):
    c.execute('SELECT pg_advisory_xact_lock(108)')
    policy = c.execute('SELECT * FROM inventory_state FOR UPDATE').fetchone()
    if policy['version'] != body.version:
        raise HTTPException(409, 'Kho nhà đã thay đổi. Tải lại trước khi lưu chính sách.')
    if not c.execute('SELECT id FROM sales WHERE id=%s AND active', (body.source_owner,)).fetchone():
        raise HTTPException(422, 'Chọn một người phụ trách đang hoạt động trong đơn vị.')
    c.execute('UPDATE inventory_state SET source_owner=%s,freshness_hours=%s',
              (body.source_owner, body.freshness_hours))
    from src.services.inventory_service import invalidate_inventory
    invalidate_inventory(c,actor,'source_policy','source-policy',
                         'Chính sách kiểm tra nguồn đã thay đổi; cần chuyên viên kiểm tra và duyệt lại.')
    audit(c, None, actor, 'INVENTORY_SOURCE_POLICY', body.model_dump())
    return readiness(c)


def verify(c, actor, identifier, body):
    c.execute('SELECT singleton FROM inventory_state FOR UPDATE')
    policy = readiness(c)
    if not policy['configured'] or actor != policy['source_owner']:
        raise HTTPException(403, 'Chỉ người phụ trách nguồn đã cấu hình được ghi nhận kiểm tra.')
    row = c.execute('SELECT * FROM properties WHERE id=%s FOR UPDATE', (identifier,)).fetchone()
    if not row:
        raise HTTPException(404, 'Không tìm thấy căn nhà.')
    if row['version'] != body.version:
        raise HTTPException(409, 'Dữ kiện đã thay đổi. Kiểm tra phiên bản mới trước khi xác nhận nguồn.')
    if not row['source_provider'] or not row['source_listing_id'] or not row['title'] or not row['district']:
        raise HTTPException(422, 'Cần nguồn, mã tin nguồn, tiêu đề và khu vực trước khi ghi nhận kiểm tra.')
    c.execute('UPDATE properties SET source_verified_at=%s,source_verified_by=%s,source_verified_version=version,'
              'source_verification_note=%s WHERE id=%s', (body.verified_at, actor, body.note, identifier))
    audit(c, None, actor, 'INVENTORY_SOURCE_VERIFIED', {'property_id': identifier, **body.model_dump(mode='json')})
    return {'id': identifier, 'version': row['version'], 'verified_at': body.verified_at}


def fresh_candidates(c, rows, required=False):
    if not c.execute('SELECT singleton FROM inventory_state').fetchone():
        if not required:
            return rows
        raise HTTPException(409, 'Chưa có cấu hình kho nhà để kiểm tra nguồn.')
    policy = readiness(c)
    if not required and not policy['source_owner'] and not policy['freshness_hours']:
        return rows
    if not policy['configured']:
        raise HTTPException(409, 'Chưa có chính sách kiểm tra nguồn hợp lệ. Người phụ trách cần cấu hình kho nhà trước khi đề xuất.')
    cutoff = datetime.now(UTC) - timedelta(hours=policy['freshness_hours'])
    fresh = [row for row in rows if row.get('source_verified_at') and row['source_verified_at'] >= cutoff
             and row.get('source_verified_version') == row['version']]
    if len(fresh) != len(rows) or (not rows and policy['available_count'] > policy['verified_count']):
        # An excluded source cannot support a definite no-match statement.
        raise HTTPException(409, 'Có căn có thể phù hợp nhưng dữ kiện nguồn chưa được kiểm tra hoặc đã hết hạn. '
                            'Người phụ trách nguồn cần kiểm tra lại trước khi tìm hoặc duyệt kết quả.')
    return fresh
