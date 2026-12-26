"""Legacy sales assistance over durable, quota-enforced tenant execution."""
import json

from fastapi import HTTPException

from src.core.config import settings
from src.core.database import db
from src.core.tenant_context import current_tenant
from src.models.public_api import AnalysisRequest
from src.services import job_service as jobs
from src.services import usage_service as usage
from src.services.staff_access import sale_conversation
from src.services.workspace_service import usage_view

PROMPT_VERSION = 'sales-legacy-v1'


def quota(c):
    """Sales receive counters and availability, never configuration/provider keys."""
    view = usage_view(c)
    remaining = view['personal']['available']
    expires = view['resets_at']
    if view['compute_payer']=='INTERNAL' or view['blocking_reason']=='PROVIDER_BUDGET_UNAVAILABLE':
        budget = c.execute("SELECT max_provider_attempts-used_provider_attempts AS remaining,ends_at "
                           "FROM tenant_provider_budgets WHERE payer='INTERNAL' AND starts_at<=now() "
                           "AND ends_at>now() ORDER BY starts_at DESC LIMIT 1").fetchone()
        if budget:
            remaining = budget['remaining'] if remaining is None else min(remaining, budget['remaining'])
            expires = budget['ends_at']
            if view['personal']['cap'] is not None:
                occupied = c.execute("SELECT count(*) AS n FROM usage_operations WHERE actor_scope=%s AND payer='INTERNAL' "
                                     "AND state IN ('RESERVED','UNKNOWN','COMMITTED') AND entitlement_id IN "
                                     "(SELECT id FROM tenant_entitlement_snapshots WHERE kind='INTERNAL' AND ends_at>now())",
                                     ('member:' + str(current_tenant().membership_id),)).fetchone()['n']
                remaining = min(remaining, max(0, view['personal']['cap'] - occupied))
    elif view['shared']:
        remaining = view['shared']['available'] if remaining is None else min(remaining, view['shared']['available'])
    return {'remaining': remaining, 'expires_at': expires, 'blocking_reason': view['blocking_reason']}


def availability():
    """Operational state only; no agency settings or balance in the Sale UI."""
    from src.services import entitlement_service as entitlements
    with db() as c:
        policy = entitlements.agency_policy(c)
        mode = 'OFF' if not policy['enabled'] else 'LIVE' if policy['automatic_analysis'] else 'MANUAL'
        reason = None
        try:
            entitlements.require(c, 'ANALYSIS', automatic=mode == 'LIVE')
        except entitlements.CapabilityDeniedError as exc:
            reason = exc.reason
        if not reason:
            counters = quota(c)
            reason = counters['blocking_reason']
            if counters['remaining'] == 0:
                reason = reason or 'CUSTOMER_CREDITS_EXHAUSTED'
        return {'mode': mode, 'available': reason is None, 'blocking_reason': reason}


def latest_analysis(conversation_id, actor, *, initiate=True, automatic=True):
    from src.api.routes.sale_ai import authorized_snapshot, redact_output

    messages = authorized_snapshot(conversation_id, actor)
    customers = [m['seq'] for m in messages if m['role']=='customer']
    if not customers:
        with db() as c:
            return None, None, quota(c)
    latest = max(customers)
    # A salesperson reply does not create a new customer requirement snapshot.
    messages = [m for m in messages if m['seq']<=latest]
    text = json.dumps(messages, ensure_ascii=False, separators=(',', ':'))
    if len(text)>12000:
        raise HTTPException(422, 'INPUT_LIMIT_EXCEEDED')
    with db(write=True) as c:
        sale_conversation(c, conversation_id, actor['id'], write=True)
        previous = c.execute("SELECT id FROM usage_operations WHERE conversation_id=%s AND input_revision=%s "
                             "AND prompt_version IN ('sales-legacy-v1','sales-manual-v1') ORDER BY created_at DESC LIMIT 1",
                             (conversation_id, latest)).fetchone()
        if previous:
            operation = usage.get(c, previous['id'])
        else:
            if not initiate:
                return latest, None, quota(c)
            policy = c.execute('SELECT version FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
            inventory = c.execute('SELECT inventory_version FROM tenants WHERE id=%s', (current_tenant().tenant_id,)).fetchone()
            if not policy:
                raise HTTPException(403, 'AGENCY_AI_DISABLED')
            request = AnalysisRequest(inquiry_external_id='sales-chat', text=text, input_revision=latest,
                                      inventory_version=inventory['inventory_version'], policy_version=policy['version'])
            prompt = PROMPT_VERSION if automatic else 'sales-manual-v1'
            key = usage.digest({'tenant':str(current_tenant().tenant_id),'conversation':conversation_id,'customer_seq':latest,
                                'workflow':prompt})
            operation = usage.analyze(c, request, key, model_version=settings.commercial_model,
                                      prompt_version=prompt, conversation_id=conversation_id, sales_workflow=True,
                                      automatic_sales=automatic)
        job = jobs.get(c, operation['job_id'])
        result = None if job['error_code']=='STALE_INVENTORY' else operation['result']
        if job['state'] in ('QUEUED','RUNNING','UNKNOWN'):
            advice = {'status':'pending'}
        elif result and result.get('sales_advice'):
            advice = redact_output(result['sales_advice'])
        else:
            advice = {'status':'error','error':'Chưa thể phân tích tin nhắn này. Bạn vẫn có thể tiếp tục tư vấn và tìm nhà thủ công.'}
        return latest, {'advice':advice, 'find':redact_output(result.get('sales_find')) if result else None}, quota(c)


def copilot(conversation_id, actor, *, initiate=True, automatic=True):
    latest, result, counters = latest_analysis(conversation_id, actor, initiate=initiate, automatic=automatic)
    return {'advice':{str(latest):result['advice']} if result else {}, 'quota':counters}


def find(conversation_id, actor, *, automatic=True):
    _, result, counters = latest_analysis(conversation_id, actor, automatic=automatic)
    if result and result['find']:
        return {**result['find'], 'quota':counters}
    if result and result['advice']['status']=='pending':
        return {'loading':True, 'quota':counters}
    return {'error':'Chưa có phân tích nhu cầu. Tiếp tục trao đổi với khách hoặc tìm bằng bộ lọc.', 'quota':counters}
