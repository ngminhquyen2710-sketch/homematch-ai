from dataclasses import replace
from uuid import uuid4

import pytest

from src.core import worker_context
from src.core.tenant_context import TenantContext, tenant_scope


def test_worker_envelope_binds_exact_operation_body_authority_and_expiry(monkeypatch):
    ctx=TenantContext(uuid4(),str(uuid4()),'MEMBER',uuid4(),3,4)
    body={'messages':[{'text':'synthetic data'}]}
    with tenant_scope(ctx):
        signed=worker_context.sign_worker_context('synthetic-service-secret','find',body)
    restored,identifier=worker_context.verify_worker_context('synthetic-service-secret',signed,'find',body)
    assert restored==ctx and identifier
    for secret,envelope,operation,payload in (
        ('wrong-secret',signed,'find',body),
        ('synthetic-service-secret',signed+'broken','find',body),
        ('synthetic-service-secret',signed,'copilot',body),
        ('synthetic-service-secret',signed,'find',{'messages':[]}),
    ):
        with pytest.raises(PermissionError):
            worker_context.verify_worker_context(secret,envelope,operation,payload)
    now=worker_context.time.time()
    monkeypatch.setattr(worker_context.time,'time',lambda:now+31)
    with pytest.raises(PermissionError):
        worker_context.verify_worker_context('synthetic-service-secret',signed,'find',body)


def test_worker_signature_requires_verified_member_or_api_authority():
    with pytest.raises(PermissionError):
        worker_context.sign_worker_context('synthetic-service-secret','find',{})
    ctx=TenantContext(uuid4(),'legacy-buyer-id','GUEST')
    with tenant_scope(ctx),pytest.raises(PermissionError):
        worker_context.sign_worker_context('synthetic-service-secret','find',{})
    credential_id=uuid4()
    with tenant_scope(replace(ctx,kind='API',actor_id=str(credential_id),api_credential_id=credential_id,api_digest='synthetic-hmac')):
        signed=worker_context.sign_worker_context('synthetic-service-secret','find',{})
        assert worker_context.verify_worker_context('synthetic-service-secret',signed,'find',{})[0].kind=='API'
