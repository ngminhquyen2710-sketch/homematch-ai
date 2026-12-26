"""Public demo with browser-session isolation and server-owned amounts."""
import re
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, field_validator

from src.core.config import settings
from src.models.search_contract import ContractModel
from src.services import payment_demo_service as payments
from src.services.subscription_catalog import DEFAULT_PLAN_ID, PLANS

router = APIRouter(prefix="/api/payment-demo", tags=["payment-demo"])
workspace_router = APIRouter(prefix='/payment-experience', tags=['workspace-payment'])


class OrderRequest(ContractModel):
    request_key: str = Field(min_length=1, max_length=100)


class ResultRequest(ContractModel):
    attempt_id: str = Field(min_length=1, max_length=100)
    outcome: Literal["PAID", "FAILED", "CANCELLED"]


class QRRequest(ContractModel):
    token: str = Field(min_length=40, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')


@router.post('/qr/status')
def qr_status(body: QRRequest):
    return payments.qr_payment(body.token)


@router.post('/qr/confirm')
def qr_confirm(body: QRRequest):
    return payments.qr_payment(body.token, confirm=True)


class CreateOrderRequest(OrderRequest):
    plan_id: str = Field(default=DEFAULT_PLAN_ID, min_length=1, max_length=100)


class AccountRequest(ContractModel):
    username: str = Field(min_length=3, max_length=100, pattern=r'^[A-Za-z0-9][A-Za-z0-9_.@-]{2,99}$')
    password: str = Field(min_length=12, max_length=200)
    agency_name: str | None = Field(default=None, min_length=1, max_length=200)
    agency_slug: str | None = Field(default=None, min_length=3, max_length=64, pattern=r'^[a-z0-9][a-z0-9-]{2,63}$')

    @field_validator('agency_slug', mode='before')
    @classmethod
    def normalize_agency_slug(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


def session(request):
    if '/workspace/billing/payment-experience' in request.url.path:
        from src.core.database import db
        from src.core.security import digest
        from src.core.tenant_context import current_tenant
        ctx = current_tenant()
        if not ctx or ctx.kind != 'MEMBER':
            raise HTTPException(401, 'Đăng nhập và chọn workspace để thanh toán.')
        with db() as c:
            if not c.execute('SELECT billing_member() AS member').fetchone()['member']:
                raise HTTPException(403, 'Bạn không có quyền thanh toán cho workspace này.')
        return digest(f'payment-workspace:{ctx.tenant_id}:{ctx.actor_id}')
    value = request.cookies.get("hm_payment_demo", "")
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise HTTPException(401, "Mở trang thanh toán để bắt đầu phiên.")
    return value


@router.get("")
@workspace_router.get('')
def overview(request: Request, response: Response):
    if '/workspace/billing/payment-experience' in request.url.path:
        from src.core.database import db
        from src.core.tenant_context import current_tenant
        value = session(request)
        ctx = current_tenant()
        with db() as c:
            workspace = c.execute('SELECT id,name FROM tenants WHERE id=%s', (ctx.tenant_id,)).fetchone()
        return {'plan': payments.PLAN, 'plans': PLANS, 'orders': payments.history(value), 'simulated': True, 'account_setup_available': False, 'workspace': {'id': str(workspace['id']), 'name': workspace['name']}}
    value = request.cookies.get("hm_payment_demo", "")
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        value = uuid4().hex
        response.set_cookie("hm_payment_demo", value, httponly=True, secure=settings.secure, samesite="strict", max_age=86400, path="/api/payment-demo")
    return {"plan": payments.PLAN, "plans": PLANS, "orders": payments.history(value), "simulated": True, "account_setup_available": True, 'agency_setup_required': settings.tenant_enforcement}


@router.post("/orders", status_code=201)
@workspace_router.post('/orders', status_code=201)
def create(body: CreateOrderRequest, request: Request):
    value = session(request)
    order = payments.create(value, body.request_key, body.plan_id)
    if '/workspace/billing/payment-experience' in request.url.path:
        from src.core.tenant_context import current_tenant
        with payments.store() as c:
            order = payments.load(c, value, order['id'])
            order['workspace_id'] = str(current_tenant().tenant_id)
            payments.save(c, order)
    return order


@router.get("/orders/{order_id}")
@workspace_router.get('/orders/{order_id}')
def get(order_id: str, request: Request):
    from src.services.payment_account_service import reconcile
    value = session(request)
    return reconcile(value, payments.get(value, order_id))


@router.post("/orders/{order_id}/checkout")
@workspace_router.post('/orders/{order_id}/checkout')
def checkout(order_id: str, body: OrderRequest, request: Request):
    value = session(request)
    if settings.tenant_enforcement and '/workspace/billing/payment-experience' not in request.url.path and not payments.get(value, order_id).get('account_setup'):
        raise HTTPException(409, 'Lưu thông tin đại lý và tài khoản Admin trước khi thanh toán.')
    return payments.checkout(value, order_id, body.request_key)


@router.post("/orders/{order_id}/result")
@workspace_router.post('/orders/{order_id}/result')
def result(order_id: str, body: ResultRequest, request: Request):
    import os
    if os.getenv('HM_CHECKOUT_PROVIDER', 'presentation') != 'presentation':
        raise HTTPException(503, 'Cổng thanh toán chưa được cấu hình.')
    from src.services.payment_account_service import reconcile
    value = session(request)
    return reconcile(value, payments.complete(value, order_id, body.attempt_id, body.outcome))


@router.post("/orders/{order_id}/activate")
@workspace_router.post('/orders/{order_id}/activate')
def activate(order_id: str, request: Request):
    return payments.activate(session(request), order_id)


@router.post('/orders/{order_id}/account')
def create_account(order_id: str, body: AccountRequest, request: Request):
    from src.services.payment_account_service import prepare, reconcile

    value = session(request)
    return reconcile(value, prepare(value, order_id, body.username, body.password, body.agency_name, body.agency_slug))
