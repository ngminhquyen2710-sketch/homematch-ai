FROM python:3.12-slim

WORKDIR /app

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

COPY sale_ai/requirements.txt .
RUN pip install --no-cache-dir --timeout 180 --retries 5 -r requirements.txt

COPY sale_ai/ .
COPY ai_ops/ ./ai_ops/
COPY src/ ./src/

RUN mkdir -p /app/data

# Tenant policy and provider accounting are imported lazily on authenticated requests.
# Verify their dependency closure without starting the server or contacting a database.
RUN HM_TENANT_ENFORCEMENT=true python -c "from backend.bridge import app; from src.core.config import settings; from src.services import entitlement_service, identity_service, job_service, usage_service, provider_cost_service; assert settings.tenant_enforcement"

EXPOSE 8100

CMD ["sh", "-c", "exec uvicorn backend.bridge:app --host 0.0.0.0 --port ${PORT:-8100}"]
