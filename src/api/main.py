import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ai_ops import runtime
from src.api.routes import agency_router, api_router
from src.api.routes.api_credentials import machine_router
from src.api.routes.payment_demo import router as payment_demo_router
from src.api.routes.public_v1 import router as commercial_router
from src.core.config import settings
from src.core.database import db
from src.core.pii import mask_pii
from src.core.security import client_ip, limit
from src.core.tenant_context import tenant_scope
from src.services.public_tenant_service import resolve_public_request
from src.services.staff_access import session_actor
from src.services.tenant_service import browser_context

runtime.configure(db_factory=db, masker=mask_pii, service='main-api')

log = logging.getLogger("homematch.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info(f"Starting {settings.app_name} in {settings.app_env} mode")
    try:
        from src.services.event_hub import event_hub
        event_hub.set_loop(asyncio.get_running_loop())
    except Exception as exc:
        log.warning("event_loop_binding_failed error_category=%s", type(exc).__name__)
    yield
    log.info("Shutting down...")


app = FastAPI(
    title="HomeMatch API",
    description="HomeMatch Sale Consultation & Matching Workspace",
    version="1.1.0-dev.6",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


def check_access(request):
    from src.services.offboarding_service import require_request_access

    with db() as c:
        require_request_access(c, request)


@app.middleware("http")
async def guard(request: Request, call_next):
    try:
        # Reject exhausted IP allowances before any credential-triggered DB work.
        if request.url.path != "/health":
            ip = client_ip(request)
            limiter = limit
            if request.url.path == '/api/payment-demo' or request.url.path.startswith('/api/payment-demo/'):
                from src.services.payment_demo_service import limit_requests
                limiter = limit_requests
            await asyncio.to_thread(limiter, f"ip:{ip}", 240)
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                await asyncio.to_thread(limiter, f"ip-write:{ip}", 60)
        if path_is_machine := request.url.path.startswith(('/api/v1/service/', '/api/public/v1/')):
            if request.headers.get('origin') or request.headers.get('sec-fetch-site'):
                raise HTTPException(403, 'Use machine credentials from your backend')
        if not path_is_machine and request.headers.get('authorization','').startswith(('Bearer hm_sbx_','Bearer hm_live_')):
            raise HTTPException(403, 'Machine credentials require service routes')
        # A DEV credential must never be combined with customer cookies to enter a business flow.
        path = request.url.path
        if not path_is_machine and request.cookies.get('hm_sale') and path.startswith(('/api/hm/','/api/v1/')):
            suffix = path.split('/',3)[3]
            if suffix.startswith('agencies/'):
                suffix = suffix.split('/', 2)[-1]
            if not suffix.startswith(('auth/','dev/ai/','catalog/')) and suffix != 'agent/status':
                def check_dev():
                    with db() as c:
                        try:
                            actor = session_actor(c,request)
                        except HTTPException as exc:
                            if exc.status_code == 401:
                                return
                            raise
                        if actor['role']=='DEV':
                            raise HTTPException(403,'Developer access is limited to AI diagnostics.')
                await asyncio.to_thread(check_dev)
        if not path_is_machine and request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin not in settings.allowed_origins or request.headers.get("x-homematch") != "1":
                raise HTTPException(403, "Nguồn yêu cầu không hợp lệ.")
        if request.method not in ("GET", "HEAD", "OPTIONS") and len(await request.body()) > 64000:
            raise HTTPException(413, "Nội dung quá dài.")
        if settings.tenant_enforcement and path.startswith(('/api/hm/', '/api/v1/')):
            suffix = path.split('/', 3)[3]
            role_hint = (request.headers.get('x-homematch-role') or request.query_params.get('role') or '').upper()
            member_resource = bool(request.cookies.get('hm_sale')) and role_hint != 'CUSTOMER' and (
                suffix.split('/', 1)[0] in {'conversations', 'catalog', 'projects', 'properties'})
            host_public = settings.public_host_routing and (
                suffix.split('/', 1)[0] in {'catalog', 'projects', 'properties', 'customer',
                                           'conversations', 'result', 'feedback', 'capabilities'}) and not member_resource
            if suffix.startswith('agencies/') or host_public:
                if host_public:
                    slug, public_suffix = None, suffix
                else:
                    parts = suffix.split('/', 2)
                    if len(parts)!=3:
                        raise HTTPException(404, 'Agency route is unavailable')
                    slug, public_suffix = parts[1], parts[2]
                def bind_public():
                    with db() as c:
                        return resolve_public_request(c, request, slug, public_suffix)
                verified = await asyncio.to_thread(bind_public)
                with tenant_scope(verified):
                    await asyncio.to_thread(check_access, request)
                    response = await call_next(request)
            elif not suffix.startswith(('auth/', 'dev/ai/', 'platform/', 'service/')) and suffix not in ('agent/status', 'capabilities') and request.cookies.get('hm_sale'):
                def bind_browser():
                    with db() as c:
                        return browser_context(c, request)
                verified = await asyncio.to_thread(bind_browser)
                with tenant_scope(verified):
                    await asyncio.to_thread(check_access, request)
                    response = await call_next(request)
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
    except HTTPException as exc:
        response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    except Exception:
        log.error('request_failed')
        response = JSONResponse(
            {"detail": "Hệ thống tạm thời không khả dụng. Dữ liệu đã lưu được giữ nguyên."}, status_code=503
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path.startswith('/api/payment-demo/orders/') and request.url.path.endswith('/account'):
        messages = {
            'agency_name': 'Tên đại lý cần có từ 1 đến 200 ký tự.',
            'agency_slug': 'Đường dẫn đại lý cần có 3–64 ký tự: chữ thường, số hoặc dấu gạch ngang.',
            'username': 'Tên đăng nhập cần có 3–100 ký tự: chữ, số, dấu chấm, gạch dưới, @ hoặc gạch ngang.',
            'password': 'Mật khẩu cần có từ 12 đến 200 ký tự.',
        }
        fields = list(dict.fromkeys(error['loc'][-1] for error in exc.errors() if error['loc'] and error['loc'][-1] in messages))
        if fields:
            # Never echo validation input: it may contain the password.
            return JSONResponse({'detail': ' '.join(messages[field] for field in fields)}, status_code=422)
    return JSONResponse({"detail": "Thông tin không hợp lệ. Kiểm tra các trường và giới hạn."}, status_code=422)


@app.get("/health")
def health():
    with db() as c:
        c.execute("SELECT 1").fetchone()
    return {"status": "ok", "app": settings.app_name, "env": settings.app_env}


# Mount with /api/hm prefix (used by Next.js frontend and integration tests)
app.include_router(api_router, prefix="/api/hm")
# Also mount with /api/v1 for standard API versioning convention
app.include_router(api_router, prefix="/api/v1")
app.include_router(agency_router, prefix='/api/hm/agencies/{agency_slug}')
app.include_router(agency_router, prefix='/api/v1/agencies/{agency_slug}')

app.include_router(machine_router, prefix='/api/v1/service')

app.include_router(commercial_router, prefix='/api/public/v1')

app.include_router(payment_demo_router)
