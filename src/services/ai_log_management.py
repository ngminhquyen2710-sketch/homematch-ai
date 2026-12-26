"""Redacted diagnostic controls; authoritative cost evidence has separate retention."""
import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from src.core.tenant_context import current_tenant
from src.services import workspace_service


def agency_admin(c):
    if workspace_service.member(c)['role'] not in ('OWNER', 'ADMIN'):
        raise HTTPException(403, 'AI_LOG_ADMIN_REQUIRED')


def command(c, action, body=None, tenant_id=None):
    if not c.execute("SELECT to_regprocedure('ai_log_command(uuid,text,jsonb)') AS present").fetchone()['present']:
        raise HTTPException(503, 'Apply AI log management migration 035')
    ctx = current_tenant()
    tid = tenant_id or (ctx.tenant_id if ctx else c.execute("SELECT nullif(current_setting('app.tenant_id',true),'')::uuid AS id").fetchone()['id'])
    try:
        return c.execute('SELECT ai_log_command(%s,%s,%s) AS result',
                         (tid, action, Jsonb(body or {}))).fetchone()['result']
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, 'AI_LOG_ADMIN_REQUIRED') from None
    except (psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation):
        raise HTTPException(409, 'LOG_POLICY_VERSION_OR_BOUNDS_CONFLICT') from None


def history(c):
    return c.execute('SELECT action,reason,detail,created_at FROM ai_log_changes '
                     'WHERE tenant_id=nullif(current_setting(\'app.tenant_id\',true),\'\')::uuid '
                     'ORDER BY created_at DESC,id DESC LIMIT 50').fetchall()
