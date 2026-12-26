"""Read-only DEV scope, separate from member and operator authority."""
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException

from src.core.config import settings
from src.core.database import db
from src.core.security import digest
from src.services.identity_service import require_platform


@contextmanager
def connection(request, role='DEV'):
    with db() as c:
        if settings.tenant_enforcement:
            require_platform(c, request, role)
            if role == 'OPERATOR' and not c.execute("SELECT to_regprocedure('operator_diagnostic_valid()') AS name").fetchone()['name']:
                raise HTTPException(503, 'Apply AI log management migration 035')
            if not c.execute("SELECT to_regprocedure('developer_diagnostic_valid()') AS name").fetchone()['name']:
                raise HTTPException(503, 'Apply diagnostic scope migration 030')
            try:
                tenant_id = UUID(request.query_params.get('tenant_id', ''))
            except ValueError:
                raise HTTPException(400, 'Select a diagnostic agency') from None
            if not c.execute('SELECT id FROM tenants WHERE id=%s', (tenant_id,)).fetchone():
                raise HTTPException(404, 'Diagnostic agency is unavailable')
            c.execute("SELECT set_config('app.tenant_id',%s,true),set_config('app.diagnostic_session_hash',%s,true)",
                      (str(tenant_id),digest(request.cookies.get('hm_sale',''))))
            predicate = 'operator_diagnostic_valid()' if role == 'OPERATOR' else 'developer_diagnostic_valid()'
            if not c.execute('SELECT '+predicate+' AS valid').fetchone()['valid']:
                raise HTTPException(403, 'DEV_DIAGNOSTIC_AUTHORITY_REQUIRED')
            # Respect the same retention cutoff as ordinary tenant reads.
            if not c.execute('SELECT offboarding_read_allowed() AS valid').fetchone()['valid']:
                raise HTTPException(403, 'Diagnostic retention window has ended')
        yield c
