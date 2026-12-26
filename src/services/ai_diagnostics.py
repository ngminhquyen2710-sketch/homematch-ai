"""Read-only developer queries and business-owner policy management."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from ai_ops import runtime
from src.core.config import settings
from src.core.database import audit, db


def settings_view(c):
    row = runtime.policy(c)
    return {
        "settings": {k: row[k] for k in ("assistance_enabled", "daily_call_limit", "version", "updated_at")},
        "quota_timezone": "Asia/Ho_Chi_Minh",
        "operator_ceiling": settings.ai_daily_ceiling,
    }


def save_settings(c, body, actor):
    from src.core.tenant_context import current_tenant
    if current_tenant() is not None:
        raise HTTPException(403,'Global AI settings require the platform control plane')
    c.execute("SELECT pg_advisory_xact_lock(108008)")
    previous = runtime.policy(c)
    if previous["version"] != body.version:
        raise HTTPException(409, "Cài đặt đã thay đổi. Tải lại để so sánh trước khi lưu.")
    if body.daily_call_limit > settings.ai_daily_ceiling:
        raise HTTPException(422, "Giới hạn vượt mức cho phép của hệ thống.")
    c.execute(
        "UPDATE ai_runtime_settings SET assistance_enabled=%s,daily_call_limit=%s,version=version+1,"
        "updated_by=%s,updated_at=now() WHERE singleton=1",
        (body.assistance_enabled, body.daily_call_limit, actor["id"]),
    )
    audit(
        c,
        None,
        actor["id"],
        "AI_SETTINGS_CHANGED",
        {
            "previous": {k: previous[k] for k in ("assistance_enabled", "daily_call_limit", "version")},
            "current": body.model_dump(),
        },
    )
    return settings_view(c)


def history(c):
    return {
        "items": c.execute(
            "SELECT id,actor,detail,created_at FROM audit_events WHERE action='AI_SETTINGS_CHANGED' "
            "ORDER BY id DESC LIMIT 50"
        ).fetchall()
    }


def usage(c):
    from src.core.tenant_context import current_tenant
    ctx=current_tenant()
    day = c.execute("SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day").fetchone()["day"]
    legacy = c.execute("SELECT calls FROM ai_usage WHERE day=%s", (day,)).fetchone() if ctx is None else None
    counts = c.execute(
        "SELECT count(*) AS attempts,count(*) FILTER (WHERE state='SUCCEEDED') AS succeeded,"
        "count(*) FILTER (WHERE state='FAILED') AS failed,count(*) FILTER (WHERE state IN ('DISPATCHED','UNKNOWN')) AS uncertain "
        "FROM ai_quota_attempts WHERE day=%s" + (' AND tenant_id=%s' if ctx else ''),
        (day,ctx.tenant_id) if ctx else (day,),
    ).fetchone()
    limit = runtime.policy(c)
    legacy_count = legacy["calls"] if legacy else 0
    return {
        **counts,
        "day": day,
        "legacy_reserved": legacy_count,
        "remaining": max(0, limit["daily_call_limit"] - counts["attempts"] - legacy_count),
        "reset_at": c.execute(
            "SELECT ((now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date+1)::timestamp "
            "AT TIME ZONE 'Asia/Ho_Chi_Minh' AS reset"
        ).fetchone()["reset"],
    }


def interval(from_time=None, to_time=None):
    end = to_time or datetime.now(UTC)
    start = from_time or end - timedelta(days=7)
    if start.tzinfo is None or end.tzinfo is None or start >= end or end - start > timedelta(days=90):
        raise HTTPException(422, "Use timezone-aware dates spanning at most 90 days.")
    return start, end


def trace_filter(start, end, service="", outcome="", model="", trace_id="", environment="", cursor=None, tenant_scoped=False):
    where = "t.started_at >= %s AND t.started_at < %s AND t.environment=%s"
    params = [start, end, environment or settings.app_env]
    for field, value in (("service", service), ("outcome", outcome), ("id", trace_id)):
        if value:
            where += " AND t." + field + "=%s"
            params.append(value)
    if model:
        where += " AND EXISTS (SELECT 1 FROM ai_quota_attempts a WHERE a.trace_id=t.id AND a.model=%s" + (" AND a.tenant_id=t.tenant_id" if tenant_scoped else "") + ")"
        params.append(model)
    if cursor:
        parts = cursor.split("|", 1)
        try:
            timestamp = datetime.fromisoformat(parts[0])
            if timestamp.tzinfo is None or len(parts[1]) > 64:
                raise ValueError()
        except (ValueError, IndexError):
            raise HTTPException(422, "Invalid cursor") from None
        where += " AND (t.started_at,t.id)<(%s,%s)"
        params.extend((timestamp, parts[1]))
    return where, params


def traces(c, start, end, limit=50, **filters):
    scope = c.execute("SELECT current_setting('app.tenant_id',true) AS tenant").fetchone()['tenant']
    where, params = trace_filter(start, end, tenant_scoped=bool(scope), **filters)
    rows = c.execute(
        "SELECT t.*, (SELECT count(*) FROM ai_spans s WHERE s.trace_id=t.id) AS span_count,"
        "(SELECT count(*) FROM ai_quota_attempts a WHERE a.trace_id=t.id" + (" AND a.tenant_id=t.tenant_id" if scope else "") + ") AS provider_attempts "
        "FROM ai_traces t WHERE " + where + " ORDER BY t.started_at DESC,t.id DESC LIMIT %s",
        (*params, limit + 1),
    ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    for row in rows:
        row['attributes'] = runtime.bounded(row['attributes'])
    return {
        "items": rows,
        "next_cursor": f"{rows[-1]['started_at'].isoformat()}|{rows[-1]['id']}" if more else None,
        "freshness": datetime.now(UTC),
        "collection": runtime.delivery_status(),
    }


def trace_detail(c, trace_id, span_offset=0):
    scope = c.execute("SELECT current_setting('app.tenant_id',true) AS tenant").fetchone()['tenant']
    row = c.execute("SELECT * FROM ai_traces WHERE id=%s AND environment=%s", (trace_id, settings.app_env)).fetchone()
    if not row:
        raise HTTPException(404, "Trace unavailable")
    row['attributes'] = runtime.bounded(row['attributes'])
    spans = c.execute('SELECT * FROM ai_spans WHERE trace_id=%s ORDER BY started_at,id LIMIT 501 OFFSET %s', (trace_id,span_offset)).fetchall()
    for item in spans:
        item['attributes'] = runtime.bounded(item['attributes'])
    return {
        "trace": row,
        "spans": spans[:500],
        "spans_truncated": len(spans)>500,
        "attempts": c.execute(
            "SELECT * FROM ai_quota_attempts WHERE trace_id=%s" + (" AND tenant_id=%s" if scope else "") + " ORDER BY started_at LIMIT 500",
            (trace_id,scope) if scope else (trace_id,)
        ).fetchall(),
        "events": c.execute(
            "SELECT * FROM ai_product_events WHERE trace_id=%s ORDER BY received_at LIMIT 100", (trace_id,)
        ).fetchall(),
        "feedback": c.execute(
            "SELECT * FROM ai_output_feedback WHERE target_type='TRACE' AND target_id=%s ORDER BY updated_at DESC LIMIT 100",
            (trace_id,),
        ).fetchall(),
        "receipts": c.execute(
            "SELECT p.id,p.job_id,p.payer,p.currency,p.state,p.input_tokens,p.output_tokens,p.cached_tokens,"
            "p.cost_coverage,p.actual_cost_microunits,p.ceiling_exceeded,p.error_category,p.price_id "
            "FROM provider_cost_attempts p JOIN ai_quota_attempts a ON a.id=p.id AND a.tenant_id=p.tenant_id "
            "WHERE a.trace_id=%s AND p.tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid LIMIT 500",
            (trace_id,)
        ).fetchall() if scope else [],
    }


def rate(n, total):
    return {"value": n / total if total else None, "numerator": n, "denominator": total}


def overview(c, start, end, **filters):
    scope = c.execute("SELECT current_setting('app.tenant_id',true) AS tenant").fetchone()['tenant']
    where, params = trace_filter(start, end, tenant_scoped=bool(scope), **filters)
    counts = c.execute(
        "SELECT count(*) AS runs,count(*) FILTER (WHERE outcome IN ('COMPLETED','ERROR','MANUAL','REJECTED')) AS terminal,"
        "count(*) FILTER (WHERE outcome='ERROR') AS errors,count(*) FILTER (WHERE outcome='MANUAL') AS manual,"
        "count(*) FILTER (WHERE outcome='REJECTED') AS rejected,"
        "count(*) FILTER (WHERE outcome IN ('RUNNING','INCOMPLETE')) AS incomplete,"
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,"
        "percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms "
        "FROM ai_traces t WHERE " + where,
        params,
    ).fetchone()
    attempts = c.execute(
        "SELECT count(*) AS attempts,count(*) FILTER (WHERE a.state='FAILED') AS failed,"
        "sum(a.input_tokens) AS input_tokens,sum(a.output_tokens) AS output_tokens,"
        "count(*) FILTER (WHERE a.input_tokens IS NOT NULL) AS token_coverage "
        "FROM ai_quota_attempts a JOIN ai_traces t ON t.id=a.trace_id " + ("AND a.tenant_id=t.tenant_id " if scope else "") + "WHERE " + where,
        params,
    ).fetchone()
    # Product analytics have a separate cohort; service/model filters do not mislabel unmatched events.
    events = c.execute(
        "SELECT name,count(*) AS n FROM ai_product_events WHERE received_at>=%s AND received_at<%s "
        "GROUP BY name ORDER BY name",
        (start, end),
    ).fetchall()
    event_counts = {r["name"]: r["n"] for r in events}
    clicks = c.execute(
        "SELECT count(DISTINCT (e.publication_id,e.unit_id,e.page_view_id,e.actor_key)) AS n "
        "FROM ai_product_events e WHERE e.name='recommendation_clicked' AND e.received_at>=%s AND e.received_at<%s "
        "AND EXISTS (SELECT 1 FROM ai_product_events i WHERE i.name='recommendation_impression' "
        "AND i.publication_id=e.publication_id AND i.unit_id=e.unit_id AND i.page_view_id=e.page_view_id "
        "AND i.actor_key=e.actor_key AND i.received_at>=%s AND i.received_at<%s)",
        (start, end, start, end),
    ).fetchone()["n"]
    votes = c.execute(
        "SELECT count(*) AS rated,count(*) FILTER (WHERE helpful) AS helpful "
        "FROM ai_output_feedback WHERE updated_at>=%s AND updated_at<%s",
        (start, end),
    ).fetchone()
    trend = c.execute(
        "SELECT (t.started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day,count(*) AS runs,"
        "count(*) FILTER (WHERE outcome='ERROR') AS errors FROM ai_traces t WHERE "
        + where
        + " GROUP BY day ORDER BY day",
        params,
    ).fetchall()
    return {
        "counts": counts,
        "attempts": attempts,
        "events": events,
        "trend": trend,
        "from": start,
        "to": end,
        "metrics": {
            "error_rate": rate(counts["errors"], counts["terminal"]),
            "fallback_rate": rate(counts["manual"], counts["terminal"]),
            "provider_failure_rate": rate(attempts["failed"], attempts["attempts"]),
            "helpfulness": rate(votes["helpful"], votes["rated"]),
            "recommendation_ctr": rate(clicks, event_counts.get("recommendation_impression", 0)),
        },
        "product_cohort": "Selected agency events in this interval; separate from trace filters." if scope else "All product events in this installation and interval; separate from trace filters.",
        "estimated_cost": None,
        "cost_coverage": 0,
        "collection": runtime.delivery_status(),
        "freshness": datetime.now(UTC),
    }


def owner_summary(c):
    start, end = interval()
    summary = overview(c, start, end)
    row = runtime.policy(c)
    today = usage(c)
    status = "PAUSED" if not row["assistance_enabled"] else "QUOTA_EXHAUSTED" if not today["remaining"] else "UNKNOWN"
    services = c.execute(
        "SELECT DISTINCT ON (service) service,outcome,error_category,finished_at "
        "FROM ai_traces WHERE environment=%s ORDER BY service,started_at DESC",
        (settings.app_env,),
    ).fetchall()
    return {
        "usage": today,
        "status": status,
        "services": services,
        "trend": summary["trend"],
        "counts": summary["counts"],
        "freshness": summary["freshness"],
        "notice": "Service status reflects recorded runs, not a live provider health check.",
    }


def events(c, start, end, limit=50, offset=0):
    return {
        "items": c.execute(
            "SELECT * FROM ai_product_events WHERE received_at>=%s AND received_at<%s "
            "ORDER BY received_at DESC,id DESC LIMIT %s OFFSET %s",
            (start, end, limit, offset),
        ).fetchall()
    }


def feedback(c, start, end, limit=50, offset=0):
    return {
        "items": c.execute(
            "SELECT * FROM ai_output_feedback WHERE updated_at>=%s AND updated_at<%s "
            "ORDER BY updated_at DESC,id DESC LIMIT %s OFFSET %s",
            (start, end, limit, offset),
        ).fetchall()
    }


def errors(c, start, end):
    return {
        "items": c.execute(
            "SELECT service,operation,error_category,deployment,count(*) AS occurrences,"
            "min(started_at) AS first_seen,max(started_at) AS last_seen,min(id) AS example_trace "
            "FROM ai_traces WHERE started_at>=%s AND started_at<%s AND environment=%s AND outcome='ERROR' "
            "GROUP BY service,operation,error_category,deployment ORDER BY occurrences DESC LIMIT 100",
            (start, end, settings.app_env),
        ).fetchall()
    }


def export_data(c, body):
    start, end = interval(body.from_time, body.to_time)
    if body.dataset == "traces":
        rows = traces(c, start, end, limit=10000)["items"]
    elif body.dataset == "events":
        rows = events(c, start, end, limit=10000)["items"]
    else:
        rows = feedback(c, start, end, limit=10000)["items"]
    if body.format == "jsonl":
        metadata = {
            "schema_version": 1,
            "from": start,
            "to": end,
            "generated_at": datetime.now(UTC),
            "dataset": body.dataset,
            "timezone": "UTC",
            "row_limit": 10000,
            "possibly_truncated": len(rows) == 10000,
        }
        return "\n".join(
            json.dumps(r, default=str, ensure_ascii=False) for r in [metadata, *rows]
        ), "application/x-ndjson"
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            safe = {}
            for k, v in row.items():
                text = (
                    json.dumps(v, default=str, ensure_ascii=False)
                    if isinstance(v, (list, dict))
                    else str(v)
                    if v is not None
                    else ""
                )
                safe[k] = "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else text
            writer.writerow(safe)
    return out.getvalue(), "text/csv"


def access(c, actor, action, target=""):
    scope = c.execute("SELECT current_setting('app.tenant_id',true) AS tenant").fetchone()['tenant']
    if scope:
        target = f'{scope}:{target}'
    c.execute(
        "INSERT INTO ai_diagnostic_access(actor_id,action,target) VALUES (%s,%s,%s)",
        (actor["id"], action, target[:128]),
    )


def record_product(
    c,
    name,
    actor,
    conversation_id=None,
    trace_id=None,
    publication_id=None,
    unit_id=None,
    page_view_id=None,
    rank=None,
    event_id=None,
    properties=None,
    source="SERVER",
    occurred_at=None,
):
    event_id = event_id or uuid4().hex
    identity = actor.get("id") or actor.get("sale_id") or actor.get("session_id") or "system"
    key = runtime.actor_key(identity)
    dedup = event_id
    if source == "CLIENT":
        dedup = f"{name}:{key}:{publication_id or trace_id}:{unit_id}:{page_view_id}"
    c.execute(
        "INSERT INTO ai_product_events(id,name,source,actor_key,actor_role,conversation_id,trace_id,publication_id,"
        "unit_id,page_view_id,displayed_rank,properties,dedup_key,occurred_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,COALESCE(%s,now())) ON CONFLICT DO NOTHING",
        (
            event_id,
            name,
            source,
            key,
            actor.get("role", "SYSTEM"),
            conversation_id,
            trace_id,
            publication_id,
            unit_id,
            page_view_id,
            rank,
            Jsonb(runtime.bounded(properties or {})),
            dedup,
            occurred_at,
        ),
    )


def maintenance():
    if settings.tenant_enforcement:
        raise RuntimeError('Use scoped AI log expiry or the lifecycle worker in tenant deployments')
    with db() as c:
        expired = c.execute(
            "UPDATE ai_spans SET attributes='{}' WHERE started_at<now()-interval '14 days' AND attributes<>'{}'"
        )
        payloads = expired.rowcount
        c.execute("UPDATE ai_traces SET attributes='{}' WHERE started_at<now()-interval '14 days'")
        c.execute(
            "UPDATE ai_traces SET outcome='INCOMPLETE',error_category='ABANDONED' WHERE outcome='RUNNING' AND started_at<now()-interval '15 minutes'"
        )
        c.execute(
            "UPDATE ai_quota_attempts SET state='UNKNOWN' WHERE state='DISPATCHED' AND started_at<now()-interval '15 minutes'"
        )
        for table, column in (
            ("ai_product_events", "received_at"),
            ("ai_feedback_history", "created_at"),
            ("ai_output_feedback", "updated_at"),
            ("ai_release_lineage", "created_at"),
            ("ai_traces", "started_at"),
        ):
            c.execute(f"DELETE FROM {table} WHERE {column}<now()-interval '90 days'")
        c.execute("DELETE FROM ai_diagnostic_access WHERE created_at<now()-interval '365 days'")
    return {"payloads_expired": payloads}
