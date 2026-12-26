"""Legacy post-commit refresh; tenant indexing uses transactional durable jobs."""
import json
import logging
from urllib.request import Request, urlopen

from src.core.config import settings
from src.core.worker_context import sign_worker_context

log = logging.getLogger(__name__)


def call_index_worker(operation, payload):
    from ai_ops import runtime
    if not settings.sale_ai_token:
        raise RuntimeError("Index worker is not configured")
    authority_headers = {}
    if settings.tenant_enforcement:
        authority_headers['X-HomeMatch-Authority'] = sign_worker_context(settings.sale_ai_token, operation, payload)
    request = Request(
        settings.sale_ai_url.rstrip("/") + "/api/ai/" + operation,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Sale-AI-Token": settings.sale_ai_token,
                 "traceparent": runtime.traceparent(), **authority_headers},
        method="POST",
    )
    with urlopen(request, timeout=90) as response:
        return json.loads(response.read(200_001))


def refresh_property_index(identifier):
    if settings.tenant_enforcement:
        return
    if not settings.sale_ai_token:
        return
    try:
        call_index_worker("index_property", {"property_id": identifier})
    except Exception:
        # Never expose request headers, provider errors or descriptions.
        log.warning("property_index_refresh_failed")
