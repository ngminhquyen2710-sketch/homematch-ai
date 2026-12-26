"""Persistent simulated payments; deliberately no access to commercial billing."""
import base64
import hashlib
import json
import math
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from src.services.subscription_catalog import DEFAULT_PLAN_ID, find_plan

PLAN = {**find_plan(DEFAULT_PLAN_ID), "amount_vnd": find_plan(DEFAULT_PLAN_ID)["first_price_vnd"]}
OPEN_STATUSES = {'PENDING', 'FAILED', 'CANCELLED', 'EXPIRED'}


@contextmanager
def store():
    path = Path(os.getenv("HM_PAYMENT_DEMO_DB", "data/payment-demo.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as c:
        with c:
            c.row_factory = sqlite3.Row
            c.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, session TEXT NOT NULL, request_key TEXT NOT NULL, data TEXT NOT NULL, UNIQUE(session,request_key))")
            c.execute("CREATE TABLE IF NOT EXISTS account_drafts (order_id TEXT PRIMARY KEY, username TEXT NOT NULL, password_hash TEXT NOT NULL)")
            c.execute('CREATE TABLE IF NOT EXISTS order_requests (session TEXT NOT NULL, request_key TEXT NOT NULL, order_id TEXT NOT NULL, plan_id TEXT NOT NULL, PRIMARY KEY(session,request_key))')
            c.execute('CREATE TABLE IF NOT EXISTS payment_qr_tokens (token_hash TEXT PRIMARY KEY, session TEXT NOT NULL, order_id TEXT NOT NULL, attempt_id TEXT NOT NULL)')
            c.execute("BEGIN IMMEDIATE")
            yield c


def load(c, session, order_id):
    row = c.execute("SELECT data FROM orders WHERE id=? AND session=?", (order_id, session)).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy đơn trong phiên thanh toán này.")
    return json.loads(row["data"])


def save(c, order):
    c.execute("UPDATE orders SET data=? WHERE id=?", (json.dumps(order), order["id"]))


def history(session):
    with store() as c:
        normalize_open_orders(c, session)
        return [json.loads(row['data']) for row in c.execute("SELECT data FROM orders WHERE session=? AND json_extract(data,'$.status')<>'SUPERSEDED' ORDER BY CASE WHEN json_extract(data,'$.status')='PAID' THEN 1 ELSE 0 END,rowid DESC LIMIT 30", (session,))]


def normalize_open_orders(c, session):
    """Repair old duplicates and enforce one current checkout under the store lock."""
    orders = [json.loads(row['data']) for row in c.execute("SELECT data FROM orders WHERE session=? AND json_extract(data,'$.status') IN ('PENDING','FAILED','CANCELLED','EXPIRED')", (session,))]
    for order in orders:
        expire_pending(order)
        save(c, order)
    if not orders:
        return None
    # Prefer a transaction already in progress, then saved signup details.
    current = max(orders, key=lambda o: (bool(o['attempts'] and o['attempts'][-1]['status']=='PENDING'), bool(o.get('account_setup')), len(o['attempts']), o['created_at']))
    for order in orders:
        if order['id'] == current['id']:
            continue
        order.update(status='SUPERSEDED', superseded_by=current['id'])
        for attempt in order['attempts']:
            if attempt['status']=='PENDING':
                attempt.update(status='CANCELLED', completed_at=time.time(), response_code='15')
        save(c, order)
    return current


def limit_requests(key, maximum, window=60):
    """Keep the independent payment flow independent of PostgreSQL availability."""
    from src.core.security import digest

    now = time.time()
    bucket = int(now // window)
    with store() as c:
        c.execute("CREATE TABLE IF NOT EXISTS rate_limits (key TEXT PRIMARY KEY, bucket INTEGER NOT NULL, calls INTEGER NOT NULL, expires_at REAL NOT NULL)")
        c.execute("DELETE FROM rate_limits WHERE expires_at<=?", (now,))
        identifier = digest(f"{window}:{key}")
        row = c.execute("SELECT calls FROM rate_limits WHERE key=? AND bucket=?", (identifier, bucket)).fetchone()
        if row and row['calls'] >= maximum:
            raise HTTPException(429, "Bạn thao tác hơi nhanh. Vui lòng chờ một chút rồi thử lại.", headers={"Retry-After": str(max(1, math.ceil(window - now % window)))})
        c.execute("INSERT INTO rate_limits VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET bucket=excluded.bucket,calls=excluded.calls,expires_at=excluded.expires_at", (identifier, bucket, (row['calls'] if row else 0) + 1, (bucket + 1) * window))


def expire_pending(order):
    if order['attempts']:
        attempt = order['attempts'][-1]
        if attempt['status'] == 'PENDING' and time.time() >= attempt['expires_at']:
            attempt.update(status='EXPIRED', completed_at=time.time(), response_code='11')
            order['status'] = 'EXPIRED'


def create(session, request_key, plan_id=DEFAULT_PLAN_ID):
    plan = find_plan(plan_id)
    with store() as c:
        current = normalize_open_orders(c, session)
        replay = c.execute('SELECT order_id,plan_id FROM order_requests WHERE session=? AND request_key=?', (session, request_key)).fetchone()
        if replay:
            if replay['plan_id'] != plan_id:
                raise HTTPException(409, 'Mã tạo đơn đã dùng cho một gói khác.')
            existing = load(c, session, replay['order_id'])
            return (current or load(c, session, existing['superseded_by'])) if existing['status']=='SUPERSEDED' else existing
        prior = c.execute("SELECT data FROM orders WHERE session=? AND request_key=?", (session, request_key)).fetchone()
        if prior:
            existing = json.loads(prior["data"])
            if existing.get("plan_id", DEFAULT_PLAN_ID) != plan_id:
                raise HTTPException(409, "Mã tạo đơn đã dùng cho một gói khác.")
            c.execute('INSERT INTO order_requests VALUES(?,?,?,?)', (session, request_key, existing['id'], plan_id))
            return (current or load(c, session, existing['superseded_by'])) if existing['status']=='SUPERSEDED' else existing
        if current:
            if current['plan_id'] != plan_id:
                if current['attempts'] and current['attempts'][-1]['status']=='PENDING':
                    raise HTTPException(409, 'Hủy giao dịch đang chờ trước khi đổi gói dịch vụ.')
                current.update({key: value for key, value in plan.items() if key != 'id'})
                current.update(plan_id=plan_id, amount_vnd=plan['first_price_vnd'], status='PENDING')
                save(c, current)
            c.execute('INSERT INTO order_requests VALUES(?,?,?,?)', (session, request_key, current['id'], plan_id))
            return current
        order = {**plan, "id": str(uuid4()), "plan_id": plan_id, "amount_vnd": plan["first_price_vnd"], "status": "PENDING", "created_at": time.time(), "attempts": [], "activation": None, "simulated": True}
        c.execute("INSERT INTO orders VALUES(?,?,?,?)", (order["id"], session, request_key, json.dumps(order)))
        c.execute('INSERT INTO order_requests VALUES(?,?,?,?)', (session, request_key, order['id'], plan_id))
        return order


def get(session, order_id):
    with store() as c:
        normalize_open_orders(c, session)
        order = load(c, session, order_id)
        expire_pending(order)
        save(c, order)
        return {**order, 'server_time': time.time()}


def checkout(session, order_id, request_key):
    if os.getenv('HM_CHECKOUT_PROVIDER', 'presentation') != 'presentation':
        raise HTTPException(503, 'Cổng thanh toán chưa được cấu hình.')
    with store() as c:
        normalize_open_orders(c, session)
        order = load(c, session, order_id)
        if order['status']=='SUPERSEDED':
            raise HTTPException(409, 'Đơn này đã được thay bằng đơn hiện tại. Tải lại trang để tiếp tục.')
        expire_pending(order)
        save(c, order)
        for attempt in order["attempts"]:
            if attempt["request_key"] == request_key:
                if attempt['status']=='PENDING':
                    ensure_qr(c, session, order, attempt)
                return {**order, 'server_time': time.time()}
        if order["status"] == "PAID":
            raise HTTPException(409, "Đơn đã thanh toán.")
        if order["attempts"] and order["attempts"][-1]["status"] == "PENDING":
            ensure_qr(c, session, order, order['attempts'][-1])
            return {**order, 'server_time': time.time()}
        attempt = {"id": str(uuid4()), "request_key": request_key, "status": "PENDING", "created_at": time.time(), "expires_at": time.time() + 900, "amount_vnd": order["amount_vnd"]}
        order["attempts"].append(attempt)
        order["status"] = "PENDING"
        ensure_qr(c, session, order, attempt)
        save(c, order)
        return {**order, 'server_time': time.time()}


def ensure_qr(c, session, order, attempt):
    if attempt.get('qr'):
        return
    import qrcode
    import qrcode.image.svg

    from src.core.config import settings
    token = secrets.token_urlsafe(32)
    url = settings.origin.split(',')[0].rstrip('/') + '/payment/scan#token=' + token
    image = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=4)
    attempt['qr'] = {'url': url, 'image': 'data:image/svg+xml;base64,' + base64.b64encode(image.to_string()).decode(), 'recipient': os.getenv('HM_CHECKOUT_RECIPIENT', 'HomeMatch'), 'reference': 'HM' + attempt['id'].replace('-', '').upper(), 'amount_vnd': attempt['amount_vnd']}
    c.execute('INSERT INTO payment_qr_tokens VALUES(?,?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), session, order['id'], attempt['id']))
    save(c, order)


def qr_payment(token, *, confirm=False):
    """Possession of the QR permits this attempt only, never account draft access."""
    if os.getenv('HM_CHECKOUT_PROVIDER', 'presentation') != 'presentation':
        raise HTTPException(503, 'Cổng thanh toán chưa được cấu hình.')
    with store() as c:
        row = c.execute('SELECT * FROM payment_qr_tokens WHERE token_hash=?', (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not row:
            raise HTTPException(404, 'Không tìm thấy mã thanh toán.')
        session, order_id, attempt_id = row['session'], row['order_id'], row['attempt_id']
    order = get(session, order_id)
    attempt = next(a for a in order['attempts'] if a['id']==attempt_id)
    if confirm:
        if order['status']=='SUPERSEDED' or attempt['status'] not in ('PENDING', 'PAID') or attempt != order['attempts'][-1]:
            raise HTTPException(409, 'Mã thanh toán đã hết hiệu lực. Mở mã mới để tiếp tục.')
        order = complete(session, order_id, attempt_id, 'PAID')
        if order['status'] != 'PAID':
            raise HTTPException(409, 'Mã thanh toán đã hết hạn.')
        from src.services.payment_account_service import reconcile
        order = reconcile(session, order)
        attempt = next(a for a in order['attempts'] if a['id']==attempt_id)
    return {'order_id': order_id, 'plan': order['name'], 'status': 'SUPERSEDED' if order['status']=='SUPERSEDED' else attempt['status'], 'amount_vnd': attempt['amount_vnd'], 'recipient': attempt['qr']['recipient'], 'reference': attempt['qr']['reference'], 'expires_at': attempt['expires_at'], 'server_time': time.time()}


def complete(session, order_id, attempt_id, outcome):
    with store() as c:
        normalize_open_orders(c, session)
        order = load(c, session, order_id)
        if order['status']=='SUPERSEDED':
            raise HTTPException(409, 'Đơn này đã được thay bằng đơn hiện tại. Tải lại trang để tiếp tục.')
        attempt = next((a for a in order["attempts"] if a["id"] == attempt_id), None)
        if not attempt:
            raise HTTPException(404, "Không tìm thấy giao dịch.")
        if attempt["status"] != "PENDING":
            return order
        if attempt != order["attempts"][-1] or order["status"] == "PAID":
            raise HTTPException(409, "Giao dịch không còn hiệu lực.")
        status = "EXPIRED" if time.time() >= attempt["expires_at"] else outcome
        attempt.update(status=status, completed_at=time.time(), response_code={"PAID": "00", "FAILED": "24", "CANCELLED": "15", "EXPIRED": "11"}[status])
        order["status"] = status
        if status == "PAID":
            order["receipt"] = {"id": "HM-" + attempt["id"], "amount_vnd": order["amount_vnd"], "paid_at": attempt["completed_at"]}
        save(c, order)
        return order


def activate(session, order_id):
    with store() as c:
        order = load(c, session, order_id)
        if order["status"] != "PAID":
            raise HTTPException(409, "Cần thanh toán thành công trước khi kích hoạt.")
        if not order["activation"]:
            now = time.time()
            order["activation"] = {"starts_at": now, "ends_at": now + order["term_days"] * 86400, "actions": order["actions"], **{key: order.get(key, PLAN[key]) for key in ("listings", "memberships", "key_families", "input_characters")}}
            save(c, order)
        return order
