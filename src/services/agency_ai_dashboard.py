"""Agency-admin projections of durable AI evidence, never decrypted payloads."""
from fastapi import HTTPException

from src.core.tenant_context import current_tenant
from src.services import entitlement_service as entitlements
from src.services import workspace_service as workspace


def authorize(c):
    row = workspace.member(c)
    if row['role'] not in ('OWNER', 'ADMIN'):
        raise HTTPException(403, 'AI_ADMINISTRATION_REQUIRED')
    return current_tenant().tenant_id


def feature_sql():
    return "CASE WHEN o.prompt_version='customer-chatbot-v1' THEN 'CHATBOT' WHEN o.prompt_version='sales-legacy-v1' THEN 'LIVE' WHEN o.prompt_version='sales-manual-v1' THEN 'MANUAL' ELSE 'ANALYSIS' END"


def overview(c, days):
    tenant = authorize(c)
    view = workspace.usage_view(c)
    totals = c.execute(
        "SELECT count(*) AS operations,count(*) FILTER(WHERE state='COMMITTED') AS completed,"
        "count(*) FILTER(WHERE state='RELEASED') AS released,"
        "count(*) FILTER(WHERE state IN ('RESERVED','UNKNOWN')) AS pending,"
        "coalesce(sum(actions) FILTER(WHERE state='COMMITTED'),0) AS credits "
        "FROM usage_operations WHERE tenant_id=%s AND created_at>=(((clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date-(%s-1))::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')",
        (tenant, days),
    ).fetchone()
    daily = c.execute(
        "WITH calendar AS (SELECT generate_series((clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date-"
        "(%s-1), (clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date,interval '1 day')::date AS day) "
        "SELECT d.day,count(o.id) AS operations,coalesce(sum(o.actions) FILTER(WHERE o.state='COMMITTED'),0) AS credits "
        "FROM calendar d LEFT JOIN usage_operations o ON o.tenant_id=%s "
        "AND (o.created_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date=d.day GROUP BY d.day ORDER BY d.day",
        (days, tenant),
    ).fetchall()
    breakdown = c.execute(
        'SELECT ' + feature_sql() + " AS feature,count(*) AS operations,"
        "coalesce(sum(o.actions) FILTER(WHERE o.state='COMMITTED'),0) AS credits "
        "FROM usage_operations o WHERE o.tenant_id=%s AND o.created_at>=(((clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date-(%s-1))::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh') "
        "GROUP BY feature ORDER BY credits DESC,feature", (tenant, days),
    ).fetchall()
    actors = c.execute(
        "SELECT o.actor_kind,o.actor_id,coalesce(s.username,CASE WHEN o.actor_kind='API' THEN 'API' ELSE 'Thành viên' END) AS name,"
        "count(*) AS operations,coalesce(sum(o.actions) FILTER(WHERE o.state='COMMITTED'),0) AS credits "
        "FROM usage_operations o LEFT JOIN memberships m ON m.tenant_id=o.tenant_id AND m.user_id::text=o.actor_id "
        "LEFT JOIN sales s ON s.id=m.legacy_sale_id WHERE o.tenant_id=%s "
        "AND o.created_at>=(((clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date-(%s-1))::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh') "
        "GROUP BY o.actor_kind,o.actor_id,s.username ORDER BY credits DESC,o.actor_id LIMIT 20", (tenant, days),
    ).fetchall()
    revocations = c.execute("SELECT to_regclass('usage_grant_revocations') AS present").fetchone()['present']
    grants = c.execute(
        "SELECT g.id,g.kind,g.actions,g.starts_at,g.expires_at,"
        "coalesce(sum(e.actions) FILTER(WHERE e.type='COMMIT'),0) AS used,"
        "g.actions-coalesce(sum(CASE e.type WHEN 'RESERVE' THEN e.actions WHEN 'RELEASE' THEN -e.actions ELSE 0 END),0) AS available "
        "FROM usage_grants g LEFT JOIN usage_credit_entries e ON e.grant_id=g.id WHERE g.tenant_id=%s "
        "AND g.starts_at<=clock_timestamp() AND g.expires_at>clock_timestamp() "
        + ("AND NOT EXISTS(SELECT 1 FROM usage_grant_revocations r WHERE r.grant_id=g.id) " if revocations else '')
        + "GROUP BY g.id ORDER BY g.expires_at LIMIT 100", (tenant,),
    ).fetchall()
    history = c.execute(
        "SELECT p.version,p.enabled,p.automatic_analysis,p.chatbot_enabled,p.preset_version,p.language,p.tone,p.input_character_limit,"
        "p.allowed_project_ids,p.changed_at,coalesce(s.username,'Quản trị viên') AS changed_by "
        "FROM tenant_ai_policy_versions p LEFT JOIN memberships m ON m.tenant_id=p.tenant_id AND m.user_id=p.changed_by "
        "LEFT JOIN sales s ON s.id=m.legacy_sale_id WHERE p.tenant_id=%s ORDER BY p.version DESC LIMIT 20", (tenant,),
    ).fetchall()
    return {
        'days': days, 'timezone': 'Asia/Ho_Chi_Minh', 'server_time': view['server_time'],
        'balance': view['shared'], 'read_reason': view['read_reason'], 'term_ends_at': view['resets_at'],
        'totals': totals, 'daily': daily, 'features': breakdown, 'actors': actors,
        'grants': grants, 'history': history, 'policy': entitlements.agency_policy(c),
        'bounds': workspace.ai_bounds(c),
        'billing_manage': workspace.permissions(workspace.member(c))['billing_manage'],
        'environment': c.execute('SELECT environment FROM tenants WHERE id=%s', (tenant,)).fetchone()['environment'],
    }


def activity(c, days, state=None, feature=None, before=None):
    tenant = authorize(c)
    clauses = ["o.tenant_id=%s", "o.created_at>=(((clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date-(%s-1))::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')"]
    values = [tenant, days]
    if state:
        clauses.append('o.state=%s')
        values.append(state)
    if feature:
        clauses.append('(' + feature_sql() + ')=%s')
        values.append(feature)
    if before:
        anchor = c.execute('SELECT created_at,id FROM usage_operations WHERE tenant_id=%s AND id=%s', (tenant, before)).fetchone()
        if not anchor:
            raise HTTPException(404, 'Activity cursor is unavailable')
        clauses.append('(o.created_at,o.id)<(%s,%s)')
        values.extend([anchor['created_at'], anchor['id']])
    rows = c.execute(
        "SELECT o.id,o.job_id,o.actor_kind,o.conversation_id,o.payer,o.actions,o.state,o.created_at,o.finished_at,"
        + feature_sql() + " AS feature,j.state AS job_state,"
        "coalesce(s.username,CASE WHEN o.actor_kind='API' THEN 'API' ELSE 'Thành viên' END) AS actor_name "
        "FROM usage_operations o JOIN jobs j ON j.id=o.job_id "
        "LEFT JOIN memberships m ON m.tenant_id=o.tenant_id AND m.user_id::text=o.actor_id "
        "LEFT JOIN sales s ON s.id=m.legacy_sale_id WHERE " + ' AND '.join(clauses)
        + ' ORDER BY o.created_at DESC,o.id DESC LIMIT 31', values,
    ).fetchall()
    return {'items': rows[:30], 'next_cursor': rows[29]['id'] if len(rows) > 30 else None}


def detail(c, identifier):
    tenant = authorize(c)
    row = c.execute(
        "SELECT o.id,o.job_id,o.conversation_id,o.payer,o.actions,o.state,o.created_at,o.finished_at,"
        "o.input_revision,o.inventory_version,o.agency_policy_version,o.platform_policy_version,o.model_version,"
        "o.prompt_version,o.trigger_kind,j.state AS job_state,j.error_code "
        "FROM usage_operations o JOIN jobs j ON j.id=o.job_id WHERE o.tenant_id=%s AND o.id=%s", (tenant, identifier),
    ).fetchone()
    if not row:
        raise HTTPException(404, 'AI activity is unavailable')
    attempts = c.execute(
        "SELECT p.state,p.input_tokens,p.output_tokens,p.cached_tokens,p.currency,p.actual_cost_microunits,p.cost_coverage,"
        "p.dispatched_at,p.finished_at,t.id AS trace_id FROM provider_cost_attempts p "
        "JOIN ai_quota_attempts a ON a.id=p.id AND a.tenant_id=p.tenant_id "
        "LEFT JOIN ai_traces t ON t.id=a.trace_id AND t.tenant_id=p.tenant_id "
        "WHERE p.tenant_id=%s AND p.job_id=%s ORDER BY p.dispatched_at LIMIT 500",
        (tenant, row['job_id']),
    ).fetchall()
    from src.core.database import audit
    audit(c, None, current_tenant().actor_id, 'AGENCY_AI_ACTIVITY_VIEWED', {'operation_id': str(identifier)})
    return {'operation': row, 'attempts': attempts}
