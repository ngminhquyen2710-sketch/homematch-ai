from fastapi import APIRouter

from src.api.routes.agent import router as agent_router
from src.api.routes.ai_operations import router as ai_operations_router
from src.api.routes.api_credentials import router as api_credentials_router
from src.api.routes.assistant import router as assistant_router
from src.api.routes.auth import router as auth_router
from src.api.routes.billing import router as billing_router
from src.api.routes.catalog import router as catalog_router
from src.api.routes.conversations import router as conversations_router
from src.api.routes.customer import router as customer_router
from src.api.routes.entitlements import router as entitlements_router
from src.api.routes.identity import router as identity_router
from src.api.routes.lifecycle import router as lifecycle_router
from src.api.routes.media import router as media_router
from src.api.routes.platform import router as platform_router
from src.api.routes.platform import support_router
from src.api.routes.sale_ai import router as sale_ai_router
from src.api.routes.staff import router as staff_router
from src.api.routes.tickets import router as tickets_router
from src.api.routes.workspace import router as workspace_router

api_router = APIRouter()
api_router.include_router(api_credentials_router)
api_router.include_router(ai_operations_router)
api_router.include_router(media_router)
api_router.include_router(staff_router)

api_router.include_router(auth_router)
api_router.include_router(identity_router)
api_router.include_router(entitlements_router)
api_router.include_router(billing_router)
api_router.include_router(workspace_router)
api_router.include_router(platform_router)
api_router.include_router(lifecycle_router)
api_router.include_router(support_router)
api_router.include_router(catalog_router)
api_router.include_router(conversations_router)
api_router.include_router(tickets_router)
api_router.include_router(customer_router)
api_router.include_router(agent_router)
api_router.include_router(sale_ai_router)
api_router.include_router(assistant_router)

agency_router = APIRouter()
agency_router.include_router(catalog_router)
agency_router.include_router(customer_router)
agency_router.include_router(conversations_router)
agency_router.include_router(assistant_router)

__all__ = ["api_router"]
