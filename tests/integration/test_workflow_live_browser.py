"""Real Chromium → production Next proxy → live API → non-owner PostgreSQL RLS.

Synthetic identities and policies only. No intercepted responses or provider calls.
"""
import json
import os
import socket
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import psycopg
import uvicorn

from src.agent import tools as matching
from src.api import main
from src.core import database
from src.core.tenant_context import tenant_scope
from src.services import consultation_sharing, public_tenant_service
from src.services import job_service as jobs
from tests.fixtures.tenants import AGENCY_A
from tests.integration.test_consultation_runtime import workflow_api  # noqa: F401
from tests.integration.test_consultation_sharing import share_api  # noqa: F401
from tests.integration.test_public_tenant_context import (  # noqa: F401
    business_api,
    isolation_database,
    lifecycle,
    pilot_cluster,
    pilot_database,
    public_api,
)
from tests.integration.test_staff_import_runtime import (  # noqa: F401
    commercial_env,
    cost_env,
    credential_api,
    entitlement_env,
    production,
    queue,
    staff_import_env,
    tenant_ai,
    usage_env,
)
from tests.integration.test_tenant_isolation import context


def test_live_browser_consultation_journey(share_api, staff_import_env, monkeypatch):  # noqa: F811
    _, env = share_api
    monkeypatch.setattr(main, 'settings', replace(main.settings, origin='http://localhost:3029,http://localhost:3000'))
    monkeypatch.setattr(public_tenant_service, 'settings', replace(public_tenant_service.settings, trusted_proxies='127.0.0.0/8'))
    monkeypatch.setattr(matching, 'settings', replace(matching.settings, consultation_workflow_enabled=True))
    monkeypatch.setattr(jobs,'settings',replace(jobs.settings,identity_secret=consultation_sharing.settings.identity_secret))
    with psycopg.connect(env.admin_url) as c:
        c.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO pilot_runtime,pilot_worker')
        c.execute("DELETE FROM properties WHERE id='private-a'")
    with tenant_scope(context(AGENCY_A)),database.db(write=True) as c:
        c.execute("UPDATE properties SET title='Synthetic verified home',district='Synthetic district',bedrooms=2 WHERE id=%s", (AGENCY_A.property_id,))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.app, host='127.0.0.1', port=port, log_level='warning', lifespan='off'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    import_done=threading.Event()
    worker_errors=[]
    def dispatch_import():
        from src import worker
        while not import_done.wait(.1):
            try:
                lease=jobs.claim()
                if not lease:
                    continue
                assert lease.row['kind']=='IMPORT', 'Unexpected provider/index job in no-provider browser fixture'
                assert jobs.ready(lease)
                with tenant_scope(jobs.actor_context(lease)):
                    result=worker.execute(lease)
                assert jobs.finish(lease,result=result)['state']=='SUCCEEDED'
                return
            except Exception as error:
                worker_errors.append(repr(error))
                return
    importer=threading.Thread(target=dispatch_import,daemon=True)
    importer.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    assert server.started
    root = Path(__file__).resolve().parents[2]
    evidence = root/'data'/('live-workflow-'+uuid4().hex)
    evidence.mkdir()
    fixture = {'api':f'http://127.0.0.1:{port}', 'agency':AGENCY_A.slug,
               'property':AGENCY_A.property_id, 'evidence':str(evidence)}
    try:
        result = subprocess.run(['node','scripts/verify-workflow-live.mjs'],cwd=root/'web',
            env={**os.environ,'HM_BROWSER_FIXTURE':json.dumps(fixture)},capture_output=True,text=True,timeout=180)
        (evidence/'browser.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
        assert result.returncode == 0, f'Live journey failed; see {evidence}/browser.log\n{result.stdout}\n{result.stderr}'
        assert not worker_errors, worker_errors
    finally:
        import_done.set()
        importer.join(timeout=5)
        server.should_exit=True
        thread.join(timeout=10)
