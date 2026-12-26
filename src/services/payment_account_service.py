"""Create one regular ADMIN login and, in tenant mode, one isolated agency per paid order."""
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from psycopg.errors import UniqueViolation

from src.core.config import settings
from src.core.database import audit, db
from src.core.security import hasher
from src.services import payment_demo_service as payments


def prepare(session, order_id, username, password, agency_name=None, agency_slug=None):
    if settings.tenant_enforcement and (not agency_name or not agency_slug or '@' in username):
        raise HTTPException(409, 'Nhập tên đại lý, đường dẫn và tên đăng nhập không có ký tự @.')
    with payments.store() as store:
        order = payments.load(store, session, order_id)
        if order['status']=='SUPERSEDED':
            raise HTTPException(409, 'Đơn này đã được thay bằng đơn hiện tại. Tải lại trang để tiếp tục.')
        if order.get('account'):
            raise HTTPException(409, "Tài khoản đã được tạo.")
        with db() as c:
            if c.execute('SELECT id FROM sales WHERE username=%s', (username,)).fetchone():
                raise HTTPException(409, "Tên đăng nhập đã tồn tại. Chọn tên khác.")
            if settings.tenant_enforcement and c.execute('SELECT id FROM tenants WHERE slug=%s', (agency_slug,)).fetchone():
                raise HTTPException(409, 'Đường dẫn đại lý đã tồn tại. Chọn đường dẫn khác.')
        store.execute('INSERT INTO account_drafts VALUES(?,?,?) ON CONFLICT(order_id) DO UPDATE SET username=excluded.username,password_hash=excluded.password_hash', (order_id, username, hasher.hash(password)))
        order['account_setup'] = {'username': username}
        if settings.tenant_enforcement:
            order['account_setup'].update(agency_name=agency_name, agency_slug=agency_slug)
        order.pop('account_setup_error', None)
        payments.save(store, order)
        return order


def provision(session, order_id):
    with payments.store() as store:
        order = payments.load(store, session, order_id)
        if order['status'] != 'PAID':
            raise HTTPException(409, "Cần thanh toán thành công trước khi tạo tài khoản.")
        draft = store.execute('SELECT username,password_hash FROM account_drafts WHERE order_id=?', (order_id,)).fetchone()
        if not draft:
            return order
        account_id = str(uuid5(NAMESPACE_URL, f"homematch:payment-admin:{order_id}"))
        try:
            with db(write=True) as c:
                if settings.tenant_enforcement:
                    setup = order['account_setup']
                    row = c.execute('SELECT payment_workspace_signup(%s,%s,%s,%s,%s,%s,%s) AS account',
                        (order_id, draft['username'], draft['password_hash'], setup['agency_name'], setup['agency_slug'], urlsplit(settings.origin).hostname, order['plan_id'])).fetchone()['account']
                else:
                    row = c.execute("SELECT id,username,role,active FROM sales WHERE id=%s", (account_id,)).fetchone()
                if not row:
                    row = c.execute(
                        "INSERT INTO sales(id,username,password_hash,role) VALUES (%s,%s,%s,'ADMIN') RETURNING id,username,role,active",
                        (account_id, draft['username'], draft['password_hash']),
                    ).fetchone()
                    audit(c, None, account_id, 'PAYMENT_ADMIN_CREATED', {'order_id': order_id})
                row = dict(row)
                if row['role'] != 'ADMIN' or not row.get('active', True):
                    raise HTTPException(409, "Tài khoản đã thay đổi. Liên hệ quản trị viên để được hỗ trợ.")
        except UniqueViolation as exc:
            if 'slug' in (exc.diag.constraint_name or ''):
                raise HTTPException(409, 'Đường dẫn đại lý đã tồn tại. Chọn đường dẫn khác.') from None
            raise HTTPException(409, "Tên đăng nhập đã tồn tại. Chọn tên khác.") from None
        # A retry after PostgreSQL commits but SQLite fails finds the same account;
        # it never resets the password or creates a second login.
        order['account'] = {key: row[key] for key in ('id', 'username', 'role', 'workspace_id', 'workspace_name', 'agency_slug', 'agency_url') if key in row}
        order.pop('account_setup_error', None)
        payments.save(store, order)
        store.execute('DELETE FROM account_drafts WHERE order_id=?', (order_id,))
        return order


def reconcile(session, order):
    if order['status'] != 'PAID' or order.get('account') or not order.get('account_setup'):
        return order
    try:
        return provision(session, order['id'])
    except HTTPException as exc:
        order['account_setup_error'] = exc.detail
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning('paid_account_provisioning_unavailable error_category=%s', type(exc).__name__)
        order['account_setup_error'] = 'Thanh toán đã thành công. Chưa thể tạo tài khoản; nhấn Kiểm tra trạng thái để thử lại.'
    return order
