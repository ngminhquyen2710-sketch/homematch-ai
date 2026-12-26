"""Encrypted durable jobs, fair dispatch leases and fenced outcome commits."""
import hashlib
import json
import secrets
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row

from src.core.config import settings
from src.core.identity_crypto import identity_cipher
from src.core.tenant_context import TenantContext, apply_connection_context, current_tenant, tenant_scope


def cipher():
    try:
        return identity_cipher(settings)
    except (ValueError,TypeError):
        raise HTTPException(503,'Job encryption configuration is unavailable') from None


def encode(value):
    return json.dumps(jsonable_encoder(value),sort_keys=True,separators=(',',':'),ensure_ascii=False)


def encrypt(value):
    return cipher().encrypt(encode(value).encode()).decode()


def decrypt(value):
    return json.loads(cipher().decrypt(value.encode()))


def fresh_authority(c,ctx):
    if ctx.chatbot_conversation_id:
        return ctx.kind == 'MEMBER' and c.execute(
            'SELECT customer_chatbot_authority(%s) AS valid', (ctx.chatbot_conversation_id,)
        ).fetchone()['valid']
    if ctx.kind=='MEMBER':
        return c.execute('SELECT tenant_member_authority_valid() AS valid').fetchone()['valid']
    if ctx.kind=='API':
        return c.execute('SELECT tenant_api_authority_valid() AS valid').fetchone()['valid']
    return False


def source_authority(c,row,ctx):
    if not fresh_authority(c,ctx):
        return False
    payload=decrypt(row['encrypted_payload'])
    if hashlib.sha256(encode(payload).encode()).hexdigest()!=row['payload_digest']:
        return False
    conversation=payload.get('body',{}).get('conversation_id') if row['kind']=='ANALYSIS' else None
    if ctx.chatbot_conversation_id:
        return payload.get('operation') == 'assistant' and conversation == ctx.chatbot_conversation_id
    if ctx.kind=='MEMBER' and conversation:
        return bool(c.execute('SELECT c.id FROM conversations c JOIN tickets t ON t.id=c.ticket_id '
            'JOIN memberships m ON m.legacy_sale_id=t.assigned_sale WHERE c.id=%s AND m.id=%s '
            'AND m.sales_capability AND m.state=\'ACTIVE\'',(conversation,ctx.membership_id)).fetchone())
    return True


def enqueue(c,kind,payload,dedup_key,*,max_attempts=3,deadline_seconds=300,deadline_at=None):
    ctx=current_tenant()
    if not ctx or not fresh_authority(c,ctx):
        raise HTTPException(403,'Job authority is unavailable')
    if not isinstance(payload,dict) or kind not in ('INDEX','ANALYSIS','IMPORT') or not 1<=max_attempts<=5 or not 1<=deadline_seconds<=3600 or not 1<=len(dedup_key)<=200:
        raise HTTPException(422,'Unsupported job parameters')
    if ctx.kind=='API':
        scope='properties:write' if kind in ('INDEX','IMPORT') else 'analysis:write'
        if not c.execute('SELECT tenant_api_authority_valid(%s) AS valid',(scope,)).fetchone()['valid']:
            raise HTTPException(403,'Job scope is insufficient')
    if kind in ('INDEX','IMPORT') and ctx.kind=='MEMBER':
        member=c.execute('SELECT role FROM memberships WHERE id=%s',(ctx.membership_id,)).fetchone()
        if member['role'] not in ('OWNER','ADMIN'):
            raise HTTPException(403,'Inventory administration is required')
    serialized=encode(payload)
    if len(serialized.encode())>64000:
        raise HTTPException(413,'Job input is too large')
    digest=hashlib.sha256(serialized.encode()).hexdigest()
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended('hm-job:'||%s,0))",(str(ctx.tenant_id),))
    existing=c.execute('SELECT * FROM jobs WHERE kind=%s AND dedup_key=%s',(kind,dedup_key)).fetchone()
    if existing:
        if existing['payload_digest']!=digest:
            raise HTTPException(409,'IDEMPOTENCY_CONFLICT')
        return get(c,existing['id'])
    from src.services import entitlement_service as entitlements
    decision=None
    if entitlements.enabled(c) and kind=='ANALYSIS':
        try:
            decision=entitlements.require(c,'ANALYSIS',input_characters=len(serialized))
        except entitlements.CapabilityDeniedError as exc:
            raise HTTPException(403,exc.reason) from None
    identifier=uuid4()
    deadline=datetime.now(UTC)+timedelta(seconds=deadline_seconds)
    if deadline_at is not None:
        if not datetime.now(UTC)<deadline_at<=datetime.now(UTC)+timedelta(seconds=3600):
            raise HTTPException(422,'Invalid execution deadline')
        deadline=deadline_at
    inventory=c.execute('SELECT inventory_version FROM tenants WHERE id=%s',(ctx.tenant_id,)).fetchone()['inventory_version']
    columns='id,tenant_id,kind,actor_id,actor_kind,actor_version,identity_version,inventory_version,dedup_key,payload_digest,encrypted_payload,encrypted_authority,max_attempts,deadline'
    values=[identifier,ctx.tenant_id,kind,ctx.actor_id,ctx.kind,ctx.authority_version,ctx.identity_version,inventory,dedup_key,digest,
            encrypt(payload),encrypt(asdict(ctx)),max_attempts,deadline]
    if decision is not None:
        columns+=',platform_policy_version,agency_policy_version'
        values.extend([decision.platform_version,decision.agency_version])
    c.execute('INSERT INTO jobs('+columns+') VALUES ('+','.join(['%s']*len(values))+')',values)
    c.execute('INSERT INTO job_outbox(id,tenant_id,job_id) VALUES (%s,%s,%s)',(uuid4(),ctx.tenant_id,identifier))
    return projection(c.execute('SELECT * FROM jobs WHERE id=%s',(identifier,)).fetchone())


def projection(row,*,current_inventory=None):
    stale=row['kind']=='ANALYSIS' and current_inventory is not None and current_inventory!=row['inventory_version']
    return {'id':row['id'],'state':row['state'],'attempt':row['attempts'],
            'result':decrypt(row['encrypted_result']) if row['encrypted_result'] and not stale else None,
            'error_code':'STALE_INVENTORY' if stale else row['error_code'],
            'inventory_version':row['inventory_version'],'cancel_requested':row['cancel_requested']}


def get(c,identifier):
    row=c.execute('SELECT * FROM jobs WHERE id=%s',(identifier,)).fetchone()
    if not row:
        raise HTTPException(404,'Job is unavailable')
    if not source_authority(c,row,current_tenant()):
        raise HTTPException(403,'Job source authority changed')
    from src.services import entitlement_service as entitlements
    if entitlements.enabled(c):
        try:
            entitlements.require(c,'READ')
        except entitlements.CapabilityDeniedError as exc:
            raise HTTPException(403,exc.reason) from None
    inventory=c.execute('SELECT inventory_version FROM tenants WHERE id=%s',(row['tenant_id'],)).fetchone()['inventory_version']
    return projection(row,current_inventory=inventory)


def cancel(c,identifier):
    ctx=current_tenant()
    if not ctx or not fresh_authority(c,ctx):
        raise HTTPException(403,'Cancellation authority is unavailable')
    if ctx.kind=='API' and not c.execute("SELECT tenant_api_authority_valid('analysis:write') AS valid").fetchone()['valid']:
        raise HTTPException(403,'Cancellation scope is insufficient')
    row=c.execute('UPDATE jobs SET cancel_requested=true WHERE id=%s AND state IN (\'QUEUED\',\'RUNNING\') RETURNING *',(identifier,)).fetchone()
    if row:
        return projection(row)
    return get(c,identifier)


@contextmanager
def worker_db():
    if not settings.worker_database_url:
        raise HTTPException(503,'Separate worker database authority is required')
    with psycopg.connect(settings.worker_database_url,row_factory=dict_row,connect_timeout=5) as c:
        apply_connection_context(c)
        yield c


@dataclass(frozen=True)
class Lease:
    job_id: UUID
    tenant_id: UUID
    fence: int
    token: str=field(repr=False)
    row: dict=field(repr=False)
    recovered: bool=False

    @property
    def digest(self):
        return hashlib.sha256(self.token.encode()).hexdigest()

    def metadata_context(self):
        return TenantContext(self.tenant_id,'worker','SERVICE',job_id=self.job_id,job_fence=self.fence,job_lease_digest=self.digest)


def claim(*,lease_seconds=120):
    if not 1<=lease_seconds<=120:
        raise ValueError('Lease duration must be bounded')
    with worker_db() as c:
        selected=c.execute("SELECT d.* FROM job_dispatch_directory d JOIN job_tenant_slots s ON s.tenant_id=d.tenant_id "
            "WHERE ((d.state='QUEUED' AND d.available_at<=now()) OR (d.state='RUNNING' AND d.lease_until<=now())) "
            "AND (SELECT count(*) FROM job_dispatch_directory active WHERE active.tenant_id=d.tenant_id "
            "AND active.state='RUNNING' AND active.lease_until>now())<s.max_concurrency "
            "ORDER BY s.last_dispatch_at,d.created_at,d.job_id FOR UPDATE OF d,s SKIP LOCKED LIMIT 1").fetchone()
        if not selected:
            return None
        token=secrets.token_urlsafe(32)
        digest=hashlib.sha256(token.encode()).hexdigest()
        fence=selected['fence']+1
        c.execute("UPDATE job_dispatch_directory SET state='RUNNING',lease_until=now()+%s*interval '1 second',lease_digest=%s,fence=%s WHERE job_id=%s",
                  (lease_seconds,digest,fence,selected['job_id']))
        c.execute('UPDATE job_tenant_slots SET last_dispatch_at=clock_timestamp() WHERE tenant_id=%s',(selected['tenant_id'],))
        lease=Lease(selected['job_id'],selected['tenant_id'],fence,token,{},selected['state']=='RUNNING')
        with tenant_scope(lease.metadata_context()):
            apply_connection_context(c)
            row=c.execute("UPDATE jobs SET state='RUNNING',attempts=attempts+1 WHERE id=%s RETURNING *",(lease.job_id,)).fetchone()
            if not row:
                raise RuntimeError('Dispatch directory references an unavailable job')
        return replace(lease,row=row)


def actor_context(lease):
    fields=decrypt(lease.row['encrypted_authority'])
    for name in ('tenant_id','membership_id','public_route_id','api_credential_id','job_id','maintenance_id'):
        if fields.get(name):
            fields[name]=UUID(fields[name])
    ctx=TenantContext(**fields)
    if ctx.tenant_id!=lease.tenant_id or ctx.actor_id!=lease.row['actor_id'] or ctx.kind!=lease.row['actor_kind'] or ctx.authority_version!=lease.row['actor_version'] or ctx.identity_version!=lease.row['identity_version']:
        raise PermissionError('Stored job authority is inconsistent')
    return replace(ctx,job_id=lease.job_id,job_fence=lease.fence,job_lease_digest=lease.digest)


def lock_lease(c,lease):
    row=c.execute("SELECT job_id FROM job_dispatch_directory WHERE job_id=%s AND fence=%s AND lease_digest=%s "
                  "AND state='RUNNING' AND lease_until>now() FOR UPDATE",(lease.job_id,lease.fence,lease.digest)).fetchone()
    if not row:
        raise HTTPException(409,'JOB_LEASE_LOST')


def renew(lease,*,lease_seconds=120):
    if not 1<=lease_seconds<=120:
        raise ValueError('Lease duration must be bounded')
    with worker_db() as c:
        lock_lease(c,lease)
        c.execute("UPDATE job_dispatch_directory SET lease_until=now()+%s*interval '1 second' WHERE job_id=%s",(lease_seconds,lease.job_id))


def ready(lease):
    with tenant_scope(lease.metadata_context()),worker_db() as c:
        lock_lease(c,lease)
        row=c.execute('SELECT * FROM jobs WHERE id=%s',(lease.job_id,)).fetchone()
    if row['cancel_requested']:
        finish(lease,state='CANCELLED',error_code='CANCELLED')
        return False
    from src.services import usage_service as usage
    with tenant_scope(lease.metadata_context()),worker_db() as c:
        operation=usage.for_job(c,lease.job_id)
    if operation and operation['state']=='UNKNOWN':
        if operation['recovery_deadline']<=datetime.now(UTC):
            finish(lease,state='FAILED',error_code='UNKNOWN_RECOVERY_EXPIRED')
        else:
            finish(lease,state='UNKNOWN',error_code='DISPATCH_OUTCOME_UNKNOWN')
        return False
    if lease.recovered and row['kind']=='ANALYSIS' and row['external_dispatch_started']:
        finish(lease,state='UNKNOWN',error_code='DISPATCH_OUTCOME_UNKNOWN')
        return False
    if row['deadline']<=datetime.now(UTC) or row['attempts']>row['max_attempts']:
        finish(lease,state='FAILED',error_code='DEADLINE' if row['deadline']<=datetime.now(UTC) else 'ATTEMPTS_EXHAUSTED')
        return False
    ctx=actor_context(lease)
    with tenant_scope(ctx),worker_db() as c:
        from src.services.entitlement_service import job_policy_valid
        valid=source_authority(c,row,ctx) and job_policy_valid(c,row)
        fenced=c.execute('SELECT tenant_job_lease_valid(true) AS valid').fetchone()['valid']
    if not valid or not fenced:
        finish(lease,state='CANCELLED',error_code='AUTHORITY_CHANGED' if not valid else 'STALE_INVENTORY')
        return False
    return True


def mark_external_dispatch(lease):
    with tenant_scope(lease.metadata_context()),worker_db() as c:
        lock_lease(c,lease)
        c.execute('UPDATE jobs SET external_dispatch_started=true WHERE id=%s',(lease.job_id,))


def finish(lease,*,result=None,state='SUCCEEDED',error_code=None,retry=False):
    with worker_db() as c:
        lock_lease(c,lease)
        with tenant_scope(lease.metadata_context()):
            apply_connection_context(c)
            row=c.execute('SELECT * FROM jobs WHERE id=%s FOR UPDATE',(lease.job_id,)).fetchone()
        if state=='SUCCEEDED':
            if actor_context(lease).chatbot_conversation_id and (
                not isinstance(result, dict) or result.get('mode') not in ('llm','rule','guardrail')
                or not isinstance(result.get('reply'), str) or not 1 <= len(result['reply']) <= 8000
            ):
                state='FAILED'
                error_code='INVALID_CHATBOT_OUTPUT'
                result=None
        if state=='SUCCEEDED':
            with tenant_scope(actor_context(lease)):
                apply_connection_context(c)
                if current_tenant().chatbot_conversation_id:
                    c.execute('SELECT id FROM conversations WHERE id=%s FOR UPDATE',
                              (current_tenant().chatbot_conversation_id,))
                from src.services.entitlement_service import job_policy_valid
                valid=source_authority(c,row,current_tenant()) and job_policy_valid(c,row,lock=True)
                fenced=c.execute('SELECT tenant_job_write_fence() AS valid').fetchone()['valid']
            if not valid or not fenced or row['cancel_requested']:
                state='CANCELLED'
                error_code='AUTHORITY_CHANGED' if not valid else 'CANCELLED' if row['cancel_requested'] else 'STALE_INVENTORY'
                result=None
        requeue=retry and row['attempts']<row['max_attempts'] and row['deadline']>datetime.now(UTC) and not row['cancel_requested']
        if requeue:
            state='QUEUED'
        with tenant_scope(lease.metadata_context()):
            apply_connection_context(c)
            c.execute('UPDATE jobs SET state=%s,encrypted_result=%s,error_code=%s,finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s',
                      (state,encrypt(result) if result is not None else None,error_code,requeue,lease.job_id))
            from src.services import usage_service as usage
            recovery_at=usage.settle(c,lease.job_id,state,result)
        if state == 'SUCCEEDED' and actor_context(lease).chatbot_conversation_id:
            with tenant_scope(actor_context(lease)):
                apply_connection_context(c)
                from src.services.customer_chatbot import publish
                publish(c, lease.job_id, result)
            with tenant_scope(lease.metadata_context()):
                apply_connection_context(c)
        c.execute("UPDATE job_dispatch_directory SET state=%s,lease_until=NULL,lease_digest=NULL,available_at=now()+%s*interval '1 second' WHERE job_id=%s",
                  ('QUEUED' if requeue or recovery_at else 'DONE',min(60,2**row['attempts']) if requeue else 0,lease.job_id))
        if recovery_at:
            c.execute('UPDATE job_dispatch_directory SET available_at=%s WHERE job_id=%s',(recovery_at,lease.job_id))
        return {'id':lease.job_id,'state':state,'error_code':error_code}
