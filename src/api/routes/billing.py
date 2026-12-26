"""Customer billing only. Manual settlement is deliberately absent until T14."""
from fastapi import APIRouter, Depends

from src.api.deps import staff
from src.api.routes.payment_demo import workspace_router
from src.core.database import db
from src.models.billing import BillingActivation, BillingOrder
from src.models.platform import SupportApproval
from src.services import billing_service as billing
from src.services.identity_service import reauthenticate

router = APIRouter(prefix='/workspace/billing', tags=['workspace-billing'])
router.include_router(workspace_router)


@router.get('')
def overview(actor=Depends(staff)):
    with db() as c:
        return billing.view(c)


@router.post('/orders', status_code=201)
def create_order(body: BillingOrder, actor=Depends(staff)):
    with db(write=True) as c:
        return billing.order(c, body)


@router.post('/activate')
def activate(body: BillingActivation, actor=Depends(staff)):
    with db(write=True) as c:
        reauthenticate(c, body.password)
        return billing.activate(c, body)


@router.post('/cancel-renewal')
def cancel_renewal(actor=Depends(staff)):
    with db(write=True) as c:
        return billing.command(c, 'cancel')


@router.post('/support/approve', status_code=201)
def support_approval(body: SupportApproval, actor=Depends(staff)):
    from src.services.platform_service import approve_support

    with db(write=True) as c:
        return approve_support(c, body)
