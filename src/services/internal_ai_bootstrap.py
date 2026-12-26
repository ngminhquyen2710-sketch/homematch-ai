"""Deployment-owner issuance of a finite, non-billable internal AI allowance."""
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.core.config import settings
from src.core.tenant_context import TenantContext, apply_connection_context
from src.services.internal_agency_bootstrap import LEGACY_ID

MODEL = 'openai/gpt-oss-120b'
PRESET = 'internal-demo-v1'
PRICE_REFERENCE = 'https://console.groq.com/docs/model/openai/gpt-oss-120b'


def bootstrap_internal_ai(operator_username, *, reason, days=30, attempts=100):
    if not settings.tenant_enforcement or not settings.migration_database_url:
        raise ValueError('Tenant enforcement and a separate migration connection are required')
    if not operator_username or not 1 <= len(reason or '') <= 300 or not 1 <= days <= 30 or not 1 <= attempts <= 100:
        raise ValueError('Require an operator reference, reason, 1-30 days and 1-100 provider attempts')
    with psycopg.connect(settings.migration_database_url,row_factory=dict_row,connect_timeout=5) as c:
        c.execute('SELECT pg_advisory_xact_lock(108)')
        owner = c.execute("SELECT current_user=pg_get_userbyid(relowner) AS valid FROM pg_class WHERE oid=to_regclass('tenant_entitlement_snapshots')").fetchone()
        if not owner or not owner['valid']:
            raise ValueError('Use the schema-owner deployment connection after migration 032')
        c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.internal_bootstrap','verified',true),set_config('app.platform_internal','verified',true)",(str(LEGACY_ID),))
        operator = c.execute("SELECT u.id,u.session_version FROM users u JOIN sales s ON s.id=u.legacy_sale_id JOIN platform_grants g ON g.user_id=u.id WHERE s.username=%s AND u.state='ACTIVE' AND g.role='OPERATOR' AND g.enabled",(operator_username,)).fetchone()
        access = c.execute('SELECT * FROM internal_agency_access WHERE tenant_id=%s',(LEGACY_ID,)).fetchone()
        member = c.execute('SELECT m.*,u.session_version FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.id=%s',(access['owner_membership_id'] if access else None,)).fetchone()
        if not operator or not member or member['role'] != 'OWNER' or member['state'] != 'ACTIVE':
            raise ValueError('An enabled operator reference and existing active internal Owner are required')
        ctx = TenantContext(LEGACY_ID,str(member['user_id']),'MEMBER',membership_id=member['id'],authority_version=member['version'],identity_version=member['session_version'])
        from src.core.tenant_context import tenant_scope
        with tenant_scope(ctx):
            apply_connection_context(c,enforce_role=False)
        c.execute("SELECT set_config('app.internal_bootstrap','verified',true),set_config('app.platform_internal','verified',true)")
        if not c.execute('SELECT internal_ai_access_valid() AS valid').fetchone()['valid']:
            raise ValueError('Internal access is unavailable')
        if c.execute("SELECT id FROM tenant_entitlement_snapshots WHERE source='INTERNAL' LIMIT 1").fetchone():
            raise ValueError('Internal AI already issued; renewal requires a separate reviewed command')
        policy = c.execute('SELECT p.* FROM platform_ai_policy_versions p JOIN platform_ai_policy_current cur ON cur.version=p.version').fetchone()
        if not policy:
            version = c.execute('SELECT coalesce(max(version),0)+1 AS version FROM platform_ai_policy_versions').fetchone()['version']
            c.execute("INSERT INTO platform_ai_policy_versions VALUES(%s,%s,%s,12000,false,'APPROVED',%s,clock_timestamp())",(version,[MODEL],[PRESET],reason))
            c.execute('INSERT INTO platform_ai_policy_current VALUES(1,%s)',(version,))
        elif MODEL not in policy['approved_models'] or PRESET not in policy['approved_presets'] or policy['provenance'] != 'APPROVED':
            raise ValueError('Existing platform policy requires separate approval; it will not be replaced')
        if c.execute('SELECT version FROM tenant_ai_policy_versions LIMIT 1').fetchone():
            raise ValueError('Existing agency policy requires separate review; it will not be replaced')
        c.execute('INSERT INTO tenant_ai_policy_versions(tenant_id,version,preset_version,input_character_limit,changed_by) VALUES(%s,1,%s,12000,%s)',(LEGACY_ID,PRESET,member['user_id']))
        boundary = c.execute("SELECT clock_timestamp() AS starts,LEAST(clock_timestamp()+%s*interval '1 day',%s::timestamptz) AS ends",(days,access['ends_at'])).fetchone()
        identifier = uuid4()
        c.execute("INSERT INTO tenant_entitlement_snapshots(id,tenant_id,kind,source,source_reference,starts_at,ends_at,access_until,listing_capacity,membership_capacity,api_key_capacity,included_actions,input_character_limit) VALUES(%s,%s,'INTERNAL','INTERNAL',%s,%s,%s,%s,%s,%s,%s,0,12000)",(identifier,LEGACY_ID,'internal:'+str(identifier),boundary['starts'],boundary['ends'],boundary['ends'],access['listing_capacity'],access['membership_capacity'],access['api_key_capacity']))
        c.execute("INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference) VALUES(%s,%s,'INTERNAL',%s,%s,'USD',%s,50000,%s,%s)",(uuid4(),LEGACY_ID,boundary['starts'],boundary['ends'],attempts,attempts*50000,reason))
        if not c.execute("SELECT id FROM provider_price_versions WHERE provider='groq' AND model=%s AND starts_at<=clock_timestamp() AND ends_at>clock_timestamp() AND provenance='APPROVED'",(MODEL,)).fetchone():
            c.execute("INSERT INTO provider_price_versions(id,provider,model,currency,starts_at,ends_at,input_microunits_per_million,output_microunits_per_million,cached_microunits_per_million,provenance,approval_reference) VALUES(%s,'groq',%s,'USD',%s,%s,150000,600000,75000,'APPROVED',%s)",(uuid4(),MODEL,boundary['starts'],boundary['ends'],PRICE_REFERENCE))
        c.execute("INSERT INTO platform_audit_events(tenant_id,actor_id,actor_version,action,reason,detail) VALUES(%s,%s,%s,'INTERNAL_AI_ISSUED',%s,%s)",(LEGACY_ID,operator['id'],operator['session_version'],reason,Jsonb({'authorization':'schema-owner deployment command','days':days,'provider_attempts':attempts,'payer':'INTERNAL','customer_credits':0})))
    return {'entitlement_id':str(identifier),'provider_attempts':attempts,'ends_at':boundary['ends'].isoformat()}


def grant_demo_credits(operator_username, *, reason, credits=100000):
    """One explicit demo grant, never a fabricated subscription or payment."""
    if not settings.tenant_enforcement or not settings.migration_database_url or not 1 <= credits <= 1000000 or not 1 <= len(reason or '') <= 300:
        raise ValueError('Deployment connection, reason and bounded credits required')
    with psycopg.connect(settings.migration_database_url, row_factory=dict_row, connect_timeout=5) as c:
        c.execute('SELECT pg_advisory_xact_lock(108)')
        c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.internal_bootstrap','verified',true),set_config('app.platform_internal','verified',true)", (str(LEGACY_ID),))
        if not c.execute('SELECT internal_bootstrap_authorized() AS valid').fetchone()['valid']:
            raise ValueError('Schema-owner demo provisioning required')
        operator = c.execute("SELECT u.id,u.session_version FROM users u JOIN sales s ON s.id=u.legacy_sale_id JOIN platform_grants g ON g.user_id=u.id WHERE s.username=%s AND g.enabled AND g.role='OPERATOR' AND u.state='ACTIVE'", (operator_username,)).fetchone()
        if not operator:
            raise ValueError('Enabled operator reference required')
        snapshot = c.execute("SELECT * FROM tenant_entitlement_snapshots WHERE kind='INTERNAL' AND ends_at>clock_timestamp() ORDER BY starts_at DESC LIMIT 1").fetchone()
        if not snapshot or not c.execute('SELECT internal_ai_access_valid() AS valid').fetchone()['valid']:
            raise ValueError('Active internal AI entitlement required')
        existing = c.execute("SELECT id,actions,expires_at FROM usage_grants WHERE source_reference='demo:chatbot-launch-v1'").fetchone()
        if existing:
            return dict(existing)
        now = c.execute('SELECT clock_timestamp() AS now').fetchone()['now']
        identifier = uuid4()
        c.execute("INSERT INTO usage_grants(id,tenant_id,kind,entitlement_id,source_reference,actions,starts_at,expires_at) VALUES(%s,%s,'DEMO',%s,'demo:chatbot-launch-v1',%s,%s,%s)",
                  (identifier, LEGACY_ID, snapshot['id'], credits, now, snapshot['ends_at']))
        # Keep actual provider spend independently bounded and visibly INTERNAL.
        c.execute("INSERT INTO tenant_provider_budgets(id,tenant_id,payer,starts_at,ends_at,currency,max_provider_attempts,per_attempt_ceiling_microunits,cost_ceiling_microunits,approval_reference) VALUES(%s,%s,'INTERNAL',%s,%s,'USD',1000,50000,50000000,%s)",
                  (uuid4(), LEGACY_ID, now, snapshot['ends_at'], reason))
        c.execute("INSERT INTO platform_audit_events(tenant_id,actor_id,actor_version,action,reason,detail) VALUES(%s,%s,%s,'DEMO_CREDITS_ISSUED',%s,%s)",
                  (LEGACY_ID, operator['id'], operator['session_version'], reason, Jsonb({'credits':credits,'grant_id':str(identifier),'payer':'INTERNAL','provider_attempt_ceiling':1000,'provider_reservation_ceiling_usd':50})))
        return {'id':identifier, 'actions':credits, 'expires_at':snapshot['ends_at']}
