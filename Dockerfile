FROM python:3.12-slim AS runtime-deps

WORKDIR /app
ENV PYTHONPATH=/app

COPY requirements.txt .
RUN pip install --no-cache-dir --timeout 180 --retries 5 -r requirements.txt

FROM runtime-deps AS checks-deps
COPY requirements-checks.txt .
COPY sale_ai/requirements.txt sale_ai/requirements.txt
RUN pip install --no-cache-dir --timeout 180 --retries 5 -r requirements-checks.txt

FROM python:3.12-slim AS runtime

WORKDIR /app

ENV PYTHONPATH=/app

COPY --from=runtime-deps /usr/local /usr/local

ENV HM_PAYMENT_DEMO_DB=/data/chroma/payment-demo.sqlite3

COPY src ./src
COPY web/lib/subscription-plans.json ./src/core/subscription-plans.json
COPY ai_ops ./ai_ops

RUN useradd --create-home hm && mkdir -p /data/chroma && chown -R hm:hm /data
USER hm

EXPOSE 8000

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers"]

FROM python:3.12-slim AS checks
WORKDIR /app
ENV PYTHONPATH=/app
COPY --from=checks-deps /usr/local /usr/local
COPY src ./src
COPY web/lib/subscription-plans.json ./src/core/subscription-plans.json
COPY tests ./tests
COPY eval ./eval
COPY sale_ai ./sale_ai
COPY ai_ops ./ai_ops
COPY scripts ./scripts
