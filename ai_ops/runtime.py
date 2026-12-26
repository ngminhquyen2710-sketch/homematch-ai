"""Bounded, best-effort tracing; policy/quota writes are authoritative and fail closed."""

import contextvars
import functools
import hashlib
import hmac
import inspect
import json
import logging
import os
import queue
import re
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ai_ops import langsmith_export

log = logging.getLogger("homematch.ai_ops")
_context = contextvars.ContextVar("ai_trace_context", default=None)
_db_factory = None
_masker = None
_service = "main-api"
_queue = queue.Queue(maxsize=1000)
_worker_lock = threading.Lock()
_worker = None
_counts = {"dropped": 0, "failed": 0, "written": 0}

# Diagnostic payloads use a closed field allowlist. Unknown source fields are never copied.
_FIELDS = set(
    """input output profile previous criteria candidates items properties route_path mode status error
intent guardrail_triggered rejection_reason rule reason category operation node tool model provider attempt
schema_version prompt_version prompt_hash temperature max_output_tokens settings_version deployment
property_type bedrooms min_area min_floor max_floor min_storeys balcony entrance_direction districts
project_ids must_amenities preferences unknown unresolved_hard loan_requested annual_rate_pct months
id unit_id unit_version project_id project_name district price area floor storeys rank score
evidence hard matched tradeoffs criterion source value actual required preference_count
count count_if_removed candidate_count no_match best_matches budget_segments segments
finance result monthly principal notice version requirement_version inventory_version
messages content text role text_length output_type changed_fields generated_rank approved_rank
input_tokens output_tokens cached_tokens usage error_category fingerprint service
phase state items_count candidate_ids selected_ids explain summary fallback_reason latency_ms
search_args search_result tool_calls_made semantic_query semantic_mode match_count
matched_constraints missing_fields constraints clarification_needed suggested_reply advice
topic buyer_intent extraction advice_result extraction_result reason_codes
query filters index_version index_count hash token_usage input_length output_length
prompt_template formula run_id trace_id job_id details stop_reason reason_code criteria_keys
recommendations apartment retrieval semantic_used semantic_error checked_count diversified
priority_score semantic_score total_score match_reasons score_components ranking
""".split()
)
_PRIVATE = set(
    "budget budget_max budget_min cash salary income phone email name username address latitude longitude".split()
)


def configure(db_factory=None, masker=None, service="main-api"):
    global _db_factory, _masker, _service
    # A worker imported by a test must not erase the main API's scoped DB adapter.
    if db_factory is not None:
        _db_factory = db_factory
    if masker is not None:
        _masker = masker
    _service = service


@contextmanager
def connection():
    if _db_factory is not None:
        with _db_factory() as c:
            yield c
    else:
        url = os.getenv("HM_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("AI operations database is not configured")
        url = url.replace("postgresql+psycopg://", "postgresql://")
        with psycopg.connect(url, row_factory=dict_row, connect_timeout=2) as c:
            from src.core.tenant_context import apply_connection_context, current_tenant
            if current_tenant() is not None or os.getenv('HM_TENANT_ENFORCEMENT','false').lower()=='true':
                apply_connection_context(c)
            yield c


def safe_text(value):
    text = str(value)[:8000]
    if _masker:
        text = _masker(text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[EMAIL]", text)
    text = re.sub(r"(?<!\w)(?:\+?84|0)[\d .-]{8,15}\d", "[PHONE]", text)
    text = re.sub(r"(?<!\d)\d{9,12}(?!\d)", "[PRIVATE_NUMBER]", text)
    text = re.sub(r"https?://[^\s]+", "[URL]", text)
    text = re.sub(r"(?i)(?:bearer\s+|(?:sk-|AIza|AQ\.)[\w.-]*)[\w.-]*", "[SECRET]", text)
    text = re.sub(r"(?i)(api[_ -]?key|password|secret|token)\s*[:=]\s*\S+", r"\1=[SECRET]", text)
    # Strip the actual configured secrets even if their vendor format changes.
    for key, secret in os.environ.items():
        if any(part in key.upper() for part in ("KEY", "TOKEN", "SECRET", "PASSWORD")) and len(secret) >= 8:
            text = text.replace(secret, "[SECRET]")
    return text


def sanitize(value, depth=0):
    if depth > 7:
        return "[DEPTH_LIMIT]"
    if isinstance(value, dict):
        return {
            k: "[PRIVATE]"
            if k in _PRIVATE
            else "[FREE_TEXT_OMITTED]"
            if k in ("text", "content", "semantic_query", "suggested_reply", "summary", "explain", "notice")
            else sanitize(v, depth + 1)
            for k, v in list(value.items())[:150]
            if k in _FIELDS or k in _PRIVATE
        }
    if isinstance(value, (list, tuple)):
        return [sanitize(v, depth + 1) for v in value[:50]]
    if isinstance(value, str):
        return safe_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if hasattr(value, "model_dump"):
        return sanitize(value.model_dump(), depth + 1)
    return "[OMITTED]"


def bounded(value):
    try:
        data = sanitize(value)
        if len(json.dumps(data, ensure_ascii=False).encode()) > 32768:
            return {"output": "[PAYLOAD_LIMIT]", "input_length": len(json.dumps(data))}
        return data
    except Exception as exc:
        log.warning('ai_telemetry_sanitization_failed error_category=%s', type(exc).__name__)
        return {"output": "[SANITIZATION_FAILED]"}


def actor_key(identifier):
    # Operator credential is never included in diagnostics. IDs cannot be reversed through the API.
    secret = os.getenv("HM_TELEMETRY_SECRET") or os.getenv("HM_SALE_AI_TOKEN")
    if not secret:
        # Persistent backend config also works in installations without Sale AI.
        from src.core.config import settings

        secret = settings.database_url
    return hmac.new(secret.encode(), identifier.encode(), hashlib.sha256).hexdigest()


def _persist(sql, params):
    try:
        with connection() as c:
            c.execute("SET LOCAL statement_timeout='1500ms'")
            c.execute(sql, params)
        _counts['written'] += 1
    except Exception:
        _counts['failed'] += 1
        log.warning('ai_telemetry_write_failed')


def _writer():
    while True:
        sql, params, task_context = _queue.get()
        try:
            task_context.run(_persist, sql, params)
        finally:
            _queue.task_done()


def emit(sql, params):
    global _worker
    from src.core.tenant_context import current_tenant
    ctx = current_tenant()
    if ctx is not None and ctx.job_id:
        # A queued writer can lose its lease as soon as settlement completes.
        # Persist fenced job spans before returning, without relaxing job RLS.
        _persist(sql, params)
        return
    with _worker_lock:
        if _worker is None:
            _worker = threading.Thread(target=_writer, name="ai-telemetry", daemon=True)
            _worker.start()
    try:
        _queue.put_nowait((sql, params, contextvars.copy_context()))
    except queue.Full:
        _counts["dropped"] += 1


def delivery_status():
    return {**_counts, "pending": _queue.qsize(), "collection": "best_effort"}


def flush(timeout=10):
    deadline = time.monotonic() + timeout
    while _queue.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.02)
    return _queue.unfinished_tasks == 0


def policy(c=None):
    if c is None:
        with connection() as conn:
            return policy(conn)
    row = c.execute("SELECT * FROM ai_runtime_settings WHERE singleton=1").fetchone()
    if not row:
        c.execute("SELECT pg_advisory_xact_lock(108007)")
        c.execute(
            "INSERT INTO ai_runtime_settings(singleton,daily_call_limit) VALUES (1,%s) ON CONFLICT DO NOTHING",
            (max(0, int(os.getenv("HM_DAILY_AI_CALLS", "100"))),),
        )
        row = c.execute("SELECT * FROM ai_runtime_settings WHERE singleton=1").fetchone()
    return dict(row)


class PolicyBlockedError(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__("AI assistance blocked: " + reason)


def available():
    try:
        with connection() as c:
            from src.core.tenant_context import current_tenant
            from src.services import entitlement_service as entitlements
            if current_tenant() and entitlements.enabled(c):
                from src.core.worker_context import worker_operation
                entitlements.require(c,'ANALYSIS',automatic=worker_operation.get()=='copilot')
            row = policy(c)
        return row["assistance_enabled"] and row["daily_call_limit"] > 0
    except PolicyBlockedError:
        return False
    except Exception as exc:
        log.warning('ai_availability_check_failed error_category=%s', type(exc).__name__)
        return False


def has_allowance():
    try:
        with connection() as c:
            from src.core.tenant_context import current_tenant
            from src.services import entitlement_service as entitlements
            if current_tenant() and entitlements.enabled(c):
                from src.core.worker_context import worker_operation
                entitlements.require(c,'ANALYSIS',automatic=worker_operation.get()=='copilot')
            row = policy(c)
            day = c.execute("SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day").fetchone()["day"]
            legacy = c.execute("SELECT calls FROM ai_usage WHERE day=%s", (day,)).fetchone()
            used = c.execute("SELECT count(*) AS n FROM ai_quota_attempts WHERE day=%s", (day,)).fetchone()["n"]
            return row["assistance_enabled"] and used + (legacy["calls"] if legacy else 0) < row["daily_call_limit"]
    except PolicyBlockedError:
        return False
    except Exception as exc:
        log.warning('ai_allowance_check_failed error_category=%s', type(exc).__name__)
        return False


def reserve_attempt(model, service=None, *, provider=None):
    """Consume one attempt before dispatch. Uncertain dispatch is conservatively charged."""
    try:
        with connection() as c:
            decision = None
            from src.core.tenant_context import current_tenant
            ctx = current_tenant()
            if os.getenv('HM_TENANT_ENFORCEMENT','false').lower()=='true' and ctx is None:
                raise PolicyBlockedError('TENANT_AUTHORITY_REQUIRED')
            if ctx is not None:
                if ctx.job_id and not c.execute('SELECT tenant_job_lease_valid(true) AS valid').fetchone()['valid']:
                    raise PolicyBlockedError('JOB_LEASE_UNAVAILABLE')
                from src.core.worker_context import worker_operation
                operation = worker_operation.get()
                required = 'properties:write' if operation=='index_property' else 'search:read' if 'embedding' in model else 'analysis:write'
                from src.services import entitlement_service as entitlements
                centralized=entitlements.enabled(c)
                if centralized:
                    try:
                        capability='INDEX' if operation=='index_property' else 'SEARCH' if 'embedding' in model else 'ANALYSIS'
                        decision=entitlements.require(c,capability,model=model,automatic=operation=='copilot')
                        entitlements.reserve_provider(c,decision)
                    except entitlements.CapabilityDeniedError as exc:
                        raise PolicyBlockedError(exc.reason) from None
                predicate = 'tenant_member_authority_valid()' if ctx.kind=='MEMBER' else 'tenant_api_authority_valid(%s)' if ctx.kind=='API' else 'false'
                if not c.execute('SELECT '+predicate+' AS valid', (required,) if ctx.kind=='API' else None).fetchone()['valid']:
                    raise PolicyBlockedError('AUTHORITY_CHANGED')
                tenant = c.execute('SELECT environment FROM tenants WHERE id=%s',(ctx.tenant_id,)).fetchone()
                if tenant and tenant['environment']=='SANDBOX' and not centralized:
                    reserved = c.execute("UPDATE sandbox_allowances SET used_provider_attempts=used_provider_attempts+1, "
                        "reserved_cost_microunits=reserved_cost_microunits+per_attempt_ceiling_microunits "
                        "WHERE tenant_id=%s AND expires_at>now() AND used_provider_attempts<max_provider_attempts "
                        "AND per_attempt_ceiling_microunits IS NOT NULL "
                        "AND reserved_cost_microunits+per_attempt_ceiling_microunits<=cost_ceiling_microunits RETURNING tenant_id",(ctx.tenant_id,)).fetchone()
                    if not reserved:
                        raise PolicyBlockedError('SANDBOX_BUDGET_UNAVAILABLE')
            c.execute("SELECT pg_advisory_xact_lock(108008)")
            row = policy(c)
            if not row["assistance_enabled"]:
                raise PolicyBlockedError("PAUSED")
            day = c.execute("SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day").fetchone()["day"]
            legacy = c.execute("SELECT calls FROM ai_usage WHERE day=%s", (day,)).fetchone()
            used = c.execute("SELECT count(*) AS n FROM ai_quota_attempts WHERE day=%s", (day,)).fetchone()["n"]
            if used + (legacy["calls"] if legacy else 0) >= row["daily_call_limit"]:
                raise PolicyBlockedError("QUOTA_EXHAUSTED")
            attempt_id = uuid4().hex
            ctx = _context.get()
            c.execute(
                "INSERT INTO ai_quota_attempts(id,day,service,trace_id,model,settings_version,state) "
                "VALUES (%s,%s,%s,%s,%s,%s,'DISPATCHED')",
                (attempt_id, day, service or _service, ctx["trace_id"] if ctx else None, model, row["version"]),
            )
            if decision is not None:
                c.execute('UPDATE ai_quota_attempts SET platform_policy_version=%s,agency_policy_version=%s,entitlement_id=%s,provider_budget_id=%s WHERE id=%s',
                          (decision.platform_version,decision.agency_version,decision.entitlement_id,decision.budget_id,attempt_id))
            from src.services import provider_cost_service as costs
            if costs.enabled(c):
                costs.capture(c,attempt_id,provider,model,decision)
            return attempt_id, row["version"]
    except PolicyBlockedError:
        raise
    except Exception:
        raise PolicyBlockedError("POLICY_UNAVAILABLE") from None


def current_trace():
    ctx = _context.get()
    return ctx["trace_id"] if ctx else None


def traceparent():
    ctx = _context.get()
    return f"00-{ctx['trace_id']}-{ctx['span_id']}-01" if ctx else ""


def collection_allowed():
    """Logging failure cannot change the authoritative provider/credit gate."""
    try:
        from src.core.tenant_context import current_tenant
        if current_tenant() is None:
            return os.getenv('HM_TENANT_ENFORCEMENT','false').lower() != 'true'
        with connection() as c:
            if not c.execute("SELECT to_regclass('ai_log_policies') AS present").fetchone()['present']:
                return True
            row = c.execute('SELECT collection_enabled FROM ai_log_policies WHERE tenant_id=%s',
                            (current_tenant().tenant_id,)).fetchone()
            return row is None or row['collection_enabled']
    except Exception as exc:
        log.warning('ai_collection_check_failed error_category=%s', type(exc).__name__)
        return False


@contextmanager
def span(operation, attributes=None, service=None, conversation_id=None, actor_role="SYSTEM", parent=None):
    service = service or _service
    previous = _context.get()
    root = previous is None
    trace_id = previous["trace_id"] if previous else uuid4().hex
    parent_id = previous["span_id"] if previous else None
    external_root = False
    # Only the authenticated internal bridge supplies an external trace context.
    if root and parent and re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", parent):
        trace_id, parent_id = parent.split("-")[1:3]
        external_root = True
    span_id = uuid4().hex[:16]
    now = datetime.now(UTC)
    start = time.monotonic()
    ctx = {"trace_id": trace_id, "span_id": span_id}
    collect = previous.get('collect', True) if previous else collection_allowed()
    ctx['collect'] = collect
    token = _context.set(ctx)
    ctx['langsmith'] = langsmith_export.begin(
        operation, service, trace_id, span_id, now,
        parent=previous.get('langsmith') if previous else None,
    ) if collect else None
    detail = {"input": attributes or {}, "outcome": "COMPLETED"}
    if root and collect:
        emit(
            "INSERT INTO ai_traces(id,service,operation,conversation_id,actor_role,environment,deployment,started_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET "
            "service=EXCLUDED.service,operation=EXCLUDED.operation,conversation_id=EXCLUDED.conversation_id,"
            "actor_role=EXCLUDED.actor_role,started_at=EXCLUDED.started_at WHERE %s",
            (
                trace_id,
                service,
                operation,
                conversation_id,
                actor_role,
                os.getenv("APP_ENV", "production"),
                os.getenv("RAILWAY_GIT_COMMIT_SHA", os.getenv("HM_DEPLOYMENT_VERSION", "unknown"))[:64],
                now,
                not external_root,
            ),
        )
    try:
        yield detail
    except Exception as exc:
        detail["outcome"] = "MANUAL" if isinstance(exc, PolicyBlockedError) else "ERROR"
        detail["error_category"] = exc.reason if isinstance(exc, PolicyBlockedError) else type(exc).__name__
        raise
    finally:
        duration = (time.monotonic() - start) * 1000
        payload = bounded({k: v for k, v in detail.items() if k != "outcome"})
        langsmith_export.complete(ctx['langsmith'], payload, detail["outcome"], datetime.now(UTC))
        if collect:
            emit(
            "INSERT INTO ai_spans(id,trace_id,parent_id,service,operation,started_at,duration_ms,outcome,attributes) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (span_id, trace_id, parent_id, service, operation, now, duration, detail["outcome"], Jsonb(payload)),
        )
        if root and not external_root and collect:
            emit(
                "UPDATE ai_traces SET finished_at=%s,duration_ms=%s,outcome=%s,error_category=%s,attributes=%s WHERE id=%s",
                (
                    datetime.now(UTC),
                    duration,
                    detail["outcome"],
                    detail.get("error_category"),
                    Jsonb(payload),
                    trace_id,
                ),
            )
        _context.reset(token)


def traced(operation, service=None, public=False):
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            # Do not persist arbitrary argument objects (database connections, credentials, account IDs).
            inputs = [
                x.model_dump() if hasattr(x, "model_dump") else x
                for x in args
                if not isinstance(x, type) and (isinstance(x, (dict, list)) or hasattr(x, "model_dump"))
            ]
            bound = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
            conversation = bound.get("conversation_id")
            with span(
                operation,
                {"input": inputs},
                service=service,
                conversation_id=conversation,
                actor_role="SALE" if "sale_id" in bound or "actor" in bound else "SYSTEM",
            ) as detail:
                result = fn(*args, **kwargs)
                detail["output"] = result
                if isinstance(result, dict):
                    mode = result.get("mode") or result.get("status")
                    if mode in ("MANUAL", "rule"):
                        detail["outcome"] = "MANUAL"
                    elif mode == "GUARDRAIL_REJECTED":
                        detail["outcome"] = "REJECTED"
                    elif result.get("error") or mode in ("DEGRADED", "error"):
                        detail["outcome"] = "ERROR"
                if public and isinstance(result, dict):
                    result = {**result, "_ai_trace_id": current_trace()}
                return result

        return wrapped

    return decorate


def provider_call(fn, *, provider, model, inputs=None, prompt_version="v1", service=None):
    # Regex cannot guarantee anonymous prose; retain structure, versions, lengths and hashes.
    observed_inputs = (
        {"input_length": len(inputs), "hash": hashlib.sha256(inputs.encode()).hexdigest()}
        if isinstance(inputs, str)
        else inputs
    )
    with span(
        "provider." + provider,
        {
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "prompt_hash": hashlib.sha256(str(inputs).encode()).hexdigest(),
            "input": observed_inputs,
        },
        service=service,
    ) as detail:
        attempt_id, version = reserve_attempt(model, service, provider=provider)
        detail["settings_version"] = version
        detail["attempt"] = attempt_id
        try:
            result = fn()
            raw_result = result.get('raw') if isinstance(result,dict) and 'raw' in result else result
            # Receipt persistence precedes parsing; a parser failure still costs
            # provider money. Financial evidence never goes through emit().
            from src.services import provider_cost_service as costs
            input_tokens,output_tokens,_ = costs.normalize_usage(raw_result)
            with connection() as c:
                if costs.enabled(c):
                    costs.settle(c,attempt_id,raw_result)
                c.execute(
                    "UPDATE ai_quota_attempts SET state='SUCCEEDED',finished_at=now(),input_tokens=%s,output_tokens=%s WHERE id=%s",
                    (input_tokens, output_tokens, attempt_id),
                )
            detail["input_tokens"], detail["output_tokens"] = input_tokens, output_tokens
            output = getattr(result, "text", None) or getattr(result, "content", None) or result
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except ValueError:
                    output = {
                        "output_type": "free_text_omitted",
                        "output_length": len(output),
                        "hash": hashlib.sha256(output.encode()).hexdigest(),
                    }
            detail["output"] = output
            return result
        except Exception as exc:
            with connection() as c:
                from src.services import provider_cost_service as costs
                if costs.enabled(c):
                    costs.settle(c,attempt_id,error_category=type(exc).__name__)
                c.execute("UPDATE ai_quota_attempts SET state='FAILED',finished_at=now() WHERE id=%s AND state='DISPATCHED'", (attempt_id,))
            raise


class ObservedModel:
    """Wrap LangChain runnables so each application retry passes the shared gate."""

    def __init__(self, inner, provider, model, *, structured=False, include_raw=False):
        self.inner, self.provider, self.model = inner, provider, model
        self.structured, self.include_raw = structured, include_raw

    def invoke(self, messages, *args, **kwargs):
        inputs = [{"role": getattr(m, "type", "unknown"), "content": getattr(m, "content", "")} for m in messages]
        result = provider_call(
            lambda: self.inner.invoke(messages, *args, **kwargs),
            provider=self.provider,
            model=self.model,
            inputs=inputs,
            service="sale-ai",
        )
        if self.structured and not self.include_raw:
            if result.get('parsing_error'):
                raise result['parsing_error']
            return result['parsed']
        return result

    def bind_tools(self, *args, **kwargs):
        return ObservedModel(self.inner.bind_tools(*args, **kwargs), self.provider, self.model)

    def with_structured_output(self, *args, **kwargs):
        include_raw = kwargs.pop('include_raw',False)
        return ObservedModel(self.inner.with_structured_output(*args, include_raw=True, **kwargs), self.provider, self.model,
                             structured=True, include_raw=include_raw)

    def with_retry(self, **kwargs):
        from langchain_core.runnables import RunnableLambda

        # Policy errors must never be retried as transient provider failures.
        kwargs["retry_if_exception_type"] = (OSError, TimeoutError, ValueError)
        return RunnableLambda(self.invoke).with_retry(**kwargs)


class ObservedGoogle:
    def __init__(self, inner):
        self.inner = inner
        self.models = self

    def __enter__(self):
        self.inner.__enter__()
        return self

    def __exit__(self, *args):
        return self.inner.__exit__(*args)

    def generate_content(self, **kwargs):
        return provider_call(
            lambda: self.inner.models.generate_content(**kwargs),
            provider="gemini",
            model=kwargs["model"],
            inputs=kwargs.get("contents"),
            prompt_version="housing-extract-v1",
            service="main-api",
        )

    def embed_content(self, **kwargs):
        return provider_call(
            lambda: self.inner.models.embed_content(**kwargs),
            provider="gemini-embedding",
            model=kwargs["model"],
            inputs={"input_length": len(kwargs.get("contents", []))},
            service="main-api",
        )


class ObservedGraph:
    def __init__(self, inner, operation, service):
        self.inner, self.operation, self.service = inner, operation, service

    def invoke(self, inputs, *args, **kwargs):
        with span(self.operation, inputs, service=self.service) as detail:
            result = self.inner.invoke(inputs, *args, **kwargs)
            detail["output"] = result
            mode = result.get("mode")
            detail["outcome"] = (
                "REJECTED"
                if mode == "GUARDRAIL_REJECTED"
                else "MANUAL"
                if mode == "MANUAL"
                else "ERROR"
                if mode == "DEGRADED"
                else "COMPLETED"
            )
            return result

    def __getattr__(self, name):
        return getattr(self.inner, name)
