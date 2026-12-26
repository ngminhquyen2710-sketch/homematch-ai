"""One restrictive decision for administration, computation and provider ceilings."""
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException

from src.core.tenant_context import current_tenant


class CapabilityDeniedError(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Decision:
    capability: str
    mode: str
    platform_version: int | None = None
    agency_version: int | None = None
    entitlement_id: object = None
    budget_id: object = None
    input_limit: int = 0


def enabled(c):
    return bool(c.execute("SELECT to_regclass('tenant_entitlement_snapshots') AS name").fetchone()['name'])


def require(c, capability, *, model=None, input_characters=0, automatic=False, check_budget=True):
    ctx = current_tenant()
    if not ctx or ctx.kind not in ('MEMBER', 'API'):
        raise CapabilityDeniedError('AUTHORITY_REQUIRED')
    scope = {'ANALYSIS':'analysis:write', 'SEARCH':'search:read', 'INDEX':'properties:write',
             'LISTINGS':'properties:write'}.get(capability)
    predicate = 'tenant_member_authority_valid()' if ctx.kind == 'MEMBER' else 'tenant_api_authority_valid(%s)'
    if not c.execute('SELECT '+predicate+' AS valid', (scope,) if ctx.kind == 'API' else None).fetchone()['valid']:
        raise CapabilityDeniedError('AUTHORITY_CHANGED')
    if ctx.kind == 'MEMBER':
        member = c.execute('SELECT role,sales_capability,personal_action_cap FROM memberships WHERE id=%s', (ctx.membership_id,)).fetchone()
        if capability in ('ANALYSIS', 'SEARCH') and not member['sales_capability']:
            raise CapabilityDeniedError('SALES_CAPABILITY_REQUIRED')
        if capability in ('INDEX', 'LISTINGS', 'MEMBERSHIPS', 'API_KEYS') and member['role'] not in ('OWNER', 'ADMIN'):
            raise CapabilityDeniedError('ADMINISTRATION_REQUIRED')
    elif capability in ('MEMBERSHIPS', 'API_KEYS'):
        raise CapabilityDeniedError('ADMINISTRATION_REQUIRED')
    tenant = c.execute('SELECT environment,state FROM tenants WHERE id=%s', (ctx.tenant_id,)).fetchone()
    if not tenant or (tenant['state'] != 'ACTIVE' and not (tenant['state']=='PROVISIONING' and capability in ('LISTINGS','MEMBERSHIPS','API_KEYS','READ','INDEX'))):
        raise CapabilityDeniedError('TENANT_UNAVAILABLE')
    if capability in ('LISTINGS', 'MEMBERSHIPS', 'API_KEYS'):
        capacity = c.execute('SELECT tenant_capacity(%s) AS capacity', (capability,)).fetchone()['capacity']
        if capacity is None:
            raise CapabilityDeniedError('SETUP_OR_TERM_REQUIRED')
        return Decision(capability, 'ADMINISTRATION')
    if capability not in ('ANALYSIS', 'INDEX', 'SEARCH', 'READ'):
        raise CapabilityDeniedError('UNSUPPORTED_CAPABILITY')
    now = c.execute('SELECT clock_timestamp() AS now').fetchone()['now']
    snapshots = c.execute('SELECT * FROM tenant_entitlement_snapshots WHERE access_until>%s ORDER BY starts_at DESC', (now,)).fetchall()
    snapshots = [row for row in snapshots if row['starts_at'] <= now and (row['source'] != 'SYNTHETIC' or tenant['environment'] == 'SANDBOX')]
    internal_valid = False
    if any(row['source'] == 'INTERNAL' for row in snapshots):
        internal_valid = c.execute('SELECT internal_ai_access_valid() AS valid').fetchone()['valid']
        snapshots = [row for row in snapshots if row['source'] != 'INTERNAL' or internal_valid]
    if capability == 'READ':
        if not snapshots:
            raise CapabilityDeniedError('ACCESS_WINDOW_EXPIRED')
        return Decision(capability, 'READ')
    policy = c.execute('SELECT p.* FROM platform_ai_policy_versions p JOIN platform_ai_policy_current current ON current.version=p.version').fetchone()
    agency = c.execute('SELECT * FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
    ceiling = c.execute('SELECT assistance_enabled,daily_call_limit FROM ai_runtime_settings WHERE singleton=1').fetchone()
    if not ceiling or not ceiling['assistance_enabled'] or ceiling['daily_call_limit'] <= 0:
        raise CapabilityDeniedError('PLATFORM_PAUSED')
    if not policy or (policy['provenance'] == 'SYNTHETIC' and tenant['environment'] != 'SANDBOX'):
        raise CapabilityDeniedError('APPROVED_PLATFORM_POLICY_REQUIRED')
    if not agency or not agency['enabled'] or agency['preset_version'] not in policy['approved_presets']:
        raise CapabilityDeniedError('AGENCY_AI_DISABLED')
    if automatic and not (agency['automatic_analysis'] and policy['automatic_allowed']):
        raise CapabilityDeniedError('AUTOMATIC_ANALYSIS_DISABLED')
    if model is not None and model not in policy['approved_models']:
        raise CapabilityDeniedError('MODEL_NOT_APPROVED')
    repair = bool(getattr(ctx, 'maintenance_id', None))
    if repair:
        if capability != 'ANALYSIS' or not maintenance_valid(c):
            raise CapabilityDeniedError('MAINTENANCE_AUTHORITY_UNAVAILABLE')
        if not snapshots:
            raise CapabilityDeniedError('ACCESS_WINDOW_EXPIRED')
        snapshot = snapshots[0]
        mode = 'PLATFORM'
    else:
        allowed_kinds = ('SANDBOX',) if tenant['environment'] == 'SANDBOX' else ('TERM', 'SETUP') if capability == 'INDEX' else ('TERM',)
        snapshot = next((row for row in snapshots if row['ends_at'] > now and row['kind'] in allowed_kinds), None)
        # Only a persisted, still-reserved job may use its captured term during
        # the two-minute completion grace. New requests never get this branch.
        if capability=='ANALYSIS' and ctx.job_id and tenant['environment']=='PRODUCTION':
            from src.services import usage_service as usage
            operation=usage.for_job(c,ctx.job_id)
            if operation and operation['payer']=='TENANT' and operation['state']=='RESERVED' and operation['execution_deadline']>now:
                captured=next((item for item in snapshots if item['id']==operation['entitlement_id'] and item['kind']=='TERM'
                    and item['ends_at']+timedelta(seconds=120)>now),None)
                if captured:
                    snapshot=captured
        mode = 'SANDBOX' if tenant['environment'] == 'SANDBOX' else 'TENANT'
        if snapshot is None and internal_valid and tenant['environment'] == 'PRODUCTION':
            snapshot = next((row for row in snapshots if row['kind'] == 'INTERNAL' and row['ends_at'] > now), None)
            if snapshot:
                mode = 'INTERNAL'
        if snapshot is None:
            raise CapabilityDeniedError('ACTIVE_TERM_REQUIRED' if tenant['environment'] != 'SANDBOX' else 'SANDBOX_EXPIRED')
        if capability == 'ANALYSIS' and mode in ('TENANT', 'INTERNAL'):
            cap = member['personal_action_cap'] if ctx.kind == 'MEMBER' else c.execute('SELECT action_cap_per_term FROM api_credentials WHERE id=%s', (ctx.api_credential_id,)).fetchone()['action_cap_per_term']
            if cap == 0:
                raise CapabilityDeniedError('ACTOR_ACTION_CAP_EXHAUSTED')
    input_limit = min(policy['max_input_characters'], agency['input_character_limit'], snapshot['input_character_limit'])
    if input_characters < 0 or input_characters > input_limit:
        raise CapabilityDeniedError('INPUT_LIMIT_EXCEEDED')
    if mode == 'SANDBOX':
        allowance = c.execute('SELECT * FROM sandbox_allowances WHERE expires_at>%s', (now,)).fetchone()
        if not allowance or allowance['per_attempt_ceiling_microunits'] is None or (check_budget and (allowance['used_provider_attempts'] >= allowance['max_provider_attempts'] or allowance['reserved_cost_microunits'] + allowance['per_attempt_ceiling_microunits'] > allowance['cost_ceiling_microunits'])):
            raise CapabilityDeniedError('SANDBOX_BUDGET_UNAVAILABLE')
        budget_id = None
    else:
        budget = c.execute('SELECT * FROM tenant_provider_budgets WHERE payer=%s AND starts_at<=%s AND ends_at>%s ORDER BY starts_at DESC LIMIT 1',
                           ('PLATFORM' if mode == 'PLATFORM' else 'INTERNAL' if mode == 'INTERNAL' else 'TENANT', now, now)).fetchone()
        if not budget or (check_budget and (budget['used_provider_attempts'] >= budget['max_provider_attempts'] or budget['reserved_cost_microunits'] + budget['per_attempt_ceiling_microunits'] > budget['cost_ceiling_microunits'])):
            raise CapabilityDeniedError('PROVIDER_BUDGET_UNAVAILABLE')
        budget_id = budget['id']
    return Decision(capability, mode, policy['version'], agency['version'], snapshot['id'], budget_id, input_limit)


def job_policy_valid(c, row, *, lock=False):
    if not enabled(c):
        return True
    if lock:
        c.execute('SELECT lock_effective_ai_policy()')
    from src.services import usage_service as usage
    operation=usage.for_job(c,row['id'])
    if operation and not usage.revision_valid(c,operation,lock=lock):
        return False
    try:
        decision=require(c,'LISTINGS' if row['kind']=='IMPORT' else 'INDEX' if row['kind']=='INDEX' else 'ANALYSIS',
                         automatic=bool(operation and operation['prompt_version']=='sales-legacy-v1'),check_budget=False)
    except CapabilityDeniedError:
        return False
    return row['kind'] in ('INDEX','IMPORT') or (decision.platform_version==row['platform_policy_version'] and decision.agency_version==row['agency_policy_version'])


def allowed_projects(c):
    if not current_tenant() or not enabled(c):
        return []
    row=c.execute('SELECT allowed_project_ids FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
    return row['allowed_project_ids'] if row else []


def presentation_instruction(c):
    if not current_tenant() or not enabled(c):
        return ''
    row=c.execute('SELECT language,tone FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
    if not row:
        return ''
    language={'vi':'Vietnamese','en':'English'}[row['language']]
    tone={'PROFESSIONAL':'professional','FRIENDLY':'friendly'}[row['tone']]
    return f'Agency presentation: write customer-facing explanations in {language} with a {tone} tone. Preserve the structured schema, source facts, safety rules and mandatory human review.'


def reserve_provider(c, decision):
    if decision.mode == 'SANDBOX':
        row = c.execute('UPDATE sandbox_allowances SET used_provider_attempts=used_provider_attempts+1, '
            'reserved_cost_microunits=reserved_cost_microunits+per_attempt_ceiling_microunits '
            'WHERE expires_at>clock_timestamp() AND used_provider_attempts<max_provider_attempts '
            'AND reserved_cost_microunits+per_attempt_ceiling_microunits<=cost_ceiling_microunits RETURNING tenant_id').fetchone()
    else:
        row = c.execute('UPDATE tenant_provider_budgets SET used_provider_attempts=used_provider_attempts+1, '
            'reserved_cost_microunits=reserved_cost_microunits+per_attempt_ceiling_microunits '
            'WHERE id=%s AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() '
            'AND used_provider_attempts<max_provider_attempts '
            'AND reserved_cost_microunits+per_attempt_ceiling_microunits<=cost_ceiling_microunits RETURNING id', (decision.budget_id,)).fetchone()
    if not row:
        raise CapabilityDeniedError('PROVIDER_BUDGET_UNAVAILABLE')


def maintenance_valid(c):
    ctx = current_tenant()
    if ctx.kind != 'MEMBER' or not ctx.maintenance_id or not ctx.maintenance_digest:
        return False
    return bool(c.execute('SELECT a.id FROM maintenance_authorizations a JOIN platform_grants g ON g.user_id=a.operator_user_id '
        'JOIN users u ON u.id=g.user_id WHERE a.id=%s AND a.secret_digest=%s AND a.tenant_id=%s AND a.membership_id=%s '
        'AND a.membership_version=%s AND a.identity_version=%s AND a.expires_at>clock_timestamp() AND a.revoked_at IS NULL '
        'AND g.role=\'OPERATOR\' AND g.enabled AND u.state=\'ACTIVE\' AND u.session_version=a.operator_version',
        (ctx.maintenance_id,ctx.maintenance_digest,ctx.tenant_id,ctx.membership_id,ctx.authority_version,ctx.identity_version)).fetchone())


def agency_policy(c):
    ctx=current_tenant()
    if not ctx or ctx.kind!='MEMBER' or not c.execute('SELECT tenant_member_authority_valid() AS valid').fetchone()['valid']:
        raise HTTPException(403,'Workspace authority is required')
    row=c.execute('SELECT * FROM tenant_ai_policy_versions ORDER BY version DESC LIMIT 1').fetchone()
    return dict(row) if row else {'version':0,'enabled':False,'automatic_analysis':False}


def save_agency_policy(c, body):
    ctx=current_tenant()
    current=agency_policy(c)
    if current['version']!=body.version:
        raise HTTPException(409,'Agency policy version changed')
    try:
        with c.transaction():
            c.execute('INSERT INTO tenant_ai_policy_versions(tenant_id,version,enabled,preset_version,language,tone,automatic_analysis,chatbot_enabled,allowed_project_ids,input_character_limit,changed_by) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)', (ctx.tenant_id,body.version+1,body.enabled,body.preset_version,body.language,body.tone,body.automatic_analysis,body.chatbot_enabled,body.allowed_project_ids,body.input_character_limit,ctx.actor_id))
    except Exception as exc:
        import psycopg
        if isinstance(exc,(psycopg.errors.CheckViolation,psycopg.errors.InsufficientPrivilege,psycopg.errors.UniqueViolation)):
            raise HTTPException(409,'Agency policy is outside approved bounds or changed') from None
        raise
    from src.core.database import audit
    audit(c,None,ctx.actor_id,'AGENCY_AI_POLICY_CHANGED',{'version':body.version+1})
    return agency_policy(c)


def issue_maintenance(c, request, *, reason, expires_seconds=900):
    """Server control-plane entry point; never a customer-selectable payer."""
    import hashlib
    import hmac
    import secrets
    from uuid import uuid4

    from src.core.config import settings
    from src.core.security import digest
    from src.services.identity_service import require_platform
    operator=require_platform(c,request,'OPERATOR')
    ctx=current_tenant()
    if not ctx or ctx.kind!='MEMBER' or str(operator['id'])!=ctx.actor_id or not 1<=expires_seconds<=900 or not 1<=len(reason)<=300:
        raise HTTPException(403,'A scoped operator business membership is required')
    if not c.execute('SELECT tenant_member_authority_valid() AS valid').fetchone()['valid'] or not c.execute('SELECT sales_capability FROM memberships WHERE id=%s',(ctx.membership_id,)).fetchone()['sales_capability']:
        raise HTTPException(403,'Assigned business capability is required')
    if len(settings.api_key_secret)<32:
        raise HTTPException(503,'Maintenance authority configuration is unavailable')
    identifier=uuid4()
    token=secrets.token_urlsafe(32)
    keyed=hmac.new(settings.api_key_secret.encode(),('maintenance:'+token).encode(),hashlib.sha256).hexdigest()
    session_hash=digest(request.cookies.get('hm_sale',''))
    expires=c.execute("SELECT LEAST(expires_at,mfa_verified_until,clock_timestamp()+%s*interval '1 second') AS expires FROM auth_sessions WHERE token_hash=%s",(expires_seconds,session_hash)).fetchone()['expires']
    c.execute("SELECT set_config('app.maintenance_session_hash',%s,true)",(session_hash,))
    try:
        c.execute('INSERT INTO maintenance_authorizations(id,tenant_id,membership_id,membership_version,identity_version,operator_user_id,operator_version,secret_digest,reason,operation,expires_at) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,\'ANALYSIS_REPAIR\',%s)',
            (identifier,ctx.tenant_id,ctx.membership_id,ctx.authority_version,ctx.identity_version,operator['id'],operator['session_version'],keyed,reason,expires))
    finally:
        c.execute("SELECT set_config('app.maintenance_session_hash','',true)")
    from src.core.database import audit
    audit(c,None,ctx.actor_id,'MAINTENANCE_AUTHORIZED',{'id':str(identifier),'reason':reason,'expires_at':expires.isoformat()})
    return {'id':identifier,'token':token,'expires_at':expires}


def maintenance_context(ctx, identifier, token):
    import hashlib
    import hmac
    from dataclasses import replace

    from src.core.config import settings
    if ctx.kind!='MEMBER' or len(settings.api_key_secret)<32:
        raise HTTPException(403,'Scoped maintenance authority is required')
    keyed=hmac.new(settings.api_key_secret.encode(),('maintenance:'+token).encode(),hashlib.sha256).hexdigest()
    return replace(ctx,maintenance_id=identifier,maintenance_digest=keyed)
